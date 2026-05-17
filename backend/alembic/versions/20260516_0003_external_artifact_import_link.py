"""external facade artifact imported file link

Revision ID: 20260516_0003
Revises: 20260516_0002
Create Date: 2026-05-16
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20260516_0003"
down_revision: Union[str, None] = "20260516_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE external_run_artifacts
        ADD COLUMN IF NOT EXISTS imported_file_id VARCHAR
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_external_artifacts_imported_file_id
        ON external_run_artifacts(imported_file_id)
        WHERE imported_file_id IS NOT NULL
        """
    )


def downgrade() -> None:
    pass
