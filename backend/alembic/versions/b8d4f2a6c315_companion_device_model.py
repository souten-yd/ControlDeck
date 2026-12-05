"""companion device model (機器ごとの使う LLM)

Revision ID: b8d4f2a6c315
Revises: a7c3e5b9d104
Create Date: 2026-12-05 23:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8d4f2a6c315"
down_revision: Union[str, Sequence[str], None] = "a7c3e5b9d104"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.add_column(sa.Column("model", sa.String(length=200), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.drop_column("model")
