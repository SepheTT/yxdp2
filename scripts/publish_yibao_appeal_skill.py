#!/usr/bin/env python3
"""
publish_yibao_appeal_skill.py — Direct-to-Postgres publisher for the yibao_appeal deep_agent skill.

Publishes the `yibao_appeal` skill (医保申诉) as a runnable, published
`deep_agent` + `tool_runtime_v1` version in the target database.

Prerequisites (must be satisfied before running with --execute):
  - Bundle staged at --bundle-root on the storage volume accessible by the backend
    container.  Default container path: /data/storage/skill-templates/yibao_appeal
  - rule_export.db placed inside <bundle-root>/references/rule_export.db
  - Feature flags enabled on the backend: FEATURE_GENERAL_ENGINE=true and
    DEEP_AGENT_TOOL_RUNTIME_ENABLED=true
  - skill-runtime:latest Docker image present on the host

WARNING: --execute MUTATES the target database.  Always run in dry-run mode first
(omit --execute) to review what will happen, then re-run with --execute --dsn ...

Dry-run (default): connect to NOTHING — just print the plan and exit.

Staging helper (--stage-from / --stage-to):
  When both flags are supplied the script copies SKILL.md + scripts/ + references/
  from --stage-from into --stage-to, ensuring rule_export.db is present in
  <stage-to>/references/rule_export.db.  The rule DB is read from
  <stage-from>/references/rule_export.db when available, with docs/yibao as a
  local-development fallback.  __pycache__ dirs are stripped.  No other action
  is taken unless --execute is also provided.

================================ SOURCE OF TRUTH ===============================
CANONICAL SOURCE for the yibao_appeal bundle is the git-tracked template dir:

    backend/app/data/skill_templates/yibao_appeal/

(see docs/skill-template-source-of-truth.md). All business edits to SKILL.md /
scripts/ / references/ MUST be made there and flow through this script's
staging step (--stage-from <canonical> --stage-to <storage volume>) before
--execute. Staged copies such as storage/skill-templates/yibao_appeal/ are
build artifacts / historical snapshots ONLY — never edit or re-publish from
them directly: known stale copies lack assemble_external_result.py and the
mandatory SKILL.md output/validation constraints, so publishing them would
silently roll back business behavior. stage_bundle() warns loudly when
--stage-from is outside the canonical template root.
================================================================================
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# psycopg is the repo's Postgres driver (psycopg v3 binary)
import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = ROOT / "tasks" / "yibao-publish-report.json"

# Canonical source of truth for skill templates (docs/skill-template-source-of-truth.md).
# --stage-from must point inside this root; anything else is a non-canonical
# snapshot and staging from it risks rolling back business behavior.
CANONICAL_TEMPLATE_ROOT = ROOT / "backend" / "app" / "data" / "skill_templates"

TARGET_SKILL_CODE = "yibao_appeal"
TARGET_SKILL_NAME = "医保申诉"

# Default container-visible path where the backend mounts the storage volume.
DEFAULT_BUNDLE_ROOT = "/data/storage/skill-templates/yibao_appeal"

# logic_notes are distilled from SKILL.md body (used as the skill's version logic).
LOGIC_NOTES = """\
本 skill 采用「脚本辅助 + 模型判断」运行方式。模型必须先通过 /skill/scripts/ \
中的脚本完成输入识别、违规通知拆解、病历索引和候选证据召回，再基于实际原文证据形成可人工复核的申诉依据。

核心约束：禁止跳过脚本直接撰写申诉材料；非 insufficient_info 的争议点必须至少有一条原文证据；\
excerpt 必须来自病历、违规通知或政策文件原文，不得改写成总结句；\
当真实证据不足只能输出 insufficient_info 时，可以额外写 simulated_argument，\
用于医生训练/启发，但必须明确为模拟，不得作为真实证据或正式申诉依据；校验脚本未通过时，不得生成最终报告。

