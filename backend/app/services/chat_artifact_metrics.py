from __future__ import annotations

import json
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def emit_artifact_metric(
    name: str,
    *,
    value: int | float = 1,
    metric_type: str = "counter",
    tags: Optional[dict[str, Any]] = None,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> None:
    payload = {
        "metric": name,
        "type": metric_type,
        "value": value,
        "tags": tags or {},
        "user_id": user_id,
        "session_id": session_id,
    }
    logger.info("chat_artifact_metric %s", json.dumps(payload, ensure_ascii=False, sort_keys=True))
