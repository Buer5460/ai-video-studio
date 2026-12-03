"""Initial core tenant, project, clip task, event and output tables.

Revision ID: 0001_initial_core
Revises:

This migration is an explicit schema snapshot. Do not use current ORM metadata
here: later model fields belong in later migrations.
"""
import sqlalchemy as sa
from alembic import op

revision = "0001_initial_core"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tenants",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "projects",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("budget_limit_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_projects_tenant_id", "projects", ["tenant_id"])
    op.create_table(
        "video_tasks",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("estimated_cost_cny", sa.Numeric(18, 4), nullable=False),
        sa.Column("actual_provider_cost_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("customer_price_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("billing_status", sa.String(length=32), nullable=False),
        sa.Column("settlement_status", sa.String(length=32), nullable=False),
        sa.Column("quote_id", sa.String(length=64), nullable=False),
        sa.Column("quote_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_task_id", sa.String(length=128), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("usage", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_task_tenant_idempotency"),
        sa.UniqueConstraint("provider_task_id"),
    )
    op.create_index("ix_video_tasks_status", "video_tasks", ["status"])
    op.create_index(
        "ix_video_tasks_tenant_created", "video_tasks", ["tenant_id", "created_at"]
    )
    op.create_table(
        "video_task_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("from_status", sa.String(length=40), nullable=True),
        sa.Column("to_status", sa.String(length=40), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["video_tasks.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_video_task_events_task_id", "video_task_events", ["task_id"])
    op.create_table(
        "video_outputs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("tos_key", sa.String(length=1024), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("duration_seconds", sa.Numeric(12, 4), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("video_codec", sa.String(length=80), nullable=True),
        sa.Column("audio_codec", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["video_tasks.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tos_key"),
    )
    op.create_index("ix_video_outputs_tenant_id", "video_outputs", ["tenant_id"])
    op.create_index("ix_video_outputs_project_id", "video_outputs", ["project_id"])
    op.create_index("ix_video_outputs_task_id", "video_outputs", ["task_id"])


def downgrade():
    op.drop_index("ix_video_outputs_task_id", table_name="video_outputs")
    op.drop_index("ix_video_outputs_project_id", table_name="video_outputs")
    op.drop_index("ix_video_outputs_tenant_id", table_name="video_outputs")
    op.drop_table("video_outputs")
    op.drop_index("ix_video_task_events_task_id", table_name="video_task_events")
    op.drop_table("video_task_events")
    op.drop_index("ix_video_tasks_tenant_created", table_name="video_tasks")
    op.drop_index("ix_video_tasks_status", table_name="video_tasks")
    op.drop_table("video_tasks")
    op.drop_index("ix_projects_tenant_id", table_name="projects")
    op.drop_table("projects")
    op.drop_table("tenants")
