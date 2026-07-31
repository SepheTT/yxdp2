from __future__ import annotations

import csv
import io
import json
import os
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from app.core.config import get_settings


OOXML_REQUIRED_MEMBERS = {
    ".pptx": "ppt/presentation.xml",
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
}
BINARY_DELIVERY_EXTENSIONS = frozenset({".pptx", ".docx", ".xlsx", ".pdf"})
TEXT_FILE_CONTENT_EXTENSIONS = frozenset(
    {
        ".c",
        ".cc",
        ".conf",
        ".cpp",
        ".css",
        ".csv",
        ".go",
        ".h",
        ".hpp",
        ".html",
        ".htm",
        ".ini",
        ".java",
        ".js",
        ".json",
        ".jsx",
        ".log",
        ".md",
        ".markdown",
        ".py",
        ".rb",
        ".rs",
        ".scss",
        ".sh",
        ".sql",
        ".svg",
        ".toml",
        ".ts",
        ".tsv",
        ".tsx",
        ".txt",
        ".xml",
        ".yaml",
        ".yml",
    }
)


@dataclass(frozen=True)
class ArtifactFileValidationResult:
    valid: bool
    reason: str = ""
    expected_type: str = ""
    detected_type: str = ""
    path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "reason": self.reason,
            "expected_type": self.expected_type,
            "detected_type": self.detected_type,
            "path": self.path,
        }


def extension_for_artifact_path(artifact_path: str | os.PathLike[str] | None) -> str:
    return PurePosixPath(str(artifact_path or "")).suffix.lower()


def is_binary_delivery_path(artifact_path: str | os.PathLike[str] | None) -> bool:
    return extension_for_artifact_path(artifact_path) in BINARY_DELIVERY_EXTENSIONS


def is_text_file_content_path_allowed(artifact_path: str | os.PathLike[str] | None) -> bool:
    suffix = extension_for_artifact_path(artifact_path)
    return bool(suffix) and suffix in TEXT_FILE_CONTENT_EXTENSIONS


def validate_text_file_content_target(artifact_path: str | os.PathLike[str] | None) -> ArtifactFileValidationResult:
    suffix = extension_for_artifact_path(artifact_path)
    if not suffix:
        return ArtifactFileValidationResult(
            valid=False,
            reason="missing_extension",
            expected_type="text_file",
            detected_type="unknown",
            path=str(artifact_path or ""),
        )
    if suffix in BINARY_DELIVERY_EXTENSIONS:
        return ArtifactFileValidationResult(
            valid=False,
            reason="binary_extension_requires_existing_file",
            expected_type=suffix.lstrip("."),
            detected_type="text",
            path=str(artifact_path or ""),
        )
    if suffix not in TEXT_FILE_CONTENT_EXTENSIONS:
        return ArtifactFileValidationResult(
            valid=False,
            reason="text_extension_unsupported",
            expected_type="text_file",
            detected_type=suffix.lstrip(".") or "unknown",
            path=str(artifact_path or ""),
        )
    return ArtifactFileValidationResult(valid=True, path=str(artifact_path or ""))


def validate_artifact_file(file_path: Path, artifact_path: str | os.PathLike[str] | None = None) -> ArtifactFileValidationResult:
    path = Path(file_path)
    label = str(artifact_path or path.name)
    suffix = extension_for_artifact_path(label)

    if suffix not in BINARY_DELIVERY_EXTENSIONS:
        return ArtifactFileValidationResult(valid=True, path=label)
    if not path.is_file():
        return ArtifactFileValidationResult(
            valid=False,
            reason="file_missing",
            expected_type=suffix.lstrip("."),
            detected_type="missing",
            path=label,
        )

    if suffix == ".pdf":
        try:
            with path.open("rb") as fh:
                header = fh.read(5)
        except OSError:
            return ArtifactFileValidationResult(
                valid=False,
                reason="file_unreadable",
                expected_type="pdf",
                detected_type="unreadable",
                path=label,
            )
        if header.startswith(b"%PDF"):
            return ArtifactFileValidationResult(valid=True, expected_type="pdf", detected_type="pdf", path=label)
        return ArtifactFileValidationResult(
            valid=False,
            reason="pdf_signature_missing",
            expected_type="pdf",
            detected_type=_detect_short_file_type(path),
            path=label,
        )

    required_member = OOXML_REQUIRED_MEMBERS[suffix]
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
    except zipfile.BadZipFile:
        return ArtifactFileValidationResult(
            valid=False,
            reason="zip_signature_missing",
            expected_type=suffix.lstrip("."),
            detected_type=_detect_short_file_type(path),
            path=label,
        )
    except OSError:
        return ArtifactFileValidationResult(
            valid=False,
            reason="file_unreadable",
            expected_type=suffix.lstrip("."),
            detected_type="unreadable",
            path=label,
        )
    if required_member in names:
        return ArtifactFileValidationResult(
            valid=True,
            expected_type=suffix.lstrip("."),
            detected_type=suffix.lstrip("."),
            path=label,
        )
    return ArtifactFileValidationResult(
        valid=False,
        reason=f"ooxml_member_missing:{required_member}",
        expected_type=suffix.lstrip("."),
        detected_type="zip",
        path=label,
    )


