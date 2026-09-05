from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one, loads_json
from app.services.clinical_method_bundle_service import CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER


TABLE_BATCH_ALLOWED_EXTENSIONS = {"xlsx", "xls", "csv"}
TABLE_BATCH_MAX_FILES = 1
TABLE_BATCH_MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024


class LaunchInputValidationError(ValueError):
    def __init__(self, status_code: int, detail: dict[str, Any]):
        super().__init__(str(detail.get("message") or detail.get("error") or "invalid launch input"))
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class LaunchInputValidationResult:
    checked: bool
    runtime_adapter: str | None = None
    file_count: int = 0


def validate_launch_input_files(
    conn: Any,
    *,
    skill_ids: Optional[list[str]] = None,
    skill_metas: Optional[list[dict[str, Any]]] = None,
    file_ids: Optional[list[str]] = None,
    file_metas: Optional[list[dict[str, Any]]] = None,
    case_id: Optional[str] = None,
    launch_contract_snapshot: Optional[dict[str, Any]] = None,
    require_explicit_contract_when_files: bool = False,
    enabled: Optional[bool] = None,
) -> LaunchInputValidationResult:
    """Validate launch files for runtimes with structured file requirements.

    Existing clinical table-batch validation remains adapter-specific. General
    file skills are gated only when an explicit launch_contract declares file
    requirements.
    """
    explicit_file_ids = _dedupe_strings(file_ids or [])
    explicit_file_metas = [dict(item) for item in (file_metas or []) if isinstance(item, dict)]
    contract = _extract_launch_contract(launch_contract_snapshot)
    if require_explicit_contract_when_files and (explicit_file_ids or explicit_file_metas):
        if not _launch_contract_has_file_requirements(contract):
            raise LaunchInputValidationError(
                400,
                {
                    "error": "explicit_file_contract_required",
                    "message": "An implicit child Skill may inherit files only when its published Version declares an explicit file launch contract.",
                },
            )

    if enabled is None:
        enabled = bool(get_settings().feature_launch_input_validator)
    if not enabled:
        return LaunchInputValidationResult(checked=False)

    metas = skill_metas if skill_metas is not None else _load_skill_metas(conn, skill_ids or [])

    if _has_table_batch_runtime(metas) or _launch_contract_requires_table_batch(launch_contract_snapshot):
        files = [
            *_load_effective_files(conn, file_ids=file_ids or [], case_id=case_id),
            *explicit_file_metas,
        ]
        _validate_table_batch_files(files)
        return LaunchInputValidationResult(
            checked=True,
            runtime_adapter=CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
            file_count=len(files),
        )

    if not _launch_contract_has_file_requirements(contract):
        return LaunchInputValidationResult(checked=False)

    files = [
        *_load_effective_files(conn, file_ids=file_ids or [], case_id=case_id),
        *explicit_file_metas,
    ]
    _validate_launch_contract_files(contract or {}, files)
    return LaunchInputValidationResult(
        checked=True,
        runtime_adapter=str((contract or {}).get("runtime_adapter") or "launch_contract"),
        file_count=len(files),
    )


