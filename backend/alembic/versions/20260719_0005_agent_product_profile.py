"""add nullable Agent Product Profile projection

Revision ID: 20260719_0005
Revises: 20260516_0004
Create Date: 2026-07-19
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20260719_0005"
down_revision: Union[str, None] = "20260516_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE skills
        ADD COLUMN IF NOT EXISTS agent_product_profile_json JSONB
        """
    )


def downgrade() -> None:
    # Product copy is authored data. Operational rollback disables the feature
    # and deliberately leaves this nullable column intact.
    pass
