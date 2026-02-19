from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel


class SandboxRunRequest(BaseModel):
    skill_version_id: str
    test_file_id: str
    kb_snapshot_id: Optional[str] = None
    run_mode: Literal["quick", "full"] = "quick"
