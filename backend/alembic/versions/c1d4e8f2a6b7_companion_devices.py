"""companion devices and pairings

Revision ID: c1d4e8f2a6b7
Revises: b5e1c7a93d20
Create Date: 2026-12-05 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c1d4e8f2a6b7"
down_revision: Union[str, Sequence[str], None] = "b5e1c7a93d20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "companion_devices",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("kind", sa.String(length=32), nullable=False, server_default="m5-stopwatch"),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_ip", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("firmware", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("conversation_id", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("companion_devices") as batch_op:
        batch_op.create_index(batch_op.f("ix_companion_devices_user_id"), ["user_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_companion_devices_key_hash"), ["key_hash"], unique=True)
    op.create_table(
        "companion_pairings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("companion_pairings") as batch_op:
        batch_op.create_index(batch_op.f("ix_companion_pairings_user_id"), ["user_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_companion_pairings_code_hash"), ["code_hash"], unique=True)


def downgrade() -> None:
    op.drop_table("companion_pairings")
    op.drop_table("companion_devices")
