"""Skill version snapshot service — immutable publish artifacts.

Creates storage/skill-snapshots/{skill_id}/{version_id}/ directories
with source/ and compiled/ subdirectories on each publish. Provides
diff capabilities including reasoning_schema structural diff.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.core.storage import resolve_legacy_stored_path

logger = logging.getLogger(__name__)


def _snapshot_root() -> Path:
    return get_settings().storage_root / "skill-snapshots"


def _version_snapshot_dir(skill_id: str, version_id: str) -> Path:
    return _snapshot_root() / skill_id / version_id


def _file_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _write_json_file(directory: Path, name: str, data: Any) -> dict:
    """Write JSON file and return file entry for manifest."""
    content = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    path = directory / name
    path.write_bytes(content)
    return {"name": name, "size": len(content), "sha256": _file_sha256(content)}


def _write_text_file(directory: Path, name: str, text: str) -> dict:
    """Write text file and return file entry for manifest."""
    content = text.encode("utf-8")
    path = directory / name
    path.write_bytes(content)
    return {"name": name, "size": len(content), "sha256": _file_sha256(content)}


def _should_skip_bundle_part(part: str) -> bool:
    return part.startswith(".") or part == "__pycache__"


def _copy_bundle_files(snapshot_dir: Path, bundle_root_path: str | None) -> list[dict[str, Any]]:
    """Copy the version bundle into the immutable snapshot and return manifest entries."""
    raw_root = str(bundle_root_path or "").strip()
    if not raw_root:
        return []
    source_root = resolve_legacy_stored_path(raw_root)
    if not source_root.exists() or not source_root.is_dir():
        return []

    bundle_dir = snapshot_dir / "bundle"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for path in sorted(source_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source_root)
        if any(_should_skip_bundle_part(part) for part in rel.parts):
            continue
        target = bundle_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = path.read_bytes()
        target.write_bytes(payload)
        entries.append({
            "path": rel.as_posix(),
            "size": len(payload),
            "sha256": _file_sha256(payload),
        })
    return entries


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def _ensure_db_columns(conn: Any, version_id: str, digest: str, path: str) -> None:
    """Idempotently sync snapshot_digest/snapshot_path on the skill_versions row."""
    execute(conn, """
        UPDATE skill_versions
        SET snapshot_digest = %s, snapshot_path = %s
        WHERE skill_version_id = %s
          AND (snapshot_digest IS DISTINCT FROM %s OR snapshot_path IS DISTINCT FROM %s)
    """, (digest, path, version_id, digest, path))


# ---------------------------------------------------------------------------
# Create snapshot
# ---------------------------------------------------------------------------

def verify_bundle_assets_snapshot(skill_id: str, version_id: str, manifest: dict, metadata: dict) -> None:
    from app.services.authoring_bundle_asset_service import result_file_facts, verify_result_bundle
    root = _version_snapshot_dir(skill_id, version_id)
    if any(p.is_symlink() for p in (root, root.parent, root.parent.parent, root / 'manifest.json')):
        raise ValueError('asset_snapshot_path_unsafe')
    if manifest.get('skill_id') != skill_id or manifest.get('version_id') != version_id:
        raise ValueError('asset_snapshot_identity_mismatch')
    declared = sorted([dict(path=f['path'], size_bytes=f['size'], sha256=f['sha256'])
                       for f in manifest['bundle_files']], key=lambda f: f['path'])
    if declared != result_file_facts(metadata) or manifest.get('bundle_root_path') != str(root / 'bundle'):
        raise ValueError('asset_snapshot_manifest_mismatch')
    verify_result_bundle(root / 'bundle', metadata)
    hashes = [f['sha256'] for f in declared]
    for group, folder in (('source_files', 'source'), ('compiled_files', 'compiled')):
        entries = manifest[group]
        names = [f['name'] for f in entries]
        if (len(names) != len(set(names)) or any(Path(n).name != n for n in names)
                or {p.relative_to(root / folder).as_posix() for p in (root / folder).rglob('*') if p.is_file()} != set(names)):
            raise ValueError('asset_snapshot_manifest_mismatch')
        for entry in entries:
            path = root / folder / entry['name']
            if path.is_symlink() or (root / folder).is_symlink():
                raise ValueError('asset_snapshot_path_unsafe')
            data = path.read_bytes()
            if len(data) != entry['size'] or _file_sha256(data) != entry['sha256']:
                raise ValueError('asset_snapshot_hash_mismatch')
            hashes.append(entry['sha256'])
    if manifest['content_digest'] != 'sha256:' + _file_sha256('|'.join(sorted(hashes)).encode()):
        raise ValueError('asset_snapshot_digest_mismatch')


def create_version_snapshot(conn: Any, skill_id: str, version_id: str) -> dict:
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s',
                        (version_id, skill_id))
    meta = loads_json((version or {}).get('authoring_meta_json'), {}) or {}
    if 'bundle_assets' not in meta:
        return _create_version_snapshot(conn, skill_id, version_id)
    from app.services.authoring_bundle_asset_service import verify_result_bundle
    verify_result_bundle(resolve_legacy_stored_path(str(version.get('bundle_root_path') or '')).resolve(), meta['bundle_assets'])
    root = _version_snapshot_dir(skill_id, version_id)
    existed = root.exists()
    if any(p.is_symlink() for p in (root, root.parent, root.parent.parent, root / 'manifest.json')):
        raise ValueError('asset_snapshot_path_unsafe')
    if existed:
        # Existing damaged artifacts are immutable: never delete/rebuild them.
        manifest = get_version_snapshot(skill_id, version_id)
        if not manifest:
            raise ValueError('asset_snapshot_incomplete')
        verify_bundle_assets_snapshot(skill_id, version_id, manifest, meta['bundle_assets'])
    try:
        manifest = _create_version_snapshot(conn, skill_id, version_id)
        verify_bundle_assets_snapshot(skill_id, version_id, manifest, meta['bundle_assets'])
        return manifest
    except Exception:
        if not existed and root.exists():
            shutil.rmtree(root)
        raise


def _create_version_snapshot(conn: Any, skill_id: str, version_id: str, *, stage: Path | None = None) -> dict:
    """Export skill version content as immutable snapshot files.

    Returns manifest dict. Writes files to storage/skill-snapshots/{skill_id}/{version_id}/.
    """
    # Load skill + version
    skill = fetch_one(conn, "SELECT skill_name, applicable_review_type, execution_profile, domain_engine, skill_kind FROM skills WHERE skill_id = %s", (skill_id,))
    version = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s", (version_id, skill_id))
    if not version:
        raise ValueError(f"Version {version_id} not found for skill {skill_id}")

    from app.services.decision_rules_lifecycle import read_bundle_rules
    read_bundle_rules(version)
    destination = _version_snapshot_dir(skill_id, version_id)
    snapshot_dir = stage or destination
    source_dir = snapshot_dir / "source"
    compiled_dir = snapshot_dir / "compiled"

    # Immutability: refuse to overwrite an existing snapshot
    if stage is None and snapshot_dir.exists():
        manifest_path = snapshot_dir / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            # Re-sync DB columns in case a prior write succeeded on disk
            # but the DB UPDATE failed or was rolled back.
            _ensure_db_columns(conn, version_id, manifest["content_digest"], str(snapshot_dir))
            return manifest
        # Incomplete snapshot (no manifest) — remove and recreate
        shutil.rmtree(snapshot_dir)
    source_dir.mkdir(parents=True, exist_ok=True)
    compiled_dir.mkdir(parents=True, exist_ok=True)

    source_files: list[dict] = []
    compiled_files: list[dict] = []
    bundle_files: list[dict] = []

    # Source files (authoring content)
    _source_json_cols = [
        ("reasoning_schema_json", "reasoning_schema.json"),
        ("section_schema_json", "section_schema.json"),
        ("facts_contract_json", "facts_contract.json"),
        ("report_template_json", "report_template.json"),
        ("authoring_meta_json", "authoring_meta.json"),
        ("input_schema_json", "input_schema.json"),
        ("output_schema_json", "output_schema.json"),
        ("skill_config_json", "skill_config.json"),
    ]
    for col, filename in _source_json_cols:
        data = loads_json(version.get(col), None)
        if data is not None:
            source_files.append(_write_json_file(source_dir, filename, data))

    # Text source files
    if version.get("clinical_intent"):
        source_files.append(_write_text_file(source_dir, "clinical_intent.txt", str(version["clinical_intent"])))
    if version.get("logic_notes"):
        source_files.append(_write_text_file(source_dir, "logic_notes.txt", str(version["logic_notes"])))

    # Compiled files (runtime artifacts)
    _compiled_json_cols = [
        ("runtime_bundle_json", "runtime_bundle.json"),
        ("compiled_dsl_json", "compiled_dsl.json"),
        ("authoring_bundle_json", "authoring_bundle.json"),
        ("launch_contract_json", "launch_contract.json"),
    ]
    for col, filename in _compiled_json_cols:
        data = loads_json(version.get(col), None)
        if data is not None:
            compiled_files.append(_write_json_file(compiled_dir, filename, data))

    # Bundle files (runtime resources such as SKILL.md, scripts, references, assets).
    # These used to be represented only by bundle_root_path, which made published
    # versions dependent on a mutable local directory.
    bundle_files = _copy_bundle_files(snapshot_dir, version.get("bundle_root_path"))

    # Compute content digest (all files combined)
    all_hashes = sorted(
        [f["sha256"] for f in source_files + compiled_files + bundle_files]
    )
    digest_input = "|".join(all_hashes).encode("utf-8")
    content_digest = f"sha256:{hashlib.sha256(digest_input).hexdigest()}"

    # Build manifest
    manifest = {
        "snapshot_version": "1.0",
        "skill_id": skill_id,
        "skill_name": (skill or {}).get("skill_name", ""),
        "version_id": version_id,
        "version_label": str(version.get("version_label", "")),
        "published_at": utc_now_iso(),
        "content_digest": content_digest,
        "runtime_adapter": str(version.get("runtime_adapter", "")),
        "domain_engine": str((skill or {}).get("domain_engine", "")),
        "pack_format": str(version.get("pack_format", "")),
        "source_files": source_files,
        "compiled_files": compiled_files,
        "bundle_root_path": str(destination / "bundle") if bundle_files else None,
        "bundle_files": bundle_files,
    }
    manifest_content = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    (snapshot_dir / "manifest.json").write_bytes(manifest_content)

    if stage is not None:
        return manifest

    # Update DB
    _ensure_db_columns(conn, version_id, content_digest, str(snapshot_dir))

    logger.info("Snapshot created: %s/%s digest=%s (%d source + %d compiled + %d bundle files)",
                skill_id[:8], version_id[:8], content_digest[:24],
                len(source_files), len(compiled_files), len(bundle_files))

    return manifest


def _verify_snapshot_directory(root: Path, manifest: dict, *, skill_id: str, version_id: str) -> None:
    if (manifest.get('skill_id'), manifest.get('version_id')) != (skill_id, version_id):
        raise ValueError('workspace_snapshot_identity_mismatch')
    expected = {'manifest.json'}
    hashes = []
    for group, directory, field in (('source_files', 'source', 'name'), ('compiled_files', 'compiled', 'name'),
                                    ('bundle_files', 'bundle', 'path')):
        for entry in manifest[group]:
            relative = Path(entry[field])
            key = (Path(directory) / relative).as_posix()
            if (relative.is_absolute() or '..' in relative.parts or not relative.parts or key in expected
                    or (field == 'name' and len(relative.parts) != 1)):
                raise ValueError('workspace_snapshot_path_unsafe')
            expected.add(key)
            path = root / key
            if (not path.is_file() or any(parent.is_symlink() for parent in (path, *path.parents)
                                          if parent == root or root in parent.parents)):
                raise ValueError('workspace_snapshot_incomplete')
            data = path.read_bytes()
            if (len(data), _file_sha256(data)) != (entry['size'], entry['sha256']):
                raise ValueError('workspace_snapshot_hash_mismatch')
            hashes.append(entry['sha256'])
    paths = list(root.rglob('*'))
    if (any(path.is_symlink() for path in paths)
            or {path.relative_to(root).as_posix() for path in paths if path.is_file()} != expected):
        raise ValueError('workspace_snapshot_manifest_mismatch')
    if manifest['content_digest'] != 'sha256:' + _file_sha256('|'.join(sorted(hashes)).encode()):
        raise ValueError('workspace_snapshot_digest_mismatch')


def verify_strict_snapshot(skill_id: str, version_id: str, *, digest: str | None = None) -> dict:
    root = _version_snapshot_dir(skill_id, version_id)
    if any(path.is_symlink() for path in (root, root.parent, root.parent.parent, root / 'manifest.json')):
        raise ValueError('workspace_snapshot_path_unsafe')
    try:
        manifest = get_version_snapshot(skill_id, version_id)
        if not manifest:
            raise ValueError('workspace_snapshot_incomplete')
        _verify_snapshot_directory(root, manifest, skill_id=skill_id, version_id=version_id)
        bundle_root = str(root / 'bundle') if manifest['bundle_files'] else None
        if manifest['bundle_root_path'] != bundle_root or (digest and manifest['content_digest'] != digest):
            raise ValueError('workspace_snapshot_digest_mismatch')
    except (OSError, KeyError, TypeError) as exc:
        raise ValueError('workspace_snapshot_incomplete') from exc
    return manifest


def create_strict_snapshot(conn: Any, skill_id: str, version_id: str) -> dict:
    """Under the Version lock, install a complete snapshot or verify an exact retry."""
    destination = _version_snapshot_dir(skill_id, version_id)
    if any(path.is_symlink() for path in (destination, destination.parent, destination.parent.parent)):
        raise ValueError('workspace_snapshot_path_unsafe')
    existing = verify_strict_snapshot(skill_id, version_id) if destination.exists() else None
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.snapshot-', dir=destination.parent) as temp:
        stage = Path(temp) / 'version'
        manifest = _create_version_snapshot(conn, skill_id, version_id, stage=stage)
        _verify_snapshot_directory(stage, manifest, skill_id=skill_id, version_id=version_id)
        if existing:
            if any(existing[field] != manifest[field] for field in (
                    'source_files', 'compiled_files', 'bundle_files', 'content_digest')):
                raise ValueError('workspace_snapshot_retry_mismatch')
            manifest = existing
        else:
            stage.rename(destination)
    _ensure_db_columns(conn, version_id, manifest['content_digest'], str(destination))
    return manifest


def strict_snapshot_metadata(skill_id: str, version_id: str) -> dict | None:
    root = _version_snapshot_dir(skill_id, version_id)
    if not root.exists() and not root.is_symlink():
        return None
    verify_strict_snapshot(skill_id, version_id)
    return json.loads((root / 'source' / 'authoring_meta.json').read_bytes())


# ---------------------------------------------------------------------------
# Read snapshot
# ---------------------------------------------------------------------------

def get_version_snapshot(skill_id: str, version_id: str) -> dict | None:
    """Read existing snapshot manifest. Returns None if not found."""
    manifest_path = _version_snapshot_dir(skill_id, version_id) / "manifest.json"
    if not manifest_path.exists():
        return None
    return json.loads(manifest_path.read_bytes())


def get_version_publication_date(skill_id: str, version_id: str) -> str | None:
    """Use the first publication recorded for this exact version."""
    try:
        snapshot = get_version_snapshot(skill_id, version_id)
    except (OSError, ValueError):
        return None
    if (not isinstance(snapshot, dict) or snapshot.get('skill_id') != skill_id
            or snapshot.get('version_id') != version_id):
        return None
    timestamp = snapshot.get('published_at')
    return timestamp if isinstance(timestamp, str) and timestamp.strip() else None


def get_version_snapshot_detail(skill_id: str, version_id: str, *, include_content: bool = True) -> dict | None:
    """Read snapshot with optional source/compiled content."""
    manifest = get_version_snapshot(skill_id, version_id)
    if not manifest:
        return None

    result: dict[str, Any] = {
        "access_level": "full" if include_content else "summary_only",
        "manifest": manifest,
        "source": None,
        "compiled": None,
        "bundle": None,
    }

    if include_content:
        snapshot_dir = _version_snapshot_dir(skill_id, version_id)
        source_dir = snapshot_dir / "source"
        compiled_dir = snapshot_dir / "compiled"
        bundle_dir = snapshot_dir / "bundle"

        source: dict[str, Any] = {}
        for entry in manifest.get("source_files", []):
            fpath = source_dir / entry["name"]
            if fpath.exists():
                try:
                    source[entry["name"]] = json.loads(fpath.read_bytes())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    source[entry["name"]] = fpath.read_text(errors="replace")

        compiled: dict[str, Any] = {}
        for entry in manifest.get("compiled_files", []):
            fpath = compiled_dir / entry["name"]
            if fpath.exists():
                try:
                    compiled[entry["name"]] = json.loads(fpath.read_bytes())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    compiled[entry["name"]] = fpath.read_text(errors="replace")

        result["source"] = source
        result["compiled"] = compiled
        bundle: dict[str, Any] = {}
        for entry in manifest.get("bundle_files", []):
            rel_path = str(entry.get("path") or "")
            if not rel_path:
                continue
            fpath = bundle_dir / rel_path
            if fpath.exists() and fpath.is_file():
                try:
                    bundle[rel_path] = json.loads(fpath.read_bytes())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    bundle[rel_path] = fpath.read_text(errors="replace")
        result["bundle"] = bundle

    return result


# ---------------------------------------------------------------------------
# Diff snapshots
# ---------------------------------------------------------------------------

def diff_version_snapshots(skill_id: str, version_a: str, version_b: str) -> dict:
    """Compare two version snapshots. Returns structural diff."""
    manifest_a = get_version_snapshot(skill_id, version_a)
    manifest_b = get_version_snapshot(skill_id, version_b)

    if not manifest_a or not manifest_b:
        missing = []
        if not manifest_a:
            missing.append(version_a)
        if not manifest_b:
            missing.append(version_b)
        return {"error": f"Snapshot not found for: {', '.join(missing)}"}

    def _manifest_file_key(entry: dict[str, Any]) -> str:
        return str(entry.get("name") or entry.get("path") or "")

    files_a = {
        _manifest_file_key(f)
        for f in manifest_a.get("source_files", []) + manifest_a.get("compiled_files", []) + manifest_a.get("bundle_files", [])
    }
    files_b = {
        _manifest_file_key(f)
        for f in manifest_b.get("source_files", []) + manifest_b.get("compiled_files", []) + manifest_b.get("bundle_files", [])
    }

    hash_a = {
        _manifest_file_key(f): f["sha256"]
        for f in manifest_a.get("source_files", []) + manifest_a.get("compiled_files", []) + manifest_a.get("bundle_files", [])
    }
    hash_b = {
        _manifest_file_key(f): f["sha256"]
        for f in manifest_b.get("source_files", []) + manifest_b.get("compiled_files", []) + manifest_b.get("bundle_files", [])
    }

    added = sorted(files_b - files_a)
    removed = sorted(files_a - files_b)
    changed = sorted(f for f in files_a & files_b if hash_a.get(f) != hash_b.get(f))

    # Reasoning schema structural diff
    reasoning_diff = None
    detail_a = get_version_snapshot_detail(skill_id, version_a)
    detail_b = get_version_snapshot_detail(skill_id, version_b)
    if detail_a and detail_b:
        rs_a = (detail_a.get("source") or {}).get("reasoning_schema.json", {})
        rs_b = (detail_b.get("source") or {}).get("reasoning_schema.json", {})
        if isinstance(rs_a, dict) and isinstance(rs_b, dict):
            reasoning_diff = diff_reasoning_schemas(rs_a, rs_b)

    return {
        "version_a": version_a,
        "version_b": version_b,
        "digest_a": manifest_a.get("content_digest", ""),
        "digest_b": manifest_b.get("content_digest", ""),
        "added_files": added,
        "removed_files": removed,
        "changed_files": [{"name": f, "diff_summary": "content changed"} for f in changed],
        "reasoning_schema_diff": reasoning_diff,
    }


def diff_reasoning_schemas(schema_a: dict, schema_b: dict) -> dict:
    """Compare two reasoning_schema structures at unit/checkpoint/selector level."""
    units_a = {u.get("unit_id", ""): u for u in (schema_a.get("reasoning_units") or [])}
    units_b = {u.get("unit_id", ""): u for u in (schema_b.get("reasoning_units") or [])}

    added = [uid for uid in units_b if uid not in units_a]
    removed_ids = [uid for uid in units_a if uid not in units_b]
    changed = []

    for uid in units_a:
        if uid in units_b:
            diffs = _diff_unit(units_a[uid], units_b[uid])
            if diffs:
                changed.append({"unit_id": uid, "changes": diffs})

    return {
        "units_added": added,
        "units_removed": removed_ids,
        "units_changed": changed,
    }


def _diff_unit(unit_a: dict, unit_b: dict) -> list[str]:
    """Compare two reasoning units and return list of change descriptions."""
    changes: list[str] = []

    for key in ("task_template", "policy_notes", "unit_name", "unit_type"):
        if str(unit_a.get(key, "")) != str(unit_b.get(key, "")):
            changes.append(f"{key} changed")

    # Checkpoints
    cps_a = {str(cp.get("id", "")): cp for cp in (unit_a.get("checkpoints") or [])}
    cps_b = {str(cp.get("id", "")): cp for cp in (unit_b.get("checkpoints") or [])}
    for cpid in cps_b:
        if cpid not in cps_a:
            changes.append(f"checkpoint {cpid} added")
    for cpid in cps_a:
        if cpid not in cps_b:
            changes.append(f"checkpoint {cpid} removed")
        elif json.dumps(cps_a[cpid], sort_keys=True) != json.dumps(cps_b[cpid], sort_keys=True):
            changes.append(f"checkpoint {cpid} changed")

    # Selectors
    if json.dumps(unit_a.get("section_selectors", []), sort_keys=True) != json.dumps(unit_b.get("section_selectors", []), sort_keys=True):
        changes.append("section_selectors changed")
    if json.dumps(unit_a.get("fact_selectors", []), sort_keys=True) != json.dumps(unit_b.get("fact_selectors", []), sort_keys=True):
        changes.append("fact_selectors changed")

    return changes


# ---------------------------------------------------------------------------
# List snapshots
# ---------------------------------------------------------------------------

def list_version_snapshots(conn: Any, skill_id: str) -> list[dict]:
    """List all published versions that have snapshots."""
    from app.core.database import fetch_all
    rows = fetch_all(conn, """
        SELECT skill_version_id, version_label, is_published, snapshot_digest, snapshot_path, created_at
        FROM skill_versions
        WHERE skill_id = %s AND snapshot_digest IS NOT NULL
        ORDER BY created_at DESC
    """, (skill_id,))

    items = []
    for row in rows:
        manifest = get_version_snapshot(skill_id, row["skill_version_id"])
        items.append({
            "version_id": row["skill_version_id"],
            "version_label": row["version_label"],
            "is_published": bool(row["is_published"]),
            "published_at": manifest.get("published_at", row["created_at"]) if manifest else row["created_at"],
            "content_digest": row["snapshot_digest"],
            "runtime_adapter": manifest.get("runtime_adapter", "") if manifest else "",
            "source_file_count": len(manifest.get("source_files", [])) if manifest else 0,
            "compiled_file_count": len(manifest.get("compiled_files", [])) if manifest else 0,
        })
    return items
