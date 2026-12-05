"""companion device update_requested_at

Revision ID: d2e5f9a3b7c8
Revises: c1d4e8f2a6b7
Create Date: 2026-12-05 18:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d2e5f9a3b7c8"
down_revision: Union[str, Sequence[str], None] = "c1d4e8f2a6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.add_column(sa.Column("update_requested_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.drop_column("update_requested_at")