def validate_retry_launch_input_files(
    conn: Any,
    run_id: str,
    *,
    enabled: Optional[bool] = None,
) -> LaunchInputValidationResult:
    run = fetch_one(
        conn,
        """
        SELECT run_id, case_id, skill_ids_json, selected_skills_json
        FROM review_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not run:
        raise LaunchInputValidationError(
            404,
            {
                "error": "resource_not_found",
                "message": f"review run not found: {run_id}",
            },
    )
    skill_ids = _dedupe_strings(loads_json(run.get("skill_ids_json"), []))
    return validate_launch_input_files(
        conn,
        skill_ids=skill_ids,
        case_id=str(run.get("case_id") or ""),
        launch_contract_snapshot=_first_launch_contract_snapshot(
            loads_json(run.get("selected_skills_json"), [])
        ),
        enabled=enabled,
    )


def _has_table_batch_runtime(metas: list[dict[str, Any]]) -> bool:
    return any(
        str(meta.get("runtime_adapter") or "").strip() == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER
        for meta in metas
    )


def _launch_contract_requires_table_batch(snapshot: Optional[dict[str, Any]]) -> bool:
    contract = _extract_launch_contract(snapshot)
    if not isinstance(contract, dict):
        return False
    if str(contract.get("runtime_adapter") or "").strip() == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        return True
    if str(contract.get("result_surface") or "").strip() == "table_batch_report":
        return True
    return False


def _extract_launch_contract(snapshot: Optional[dict[str, Any]]) -> dict[str, Any] | None:
    if not isinstance(snapshot, dict):
        return None
    contract = snapshot.get("launch_contract")
    if isinstance(contract, dict):
        return contract
    if any(
        key in snapshot
        for key in (
            "runtime_adapter",
            "mode",
            "result_surface",
            "requires_upload",
            "accepts_file_types",
            "max_files_per_run",
            "max_file_size_mb",
        )
    ):
        return snapshot
    return None


def _launch_contract_has_file_requirements(contract: dict[str, Any] | None) -> bool:
    if not isinstance(contract, dict):
        return False
    if contract.get("requires_upload") is True:
        return True
    if _accepted_extensions(contract):
        return True
    return False


def _accepted_extensions(contract: dict[str, Any]) -> set[str]:
    return {
        str(item or "").strip().lower().lstrip(".")
        for item in (contract.get("accepts_file_types") or [])
        if str(item or "").strip()
    }


def _positive_int(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _first_launch_contract_snapshot(items: Any) -> dict[str, Any] | None:
    if isinstance(items, dict):
        items = items.get("items") if isinstance(items.get("items"), list) else [items]
    if not isinstance(items, list):
        return None
    for item in items:
        if isinstance(item, dict) and _launch_contract_requires_table_batch(item):
            return item
    return None


def _load_skill_metas(conn: Any, skill_ids: list[str]) -> list[dict[str, Any]]:
    selected = _dedupe_strings(skill_ids)
    if not selected:
        return []
    return fetch_all(
        conn,
        """
        SELECT s.skill_id,
               s.applicable_review_type,
               s.capability_type,
               sv.runtime_adapter
        FROM skills s
        LEFT JOIN LATERAL (
            SELECT runtime_adapter
            FROM skill_versions
            WHERE skill_id = s.skill_id
              AND is_published = 1
            ORDER BY created_at DESC
            LIMIT 1
        ) sv ON TRUE
        WHERE s.skill_id = ANY(%s)
        """,
        (selected,),
    )


def _load_effective_files(
    conn: Any,
    *,
    file_ids: list[str],
    case_id: Optional[str],
) -> list[dict[str, Any]]:
    selected = _dedupe_strings(file_ids)
    if selected:
        rows = fetch_all(
            conn,
            """
            SELECT file_id, original_name, file_size_bytes
            FROM files
            WHERE file_id = ANY(%s)
            ORDER BY original_name ASC
            """,
            (selected,),
        )
        if len(rows) != len(selected):
            found = {str(row.get("file_id") or "") for row in rows}
            missing = [file_id for file_id in selected if file_id not in found]
            raise LaunchInputValidationError(
                404,
                {
                    "error": "resource_not_found",
                    "message": f"file_id not found: {', '.join(missing)}",
                    "file_ids": missing,
                },
            )
        return rows
    case = str(case_id or "").strip()
    if not case:
        return []
    return fetch_all(
        conn,
        """
        SELECT f.file_id, f.original_name, f.file_size_bytes, rcf.file_order
        FROM review_case_files rcf
        JOIN files f ON f.file_id = rcf.file_id
        WHERE rcf.case_id = %s
        ORDER BY rcf.file_order ASC, f.original_name ASC
        """,
        (case,),
    )


def _validate_table_batch_files(files: list[dict[str, Any]]) -> None:
    if not files:
        raise _validation_error(
            "files_required",
            "clinical_table_batch requires exactly one Excel/CSV file.",
            runtime_adapter=CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
            accepted_file_types=sorted(TABLE_BATCH_ALLOWED_EXTENSIONS),
            max_files=TABLE_BATCH_MAX_FILES,
        )
    if len(files) > TABLE_BATCH_MAX_FILES:
        raise _validation_error(
            "too_many_files",
            "clinical_table_batch accepts only one Excel/CSV file per run.",
            runtime_adapter=CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
            file_count=len(files),
            max_files=TABLE_BATCH_MAX_FILES,
        )

    file_row = files[0]
    original_name = str(file_row.get("original_name") or file_row.get("file_id") or "").strip()
    suffix = Path(original_name).suffix.lower().lstrip(".")
    if suffix not in TABLE_BATCH_ALLOWED_EXTENSIONS:
        raise _validation_error(
            "invalid_file_type",
            "clinical_table_batch only accepts .xlsx, .xls, or .csv files.",
            runtime_adapter=CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
            file_id=str(file_row.get("file_id") or ""),
            original_name=original_name,
            actual_extension=suffix or None,
            accepted_file_types=sorted(TABLE_BATCH_ALLOWED_EXTENSIONS),
        )

    size = file_row.get("file_size_bytes")
    if isinstance(size, int) and size > TABLE_BATCH_MAX_FILE_SIZE_BYTES:
        raise _validation_error(
            "file_too_large",
            "clinical_table_batch file exceeds the 50 MB limit.",
            runtime_adapter=CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
            file_id=str(file_row.get("file_id") or ""),
            original_name=original_name,
            file_size_bytes=size,
            max_file_size_bytes=TABLE_BATCH_MAX_FILE_SIZE_BYTES,
        )


def _validate_launch_contract_files(contract: dict[str, Any], files: list[dict[str, Any]]) -> None:
    accepted = _accepted_extensions(contract)
    max_files = _positive_int(contract.get("max_files_per_run"))
    max_size_mb = _positive_int(contract.get("max_file_size_mb"))
    max_size_bytes = max_size_mb * 1024 * 1024 if max_size_mb is not None else None
    runtime_adapter = str(contract.get("runtime_adapter") or "launch_contract").strip() or "launch_contract"

    if contract.get("requires_upload") is True and not files:
        raise _validation_error(
            "files_required",
            "This skill requires uploaded input files before it can run.",
            runtime_adapter=runtime_adapter,
            accepted_file_types=sorted(accepted) if accepted else None,
            max_files=max_files,
            max_file_size_bytes=max_size_bytes,
        )
    if max_files is not None and len(files) > max_files:
        raise _validation_error(
            "too_many_files",
            f"This skill accepts at most {max_files} uploaded file(s) per run.",
            runtime_adapter=runtime_adapter,
            file_count=len(files),
            max_files=max_files,
        )

    for file_row in files:
        original_name = str(file_row.get("original_name") or file_row.get("file_id") or "").strip()
        suffix = Path(original_name).suffix.lower().lstrip(".")
        if accepted and suffix not in accepted:
            raise _validation_error(
                "invalid_file_type",
                "This skill does not accept the uploaded file type.",
                runtime_adapter=runtime_adapter,
                file_id=str(file_row.get("file_id") or ""),
                original_name=original_name,
                actual_extension=suffix or None,
                accepted_file_types=sorted(accepted),
            )
        size = file_row.get("file_size_bytes")
        if max_size_bytes is not None and isinstance(size, int) and size > max_size_bytes:
            raise _validation_error(
                "file_too_large",
                f"This skill file exceeds the {max_size_mb} MB limit.",
                runtime_adapter=runtime_adapter,
                file_id=str(file_row.get("file_id") or ""),
                original_name=original_name,
                file_size_bytes=size,
                max_file_size_bytes=max_size_bytes,
            )


def _validation_error(
    code: str,
    message: str,
    *,
    runtime_adapter: str,
    **extra: Any,
) -> LaunchInputValidationError:
    detail = {
        "error": code,
        "message": message,
        "runtime_adapter": runtime_adapter,
    }
    detail.update({key: value for key, value in extra.items() if value is not None})
    return LaunchInputValidationError(422, detail)


def _dedupe_strings(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = str(raw or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
