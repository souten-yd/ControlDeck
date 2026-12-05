"""companion device pending_message_id

Revision ID: a7c3e5b9d104
Revises: d2e5f9a3b7c8
Create Date: 2026-12-05 21:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7c3e5b9d104"
down_revision: Union[str, Sequence[str], None] = "d2e5f9a3b7c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.add_column(sa.Column("pending_message_id", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.drop_column("pending_message_id")
