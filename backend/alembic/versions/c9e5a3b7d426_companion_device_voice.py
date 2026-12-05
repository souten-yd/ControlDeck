"""companion device voice (機器ごとの読み上げの声と速さ)

Revision ID: c9e5a3b7d426
Revises: b8d4f2a6c315
Create Date: 2026-12-05 23:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c9e5a3b7d426"
down_revision: Union[str, Sequence[str], None] = "b8d4f2a6c315"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.add_column(sa.Column("voice", sa.String(length=16), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("speech_rate", sa.Float(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.drop_column("speech_rate")
        batch_op.drop_column("voice")
