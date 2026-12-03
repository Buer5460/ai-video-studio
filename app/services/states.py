from __future__ import annotations


CLIP_TASK_TRANSITIONS = {
    "draft": {"validated", "awaiting_confirmation", "cancelled"},
    "validated": {"estimated", "awaiting_confirmation", "cancelled"},
    "estimated": {"awaiting_confirmation", "cancelled"},
    "awaiting_confirmation": {"submitting", "cancelled", "expired"},
    "submitting": {
        "submitted",
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "expired",
        "submission_unknown",
        "provider_throttled",
        "cancellation_unknown",
    },
    "provider_throttled": {"submitting", "cancelled", "expired"},
    "cancellation_unknown": {
        "submitted",
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "expired",
    },
    "submission_unknown": {
        "submitted",
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "expired",
    },
    "submitted": {"queued", "running", "succeeded", "failed", "cancelled", "expired", "cancellation_unknown"},
    "queued": {"running", "succeeded", "failed", "cancelled", "expired", "cancellation_unknown"},
    "running": {"succeeded", "failed", "cancelled", "expired", "cancellation_unknown"},
    "succeeded": {
        "downloading",
        "delivery_pending",
        "delivery_failed",
        "delivered",
    },
    "downloading": {"downloaded", "delivery_failed"},
    "downloaded": {"quality_checked", "quality_failed", "delivery_failed"},
    "quality_checked": {"delivered", "quality_failed"},
    "delivery_pending": {"succeeded", "delivery_failed", "delivered"},
    "delivery_failed": {"succeeded", "downloading", "delivered"},
    "quality_failed": {"delivered"},
}

COMPOSITION_TASK_TRANSITIONS = {
    "draft": {"validated", "cancelled"},
    "validated": {"awaiting_confirmation", "queued", "cancelled"},
    "awaiting_confirmation": {"quota_frozen", "cancelled", "expired"},
    "quota_frozen": {"queued", "failed", "cancelled"},
    "queued": {"assembling", "failed", "cancelled", "expired"},
    "assembling": {"transcoding", "failed", "cancelled"},
    "transcoding": {"quality_checked", "failed"},
    "quality_checked": {"delivered", "failed"},
    "failed": {"queued"},
}


def transition_allowed(task_type: str, current: str, target: str) -> bool:
    if current == target:
        return True
    transitions = (
        CLIP_TASK_TRANSITIONS
        if task_type == "clip"
        else COMPOSITION_TASK_TRANSITIONS
        if task_type == "composition"
        else None
    )
    if transitions is None:
        return False
    return target in transitions.get(current, set())
