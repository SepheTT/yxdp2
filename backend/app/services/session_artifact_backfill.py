from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one
from app.services.artifact_file_validation import validate_run_artifact_file
from app.services import session_artifact_service as sas


@dataclass
class BackfillReport:
    batch_id: str
    scanned_messages: int = 0
    scanned_runs: int = 0
    created_counts: dict[str, int] = field(
        default_factory=lambda: {
            "from_artifact_json": 0,
            "from_run_file": 0,
            "from_run_output": 0,
        }
    )
    skipped_conflict: int = 0
    skipped_invalid_artifact_files: int = 0
    failed: int = 0
    artifact_ids_json_backfilled: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)

    def add_failure(self, *, source: str, record_id: str, error: str) -> None:
        self.failed += 1
        self.failures.append(
            {
                "source": source,
                "record_id": record_id,
                "error": error[:500],
            }
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "scanned_messages": self.scanned_messages,
            "scanned_runs": self.scanned_runs,
            "created_counts": dict(self.created_counts),
            "skipped_conflict": self.skipped_conflict,
            "skipped_invalid_artifact_files": self.skipped_invalid_artifact_files,
            "failed": self.failed,
            "artifact_ids_json_backfilled": self.artifact_ids_json_backfilled,
            "failures": list(self.failures),
        }


def generate_backfill_batch_id(now: Optional[datetime] = None) -> str:
    dt = now or datetime.now(timezone.utc)
    return f"backfill_{dt.strftime('%Y%m%d_%H%M%S')}"


def should_index_run_output(
    *,
    output: str,
    output_format: Optional[str],
    original_output_format: Optional[str],
    has_file_artifacts: bool,
) -> bool:
    if has_file_artifacts:
        return False
    if not (output or "").strip():
        return False
    fmt = str(output_format or "").lower()
    original = str(original_output_format or "").lower()
    return fmt in {"html", "markdown"} or original in {"html", "markdown"} or len(output) > 200


def guess_run_file_content_type(relative_path: str) -> str:
    lower = str(relative_path or "").lower()
    if lower.endswith((".html", ".htm")):
        return "html"
    if lower.endswith((".md", ".markdown")):
        return "markdown"
    if lower.endswith(".txt"):
        return "text"
    return "code"


def run_artifact_file_exists(run_id: str, relative_path: str) -> bool:
    root = (Path(get_settings().storage_root) / "artifacts" / run_id).resolve()
    candidate = (root / relative_path).resolve()
    if root != candidate and not str(candidate).startswith(str(root) + "/"):
        return False
    return candidate.is_file()


def backfill_ai_message_batch(
    conn,
    *,
    batch_id: str,
    limit: int = 100,
    offset: int = 0,
    dry_run: bool = False,
) -> BackfillReport:
    report = BackfillReport(batch_id=batch_id)
    rows = fetch_all(
        conn,
        """
        SELECT cm.message_id, cm.session_id, cm.artifact_json, cm.artifact_ids_json, cs.user_id
        FROM chat_messages cm
        JOIN chat_sessions cs ON cs.session_id = cm.session_id
        WHERE cm.artifact_json IS NOT NULL
          AND cm.artifact_json != ''
        ORDER BY cm.created_at ASC, cm.message_id ASC
        LIMIT %s OFFSET %s
        """,
        (limit, offset),
    )

    for row in rows:
        report.scanned_messages += 1
        message_id = str(row.get("message_id") or "")
        try:
            artifact = json.loads(row["artifact_json"]) if isinstance(row.get("artifact_json"), str) else row.get("artifact_json")
            if not isinstance(artifact, dict):
                raise ValueError("artifact_json is not an object")

            existing = fetch_one(
                conn,
                """
                SELECT artifact_id
                FROM session_artifacts
                WHERE session_id = %s
                  AND source_type = 'ai_generated'
                  AND source_message_id = %s
                LIMIT 1
                """,
                (row["session_id"], message_id),
            )

            artifact_id = existing.get("artifact_id") if existing else None
            if existing:
                report.skipped_conflict += 1
            elif not dry_run:
                created = sas.create_artifact(
                    conn,
                    session_id=row["session_id"],
                    user_id=row["user_id"],
                    source_type="ai_generated",
                    source_message_id=message_id,
                    title=str(artifact.get("title") or "AI 生成"),
                    content_type=str(artifact.get("type") or "code"),
                    size_bytes=len(str(artifact.get("content") or "").encode("utf-8")),
                    editable=True,
                    previewable=True,
                    backfill_batch_id=batch_id,
                )
                if not created or not created.get("artifact_id"):
                    raise ValueError("create_artifact returned empty result")
                artifact_id = created["artifact_id"]
                report.created_counts["from_artifact_json"] += 1
            else:
                report.created_counts["from_artifact_json"] += 1
                artifact_id = "__dry_run__"

            if artifact_id and artifact_id != "__dry_run__" and _should_backfill_message_artifact_id(row.get("artifact_ids_json"), artifact_id):
                sas.append_artifact_id_to_message(conn, message_id, artifact_id)
                report.artifact_ids_json_backfilled += 1
        except Exception as exc:
            report.add_failure(source="artifact_json", record_id=message_id or "unknown", error=str(exc))

    return report


