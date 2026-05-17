"""external run reverse link indexes

Revision ID: 20260516_0004
Revises: 20260516_0003
Create Date: 2026-05-16
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20260516_0004"
down_revision: Union[str, None] = "20260516_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for table_name in ("general_runs", "review_runs"):
        op.execute(
            f"""
            ALTER TABLE {table_name}
            ADD COLUMN IF NOT EXISTS external_run_id VARCHAR
            """
        )
        op.execute(
            f"""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_{table_name}_external_run_id
            ON {table_name}(external_run_id)
            WHERE external_run_id IS NOT NULL
            """
        )


def downgrade() -> None:
    pass
