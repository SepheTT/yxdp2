from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass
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
