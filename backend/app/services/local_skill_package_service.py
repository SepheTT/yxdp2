from __future__ import annotations

import io
import json
import shutil
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, loads_json
from app.services.compatibility_scanner import validate_runtime_override
from app.services.github_import_service import (
    _build_agent_policy,
    _build_file_manifest,
    _build_scan_kwargs,
    _detect_bundle,
)
from app.services.skill_package_service import (
    create_skill_package,
    get_skill_package,
    update_skill_package_materialization,
)
from app.services.skill_service import create_skill_from_markdown
from app.skills_runtime.skillmd_parser import parse_skill_md
from app.services.compatibility_scanner import scan_bundle


@dataclass
class LocalPackageUpload:
    filename: str
    content: bytes
    relative_path: str | None = None


def _normalize_rel_path(value: str) -> str:
    raw = str(value or "").replace("\\", "/").strip().strip("/")
    if not raw:
        raise ValueError("empty upload path")
    path = PurePosixPath(raw)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"invalid upload path: {value}")
    return str(path)


def _decode_text(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return payload.decode(encoding)
        except Exception:  # noqa: BLE001
            continue
    return payload.decode("utf-8", errors="ignore")


def _load_zip_entries(filename: str, payload: bytes) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(payload), "r") as zf:  # type: ignore[name-defined]
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel_path = _normalize_rel_path(info.filename)
            result[rel_path] = zf.read(info)
    if not result:
        raise ValueError("zip package is empty")
    return result


def _collect_uploaded_files(files: list[LocalPackageUpload]) -> tuple[dict[str, bytes], str]:
    if not files:
        raise ValueError("no files uploaded")
    if len(files) == 1 and files[0].filename.lower().endswith(".zip"):
        return _load_zip_entries(files[0].filename, files[0].content), "zip"

    mapping: dict[str, bytes] = {}
    mode = "directory" if any(str(item.relative_path or "").strip() for item in files) else "file"
    for item in files:
        rel_path = item.relative_path or item.filename
        normalized = _normalize_rel_path(rel_path)
        mapping[normalized] = item.content
    return mapping, mode


def _resolve_bundle_root(file_map: dict[str, bytes]) -> tuple[str, dict[str, bytes]]:
    skill_md_paths = [
        path for path in file_map
        if PurePosixPath(path).name.lower() == "skill.md"
    ]
    if not skill_md_paths:
        raise ValueError("package must contain exactly one SKILL.md")
    if len(skill_md_paths) != 1:
        raise ValueError("package contains multiple SKILL.md files")

    skill_md_path = skill_md_paths[0]
    root = str(PurePosixPath(skill_md_path).parent)
    root_prefix = "" if root in ("", ".") else f"{root}/"
    trimmed: dict[str, bytes] = {}
    for path, payload in file_map.items():
        if root_prefix:
            if not path.startswith(root_prefix):
                continue
            target = path[len(root_prefix):]
        else:
            target = path
        trimmed[target] = payload
    return ("" if root in ("", ".") else root, trimmed)


