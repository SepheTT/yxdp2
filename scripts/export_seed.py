#!/usr/bin/env python3
"""Export a complete deployment seed package.

Exports all data needed to bootstrap a fresh production environment:
  - Skills (definitions, published versions, market listings, installs)
  - Skill bundle files (sandbox scripts)
  - KB documents (metadata + original files)
  - KB bindings
  - Admin user
  - Departments
  - System settings

Output: a .tar.gz package containing seed_data.json + all referenced files.

Usage:
    cd backend && source .venv/bin/activate
    python ../scripts/export_seed.py
    # Output: ../deploy-seed/seed-package-{date}.tar.gz
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tarfile
from datetime import datetime
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.config import get_settings


def _json_safe(val):
    if val is None:
        return None
    if isinstance(val, str):
        try:
            return json.loads(val)
        except (json.JSONDecodeError, TypeError):
            return val
    return val


def _normalize_bundle_path(raw_path: str) -> str:
    """Extract relative path under storage/ from an absolute bundle path."""
    if not raw_path:
        return raw_path
    for marker in ("/storage/", "storage/"):
        idx = raw_path.find(marker)
        if idx != -1:
            return raw_path[idx + len(marker) if marker.startswith("/") else idx:]
    return raw_path


def export_seed():
    import psycopg
    from psycopg.rows import dict_row

    settings = get_settings()
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)

    print("Collecting data...")

    # ── Skills ────────────────────────────────────────────────────
    skills = conn.execute(
        """SELECT skill_id, skill_name, skill_code, skill_category,
                  applicable_review_type, status, execution_profile,
                  owner_user_id, visibility_scope, department_id
           FROM skills WHERE status != 'archived' ORDER BY skill_name"""
    ).fetchall()
    skill_ids = [s["skill_id"] for s in skills]
    print(f"  Skills: {len(skills)}")

    # ── Skill Versions (published) ────────────────────────────────
    versions = []
    if skill_ids:
        ph = ",".join(["%s"] * len(skill_ids))
        versions = conn.execute(
            f"""SELECT DISTINCT ON (skill_id)
                       skill_version_id, skill_id, version_label, clinical_intent,
                       logic_notes, contraindication_notes,
                       input_schema_json, output_schema_json,
                       rule_templates_json, risk_mapping_rules_json,
                       compiled_dsl_json, validation_result, validation_messages_json,
                       is_published, release_note, pack_format,
                       runtime_mode, agent_policy_json, execution_protocol,
                       bundle_root_path, source_ref,
                       compatibility_status, bundle_status
                FROM skill_versions
                WHERE skill_id IN ({ph}) AND is_published = 1
                ORDER BY skill_id, created_at DESC""",
            tuple(skill_ids),
        ).fetchall()
    print(f"  Versions: {len(versions)}")

    # Parse JSON fields in versions
    json_fields = [
        "input_schema_json", "output_schema_json", "rule_templates_json",
        "risk_mapping_rules_json", "compiled_dsl_json", "validation_messages_json",
        "agent_policy_json",
    ]
    for v in versions:
        for f in json_fields:
            v[f] = _json_safe(v.get(f))

    # ── Market Listings ───────────────────────────────────────────
    listings = []
    if skill_ids:
        listings = conn.execute(
            f"""SELECT listing_id, skill_id, version_id, status,
                       trust_level, source_type, source_ref,
                       display_name, display_description
                FROM skill_market_listings
                WHERE skill_id IN ({ph}) AND status = 'published'""",
            tuple(skill_ids),
        ).fetchall()
    print(f"  Market listings: {len(listings)}")

    # ── Skill Installs ────────────────────────────────────────────
    installs = []
    if listings:
        listing_ids = [l["listing_id"] for l in listings]
        ph_l = ",".join(["%s"] * len(listing_ids))
        installs = conn.execute(
            f"""SELECT install_id, user_id, listing_id, installed_skill_id,
                       installed_version_id, pin_version, status
                FROM skill_installs
                WHERE listing_id IN ({ph_l})""",
            tuple(listing_ids),
        ).fetchall()
    print(f"  Installs: {len(installs)}")

    # ── KB Documents + Files ──────────────────────────────────────
    kb_docs = conn.execute(
        """SELECT doc_id, doc_title, doc_type, version_label, effective_date,
                  source_file_id, parse_status, index_status,
                  visibility_scope, owner_user_id, source_channel,
                  parse_strategy, kb_tier, department_id
           FROM kb_documents
           ORDER BY created_at"""
    ).fetchall()
    print(f"  KB documents: {len(kb_docs)}")

    # Collect associated files
    file_ids = set()
    for d in kb_docs:
        if d.get("source_file_id"):
            file_ids.add(d["source_file_id"])

    files = []
    if file_ids:
        ph_f = ",".join(["%s"] * len(file_ids))
        files = conn.execute(
            f"""SELECT file_id, original_name, stored_path, file_sha256,
                       file_size_bytes, uploaded_by, visibility_scope,
                       owner_user_id, source_channel, lifecycle_status
                FROM files WHERE file_id IN ({ph_f})""",
            tuple(file_ids),
        ).fetchall()
    print(f"  Files (KB): {len(files)}")

    # ── KB Bindings ───────────────────────────────────────────────
    kb_bindings = []
    if skill_ids:
        kb_bindings = conn.execute(
            f"""SELECT binding_id, skill_id, doc_id, binding_role, enabled
                FROM skill_kb_bindings WHERE skill_id IN ({ph})""",
            tuple(skill_ids),
        ).fetchall()
    print(f"  KB bindings: {len(kb_bindings)}")

    # ── Admin User ────────────────────────────────────────────────
    admin_users = conn.execute(
        """SELECT user_id, username, display_name, email, password_hash,
                  role, department, is_active, is_department_head
           FROM users WHERE role = 'admin'"""
    ).fetchall()
    print(f"  Admin users: {len(admin_users)}")

    # ── Departments ───────────────────────────────────────────────
    departments = conn.execute(
        "SELECT department_id, name, is_active FROM departments"
    ).fetchall()
    print(f"  Departments: {len(departments)}")

    # ── System Settings ───────────────────────────────────────────
    sys_settings = conn.execute(
        "SELECT setting_key, setting_value_json FROM system_settings"
    ).fetchall()
    for s in sys_settings:
        s["setting_value_json"] = _json_safe(s.get("setting_value_json"))
    print(f"  System settings: {len(sys_settings)}")

    conn.close()

    # ── Collect disk files ────────────────────────────────────────
    storage_root = Path(settings.storage_root)
    disk_files: list[tuple[str, Path]] = []  # (archive_path, local_path)

    # KB original files
    for f in files:
        stored = f.get("stored_path", "")
        if not stored:
            continue
        filename = Path(stored).name
        # Try multiple candidate paths
        candidates = [
            Path(stored),                          # absolute path as-is
            storage_root / "uploads" / filename,   # under current STORAGE_ROOT
        ]
        # Handle Docker container path (/data/storage/...) → local ./storage/...
        rel = _normalize_bundle_path(stored)
        if rel:
            candidates.append(storage_root / rel)
        local_path = None
        for c in candidates:
            if c.exists():
                local_path = c
                break
        if local_path:
            rel_in_archive = f"uploads/{filename}"
            disk_files.append((rel_in_archive, local_path))
        else:
            print(f"  [WARN] KB file not found: {stored}")

    # Skill bundle directories
    bundle_dirs: list[tuple[str, Path]] = []
    for v in versions:
        raw_path = v.get("bundle_root_path")
        if not raw_path:
            continue
        rel = _normalize_bundle_path(raw_path)
        # Try multiple candidate paths
        candidates = [
            storage_root / rel,    # relative under current STORAGE_ROOT
            Path(raw_path),        # absolute path as-is
        ]
        local_dir = None
        for c in candidates:
            if c.exists() and c.is_dir():
                local_dir = c
                break
        if local_dir:
            bundle_dirs.append((rel, local_dir))
            v["_bundle_relative_path"] = rel
        else:
            print(f"  [WARN] Bundle dir not found: {raw_path}")

    print(f"  Disk files to pack: {len(disk_files)}")
    print(f"  Bundle dirs to pack: {len(bundle_dirs)}")

    # ── Build seed data ───────────────────────────────────────────
    seed_data = {
        "export_version": 2,
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "skills": [dict(s) for s in skills],
        "versions": [dict(v) for v in versions],
        "listings": [dict(l) for l in listings],
        "installs": [dict(i) for i in installs],
        "kb_documents": [dict(d) for d in kb_docs],
        "files": [dict(f) for f in files],
        "kb_bindings": [dict(b) for b in kb_bindings],
        "admin_users": [dict(u) for u in admin_users],
        "departments": [dict(d) for d in departments],
        "system_settings": [dict(s) for s in sys_settings],
    }

    # ── Package as tar.gz ─────────────────────────────────────────
    output_dir = Path(__file__).resolve().parent.parent / "deploy-seed"
    output_dir.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now().strftime("%Y%m%d-%H%M")
    tar_path = output_dir / f"seed-package-{date_str}.tar.gz"

    # Write JSON to temp file
    json_tmp = output_dir / "seed_data.json"
    with open(json_tmp, "w", encoding="utf-8") as f:
        json.dump(seed_data, f, ensure_ascii=False, indent=2, default=str)

    print(f"\nPacking {tar_path.name}...")
    with tarfile.open(tar_path, "w:gz") as tar:
        # seed_data.json
        tar.add(json_tmp, arcname="seed_data.json")

        # KB files
        for archive_path, local_path in disk_files:
            tar.add(local_path, arcname=archive_path)

        # Skill bundles
        for rel_path, local_dir in bundle_dirs:
            for root, dirs, fnames in os.walk(local_dir):
                for fname in fnames:
                    full = Path(root) / fname
                    arcname = rel_path + "/" + str(full.relative_to(local_dir))
                    tar.add(full, arcname=arcname)

    # Cleanup temp
    json_tmp.unlink(missing_ok=True)

    size_mb = tar_path.stat().st_size / 1024 / 1024
    print(f"\nDone! Package: {tar_path}")
    print(f"Size: {size_mb:.1f} MB")
    print(f"\n将以下文件交给部署同事：")
    print(f"  1. {tar_path}")
    print(f"  2. scripts/import_seed.py")
    print(f"  3. scripts/reindex_kb.py")
    print(f"  4. docs/deployment-seed-guide.md")


if __name__ == "__main__":
    export_seed()