流程分流：上传 ENC-*.sqlite → 结构化自查流程；仅病历 PDF/文本 + 违规通知 → 文本申诉流程。\
结构化自查流程：resolve_context → match_rules → evaluate_deterministic → collect_evidence \
→ 模型 → validate_result → assemble_self_audit_report。\
综合审核（有 ENC-*.sqlite + 违规通知文字）扩展 notice_points → reconcile 两步。\
文本源回落时无编码级对账，仅 appeal_items 输出；insufficient_info 可带 simulated_argument 训练样本。\
校验通过后报告脚本同时写出 /output/yibao_appeal_result.json，供外部 API 读取 artifact_json 结构化结果。\
"""

CLINICAL_INTENT = (
    "基于违规通知和病历原文生成医保申诉依据材料，所有非证据不足结论必须引用原文证据。"
)

YIBAO_LAUNCH_CONTRACT: dict[str, Any] = {
    "contract_schema_version": "v2",
    "mode": "job",
    "entry_label": "开始医保审核",
    "result_surface": "artifact_preview",
    "supports_inline_edit": False,
    "export_formats": [],
    "history_mode": "runs",
    "runner_scope": "general",
    "accepts_file_types": ["sqlite", "db", "txt", "md"],
    "requires_upload": True,
    "max_files_per_run": 2,
    "max_file_size_mb": 80,
    "needs_kb_docs": False,
    "needs_rule_assets": False,
    "generates_rule_assets": False,
    "uses_legacy_rule_reasoner": False,
    "needs_case_pdf": False,
}

YIBAO_EXTERNAL_INTERFACE_SOURCE = "manual:yibao_appeal.artifact_json.v2"


def _yibao_external_interface_payload() -> dict[str, Any]:
    return {
        "schema_version": "external-interface/v1",
        "accepts_text": True,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 2},
        "file_policy": {
            "allowed_content_types": [
                "application/vnd.sqlite3",
                "application/x-sqlite3",
                "application/octet-stream",
                "text/plain",
            ],
            "max_file_size_bytes": 80 * 1024 * 1024,
        },
        "domain_shape": "general_task",
        "runtime_file_purpose": "task_materials",
        "result_shape": "artifact_json",
        "result_artifact_path": "yibao_appeal_result.json",
        "result_schema_version": "yibao_appeal_result/v1",
        "caller_supplied_fields": ["input.input_text", "files"],
        "admin_fixed_fields": ["skill_id", "skill_version_id"],
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _now_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def _fetch_one(conn: Any, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def _preflight_bundle_root(bundle_root: str) -> dict[str, Any]:
    root = Path(bundle_root)
    required = [
        root / "SKILL.md",
        root / "scripts",
        root / "references",
        root / "references" / "rule_export.db",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError(
            "Bundle preflight failed; missing required files visible at "
            f"--bundle-root={bundle_root}: {missing}"
        )
    script_count = len([path for path in (root / "scripts").glob("*.py") if path.is_file()])
    rule_db_size = (root / "references" / "rule_export.db").stat().st_size
    if script_count == 0:
        raise FileNotFoundError(f"Bundle preflight failed; no Python scripts under {root / 'scripts'}")
    if rule_db_size <= 0:
        raise FileNotFoundError(f"Bundle preflight failed; rule_export.db is empty at {root / 'references' / 'rule_export.db'}")
    return {
        "bundle_root": str(root),
        "script_count": script_count,
        "rule_export_db_bytes": rule_db_size,
    }


# ---------------------------------------------------------------------------
# Staging helper (--stage-from / --stage-to)
# ---------------------------------------------------------------------------


def stage_bundle(*, stage_from: str, stage_to: str) -> dict[str, Any]:
    """Copy SKILL.md + scripts/ + references/ from stage_from into stage_to,
    then ensure rule_export.db exists in <stage-to>/references/.
    __pycache__ directories are skipped.
    """
    src = Path(stage_from).resolve()
    dst = Path(stage_to).resolve()

    if not src.is_dir():
        raise FileNotFoundError(f"--stage-from directory does not exist: {src}")

    # Source-of-truth guard: staging must normally read from the canonical
    # git-tracked template root. Warn loudly (do not hard-fail: container /
    # middle-machine mounts may legitimately rebase the path) so an operator
    # staging from a stale snapshot cannot miss it.
    if not src.is_relative_to(CANONICAL_TEMPLATE_ROOT):
        print(
            "WARNING: --stage-from is OUTSIDE the canonical template root "
            f"({CANONICAL_TEMPLATE_ROOT}). The canonical yibao_appeal source is "
            "backend/app/data/skill_templates/yibao_appeal/; staging from a "
            "non-canonical snapshot may publish stale business behavior. "
            "See docs/skill-template-source-of-truth.md.",
            file=sys.stderr,
        )

    dst.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []

    # Copy SKILL.md
    skill_md_src = src / "SKILL.md"
    if not skill_md_src.exists():
        raise FileNotFoundError(f"Required SKILL.md not found at {skill_md_src}")
    shutil.copy2(skill_md_src, dst / "SKILL.md")
    copied.append("SKILL.md")

    # Copy scripts/ (skip __pycache__)
    scripts_src = src / "scripts"
    if not scripts_src.is_dir():
        raise FileNotFoundError(f"Required scripts/ directory not found at {scripts_src}")
    scripts_dst = dst / "scripts"
    if scripts_dst.exists():
        shutil.rmtree(scripts_dst)
    shutil.copytree(
        scripts_src,
        scripts_dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    copied.append("scripts/")

    # Copy references/
    refs_src = src / "references"
    if refs_src.is_dir():
        refs_dst = dst / "references"
        if refs_dst.exists():
            shutil.rmtree(refs_dst)
        shutil.copytree(
            refs_src,
            refs_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        copied.append("references/")

    # Prefer the versioned rule DB in the skill template.  Keep docs/yibao as a
    # development fallback for older checkouts or ad hoc local staging.
    versioned_rule_db = src / "references" / "rule_export.db"
    fallback_rule_db = ROOT / "docs" / "yibao" / "rule_export.db"
    rule_db_src = versioned_rule_db if versioned_rule_db.exists() else fallback_rule_db
    rule_db_dst = dst / "references" / "rule_export.db"
    rule_db_dst.parent.mkdir(parents=True, exist_ok=True)
    if not rule_db_src.exists():
        raise FileNotFoundError(
            "Required rule_export.db not found. Expected either "
            f"{versioned_rule_db} or fallback {fallback_rule_db}"
        )
    shutil.copy2(rule_db_src, rule_db_dst)
    copied.append(f"{rule_db_src.relative_to(ROOT)} → {rule_db_dst.relative_to(dst)}")

    return {"stage_from": str(src), "stage_to": str(dst), "copied": copied}


# ---------------------------------------------------------------------------
# Dry-run printer
# ---------------------------------------------------------------------------


def print_dry_run_plan(*, bundle_root: str) -> None:
    print()
    print("=" * 72)
    print("  yibao_appeal deep_agent skill publisher — DRY RUN PLAN")
    print("=" * 72)
    print()

    print("STEP 1 — skills upsert (idempotent)")
    print(f"  skill_code : {TARGET_SKILL_CODE}")
    print(f"  skill_name : {TARGET_SKILL_NAME}")
    print("  execution_profile : general_flexible")
    print("  skill_scope       : general  (inferred from general_flexible profile)")
    print("  capability_type   : general_assistant")
    print("  skill_kind        : package")
    print("  domain_engine     : general")
    print("  capability_family : general")
    print("  skill_category    : compliance")
    print("  applicable_review_type : yibao_compliance")
    print("  visibility_scope  : system")
    print("  owner_user_id     : system")
    print()

    print("STEP 2 — create_skill_version (via app.services.skill_service.create_skill_version)")
    print("  payload keys that will be passed:")
    print(f"    version_label     : yibao-appeal-deep-agent-{_now_label()}  (label at execution time)")
    print(f"    clinical_intent   : {CLINICAL_INTENT}")
    print("    runtime_mode      : deep_agent")
    print("    execution_protocol: tool_runtime_v1  (requested in payload)")
    print("    bundle_root_path  : <NOT passed in create_skill_version payload — see STEP 3>")
    print("      NOTE: create_skill_version inherits bundle_root_path from previous")
    print("      published version (skill_service.py:1282 prev_bundle). Because this is")
    print("      a brand-new skill with no prior versions, prev_bundle will be None.")
    print("      Per skill_service.py:1289: if execution_protocol=='tool_runtime_v1'")
    print("      and not prev_bundle → execution_protocol is silently downgraded to")
    print("      'code_block_v1'.  We re-assert the correct values in STEP 3 via direct")
    print("      UPDATE, setting both bundle_root_path and execution_protocol='tool_runtime_v1'.")
    print("    agent_policy      : {max_steps: 300, sandbox_image: 'skill-runtime:latest',")
    print("                          network_enabled: false}")
    print("      (tool_runtime_v1 only needs max_steps + sandbox_image; no allow_code_execution)")
    print("    logic_notes       : (SKILL.md body — see script LOGIC_NOTES constant)")
    print("    validation_result : ok")
    print("    validation_messages: ['yibao_appeal_deep_agent_bundle']")
    print("    output_object_types: ['appeal_item']")
    print("    launch_contract   : general job, accepts .sqlite/.db/.txt/.md, max_files=2")
    print("    method_version    : yibao-appeal/v1.0.0")
    print()

    print("STEP 3 — skill_versions UPDATE (direct SQL after version creation)")
    print("  Columns set by the UPDATE:")
    print("    is_published          = 1")
    print("    runtime_mode          = 'deep_agent'")
    print("    execution_protocol    = 'tool_runtime_v1'")
    print("    runtime_status        = 'ready'")
    print("    bundle_status         = 'ready'")
    print(f"    bundle_root_path      = '{bundle_root}'")
    print("    launch_contract_json  = YIBAO_LAUNCH_CONTRACT")
    print("    entry_shell_policy    = 'auto'")
    print("    compatibility_status  = 'compatible'")
    print("  (Sibling published versions are first demoted: is_published = 0)")
    print()

    print("STEP 4 — external interface metadata")
    print("  Inserts skill_version_external_interfaces for the published version:")
    print("    adapter inferred by readiness: general_file_skill")
    print("    accepts: input_text + 1-2 files")
    print("    allowed file content types include: application/vnd.sqlite3, application/octet-stream, text/plain")
    print(f"    source: {YIBAO_EXTERNAL_INTERFACE_SOURCE}")
    print("    result_shape: artifact_json")
    print("    result_artifact_path: yibao_appeal_result.json")
    print("    result_schema_version: yibao_appeal_result/v1")
    print()

    print("STEP 5 — skills UPDATE")
    print("    status = 'published'")
    print()

    print("STEP 6 — verify, then commit + write JSON report to:")
    print(f"    {REPORT_PATH}")
    print()

    print("-" * 72)
    print("DRY RUN — no changes made. Re-run with --execute --dsn <DSN> to apply.")
    print("-" * 72)
    print()


# ---------------------------------------------------------------------------
# Execution helpers (only called with --execute)
# ---------------------------------------------------------------------------


def _ensure_skill(conn: Any) -> dict[str, Any]:
    from app.core.database import execute, utc_now_iso
    from app.services.skill_service import create_skill

    existing = _fetch_one(
        conn,
        "SELECT * FROM skills WHERE skill_code = %s OR skill_name = %s ORDER BY created_at DESC LIMIT 1",
        (TARGET_SKILL_CODE, TARGET_SKILL_NAME),
    )
    if existing:
        execute(
            conn,
            """
            UPDATE skills
               SET skill_name = %s,
                   skill_code = %s,
                   skill_category = %s,
                   applicable_review_type = %s,
                   skill_scope = %s,
                   capability_type = %s,
                   execution_profile = %s,
                   skill_kind = %s,
                   domain_engine = %s,
                   capability_family = %s,
                   owner_user_id = %s,
                   visibility_scope = %s,
                   updated_by = %s,
                   updated_at = %s
             WHERE skill_id = %s
            """,
            (
                TARGET_SKILL_NAME,
                TARGET_SKILL_CODE,
                "compliance",
                "yibao_compliance",
                "general",
                "general_assistant",
                "general_flexible",
                "package",
                "general",
                "general",
                "system",
                "system",
                "yibao-appeal-publish-script",
                utc_now_iso(),
                existing["skill_id"],
            ),
        )
        action = "updated"
        skill_id = existing["skill_id"]
    else:
        skill_id = create_skill(
            conn,
            {
                "skill_name": TARGET_SKILL_NAME,
                "skill_code": TARGET_SKILL_CODE,
                "skill_category": "compliance",
                "applicable_review_type": "yibao_compliance",
                "execution_profile": "general_flexible",
                "skill_scope": "general",
                "capability_type": "general_assistant",
                "skill_kind": "package",
                "domain_engine": "general",
                "capability_family": "general",
                "owner_user_id": "system",
                "updated_by": "yibao-appeal-publish-script",
                "visibility_scope": "system",
            },
        )
        action = "inserted"

    row = _fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, status, capability_type,
               skill_scope, execution_profile, owner_user_id, visibility_scope
        FROM skills
        WHERE skill_id = %s
        """,
        (skill_id,),
    )
    return {"action": action, **(row or {"skill_id": skill_id})}