def _load_optional_manifest(file_map: dict[str, bytes]) -> dict[str, Any]:
    payload = file_map.get("skill.pkg.json")
    if not payload:
        return {}
    try:
        parsed = json.loads(_decode_text(payload))
    except json.JSONDecodeError as exc:
        raise ValueError("skill.pkg.json is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("skill.pkg.json must be a JSON object")
    return parsed


def _detect_local_pack_format(
    *,
    manifest: dict[str, Any],
    file_map: dict[str, bytes],
    parse_result,
    bundle_info: dict[str, Any],
) -> str:
    explicit = str(manifest.get("pack_format") or "").strip()
    if explicit:
        return explicit

    paths = sorted(file_map.keys())
    top_dirs = {PurePosixPath(path).parts[0] for path in paths if len(PurePosixPath(path).parts) > 1}

    if parse_result.is_pharma_skill:
        return "clinical_method_bundle"
    if "workflow" in top_dirs or any(path.endswith((".workflow.json", ".workflow.yaml", ".workflow.yml")) for path in paths):
        return "workflow_bundle"
    if "tools" in top_dirs or bool(manifest.get("tool_specs")):
        return "tool_runtime_bundle"
    if "scripts" in top_dirs:
        if bool(manifest.get("agent_policy")) or "sandbox" in top_dirs:
            return "deep_agent_bundle"
        return "script_bundle"
    if "prompts" in top_dirs or "variables" in manifest or "prompt_refs" in manifest:
        return "prompt_bundle"
    if bundle_info.get("is_bundle"):
        return "prompt_bundle"
    return "prompt_md"


def _persist_bundle_files(package_id: str, file_map: dict[str, bytes]) -> Path:
    settings = get_settings()
    bundle_root = settings.uploads_dir / "skill_packages" / package_id / "bundle"
    if bundle_root.exists():
        shutil.rmtree(bundle_root)
    bundle_root.mkdir(parents=True, exist_ok=True)
    for rel_path, payload in file_map.items():
        target = bundle_root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return bundle_root


def _build_tree_entries(file_map: dict[str, bytes]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for rel_path, payload in sorted(file_map.items()):
        entries.append({
            "path": rel_path,
            "type": "blob",
            "size": len(payload),
        })
    return entries


def import_local_skill_package(
    conn: Any,
    *,
    owner_user_id: str,
    files: list[LocalPackageUpload],
) -> dict[str, Any]:
    raw_files, ingest_mode = _collect_uploaded_files(files)
    source_root, bundle_files = _resolve_bundle_root(raw_files)
    skill_md = _decode_text(bundle_files["SKILL.md"])
    parse_result = parse_skill_md(skill_md)
    manifest = _load_optional_manifest(bundle_files)
    tree_entries = _build_tree_entries(bundle_files)
    bundle_info = _detect_bundle(tree_entries)
    script_contents = {
        path: _decode_text(payload)
        for path, payload in bundle_files.items()
        if path.startswith("scripts/")
    }
    compatibility_report = scan_bundle(
        skill_md,
        tree_entries,
        script_contents=script_contents,
        **_build_scan_kwargs(parse_result.frontmatter),
    )
    pack_format = _detect_local_pack_format(
        manifest=manifest,
        file_map=bundle_files,
        parse_result=parse_result,
        bundle_info=bundle_info,
    )

    package_id = create_skill_package(
        conn,
        package_id=None,
        owner_user_id=owner_user_id,
        source_type="local_upload",
        source_ref=files[0].filename if len(files) == 1 else ingest_mode,
        source_path=source_root or "SKILL.md",
        pack_format=pack_format,
        bundle_root_path="__pending__",
        manifest={
            "entry": "SKILL.md",
            "source": "local_upload",
            "ingest_mode": ingest_mode,
            "skill_name": parse_result.overrides.get("skill_name") or "Untitled Skill",
            "pack_format": pack_format,
            "is_bundle": bundle_info.get("is_bundle", False),
            "suggested_runtime_mode": compatibility_report.suggested_runtime_mode,
            "suggested_execution_protocol": compatibility_report.suggested_execution_protocol,
            "manifest_declared_pack_format": manifest.get("pack_format"),
        },
        file_manifest=_build_file_manifest(tree_entries),
        compatibility_status=compatibility_report.status,
        compatibility_report=asdict(compatibility_report),
        import_status="staged",
    )
    bundle_root = _persist_bundle_files(package_id, bundle_files)
    update_skill_package_materialization(
        conn,
        package_id,
        bundle_root_path=str(bundle_root),
        import_status="staged",
    )
    item = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=True,
    )
    assert item is not None
    return {
        "package_id": package_id,
        "pack_format": pack_format,
        "compatibility_status": compatibility_report.status,
        "suggested_runtime_mode": compatibility_report.suggested_runtime_mode,
        "suggested_execution_protocol": compatibility_report.suggested_execution_protocol,
        "is_bundle": bool(bundle_info.get("is_bundle")),
        "ingest_mode": ingest_mode,
        "package": item,
    }


def _load_bundle_files_from_root(bundle_root: Path) -> dict[str, bytes]:
    if not bundle_root.exists():
        raise ValueError("package bundle root is missing")
    result: dict[str, bytes] = {}
    for path in sorted(bundle_root.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(bundle_root).as_posix()
        result[rel_path] = path.read_bytes()
    return result


def materialize_local_skill_package(
    conn: Any,
    *,
    package_id: str,
    owner_user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    item = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=is_admin,
        include_system=False,
    )
    if not item:
        raise ValueError("skill package not found")

    if item.get("materialized_skill_id") and item.get("materialized_version_id"):
        return {
            "package_id": package_id,
            "skill_id": item.get("materialized_skill_id"),
            "version_id": item.get("materialized_version_id"),
            "already_materialized": True,
        }

    bundle_root_path = str(item.get("bundle_root_path") or "").strip()
    if not bundle_root_path:
        raise ValueError("package bundle root is missing")
    bundle_root = Path(bundle_root_path)
    bundle_files = _load_bundle_files_from_root(bundle_root)
    if "SKILL.md" not in bundle_files:
        raise ValueError("package is missing SKILL.md")

    skill_md = _decode_text(bundle_files["SKILL.md"])
    parse_result = parse_skill_md(skill_md)
    manifest = item.get("manifest") if isinstance(item.get("manifest"), dict) else {}
    compatibility_report = item.get("compatibility_report") if isinstance(item.get("compatibility_report"), dict) else {}
    compatibility_status = str(item.get("compatibility_status") or "").strip().lower()

    if compatibility_status == "incompatible" and not parse_result.is_pharma_skill:
        raise ValueError("package is incompatible and cannot be materialized")

    suggested_runtime_mode = str(
        compatibility_report.get("suggested_runtime_mode")
        or manifest.get("suggested_runtime_mode")
        or "default"
    ).strip() or "default"
    runtime_mode = validate_runtime_override(suggested_runtime_mode, None)
    suggested_protocol = str(
        compatibility_report.get("suggested_execution_protocol")
        or manifest.get("suggested_execution_protocol")
        or "code_block_v1"
    ).strip() or "code_block_v1"
    execution_protocol = (
        "tool_runtime_v1"
        if runtime_mode == "deep_agent" and suggested_protocol == "tool_runtime_v1"
        else "code_block_v1"
    )
    agent_policy = _build_agent_policy(
        has_scripts=any(path.startswith("scripts/") for path in bundle_files),
        runtime_mode=runtime_mode,
        frontmatter_policy=(
            manifest.get("agent_policy")
            if isinstance(manifest.get("agent_policy"), dict)
            else parse_result.frontmatter.get("agent_policy")
            if isinstance(parse_result.frontmatter.get("agent_policy"), dict)
            else None
        ),
    )

    overrides = dict(parse_result.overrides)
    overrides.update({
        "updated_by": owner_user_id,
        "owner_user_id": owner_user_id,
        "visibility_scope": "user",
        "package_id": package_id,
        "materialize_package": True,
        "runtime_mode": runtime_mode,
        "execution_protocol": execution_protocol,
        "agent_policy": agent_policy,
        "version_label": f"package-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
    })

    result = create_skill_from_markdown(
        conn,
        file_name="SKILL.md",
        markdown_text=skill_md,
        overrides=overrides,
        raw_text=skill_md,
    )
    skill_id = str(result["skill_id"])
    version_id = str(result["version_id"])
    skill_md_path = str(bundle_root / "SKILL.md")
    pack_format = str(item.get("pack_format") or manifest.get("pack_format") or "skill_md")
    compatibility_status = str(item.get("compatibility_status") or "").strip() or None
    runtime_status = "pending" if runtime_mode == "deep_agent" else None
    bundle_status = "staging" if runtime_mode == "deep_agent" or any(path.startswith("scripts/") for path in bundle_files) else None

    execute(
        conn,
        """
        UPDATE skill_versions
        SET pack_format = %s,
            skill_md_path = %s,
            runtime_mode = %s,
            execution_protocol = %s,
            agent_policy_json = %s,
            runtime_status = %s,
            bundle_root_path = %s,
            package_id = %s,
            source_ref = %s,
            compatibility_status = %s,
            compatibility_report_json = %s,
            bundle_status = %s
        WHERE skill_version_id = %s
        """,
        (
            pack_format,
            skill_md_path,
            runtime_mode,
            execution_protocol,
            dumps_json(agent_policy) if agent_policy else None,
            runtime_status,
            str(bundle_root),
            package_id,
            item.get("source_ref"),
            compatibility_status,
            dumps_json(compatibility_report) if compatibility_report else None,
            bundle_status,
            version_id,
        ),
    )
    update_skill_package_materialization(
        conn,
        package_id,
        materialized_skill_id=skill_id,
        materialized_version_id=version_id,
        import_status="materialized",
    )
    refreshed = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=is_admin,
        include_system=False,
    )
    return {
        "package_id": package_id,
        "skill_id": skill_id,
        "version_id": version_id,
        "skill_name": result.get("skill_name"),
        "runtime_mode": runtime_mode,
        "execution_protocol": execution_protocol,
        "pack_format": pack_format,
        "already_materialized": False,
        "package": refreshed,
    }
