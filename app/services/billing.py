from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CreditTransaction,
    TaskEvent,
    Tenant,
    UsageLedger,
    VideoTask,
    utcnow,
)


class BillingError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _transaction(
    db: Session,
    *,
    tenant: Tenant,
    task: VideoTask,
    transaction_type: str,
    amount: Decimal,
    idempotency_key: str,
    actor: str,
    reason: str,
) -> None:
    db.add(
        CreditTransaction(
            id=f"credit_{uuid.uuid4().hex}",
            tenant_id=tenant.id,
            task_id=task.id,
            transaction_type=transaction_type,
            amount_cny=amount,
            available_after_cny=tenant.available_credit_cny,
            frozen_after_cny=tenant.frozen_credit_cny,
            idempotency_key=idempotency_key,
            actor=actor,
            reason=reason[:255],
            created_at=utcnow(),
        )
    )


def freeze_task_quote(db: Session, task: VideoTask, actor: str) -> Decimal:
    """Reserve the confirmed customer quote; caller owns the surrounding transaction."""
    ledger = db.scalar(
        select(UsageLedger).where(UsageLedger.task_id == task.id).with_for_update()
    )
    tenant = db.scalar(
        select(Tenant).where(Tenant.id == task.tenant_id).with_for_update()
    )
    if not ledger or not tenant:
        raise BillingError("billing_record_missing", "Billing account or quote ledger is missing")
    if ledger.billing_status == "frozen":
        return Decimal(task.customer_price_cny or 0)
    if ledger.billing_status != "quoted":
        raise BillingError("quote_not_reservable", "Quote is not available for reservation")

    amount = Decimal(task.customer_price_cny or 0)
    if not amount.is_finite() or amount <= 0:
        raise BillingError("invalid_quote_amount", "Confirmed quote amount is invalid")
    if Decimal(tenant.available_credit_cny) < amount:
        raise BillingError("insufficient_credits", "Insufficient available credits for this quote")

    tx_key = f"freeze:{task.id}"
    if db.scalar(
        select(CreditTransaction.id).where(CreditTransaction.idempotency_key == tx_key)
    ):
        return amount

    tenant.available_credit_cny = Decimal(tenant.available_credit_cny) - amount
    tenant.frozen_credit_cny = Decimal(tenant.frozen_credit_cny) + amount
    tenant.credit_version += 1
    ledger.billing_status = "frozen"
    ledger.settlement_status = "reserved"
    task.billing_status = "frozen"
    db.flush()
    _transaction(
        db,
        tenant=tenant,
        task=task,
        transaction_type="freeze",
        amount=amount,
        idempotency_key=tx_key,
        actor=actor,
        reason="User confirmed quote; reserve customer credits",
    )
    return amount


def release_task_reservation(
    db: Session,
    task: VideoTask,
    *,
    actor: str,
    reason: str,
    actual_provider_cost_cny: Decimal = Decimal("0"),
) -> None:
    """Release a frozen quote after a known pre-acceptance failure."""
    ledger = db.scalar(
        select(UsageLedger).where(UsageLedger.task_id == task.id).with_for_update()
    )
    tenant = db.scalar(
        select(Tenant).where(Tenant.id == task.tenant_id).with_for_update()
    )
    if not ledger or not tenant:
        raise BillingError("billing_record_missing", "Billing account or quote ledger is missing")
    if ledger.billing_status in {"released", "refunded"}:
        return
    if ledger.billing_status != "frozen":
        raise BillingError("reservation_not_frozen", "No frozen quote exists to release")

    reserved = Decimal(task.customer_price_cny or 0)
    actual = Decimal(actual_provider_cost_cny)
    if actual != 0:
        raise BillingError(
            "reconcile_required",
            "A non-zero provider cost requires settlement, not pre-acceptance release",
        )
    if Decimal(tenant.frozen_credit_cny) < reserved:
        raise BillingError("frozen_balance_mismatch", "Frozen credit balance is inconsistent")

    tenant.frozen_credit_cny = Decimal(tenant.frozen_credit_cny) - reserved
    tenant.available_credit_cny = Decimal(tenant.available_credit_cny) + reserved
    tenant.credit_version += 1
    ledger.actual_provider_cost_cny = Decimal("0")
    ledger.customer_price_cny = Decimal("0")
    ledger.gross_margin_cny = Decimal("0")
    ledger.billing_status = "released"
    ledger.settlement_status = "released"
    task.actual_provider_cost_cny = Decimal("0")
    task.customer_price_cny = Decimal("0")
    task.gross_margin_cny = Decimal("0")
    task.billing_status = "released"
    task.settlement_status = "released"
    db.flush()
    _transaction(
        db,
        tenant=tenant,
        task=task,
        transaction_type="release",
        amount=reserved,
        idempotency_key=f"release:{task.id}",
        actor=actor,
        reason=reason,
    )