def _ensure_version(conn: Any, *, skill_id: str, bundle_root: str) -> dict[str, Any]:
    from app.core.database import dumps_json, execute, utc_now_iso
    from app.services.skill_service import create_skill_version

    # Demote all existing published versions for this skill first (idempotent).
    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))

    version_label = f"yibao-appeal-deep-agent-{_now_label()}"

    agent_policy = {
        "max_steps": 300,
        "sandbox_image": "skill-runtime:latest",
        # network_enabled=false: yibao_appeal is fully offline — it reads
        # rule_export.db and patient SQLite files from /work, no HTTP needed.
        "network_enabled": False,
    }

    # IMPORTANT: create_skill_version will downgrade execution_protocol from
    # 'tool_runtime_v1' to 'code_block_v1' because this is a brand-new skill
    # (no previous published version → prev_bundle is None, see skill_service.py:1289).
    # We pass bundle_root_path via the payload so it at least ends up persisted,
    # but the service writes prev_bundle (which is None) into the INSERT, not
    # the payload value.  The re-assertion UPDATE below (STEP 3) corrects both
    # execution_protocol and bundle_root_path to their canonical values.
    version_id = create_skill_version(
        conn,
        skill_id,
        {
            "version_label": version_label,
            "clinical_intent": CLINICAL_INTENT,
            "logic_notes": LOGIC_NOTES,
            "runtime_mode": "deep_agent",
            "runtime_adapter": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "agent_policy": agent_policy,
            "validation_result": "ok",
            "validation_messages": ["yibao_appeal_deep_agent_bundle"],
            "output_object_types": ["appeal_item"],
            "launch_contract": YIBAO_LAUNCH_CONTRACT,
            "entry_shell_policy": "auto",
            "method_version": "yibao-appeal/v1.0.0",
        },
    )

    release_note = (
        "yibao_appeal v1.0.0: deep_agent + tool_runtime_v1 publish; "
        "offline rule_export.db in bundle; evidence-constrained output required."
    )

    # Re-assert execution_protocol='tool_runtime_v1' and set bundle_root_path,
    # runtime_status, bundle_status, compatibility_status, is_published in one UPDATE.
    # This overrides whatever create_skill_version wrote for those columns.
    execute(
        conn,
        """
        UPDATE skill_versions
           SET is_published         = 1,
               release_note         = %s,
               runtime_mode         = 'deep_agent',
               runtime_adapter      = 'deep_agent',
               execution_protocol   = 'tool_runtime_v1',
               bundle_root_path     = %s,
               bundle_status        = 'ready',
               runtime_status       = 'ready',
               launch_contract_json = %s,
               entry_shell_policy   = 'auto',
               compatibility_status = 'compatible'
         WHERE skill_id = %s AND skill_version_id = %s
        """,
        (
            release_note,
            bundle_root,
            dumps_json(YIBAO_LAUNCH_CONTRACT),
            skill_id,
            version_id,
        ),
    )

    from app.schemas.external_interface import EXTERNAL_INTERFACE_SCHEMA_VERSION, ExternalInterfaceV1

    interface_payload = ExternalInterfaceV1.model_validate(_yibao_external_interface_payload()).public_contract()
    execute(
        conn,
        """
        INSERT INTO skill_version_external_interfaces(
            skill_version_id,
            skill_id,
            schema_version,
            interface_json,
            source,
            created_by,
            created_at,
            updated_at
        )
        VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s)
        ON CONFLICT (skill_version_id) DO UPDATE
        SET schema_version = EXCLUDED.schema_version,
            interface_json = EXCLUDED.interface_json,
            source = EXCLUDED.source,
            created_by = EXCLUDED.created_by,
            updated_at = EXCLUDED.updated_at
        """,
        (
            version_id,
            skill_id,
            EXTERNAL_INTERFACE_SCHEMA_VERSION,
            dumps_json(interface_payload),
            YIBAO_EXTERNAL_INTERFACE_SOURCE,
            "yibao-appeal-publish-script",
            utc_now_iso(),
            utc_now_iso(),
        ),
    )

    execute(
        conn,
        "UPDATE skills SET status = %s, updated_at = %s WHERE skill_id = %s",
        ("published", utc_now_iso(), skill_id),
    )

    row = _fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, is_published, runtime_mode,
               runtime_adapter,
               execution_protocol, bundle_root_path, bundle_status, runtime_status,
               compatibility_status
          FROM skill_versions
         WHERE skill_id = %s AND skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    return {"action": "inserted", **(row or {"skill_version_id": version_id})}


