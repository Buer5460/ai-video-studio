"""Credit freeze and usage ledger.

Revision ID: 0003_credit_ledger
Revises: 0002_tenant_budget_policies
"""
import sqlalchemy as sa
from alembic import op

revision = "0003_credit_ledger"
down_revision = "0002_tenant_budget_policies"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "video_tasks",
        sa.Column("gross_margin_cny", sa.Numeric(18, 4), nullable=True),
    )
    op.add_column(
        "tenants",
        sa.Column(
            "available_credit_cny",
            sa.Numeric(18, 4),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "tenants",
        sa.Column(
            "frozen_credit_cny",
            sa.Numeric(18, 4),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "tenants",
        sa.Column("credit_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "usage_ledger",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("estimated_cost_cny", sa.Numeric(18, 4), nullable=False),
        sa.Column("actual_provider_cost_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("customer_price_cny", sa.Numeric(18, 4), nullable=False),
        sa.Column("gross_margin_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("pricing_basis", sa.String(length=255), nullable=False),
        sa.Column("billing_status", sa.String(length=32), nullable=False),
        sa.Column("settlement_status", sa.String(length=32), nullable=False),
        sa.Column("provider_usage", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["video_tasks.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id"),
    )
    op.create_index("ix_usage_ledger_tenant_id", "usage_ledger", ["tenant_id"])
    op.create_table(
        "credit_transactions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("transaction_type", sa.String(length=32), nullable=False),
        sa.Column("amount_cny", sa.Numeric(18, 4), nullable=False),
        sa.Column("available_after_cny", sa.Numeric(18, 4), nullable=False),
        sa.Column("frozen_after_cny", sa.Numeric(18, 4), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["video_tasks.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_credit_tx_idempotency"),
    )
    op.create_index(
        "ix_credit_tx_tenant_created",
        "credit_transactions",
        ["tenant_id", "created_at"],
    )


def downgrade():
    op.drop_index("ix_credit_tx_tenant_created", table_name="credit_transactions")
    op.drop_table("credit_transactions")
    op.drop_index("ix_usage_ledger_tenant_id", table_name="usage_ledger")
    op.drop_table("usage_ledger")
    op.drop_column("video_tasks", "gross_margin_cny")
    op.drop_column("tenants", "credit_version")
    op.drop_column("tenants", "frozen_credit_cny")
    op.drop_column("tenants", "available_credit_cny")
