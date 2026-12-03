"""Persist file-level quality report for video outputs.

Revision ID: 0005_video_quality_report
Revises: 0004_composition_tasks
"""
import sqlalchemy as sa
from alembic import op

revision = "0005_video_quality_report"
down_revision = "0004_composition_tasks"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "video_outputs",
        sa.Column("quality_report", sa.JSON(), nullable=True),
    )


def downgrade():
    op.drop_column("video_outputs", "quality_report")