def backfill_run_batch(
    conn,
    *,
    batch_id: str,
    limit: int = 100,
    offset: int = 0,
    dry_run: bool = False,
) -> BackfillReport:
    report = BackfillReport(batch_id=batch_id)
    rows = fetch_all(
        conn,
        """
        SELECT run_id, output, output_artifacts_json, options_json
        FROM general_runs
        WHERE options_json IS NOT NULL
          AND options_json LIKE %s
          -- A failed or cancelled run keeps its files for audit, but they are not
          -- a delivery. Materialising them into a Chat session later would put
          -- artifacts the completion gate rejected back in front of the user.
          AND status = 'success'
        ORDER BY created_at ASC, run_id ASC
        LIMIT %s OFFSET %s
        """,
        ('%"chat_session_id"%', limit, offset),
    )

    session_owner_cache: dict[str, Optional[str]] = {}
    for row in rows:
        run_id = str(row.get("run_id") or "")
        try:
            options = json.loads(row["options_json"]) if isinstance(row.get("options_json"), str) else row.get("options_json")
            if not isinstance(options, dict):
                raise ValueError("options_json is not an object")
            session_id = str(options.get("chat_session_id") or "").strip()
            if not session_id:
                continue

            report.scanned_runs += 1
            user_id = session_owner_cache.get(session_id)
            if user_id is None:
                session_row = fetch_one(
                    conn,
                    "SELECT user_id FROM chat_sessions WHERE session_id = %s",
                    (session_id,),
                )
                user_id = str((session_row or {}).get("user_id") or "")
                session_owner_cache[session_id] = user_id or None
            if not user_id:
                raise ValueError("session owner not found")

            raw_artifacts = row.get("output_artifacts_json")
            parsed_artifacts = json.loads(raw_artifacts) if isinstance(raw_artifacts, str) and raw_artifacts else (raw_artifacts or [])
            artifact_items = parsed_artifacts if isinstance(parsed_artifacts, list) else []
            has_file_artifacts = False

            for item in artifact_items:
                if not isinstance(item, dict):
                    continue
                relative_path = str(item.get("path") or item.get("name") or "").strip()
                if not relative_path:
                    continue
                existing = fetch_one(
                    conn,
                    """
                    SELECT artifact_id
                    FROM session_artifacts
                    WHERE session_id = %s
                      AND source_type = 'job_run'
                      AND source_run_id = %s
                      AND COALESCE(source_artifact_path, '__output__') = %s
                    LIMIT 1
                    """,
                    (session_id, run_id, relative_path),
                )
                if existing:
                    report.skipped_conflict += 1
                    has_file_artifacts = True
                    continue
                if not run_artifact_file_exists(run_id, relative_path):
                    raise FileNotFoundError(f"artifact file missing: {relative_path}")
                validation = validate_run_artifact_file(run_id, relative_path)
                if not validation.valid:
                    report.skipped_invalid_artifact_files += 1
                    continue
                has_file_artifacts = True
                if dry_run:
                    report.created_counts["from_run_file"] += 1
                    continue
                content_type = guess_run_file_content_type(relative_path)
                previewable, editable = sas.derive_artifact_capabilities(
                    content_type,
                    relative_path,
                )
                created = sas.create_artifact(
                    conn,
                    session_id=session_id,
                    user_id=user_id,
                    source_type="job_run",
                    source_run_id=run_id,
                    source_artifact_path=relative_path,
                    title=str(item.get("name") or relative_path),
                    content_type=content_type,
                    size_bytes=int(item["size_bytes"]) if isinstance(item.get("size_bytes"), (int, float)) else None,
                    editable=editable,
                    previewable=previewable,
                    backfill_batch_id=batch_id,
                )
                if not created or not created.get("artifact_id"):
                    raise ValueError(f"create_artifact failed for {relative_path}")
                report.created_counts["from_run_file"] += 1

            output_text = str(row.get("output") or "")
            output_format = ""
            original_output_format = ""
            if artifact_items and isinstance(artifact_items, list):
                # Historical runs may not persist format metadata separately.
                output_format = ""
                original_output_format = ""
            if should_index_run_output(
                output=output_text,
                output_format=output_format,
                original_output_format=original_output_format,
                has_file_artifacts=has_file_artifacts,
            ):
                existing_output = fetch_one(
                    conn,
                    """
                    SELECT artifact_id
                    FROM session_artifacts
                    WHERE session_id = %s
                      AND source_type = 'job_run'
                      AND source_run_id = %s
                      AND COALESCE(source_artifact_path, '__output__') = '__output__'
                    LIMIT 1
                    """,
                    (session_id, run_id),
                )
                if existing_output:
                    report.skipped_conflict += 1
                elif dry_run:
                    report.created_counts["from_run_output"] += 1
                else:
                    content_type = "markdown" if output_text.lstrip().startswith("#") else "text"
                    if "<html" in output_text.lower() or "<div" in output_text.lower():
                        content_type = "html"
                    created = sas.create_artifact(
                        conn,
                        session_id=session_id,
                        user_id=user_id,
                        source_type="job_run",
                        source_run_id=run_id,
                        source_artifact_path=None,
                        title="运行输出",
                        content_type=content_type,
                        size_bytes=len(output_text.encode("utf-8")),
                        editable=True,
                        previewable=True,
                        backfill_batch_id=batch_id,
                    )
                    if not created or not created.get("artifact_id"):
                        raise ValueError("create_artifact failed for __output__")
                    report.created_counts["from_run_output"] += 1
        except Exception as exc:
            report.add_failure(source="run", record_id=run_id or "unknown", error=str(exc))

    return report


