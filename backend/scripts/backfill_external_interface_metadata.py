#!/usr/bin/env python3
from __future__ import annotations

from app.services.external_skill_interface_metadata_service import main


# Legacy capability-driven pilot backfill kept for the insurance appeal V0 row.
# New profile-backed materialization should use backfill_external_interface_profiles.py.
if __name__ == "__main__":
    raise SystemExit(main())
