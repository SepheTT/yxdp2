#!/usr/bin/env python3
"""Import a seed package into a fresh production database.

Reads seed_data.json from the extracted seed package and populates:
  - Skills, versions, market listings, installs
  - KB documents + files (metadata only; reindex separately)
  - KB bindings
  - Admin user (upsert)
  - Departments
  - System settings

File restoration:
  - Copies uploads/ files to STORAGE_ROOT/uploads/
  - Copies skill bundle dirs to STORAGE_ROOT/bundles/ (or skill-templates/)

Does NOT trigger KB reindexing — run reindex_kb.py after all services are up.

Usage:
    cd backend && source .venv/bin/activate
    python ../scripts/import_seed.py --package ../deploy-seed/seed-package-XXXX.tar.gz

Options:
    --package PATH    Path to the seed .tar.gz package
    --force           Overwrite existing records (default: skip existing)
    --dry-run         Show what would be imported without writing
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))


def _dumps(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False)


def _row_exists(conn, table: str, pk_col: str, pk_val: str) -> bool:
    row = conn.execute(
        f"SELECT 1 FROM {table} WHERE {pk_col} = %s LIMIT 1", (pk_val,)
    ).fetchone()
    return row is not None


def import_seed(package_path: Path, *, force: bool = False, dry_run: bool = False):
    import psycopg
    from psycopg.rows import dict_row
    from app.core.config import get_settings

    settings = get_settings()
    storage_root = Path(settings.storage_root)
    uploads_dir = storage_root / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    # ── Extract package ───────────────────────────────────────────
    print(f"Extracting {package_path.name}...")
    tmp_dir = tempfile.mkdtemp(prefix="seed-import-")
    try:
        with tarfile.open(package_path, "r:gz") as tar:
            tar.extractall(tmp_dir)

        seed_file = Path(tmp_dir) / "seed_data.json"
        if not seed_file.exists():
            print("ERROR: seed_data.json not found in package")
            return

        with open(seed_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        print(f"Seed version: {data.get('export_version')}")
        print(f"Exported at: {data.get('exported_at')}")

        if dry_run:
            print("\n[DRY RUN] Would import:")
            for key in ["skills", "versions", "listings", "installs",
                        "kb_documents", "files", "kb_bindings",
                        "admin_users", "departments", "system_settings"]:
                print(f"  {key}: {len(data.get(key, []))}")
            return

        conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)

        # ── 1. Departments ────────────────────────────────────────
        print("\n1. Departments...")
        for dept in data.get("departments", []):
            if _row_exists(conn, "departments", "department_id", dept["department_id"]):
                if force:
                    conn.execute(
                        "UPDATE departments SET name = %s, is_active = %s WHERE department_id = %s",
                        (dept["name"], dept.get("is_active", True), dept["department_id"]),
                    )
                    print(f"   Updated: {dept['name']}")
                else:
                    print(f"   Skipped (exists): {dept['name']}")
            else:
                conn.execute(
                    """INSERT INTO departments(department_id, name, is_active, created_at)
                       VALUES (%s, %s, %s, NOW())""",
                    (dept["department_id"], dept["name"], dept.get("is_active", True)),
                )
                print(f"   Created: {dept['name']}")

        # ── 2. Admin Users ────────────────────────────────────────
        print("\n2. Admin users...")
        for user in data.get("admin_users", []):
            existing = conn.execute(
                "SELECT user_id FROM users WHERE username = %s", (user["username"],)
            ).fetchone()
            if existing:
                if force:
                    conn.execute(
                        """UPDATE users SET display_name = %s, password_hash = %s,
                              role = %s, department = %s, is_active = %s,
                              is_department_head = %s
                           WHERE username = %s""",
                        (
                            user.get("display_name"), user["password_hash"],
                            user["role"], user.get("department"),
                            user.get("is_active", True), user.get("is_department_head", False),
                            user["username"],
                        ),
                    )
                    print(f"   Updated: {user['username']}")
                else:
                    print(f"   Skipped (exists): {user['username']}")
            else:
                conn.execute(
                    """INSERT INTO users(user_id, username, display_name, email,
                          password_hash, role, department, is_active,
                          is_department_head, created_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())""",
                    (
                        user["user_id"], user["username"],
                        user.get("display_name"), user.get("email"),
                        user["password_hash"], user["role"],
                        user.get("department"), user.get("is_active", True),
                        user.get("is_department_head", False),
                    ),
                )
                print(f"   Created: {user['username']}")

        # ── 3. System Settings ────────────────────────────────────
        print("\n3. System settings...")
        for s in data.get("system_settings", []):
            existing = conn.execute(
                "SELECT setting_key FROM system_settings WHERE setting_key = %s",
                (s["setting_key"],),
            ).fetchone()
            val_json = _dumps(s["setting_value_json"])
            if existing:
                if force:
                    conn.execute(
                        "UPDATE system_settings SET setting_value_json = %s WHERE setting_key = %s",
                        (val_json, s["setting_key"]),
                    )
                    print(f"   Updated: {s['setting_key']}")
                else:
                    print(f"   Skipped (exists): {s['setting_key']}")
            else:
                conn.execute(
                    """INSERT INTO system_settings(setting_key, setting_value_json, updated_at)
                       VALUES (%s, %s, NOW())""",
                    (s["setting_key"], val_json),
                )
                print(f"   Created: {s['setting_key']}")

        # ── 4. Files (KB backing files) ───────────────────────────
        print("\n4. KB files...")
        files_created = 0
        for fr in data.get("files", []):
            if _row_exists(conn, "files", "file_id", fr["file_id"]):
                if not force:
                    continue

            # Copy physical file
            src_in_archive = Path(tmp_dir) / "uploads" / Path(fr["stored_path"]).name
            if not src_in_archive.exists():
                # Try matching by file_id + extension
                for candidate in Path(tmp_dir).glob("uploads/*"):
                    if candidate.name.startswith(fr["file_id"][:8]):
                        src_in_archive = candidate
                        break

            dest_path = uploads_dir / Path(fr["stored_path"]).name
            if src_in_archive.exists() and not dest_path.exists():
                shutil.copy2(src_in_archive, dest_path)

            # Update stored_path to point to current environment
            new_stored_path = str(dest_path)

            if _row_exists(conn, "files", "file_id", fr["file_id"]):
                conn.execute(
                    "UPDATE files SET stored_path = %s WHERE file_id = %s",
                    (new_stored_path, fr["file_id"]),
                )
            else:
                conn.execute(
                    """INSERT INTO files(file_id, original_name, stored_path, file_sha256,
                          file_size_bytes, uploaded_by, created_at,
                          visibility_scope, owner_user_id, source_channel, lifecycle_status)
                       VALUES (%s,%s,%s,%s,%s,%s,NOW(),%s,%s,%s,%s)""",
                    (
                        fr["file_id"], fr["original_name"], new_stored_path,
                        fr.get("file_sha256", ""), fr.get("file_size_bytes", 0),
                        fr.get("uploaded_by", "system"),
                        fr.get("visibility_scope", "system"),
                        fr.get("owner_user_id", "system"),
                        fr.get("source_channel", "kb_upload"),
                        fr.get("lifecycle_status", "active"),
                    ),
                )
                files_created += 1
        print(f"   Files processed: {len(data.get('files', []))} ({files_created} created)")

        # ── 5. KB Documents ───────────────────────────────────────
        print("\n5. KB documents...")
        kb_created = 0
        for doc in data.get("kb_documents", []):
            if _row_exists(conn, "kb_documents", "doc_id", doc["doc_id"]):
                if not force:
                    continue
                conn.execute("DELETE FROM kb_documents WHERE doc_id = %s", (doc["doc_id"],))

            conn.execute(
                """INSERT INTO kb_documents(
                     doc_id, doc_title, doc_type, version_label, effective_date,
                     source_file_id, upload_status, parse_status, index_status,
                     visibility_scope, owner_user_id, source_channel,
                     parse_strategy, kb_tier, department_id,
                     is_searchable, created_at, status_updated_at
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(),NOW())""",
                (
                    doc["doc_id"], doc["doc_title"], doc.get("doc_type", "guideline"),
                    doc.get("version_label"), doc.get("effective_date"),
                    doc.get("source_file_id"),
                    "uploaded", "pending", "queued",
                    doc.get("visibility_scope", "system"),
                    doc.get("owner_user_id", "system"),
                    doc.get("source_channel", "kb_upload"),
                    doc.get("parse_strategy"),
                    doc.get("kb_tier", "system"),
                    doc.get("department_id"),
                    False,
                ),
            )
            kb_created += 1
        print(f"   KB docs processed: {len(data.get('kb_documents', []))} ({kb_created} created)")

        # ── 6. Skills ─────────────────────────────────────────────
        print("\n6. Skills...")
        skills_created = 0
        for skill in data.get("skills", []):
            if _row_exists(conn, "skills", "skill_id", skill["skill_id"]):
                if not force:
                    continue
                conn.execute(
                    """UPDATE skills SET skill_name = %s, status = %s,
                          execution_profile = %s, visibility_scope = %s, department_id = %s
                       WHERE skill_id = %s""",
                    (
                        skill["skill_name"], skill["status"],
                        skill.get("execution_profile", "general_flexible"),
                        skill.get("visibility_scope", "system"),
                        skill.get("department_id"),
                        skill["skill_id"],
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO skills(
                         skill_id, skill_name, skill_code, skill_category,
                         applicable_review_type, status, execution_profile,
                         owner_user_id, visibility_scope, department_id, created_at
                       ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())""",
                    (
                        skill["skill_id"], skill["skill_name"], skill["skill_code"],
                        skill.get("skill_category"),
                        skill.get("applicable_review_type"),
                        skill["status"],
                        skill.get("execution_profile", "general_flexible"),
                        skill.get("owner_user_id", "system"),
                        skill.get("visibility_scope", "system"),
                        skill.get("department_id"),
                    ),
                )
                skills_created += 1
        print(f"   Skills processed: {len(data.get('skills', []))} ({skills_created} created)")

        # ── 7. Skill Versions ─────────────────────────────────────
        print("\n7. Skill versions...")
        ver_created = 0
        for v in data.get("versions", []):
            if _row_exists(conn, "skill_versions", "skill_version_id", v["skill_version_id"]):
                if not force:
                    continue
                conn.execute(
                    "DELETE FROM skill_versions WHERE skill_version_id = %s",
                    (v["skill_version_id"],),
                )

            # Fix bundle_root_path for production
            bundle_path = v.get("_bundle_relative_path") or v.get("bundle_root_path")
            if bundle_path:
                bundle_path = str(storage_root / bundle_path)

            conn.execute(
                """INSERT INTO skill_versions(
                     skill_version_id, skill_id, version_label, clinical_intent,
                     logic_notes, contraindication_notes,
                     input_schema_json, output_schema_json,
                     rule_templates_json, risk_mapping_rules_json,
                     compiled_dsl_json, validation_result, validation_messages_json,
                     is_published, release_note, pack_format,
                     runtime_mode, agent_policy_json, execution_protocol,
                     bundle_root_path, source_ref,
                     compatibility_status, bundle_status, created_at
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())""",
                (
                    v["skill_version_id"], v["skill_id"],
                    v.get("version_label"), v.get("clinical_intent"),
                    v.get("logic_notes"), v.get("contraindication_notes"),
                    _dumps(v.get("input_schema_json")),
                    _dumps(v.get("output_schema_json")),
                    _dumps(v.get("rule_templates_json")),
                    _dumps(v.get("risk_mapping_rules_json")),
                    _dumps(v.get("compiled_dsl_json")),
                    v.get("validation_result"),
                    _dumps(v.get("validation_messages_json")),
                    1,
                    v.get("release_note"),
                    v.get("pack_format"),
                    v.get("runtime_mode"),
                    _dumps(v.get("agent_policy_json")),
                    v.get("execution_protocol"),
                    bundle_path,
                    v.get("source_ref"),
                    v.get("compatibility_status"),
                    v.get("bundle_status"),
                ),
            )
            ver_created += 1
        print(f"   Versions processed: {len(data.get('versions', []))} ({ver_created} created)")

        # ── 8. Copy bundle files ──────────────────────────────────
        print("\n8. Skill bundle files...")
        bundles_copied = 0
        for v in data.get("versions", []):
            rel = v.get("_bundle_relative_path")
            if not rel:
                continue
            src_dir = Path(tmp_dir) / rel
            if not src_dir.exists():
                print(f"   [WARN] Bundle not in package: {rel}")
                continue
            dest_dir = storage_root / rel
            if dest_dir.exists():
                if not force:
                    continue
                shutil.rmtree(dest_dir)
            dest_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src_dir, dest_dir)
            bundles_copied += 1
        print(f"   Bundles copied: {bundles_copied}")

        # ── 9. Market Listings ────────────────────────────────────
        print("\n9. Market listings...")
        lst_created = 0
        for lst in data.get("listings", []):
            if _row_exists(conn, "skill_market_listings", "listing_id", lst["listing_id"]):
                if not force:
                    continue
                conn.execute(
                    "DELETE FROM skill_installs WHERE listing_id = %s",
                    (lst["listing_id"],),
                )
                conn.execute(
                    "DELETE FROM skill_market_listings WHERE listing_id = %s",
                    (lst["listing_id"],),
                )

            conn.execute(
                """INSERT INTO skill_market_listings(
                     listing_id, skill_id, version_id, status,
                     trust_level, source_type, source_ref,
                     display_name, display_description, created_at
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())""",
                (
                    lst["listing_id"], lst["skill_id"],
                    lst.get("version_id"), lst.get("status", "published"),
                    lst.get("trust_level", "official"),
                    lst.get("source_type"), lst.get("source_ref"),
                    lst.get("display_name"), lst.get("display_description"),
                ),
            )
            lst_created += 1
        print(f"   Listings processed: {len(data.get('listings', []))} ({lst_created} created)")

        # ── 10. Skill Installs ────────────────────────────────────
        print("\n10. Skill installs...")
        inst_created = 0
        for inst in data.get("installs", []):
            if _row_exists(conn, "skill_installs", "install_id", inst["install_id"]):
                continue
            # Only import if the referenced user exists
            user_exists = conn.execute(
                "SELECT 1 FROM users WHERE user_id = %s", (inst["user_id"],)
            ).fetchone()
            if not user_exists:
                continue
            conn.execute(
                """INSERT INTO skill_installs(
                     install_id, user_id, listing_id, installed_skill_id,
                     installed_version_id, pin_version, status, installed_at
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,NOW())""",
                (
                    inst["install_id"], inst["user_id"], inst["listing_id"],
                    inst.get("installed_skill_id"), inst.get("installed_version_id"),
                    inst.get("pin_version", False), inst.get("status", "active"),
                ),
            )
            inst_created += 1
        print(f"   Installs processed: {len(data.get('installs', []))} ({inst_created} created)")

        # ── 11. KB Bindings ───────────────────────────────────────
        print("\n11. KB bindings...")
        bind_created = 0
        for b in data.get("kb_bindings", []):
            if _row_exists(conn, "skill_kb_bindings", "binding_id", b["binding_id"]):
                continue
            # Only import if both skill and doc exist
            skill_ok = _row_exists(conn, "skills", "skill_id", b["skill_id"])
            doc_ok = _row_exists(conn, "kb_documents", "doc_id", b["doc_id"])
            if not skill_ok or not doc_ok:
                continue
            conn.execute(
                """INSERT INTO skill_kb_bindings(
                     binding_id, skill_id, doc_id, binding_role, enabled, created_at
                   ) VALUES (%s,%s,%s,%s,%s,NOW())""",
                (
                    b["binding_id"], b["skill_id"], b["doc_id"],
                    b.get("binding_role"), b.get("enabled", True),
                ),
            )
            bind_created += 1
        print(f"   Bindings processed: {len(data.get('kb_bindings', []))} ({bind_created} created)")

        conn.commit()
        conn.close()

        print("\n" + "=" * 50)
        print("Import complete!")
        print("=" * 50)
        print("\nNext steps:")
        print("  1. Start all services: docker-compose up -d")
        print("  2. Run KB reindex: python scripts/reindex_kb.py")
        print("  3. Verify: bash scripts/healthcheck.sh")

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="Import seed package")
    parser.add_argument("--package", "-p", type=str, required=True, help="Path to seed .tar.gz")
    parser.add_argument("--force", action="store_true", help="Overwrite existing records")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing")
    args = parser.parse_args()

    pkg = Path(args.package)
    if not pkg.exists():
        print(f"Package not found: {pkg}")
        sys.exit(1)

    import_seed(pkg, force=args.force, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
