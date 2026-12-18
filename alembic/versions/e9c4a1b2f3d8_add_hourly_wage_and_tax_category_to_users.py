"""add_hourly_wage_and_tax_category_to_users

Revision ID: e9c4a1b2f3d8
Revises: d7a1c3e5f9b2
Create Date: 2026-12-17 20:35:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9c4a1b2f3d8"
down_revision: str | None = "d7a1c3e5f9b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """ユーザーに時給単価と税区分カラムを追加する。"""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("hourly_wage", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "tax_category",
                sa.String(),
                nullable=False,
                server_default="monthly_ko",
            )
        )
        batch_op.create_check_constraint(
            "ck_users_tax_category",
            "tax_category IN ('monthly_ko', 'monthly_otsu', 'daily_hei')",
        )


def downgrade() -> None:
    """時給単価と税区分カラムを削除する。"""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_constraint("ck_users_tax_category", type_="check")
        batch_op.drop_column("tax_category")
        batch_op.drop_column("hourly_wage")
