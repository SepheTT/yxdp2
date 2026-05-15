"""external facade v0.4 schema

Revision ID: 20260516_0001
Revises: None
Create Date: 2026-05-16
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20260516_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS skill_version_external_interfaces (
            skill_version_id TEXT PRIMARY KEY REFERENCES skill_versions(skill_version_id),
            skill_id TEXT NOT NULL REFERENCES skills(skill_id),
            schema_version TEXT NOT NULL,
            interface_json JSONB NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            created_by TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_skill_version_external_interfaces_skill
        ON skill_version_external_interfaces(skill_id)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_skill_version_external_interfaces_schema_version
        ON skill_version_external_interfaces(schema_version)
        """
    )

    for table_name in ("general_runs", "review_runs"):
        op.execute(
            f"""
            ALTER TABLE {table_name}
            ADD COLUMN IF NOT EXISTS runtime_origin TEXT DEFAULT 'internal'
            """
        )
        op.execute(
            f"""
            UPDATE {table_name}
            SET runtime_origin = 'internal'
            WHERE runtime_origin IS NULL
            """
        )
        op.execute(
            f"""
            ALTER TABLE {table_name}
            ALTER COLUMN runtime_origin SET DEFAULT 'internal'
            """
        )
        op.execute(
            f"""
            ALTER TABLE {table_name}
            ALTER COLUMN runtime_origin SET NOT NULL
            """
        )


def downgrade() -> None:
    pass