def filter_valid_output_artifacts(output_dir: Path, artifacts: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    root = Path(output_dir).resolve()
    for artifact in artifacts or []:
        if not isinstance(artifact, dict):
            continue
        rel_path = str(artifact.get("path") or artifact.get("name") or "").strip()
        candidate = _safe_child_path(root, rel_path)
        if candidate is None:
            rejected.append({**artifact, "validation": ArtifactFileValidationResult(
                valid=False,
                reason="invalid_relative_path",
                expected_type="artifact_file",
                detected_type="invalid_path",
                path=rel_path,
            ).to_dict()})
            continue
        validation = validate_artifact_file(candidate, rel_path)
        if validation.valid:
            valid.append(artifact)
        else:
            rejected.append({**artifact, "validation": validation.to_dict()})
    return valid, rejected


def validate_run_artifact_file(run_id: str, relative_path: str) -> ArtifactFileValidationResult:
    root = (Path(get_settings().storage_root) / "artifacts" / str(run_id)).resolve()
    candidate = _safe_child_path(root, relative_path)
    if candidate is None:
        return ArtifactFileValidationResult(
            valid=False,
            reason="invalid_relative_path",
            expected_type="artifact_file",
            detected_type="invalid_path",
            path=relative_path,
        )
    return validate_artifact_file(candidate, relative_path)


def _safe_child_path(root: Path, relative_path: str) -> Path | None:
    rel = Path(str(relative_path or ""))
    if not relative_path or rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
        return None
    candidate = (root / rel).resolve()
    if candidate == root or not str(candidate).startswith(str(root) + os.sep):
        return None
    return candidate


# ---------------------------------------------------------------------------
# Completion contract verifier registry
#
# Deterministic host allowlist for the v3 completion contract. A verifier here
# only proves that a file exists, is the declared basic type, and that the
# declared structural validator actually ran. It never claims design quality,
# narrative quality or domain correctness.
# ---------------------------------------------------------------------------

COMPLETION_VALIDATOR_ARTIFACT_FILE = "artifact_file_v1"
COMPLETION_VALIDATOR_JSON_NONEMPTY = "json_nonempty_v1"

COMPLETION_VALIDATOR_IDS = frozenset(
    {COMPLETION_VALIDATOR_ARTIFACT_FILE, COMPLETION_VALIDATOR_JSON_NONEMPTY}
)

# Formats with a deterministic basic verifier owned by this module. A format
# outside this set has no host owner and fails closed at publish time.
COMPLETION_SUPPORTED_FORMATS = frozenset(
    {"pptx", "docx", "xlsx", "pdf", "json", "csv", "tsv", "html", "htm"}
)

# Output object types that carry no family obligation of their own.
GENERIC_OUTPUT_OBJECT_TYPES = frozenset(
    {"artifact", "file", "text", "markdown", "consult_answer"}
)

# Structured/evidence families mapped to the validators that produce a host
# receipt. This registry is intentionally empty: no family validator has been
# proven to emit an unforgeable host receipt yet, so every structured JSON
# deliverable fails closed instead of completing on "it parses".
FAMILY_COMPLETION_VALIDATORS: dict[str, tuple[str, ...]] = {}

_CSV_LIKE_DELIMITERS = {"csv": ",", "tsv": "\t"}
_COMPLETION_MAX_TEXT_PROBE_BYTES = 4 * 1024 * 1024


def completion_validator_has_host_owner(validator_id: str) -> bool:
    return str(validator_id or "").strip().lower() in COMPLETION_VALIDATOR_IDS


def completion_format_has_host_verifier(fmt: str) -> bool:
    return str(fmt or "").strip().lower().lstrip(".") in COMPLETION_SUPPORTED_FORMATS


def resolve_family_completion_validators(
    family_keys: Iterable[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Map family registry keys to mandatory validator IDs.

    Returns ``(mandatory_ids, unresolved_keys)``. An unmapped key is never
    downgraded to "no requirement" — it is reported as unresolved so callers
    fail closed.
    """
    mandatory: list[str] = []
    unresolved: list[str] = []
    for raw_key in family_keys or ():
        key = str(raw_key or "").strip()
        if not key:
            continue
        validator_ids = FAMILY_COMPLETION_VALIDATORS.get(key)
        if not validator_ids:
            unresolved.append(key)
            continue
        mandatory.extend(validator_ids)
    return tuple(dict.fromkeys(mandatory)), tuple(dict.fromkeys(unresolved))


class _StartTagProbe(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.saw_start_tag = False

    def handle_starttag(self, tag: str, attrs: Any) -> None:  # noqa: ARG002
        self.saw_start_tag = True


def _read_completion_text(path: Path, label: str, expected_type: str) -> tuple[str | None, ArtifactFileValidationResult | None]:
    try:
        raw = path.read_bytes()
    except OSError:
        return None, ArtifactFileValidationResult(
            valid=False,
            reason="file_unreadable",
            expected_type=expected_type,
            detected_type="unreadable",
            path=label,
        )
    if not raw.strip():
        return None, ArtifactFileValidationResult(
            valid=False,
            reason="file_empty",
            expected_type=expected_type,
            detected_type="empty",
            path=label,
        )
    try:
        return raw[:_COMPLETION_MAX_TEXT_PROBE_BYTES].decode("utf-8"), None
    except UnicodeDecodeError:
        return None, ArtifactFileValidationResult(
            valid=False,
            reason="not_utf8",
            expected_type=expected_type,
            detected_type="binary",
            path=label,
        )


def validate_json_nonempty(file_path: Path, artifact_path: str | os.PathLike[str] | None = None) -> ArtifactFileValidationResult:
    """``json_nonempty_v1``: parseable UTF-8 JSON with a non-empty top-level object/list."""
    path = Path(file_path)
    label = str(artifact_path or path.name)
    if not path.is_file():
        return ArtifactFileValidationResult(
            valid=False, reason="file_missing", expected_type="json", detected_type="missing", path=label
        )
    text, failure = _read_completion_text(path, label, "json")
    if failure is not None:
        return failure
    try:
        parsed = json.loads(text or "")
    except ValueError:
        return ArtifactFileValidationResult(
            valid=False, reason="json_unparseable", expected_type="json", detected_type="text", path=label
        )
    if not isinstance(parsed, (dict, list)):
        return ArtifactFileValidationResult(
            valid=False,
            reason="json_top_level_not_object_or_list",
            expected_type="json",
            detected_type=type(parsed).__name__,
            path=label,
        )
    if not parsed:
        return ArtifactFileValidationResult(
            valid=False, reason="json_top_level_empty", expected_type="json", detected_type="json", path=label
        )
    return ArtifactFileValidationResult(valid=True, expected_type="json", detected_type="json", path=label)


def _validate_csv_like(path: Path, label: str, fmt: str) -> ArtifactFileValidationResult:
    text, failure = _read_completion_text(path, label, fmt)
    if failure is not None:
        return failure
    delimiter = _CSV_LIKE_DELIMITERS.get(fmt, ",")
    try:
        rows = [row for row in csv.reader(io.StringIO(text or ""), delimiter=delimiter) if any(cell.strip() for cell in row)]
    except (csv.Error, ValueError):
        return ArtifactFileValidationResult(
            valid=False, reason="csv_unparseable", expected_type=fmt, detected_type="text", path=label
        )
    if not rows:
        return ArtifactFileValidationResult(
            valid=False, reason="csv_no_rows", expected_type=fmt, detected_type="text", path=label
        )
    return ArtifactFileValidationResult(valid=True, expected_type=fmt, detected_type=fmt, path=label)


def _validate_html(path: Path, label: str, fmt: str) -> ArtifactFileValidationResult:
    text, failure = _read_completion_text(path, label, fmt)
    if failure is not None:
        return failure
    probe = _StartTagProbe()
    try:
        probe.feed(text or "")
        probe.close()
    except Exception:  # noqa: BLE001 - a parser blow-up is an invalid deliverable
        return ArtifactFileValidationResult(
            valid=False, reason="html_unparseable", expected_type=fmt, detected_type="text", path=label
        )
    if not probe.saw_start_tag:
        return ArtifactFileValidationResult(
            valid=False, reason="html_no_start_tag", expected_type=fmt, detected_type="text", path=label
        )
    return ArtifactFileValidationResult(valid=True, expected_type=fmt, detected_type=fmt, path=label)


def validate_completion_artifact_file(
    file_path: Path,
    artifact_path: str | os.PathLike[str] | None = None,
    *,
    validator_ids: Iterable[str] = (COMPLETION_VALIDATOR_ARTIFACT_FILE,),
) -> ArtifactFileValidationResult:
    """Run every declared completion verifier against one candidate artifact.

    Stricter than :func:`validate_artifact_file`, which stays as-is for the
    existing runtime filter: this one also proves non-binary deliverables are
    non-empty and structurally parseable, and it rejects any format without a
    host owner instead of passing it through.
    """
    path = Path(file_path)
    label = str(artifact_path or path.name)
    fmt = extension_for_artifact_path(label).lstrip(".")
    requested = [str(value or "").strip().lower() for value in validator_ids or ()]
    requested = [value for value in requested if value]
    if not requested:
        return ArtifactFileValidationResult(
            valid=False, reason="completion_validator_missing", expected_type=fmt or "artifact_file", detected_type="unknown", path=label
        )
    unowned = [value for value in requested if value not in COMPLETION_VALIDATOR_IDS]
    if unowned:
        return ArtifactFileValidationResult(
            valid=False,
            reason=f"completion_validator_unavailable:{','.join(sorted(unowned))}",
            expected_type=fmt or "artifact_file",
            detected_type="unknown",
            path=label,
        )
    if not completion_format_has_host_verifier(fmt):
        return ArtifactFileValidationResult(
            valid=False,
            reason="completion_format_unavailable",
            expected_type=fmt or "artifact_file",
            detected_type="unknown",
            path=label,
        )
    if not path.is_file():
        return ArtifactFileValidationResult(
            valid=False, reason="file_missing", expected_type=fmt, detected_type="missing", path=label
        )

    if COMPLETION_VALIDATOR_ARTIFACT_FILE in requested:
        if fmt in {"pptx", "docx", "xlsx", "pdf"}:
            binary_result = validate_artifact_file(path, label)
            if not binary_result.valid:
                return binary_result
        elif fmt == "json":
            base = validate_json_nonempty(path, label)
            if not base.valid:
                return base
        elif fmt in _CSV_LIKE_DELIMITERS:
            csv_result = _validate_csv_like(path, label, fmt)
            if not csv_result.valid:
                return csv_result
        else:  # html / htm
            html_result = _validate_html(path, label, fmt)
            if not html_result.valid:
                return html_result

    if COMPLETION_VALIDATOR_JSON_NONEMPTY in requested:
        json_result = validate_json_nonempty(path, label)
        if not json_result.valid:
            return json_result

    return ArtifactFileValidationResult(valid=True, expected_type=fmt, detected_type=fmt, path=label)


def build_persist_receipt(
    candidates: Iterable[dict[str, Any]],
    persisted: Iterable[dict[str, Any]],
    *,
    rejected: Iterable[dict[str, Any]] = (),
    rescued: Iterable[str] = (),
) -> dict[str, Any]:
    """Pure receipt for one artifact collect/validate/persist cycle.

    ``_persist_artifacts()`` only returns what survived, so "never produced" and
    "produced but could not be stored" used to be indistinguishable. Diffing the
    candidate list against the persisted list recovers that distinction without
    changing the existing persistence signature or adding a database column.
    """
    persisted_list = [dict(item) for item in persisted or () if isinstance(item, dict)]
    persisted_keys = {_artifact_key(item) for item in persisted_list}
    persist_failures = [
        {
            "path": _artifact_key(item),
            "reason": "persist_failed",
        }
        for item in candidates or ()
        if isinstance(item, dict) and _artifact_key(item) not in persisted_keys
    ]
    rejected_list = [
        {
            "path": _artifact_key(item),
            "validation": item.get("validation") if isinstance(item.get("validation"), dict) else {},
        }
        for item in rejected or ()
        if isinstance(item, dict)
    ]
    rescued_list = [str(value or "").strip() for value in rescued or () if str(value or "").strip()]
    return {
        "persisted": persisted_list,
        "rejected": rejected_list,
        "persist_failures": persist_failures,
        "rescued": rescued_list,
    }


def _artifact_key(artifact: dict[str, Any]) -> str:
    return str(artifact.get("path") or artifact.get("name") or "").strip()


def _detect_short_file_type(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            sample = fh.read(16)
    except OSError:
        return "unreadable"
    if sample.startswith(b"PK\x03\x04"):
        return "zip"
    if sample.startswith(b"%PDF"):
        return "pdf"
    if not sample:
        return "empty"
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError:
        return "binary"
    return "text"
