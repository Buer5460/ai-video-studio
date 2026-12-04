"""Prompt library and pluggable distribution scaffolds.

Revision ID: 0008_prompt_library_and_distribution
Revises: 0007_users_sessions
"""
import sqlalchemy as sa
from alembic import op

revision = "0008_prompt_library_and_distribution"
down_revision = "0007_users_sessions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "prompt_templates",
        sa.Column("id", sa.String(length=80), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=True),
        sa.Column("category", sa.String(length=60), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("prompt_text", sa.Text(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("use_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_prompt_templates_tenant_id", "prompt_templates", ["tenant_id"]
    )
    op.create_index(
        "ix_prompt_templates_scope_category",
        "prompt_templates",
        ["tenant_id", "category"],
    )
    op.create_table(
        "prompt_interactions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("template_id", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["template_id"], ["prompt_templates.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "user_id", "template_id", "action",
            name="uq_prompt_interaction",
        ),
    )
    op.create_table(
        "publisher_accounts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("credential_status", sa.String(length=24), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "platform", "label", name="uq_publisher_account"
        ),
    )
    op.create_index(
        "ix_publisher_accounts_tenant_id", "publisher_accounts", ["tenant_id"]
    )
    op.create_table(
        "distribution_tasks",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("video_output_id", sa.String(length=64), nullable=False),
        sa.Column("platforms", sa.JSON(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("hashtags", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("results", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["video_output_id"], ["video_outputs.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_distribution_tenant_created",
        "distribution_tasks",
        ["tenant_id", "created_at"],
    )
    op.create_index(
        "ix_distribution_tasks_video_output_id",
        "distribution_tasks",
        ["video_output_id"],
    )


def downgrade():
    op.drop_index(
        "ix_distribution_tasks_video_output_id", table_name="distribution_tasks"
    )
    op.drop_index("ix_distribution_tenant_created", table_name="distribution_tasks")
    op.drop_table("distribution_tasks")
    op.drop_index("ix_publisher_accounts_tenant_id", table_name="publisher_accounts")
    op.drop_table("publisher_accounts")
    op.drop_table("prompt_interactions")
    op.drop_index(
        "ix_prompt_templates_scope_category", table_name="prompt_templates"
    )
    op.drop_index("ix_prompt_templates_tenant_id", table_name="prompt_templates")
    op.drop_table("prompt_templates")
