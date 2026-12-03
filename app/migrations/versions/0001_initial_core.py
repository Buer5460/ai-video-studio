"""Initial core tenant, project, task, event and output tables.

Revision ID: 0001_initial_core
Revises:
"""
from alembic import op

from app.db import Base
from app import models  # noqa: F401 - register model metadata

revision = "0001_initial_core"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    Base.metadata.create_all(bind=op.get_bind())


def downgrade():
    Base.metadata.drop_all(bind=op.get_bind())
