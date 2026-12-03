"""Separate composition tasks from provider clip tasks.

Revision ID: 0004_composition_tasks
Revises: 0003_credit_ledger
"""
import sqlalchemy as sa
from alembic import op

revision = "0004_composition_tasks"
down_revision = "0003_credit_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "composition_tasks",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("timeline", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_composition_tenant_idempotency",
        ),
    )
    op.create_index(
        "ix_composition_tasks_status", "composition_tasks", ["status"]
    )
    op.create_index(
        "ix_composition_tenant_created",
        "composition_tasks",
        ["tenant_id", "created_at"],
    )
    op.create_table(
        "composition_task_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("from_status", sa.String(length=40), nullable=True),
        sa.Column("to_status", sa.String(length=40), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["composition_tasks.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_composition_task_events_task_id",
        "composition_task_events",
        ["task_id"],
    )
    with op.batch_alter_table("video_outputs") as batch:
        batch.alter_column("task_id", existing_type=sa.String(length=64), nullable=True)
        batch.create_foreign_key(
            "fk_video_outputs_composition_task",
            "composition_tasks",
            ["composition_task_id"],
            ["id"],
        )
        batch.add_column(
            sa.Column("composition_task_id", sa.String(length=64), nullable=True)
        )


def downgrade():
    with op.batch_alter_table("video_outputs") as batch:
        batch.drop_column("composition_task_id")
    op.drop_index(
        "ix_composition_task_events_task_id",
        table_name="composition_task_events",
    )
    op.drop_table("composition_task_events")
    op.drop_index("ix_composition_tenant_created", table_name="composition_tasks")
    op.drop_index("ix_composition_tasks_status", table_name="composition_tasks")
    op.drop_table("composition_tasks")