def rollback_backfill_batch(conn, batch_id: str) -> dict[str, Any]:
    rows = fetch_all(
        conn,
        """
        SELECT artifact_id, source_message_id
        FROM session_artifacts
        WHERE backfill_batch_id = %s
        """,
        (batch_id,),
    )

    by_message: dict[str, list[str]] = {}
    for row in rows:
        message_id = str(row.get("source_message_id") or "").strip()
        artifact_id = str(row.get("artifact_id") or "").strip()
        if message_id and artifact_id:
            by_message.setdefault(message_id, []).append(artifact_id)

    for message_id, artifact_ids in by_message.items():
        current = fetch_one(
            conn,
            "SELECT artifact_ids_json FROM chat_messages WHERE message_id = %s",
            (message_id,),
        )
        if not current:
            continue
        filtered = [
            aid
            for aid in _load_json_list(current.get("artifact_ids_json"))
            if aid not in set(artifact_ids)
        ]
        conn.execute(
            "UPDATE chat_messages SET artifact_ids_json = %s WHERE message_id = %s",
            (json.dumps(filtered, ensure_ascii=False) if filtered else None, message_id),
        )

    conn.execute("DELETE FROM session_artifacts WHERE backfill_batch_id = %s", (batch_id,))
    return {
        "batch_id": batch_id,
        "deleted_artifacts": len(rows),
        "scrubbed_messages": len(by_message),
    }


def _should_backfill_message_artifact_id(raw_ids: Any, artifact_id: str) -> bool:
    return artifact_id not in set(_load_json_list(raw_ids))


def _load_json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed if str(item).strip()]