def mark_reconciliation_pending(
    db: Session,
    task: VideoTask,
    provider_usage: dict | None = None,
) -> None:
    ledger = db.scalar(select(UsageLedger).where(UsageLedger.task_id == task.id))
    if ledger and ledger.billing_status == "frozen":
        ledger.billing_status = "pending_reconciliation"
        ledger.settlement_status = "pending"
        task.billing_status = "pending_reconciliation"
        task.settlement_status = "pending"
    if ledger and provider_usage is not None:
        ledger.provider_usage = provider_usage


def settle_task(
    db: Session,
    task_id: str,
    *,
    actual_provider_cost_cny: Decimal,
    customer_price_cny: Decimal,
    actor: str,
    reason: str,
) -> UsageLedger:
    """Settle only after actual supplier cost is reconciled; does not infer price from tokens."""
    actual = Decimal(actual_provider_cost_cny)
    customer_charge = Decimal(customer_price_cny)
    if not actual.is_finite() or actual < 0:
        raise BillingError("invalid_actual_cost", "Actual provider cost must be finite and non-negative")
    if not customer_charge.is_finite() or customer_charge < 0:
        raise BillingError("invalid_customer_price", "Customer price must be finite and non-negative")

    task = db.scalar(
        select(VideoTask).where(VideoTask.id == task_id).with_for_update()
    )
    if not task:
        raise BillingError("task_not_found", "Task not found")
    if task.status not in {
        "succeeded",
        "failed",
        "cancelled",
        "expired",
        "delivery_failed",
        "quality_failed",
        "delivered",
    }:
        raise BillingError(
            "task_not_terminal",
            "Supplier cost can only be settled after the task reaches a terminal state",
        )
    ledger = db.scalar(
        select(UsageLedger).where(UsageLedger.task_id == task_id).with_for_update()
    )
    tenant = db.scalar(
        select(Tenant).where(Tenant.id == task.tenant_id).with_for_update()
    )
    if not ledger or not tenant:
        raise BillingError("billing_record_missing", "Billing account or usage ledger is missing")
    if ledger.billing_status not in {"frozen", "pending_reconciliation"}:
        if ledger.billing_status in {"settled", "refunded"}:
            return ledger
        raise BillingError("task_not_settleable", "Task does not have a frozen reservation")

    reserved = Decimal(task.customer_price_cny or 0)
    if customer_charge > reserved:
        raise BillingError(
            "customer_charge_exceeds_quote",
            "Final customer price cannot exceed the user-confirmed quote",
        )
    if Decimal(tenant.frozen_credit_cny) < reserved:
        raise BillingError("frozen_balance_mismatch", "Frozen credit balance is inconsistent")
    if db.scalar(
        select(CreditTransaction.id).where(
            CreditTransaction.idempotency_key == f"settle:{task.id}"
        )
    ):
        return ledger

    released = reserved - customer_charge
    tenant.frozen_credit_cny = Decimal(tenant.frozen_credit_cny) - reserved
    tenant.available_credit_cny = Decimal(tenant.available_credit_cny) + released
    tenant.credit_version += 1
    ledger.actual_provider_cost_cny = actual
    ledger.customer_price_cny = customer_charge
    ledger.gross_margin_cny = customer_charge - actual
    ledger.billing_status = "settled" if customer_charge > 0 else "refunded"
    ledger.settlement_status = "settled" if customer_charge > 0 else "refunded"
    task.actual_provider_cost_cny = actual
    task.customer_price_cny = customer_charge
    task.gross_margin_cny = customer_charge - actual
    task.billing_status = ledger.billing_status
    task.settlement_status = ledger.settlement_status
    db.flush()

    if customer_charge > 0:
        _transaction(
            db,
            tenant=tenant,
            task=task,
            transaction_type="settle",
            amount=customer_charge,
            idempotency_key=f"settle:{task.id}",
            actor=actor,
            reason=reason,
        )
    if released > 0:
        _transaction(
            db,
            tenant=tenant,
            task=task,
            transaction_type="release",
            amount=released,
            idempotency_key=f"refund-reserve:{task.id}",
            actor=actor,
            reason="Release unused confirmed reservation: " + reason,
        )
    db.add(
        TaskEvent(
            id=f"event_{uuid.uuid4().hex}",
            task_id=task.id,
            from_status=task.status,
            to_status=task.status,
            actor=actor,
            event_type="billing_settled",
            details={
                "actual_provider_cost_cny": str(actual),
                "customer_price_cny": str(customer_charge),
                "gross_margin_cny": str(customer_charge - actual),
                "reason": reason[:200],
            },
        )
    )
    db.commit()
    db.refresh(ledger)
    return ledger


