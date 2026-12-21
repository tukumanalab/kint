"""add_commuting_allowance_to_users

Revision ID: fc98318d1596
Revises: e9c4a1b2f3d8
Create Date: 2026-12-21 14:49:47.829664

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "fc98318d1596"
down_revision: str | None = "e9c4a1b2f3d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """ユーザーに通勤手当（1出勤あたり）カラムを追加する。"""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("commuting_allowance", sa.Integer(), nullable=True))


def downgrade() -> None:
    """通勤手当カラムを削除する。"""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("commuting_allowance")