def _verification(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    skill = _fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, capability_type, skill_scope,
               execution_profile, status, owner_user_id, visibility_scope
        FROM skills
        WHERE skill_id = %s
        """,
        (skill_id,),
    )
    version = _fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, is_published, runtime_mode,
               runtime_adapter,
               execution_protocol, bundle_root_path, bundle_status, runtime_status,
               compatibility_status, launch_contract_json
          FROM skill_versions
         WHERE skill_version_id = %s
        """,
        (version_id,),
    )
    external_interface = _fetch_one(
        conn,
        """
        SELECT skill_version_id, schema_version, interface_json, source
        FROM skill_version_external_interfaces
        WHERE skill_version_id = %s
        """,
        (version_id,),
    )
    published_count = _fetch_one(
        conn,
        """
        SELECT COUNT(*) AS count
        FROM skill_versions
        WHERE skill_id = %s AND is_published = 1
        """,
        (skill_id,),
    )
    return {
        "skill_row": skill,
        "published_version_row": version,
        "external_interface_row": external_interface,
        "published_version_count": int((published_count or {}).get("count") or 0),
    }


# ---------------------------------------------------------------------------
# Main publish function
# ---------------------------------------------------------------------------


def publish(*, dsn: str, bundle_root: str, output: Path) -> dict[str, Any]:
    bundle_preflight = _preflight_bundle_root(bundle_root)
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        report: dict[str, Any] = {
            "schema_version": "yibao-appeal-publish/v1",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "execute": True,
            "bundle_root": bundle_root,
            "bundle_preflight": bundle_preflight,
            "skill_code": TARGET_SKILL_CODE,
            "skill_name": TARGET_SKILL_NAME,
        }

        skill = _ensure_skill(conn)
        skill_id = str(skill["skill_id"])
        version = _ensure_version(conn, skill_id=skill_id, bundle_root=bundle_root)
        version_id = str(version["skill_version_id"])
        verification = _verification(conn, skill_id=skill_id, version_id=version_id)

        blockers: list[str] = []
        skill_row = verification.get("skill_row") or {}
        version_row = verification.get("published_version_row") or {}
        external_interface_row = verification.get("external_interface_row") or {}

        if skill_row.get("execution_profile") != "general_flexible":
            blockers.append("skill_execution_profile")
        if skill_row.get("owner_user_id") != "system":
            blockers.append("skill_owner_user_id")
        if skill_row.get("visibility_scope") != "system":
            blockers.append("skill_visibility_scope")
        if not bool(version_row.get("is_published")):
            blockers.append("version_is_published")
        if version_row.get("runtime_mode") != "deep_agent":
            blockers.append("version_runtime_mode")
        if version_row.get("runtime_adapter") != "deep_agent":
            blockers.append("version_runtime_adapter")
        if version_row.get("execution_protocol") != "tool_runtime_v1":
            blockers.append("version_execution_protocol")
        if version_row.get("bundle_root_path") != bundle_root:
            blockers.append("version_bundle_root_path")
        launch_contract = version_row.get("launch_contract_json") or {}
        if isinstance(launch_contract, str):
            try:
                launch_contract = json.loads(launch_contract)
            except json.JSONDecodeError:
                launch_contract = {}
        if not isinstance(launch_contract, dict) or launch_contract.get("mode") != "job":
            blockers.append("version_launch_contract_mode")
        if not isinstance(launch_contract, dict) or launch_contract.get("runner_scope") != "general":
            blockers.append("version_launch_contract_runner_scope")
        ui_accepts = set((launch_contract if isinstance(launch_contract, dict) else {}).get("accepts_file_types") or [])
        if "sqlite" not in ui_accepts:
            blockers.append("version_launch_contract_sqlite")
        if int((launch_contract if isinstance(launch_contract, dict) else {}).get("max_files_per_run") or 0) < 2:
            blockers.append("version_launch_contract_max_files")
        if version_row.get("runtime_status") != "ready":
            blockers.append("version_runtime_status")
        if version_row.get("bundle_status") != "ready":
            blockers.append("version_bundle_status")
        if skill_row.get("status") != "published":
            blockers.append("skill_status_published")
        if int(verification.get("published_version_count") or 0) != 1:
            blockers.append("published_version_count")
        if external_interface_row.get("source") != YIBAO_EXTERNAL_INTERFACE_SOURCE:
            blockers.append("external_interface_source")
        interface_json = external_interface_row.get("interface_json") or {}
        if isinstance(interface_json, str):
            try:
                interface_json = json.loads(interface_json)
            except json.JSONDecodeError:
                interface_json = {}
        file_policy = (interface_json if isinstance(interface_json, dict) else {}).get("file_policy") or {}
        allowed_types = set(file_policy.get("allowed_content_types") or [])
        if "application/vnd.sqlite3" not in allowed_types:
            blockers.append("external_interface_sqlite_content_type")
        if interface_json.get("result_shape") != "artifact_json":
            blockers.append("external_interface_result_shape")
        if interface_json.get("result_artifact_path") != "yibao_appeal_result.json":
            blockers.append("external_interface_result_artifact_path")
        if interface_json.get("result_schema_version") != "yibao_appeal_result/v1":
            blockers.append("external_interface_result_schema_version")

        report.update(
            {
                "skill": skill,
                "version": version,
                "verification": verification,
                "verdict": {"status": "pass" if not blockers else "fail", "blocking": blockers},
            }
        )
        if blockers:
            conn.rollback()
        else:
            conn.commit()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(_json_bytes(report))
        return report


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Publish yibao_appeal (医保申诉) as a deep_agent skill in the target Postgres DB.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  # Dry-run (default) — no DB connection:\n"
            "  python scripts/publish_yibao_appeal_skill.py\n\n"
            "  # Stage bundle from source tree to a storage volume path:\n"
            "  python scripts/publish_yibao_appeal_skill.py \\\n"
            "    --stage-from backend/app/data/skill_templates/yibao_appeal \\\n"
            "    --stage-to /data/storage/skill-templates/yibao_appeal\n\n"
            "  # Publish to DB:\n"
            "  python scripts/publish_yibao_appeal_skill.py \\\n"
            "    --execute \\\n"
            "    --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \\\n"
            "    --bundle-root /data/storage/skill-templates/yibao_appeal\n"
        ),
    )
    parser.add_argument(
        "--dsn",
        default=None,
        help="Postgres DSN. Required when --execute is set.",
    )
    parser.add_argument(
        "--bundle-root",
        default=DEFAULT_BUNDLE_ROOT,
        help=f"Container-visible path to the staged yibao_appeal bundle. Default: {DEFAULT_BUNDLE_ROOT}",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Mutate the target DB. Omit for dry-run (no connection made).",
    )
    parser.add_argument(
        "--output",
        default=str(REPORT_PATH),
        help="Path to write the JSON publish report (only written when --execute).",
    )
    parser.add_argument(
        "--stage-from",
        default=None,
        metavar="SRC_DIR",
        help="Source directory to stage from (requires --stage-to).",
    )
    parser.add_argument(
        "--stage-to",
        default=None,
        metavar="DST_DIR",
        help="Destination directory for staging (requires --stage-from).",
    )
    args = parser.parse_args()

    # Handle staging helper
    if args.stage_from or args.stage_to:
        if not (args.stage_from and args.stage_to):
            parser.error("--stage-from and --stage-to must both be provided together.")
        print(f"Staging bundle from: {args.stage_from}")
        print(f"Staging bundle to  : {args.stage_to}")
        result = stage_bundle(stage_from=args.stage_from, stage_to=args.stage_to)
        print("Staged files:")
        for item in result["copied"]:
            print(f"  {item}")
        print("Staging complete.")
        if not args.execute:
            return 0

    # Dry-run mode — no DB connection
    if not args.execute:
        print_dry_run_plan(bundle_root=args.bundle_root)
        return 0

    # Execute mode
    if not args.dsn:
        parser.error("--dsn is required when --execute is set.")

    report = publish(dsn=args.dsn, bundle_root=args.bundle_root, output=Path(args.output))
    print(
        json.dumps(
            {
                "status": report["verdict"]["status"],
                "blocking": report["verdict"]["blocking"],
                "execute": report.get("execute"),
                "skill_id": (report.get("skill") or {}).get("skill_id"),
                "skill_version_id": (report.get("version") or {}).get("skill_version_id"),
                "report_path": args.output,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["verdict"]["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
