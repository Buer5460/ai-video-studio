"""Tenant-owned optional budget policies.

Revision ID: 0002_tenant_budget_policies
Revises: 0001_initial_core
"""
import sqlalchemy as sa
from alembic import op

revision = "0002_tenant_budget_policies"
down_revision = "0001_initial_core"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "budget_policies",
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("max_single_task_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("daily_limit_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("monthly_limit_cny", sa.Numeric(18, 4), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("tenant_id"),
    )


def downgrade():
    op.drop_table("budget_policies")