def refund_settled_task(
    db: Session,
    task_id: str,
    *,
    amount_cny: Decimal,
    idempotency_key: str,
    actor: str,
    reason: str,
) -> UsageLedger:
    refund_amount = Decimal(amount_cny)
    if not refund_amount.is_finite() or refund_amount <= 0:
        raise BillingError("invalid_refund_amount", "Refund must be finite and greater than zero")
    ledger = db.scalar(
        select(UsageLedger).where(UsageLedger.task_id == task_id).with_for_update()
    )
    task = db.scalar(select(VideoTask).where(VideoTask.id == task_id).with_for_update())
    if not ledger or not task:
        raise BillingError("billing_record_missing", "Task billing record is missing")
    if db.scalar(
        select(CreditTransaction.id).where(
            CreditTransaction.idempotency_key == idempotency_key
        )
    ):
        return ledger
    if ledger.billing_status not in {"settled", "partially_refunded", "refunded"}:
        raise BillingError("task_not_refundable", "Only settled charges can be refunded")
    charged = Decimal(ledger.customer_price_cny)
    if refund_amount > charged:
        raise BillingError("refund_exceeds_charge", "Refund exceeds the settled customer charge")
    tenant = db.scalar(
        select(Tenant).where(Tenant.id == task.tenant_id).with_for_update()
    )
    if not tenant:
        raise BillingError("tenant_not_found", "Tenant billing account is missing")

    ledger.customer_price_cny = charged - refund_amount
    ledger.gross_margin_cny = ledger.customer_price_cny - Decimal(
        ledger.actual_provider_cost_cny or 0
    )
    ledger.billing_status = "refunded" if ledger.customer_price_cny == 0 else "partially_refunded"
    ledger.settlement_status = ledger.billing_status
    task.customer_price_cny = ledger.customer_price_cny
    task.gross_margin_cny = ledger.gross_margin_cny
    task.billing_status = ledger.billing_status
    task.settlement_status = ledger.settlement_status
    tenant.available_credit_cny = Decimal(tenant.available_credit_cny) + refund_amount
    tenant.credit_version += 1
    db.flush()
    _transaction(
        db,
        tenant=tenant,
        task=task,
        transaction_type="refund",
        amount=refund_amount,
        idempotency_key=idempotency_key,
        actor=actor,
        reason=reason,
    )
    db.add(
        TaskEvent(
            id=f"event_{uuid.uuid4().hex}",
            task_id=task.id,
            from_status=task.status,
            to_status=task.status,
            actor=actor,
            event_type="billing_refunded",
            details={"refund_amount_cny": str(refund_amount), "reason": reason[:200]},
        )
    )
    db.commit()
    db.refresh(ledger)
    return ledger
