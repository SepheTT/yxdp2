"""external facade admin exposure support

Revision ID: 20260516_0002
Revises: 20260516_0001
Create Date: 2026-05-16
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20260516_0002"
down_revision: Union[str, None] = "20260516_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE external_idempotency_keys
        ADD COLUMN IF NOT EXISTS first_request_fingerprint_json TEXT
        """
    )
    op.execute(
        """
        ALTER TABLE external_idempotency_keys
        ADD COLUMN IF NOT EXISTS replay_warning_json TEXT
        """
    )


def downgrade() -> None:
    pass
