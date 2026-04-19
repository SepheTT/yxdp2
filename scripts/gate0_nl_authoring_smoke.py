#!/usr/bin/env python3
"""Gate 0 smoke: NL authoring v1 链路咬合验证（2026-04-19 修订版）

对应 backlog `[G0-T2]`。4 条签收项必须同时过。
文档参考：
- tasks/nl-authoring-convergence-note-2026-04-19.md (D6/D8/D10/D13)
- tasks/nl-clinical-method-authoring-v1-impl-sketch-2026-04-17.md §3.4, §4.7, §6a
- tasks/nl-authoring-gate0-runtime-contract-smoke-2026-04-18.md（配套备忘）

本脚本 **不跑完整 LangGraph**（那依赖 LLM mock + 完整 review workflow），
只验证契约级咬合：DDL 生效、resolve_publish_readiness 可用、view 过滤正确、run_purpose 可分类。

用法：
    python3 scripts/gate0_nl_authoring_smoke.py --apply           # preflight + DDL + smoke + 断言
    python3 scripts/gate0_nl_authoring_smoke.py --ddl-only        # preflight + DDL
    python3 scripts/gate0_nl_authoring_smoke.py --assert-only     # preflight + smoke + 断言（DDL 已在）
    python3 scripts/gate0_nl_authoring_smoke.py --ddl-dry         # preflight + 打印 DDL 不执行
    python3 scripts/gate0_nl_authoring_smoke.py --teardown        # 清理本脚本造的测试数据 + 临时 view

退出码：
    0 = 4 条签收项全过
    1 = preflight 失败 / DDL 失败 / 至少 1 条签收项未过
    2 = 参数错误
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso  # noqa: E402

SMOKE_PREFIX = "GATE0_SMOKE_"
SMOKE_SKILL_ID = f"{SMOKE_PREFIX}skill"
SMOKE_OWNER = f"{SMOKE_PREFIX}owner"


# ─── Preflight schema guard ───────────────────────────────────────────
# 覆盖脚本实际使用的所有列（不止备忘列）。缺任一列 fail fast，不进 DDL 不进 fixture。

PREFLIGHT_SCHEMA: dict[str, list[str]] = {
    "skills": [
        "skill_id", "skill_name", "status", "created_at", "updated_at", "updated_by",
        "owner_user_id", "visibility_scope", "skill_scope", "execution_profile",
        "domain_engine", "applicable_review_type",
    ],
    "skill_versions": [
        # 基础列
        "skill_version_id", "skill_id", "version_label", "is_published", "created_at",
        "reasoning_schema_json", "section_schema_json", "facts_contract_json",
        "runtime_mode", "runtime_adapter",
        # PR1-T1 新字段（NL authoring v1）
        "authoring_source", "source_type", "method_source_doc_id",
        "source_doc_ids_json", "method_version", "method_compile_hash",
        "last_dryrun_run_id", "dryrun_approved_at",
    ],
    "review_cases": [
        "case_id", "case_name", "patient_id_masked", "created_at",
    ],
    "review_runs": [
        # 基础必填
        "run_id", "case_id", "review_types_json", "runner_scope",
        "status", "created_at",
        # 脚本用到
        "primary_skill_id", "owner_user_id", "visibility_scope",
        # run_purpose 是本脚本 ALTER 要加的 → 不检查
    ],
    "audit_runs": [
        "audit_id", "run_id", "created_at",
        "skill_version_bundle_json", "kb_snapshot_id", "model_name",
        "retrieval_trace_json",
    ],
    "sandbox_runs": [
        "sandbox_run_id", "skill_version_id", "run_mode", "passed",
        "response_json", "created_at",
    ],
    "general_runs": [
        "run_id",  # run_purpose 本脚本会 ALTER 加 → 不检查
    ],
}


def ensure_preflight_schema(conn: Any) -> None:
    """Fail fast if required columns are missing."""
    missing: list[str] = []
    for table, required_cols in PREFLIGHT_SCHEMA.items():
        rows = fetch_all(
            conn,
            """SELECT column_name FROM information_schema.columns
               WHERE table_name = %s AND table_schema = 'public'""",
            (table,),
        )
        existing = {r["column_name"] for r in rows}
        if not existing:
            missing.append(f"{table} (table itself not found in information_schema)")
            continue
        for col in required_cols:
            if col not in existing:
                missing.append(f"{table}.{col}")
    if missing:
        print("[PREFLIGHT FAIL] required columns are missing from current schema:", file=sys.stderr)
        for m in missing:
            print(f"  - {m}", file=sys.stderr)
        print(
            "[hint] ensure PR1-T1 DDL migration has been applied "
            "(skill_versions new fields) before running smoke.",
            file=sys.stderr,
        )
        sys.exit(1)
    print("[PREFLIGHT OK] required columns present across {} tables.".format(len(PREFLIGHT_SCHEMA)))


# ─── PublishReadiness (inline preview; 真实实现在 PR1-T5) ──────────────

@dataclass
class PublishReadiness:
    kind: Literal["sandbox_required", "dryrun_required", "general_skip"]
    approved: bool
    source_run_id: Optional[str]


def resolve_publish_readiness(conn: Any, skill_id: str, version_id: str) -> PublishReadiness:
    """预览版。对齐 impl sketch §4.7 和 ADR-20。

    真实实现在 PR1-T5 搬到 backend/app/services/skill_normalizer/publish_readiness.py。
    smoke 用本版本证明契约可工作。
    """
    skill = fetch_one(conn, "SELECT execution_profile FROM skills WHERE skill_id = %s", (skill_id,))
    version = fetch_one(
        conn,
        """SELECT authoring_source, last_dryrun_run_id, dryrun_approved_at
           FROM skill_versions WHERE skill_version_id = %s""",
        (version_id,),
    )

    if skill and (skill.get("execution_profile") or "") == "general_flexible":
        return PublishReadiness("general_skip", True, None)

    authoring = (version or {}).get("authoring_source") or "manual"
    if authoring == "nl_clinical_method_authoring_v1":
        return _resolve_dryrun(conn, version)
    return _resolve_sandbox(conn, version_id)


def _resolve_dryrun(conn: Any, version: Optional[dict]) -> PublishReadiness:
    run_id = (version or {}).get("last_dryrun_run_id")
    approved_at = (version or {}).get("dryrun_approved_at")
    if not run_id or not approved_at:
        return PublishReadiness("dryrun_required", False, None)
    run = fetch_one(conn, "SELECT run_purpose FROM review_runs WHERE run_id = %s", (run_id,))
    if not run or run.get("run_purpose") != "authoring_dryrun":
        return PublishReadiness("dryrun_required", False, run_id)
    return PublishReadiness("dryrun_required", True, run_id)


def _resolve_sandbox(conn: Any, version_id: str) -> PublishReadiness:
    sandbox = fetch_one(
        conn,
        # 真实列名是 sandbox_run_id（database_pg.py:743），不是 run_id
        """SELECT sandbox_run_id, passed FROM sandbox_runs
           WHERE skill_version_id = %s ORDER BY created_at DESC LIMIT 1""",
        (version_id,),
    )
    if sandbox and int(sandbox.get("passed") or 0) == 1:
        return PublishReadiness("sandbox_required", True, sandbox["sandbox_run_id"])
    return PublishReadiness("sandbox_required", False, None)


# ─── DDL: run_purpose + smoke view ────────────────────────────────────

DDL_STATEMENTS = [
    # D10/ADR-19: 两张底表都要加字段（skill_runs_view 是 UNION ALL）
    "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review'",
    "ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review'",
    # smoke 阶段用独立 view 名（不复用 production_skill_runs_view，后者在 PR3-T2 正式落地时建）
    # smoke 只过滤 review_runs + general_runs 两张底表，不重建 skill_runs_view
    """CREATE OR REPLACE VIEW production_review_runs_smoke AS
        SELECT run_id, run_purpose FROM review_runs WHERE run_purpose = 'production_review'
        UNION ALL
        SELECT run_id, run_purpose FROM general_runs WHERE run_purpose = 'production_review'""",
]


def apply_ddl(conn: Any, dry: bool = False) -> None:
    for sql in DDL_STATEMENTS:
        label = "DDL DRY" if dry else "DDL APPLY"
        # 完整打印 SQL（不截断），方便 review
        print(f"[{label}]\n{sql.strip()}\n")
        if not dry:
            execute(conn, sql)
    if not dry:
        conn.commit()


# ─── Smoke fixture helpers ────────────────────────────────────────────

def _mk_id(kind: str) -> str:
    return f"{SMOKE_PREFIX}{kind}_{uuid.uuid4().hex[:8]}"


def _compute_smoke_hash(reasoning: dict, section: dict, facts: dict) -> str:
    payload = json.dumps(
        {"reasoning_schema": reasoning, "section_schema": section, "facts_contract": facts},
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def create_smoke_skill_and_nl_draft(conn: Any) -> tuple[str, str]:
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO skills (
            skill_id, skill_name, skill_code, status, created_at, updated_at, updated_by,
            owner_user_id, visibility_scope, skill_scope, execution_profile,
            domain_engine, applicable_review_type
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (skill_id) DO UPDATE SET updated_at = EXCLUDED.updated_at""",
        (
            SMOKE_SKILL_ID,
            "Gate0 Smoke Skill",
            "gate0_smoke",
            "draft",
            now, now,
            SMOKE_OWNER,
            SMOKE_OWNER,
            "user",
            "case",
            "medical_strict",
            "clinical",
            "chart_qc_case_review",
        ),
    )

    version_id = _mk_id("ver_nl")
    reasoning_schema = {"reasoning_units": [], "smoke": True}
    section_schema = {"sections": []}
    facts_contract = {"facts": []}

    execute(
        conn,
        """INSERT INTO skill_versions (
            skill_version_id, skill_id, version_label, is_published,
            created_at, reasoning_schema_json, section_schema_json, facts_contract_json,
            runtime_mode, runtime_adapter,
            authoring_source, source_type, method_source_doc_id, source_doc_ids_json,
            method_version, method_compile_hash
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            version_id,
            SMOKE_SKILL_ID,
            "v0.1-nl-smoke",
            0,  # draft
            now,
            json.dumps(reasoning_schema),
            json.dumps(section_schema),
            json.dumps(facts_contract),
            "default",
            "clinical_case",
            "nl_clinical_method_authoring_v1",
            "hospital_protocol",
            None,
            json.dumps([]),
            "1.0.0",
            _compute_smoke_hash(reasoning_schema, section_schema, facts_contract),
        ),
    )
    conn.commit()
    return SMOKE_SKILL_ID, version_id


def create_smoke_manual_version(
    conn: Any, skill_id: str, *, label_suffix: str
) -> str:
    """创建一个 authoring_source='manual' 的 draft version 供 sandbox path 测试用。"""
    version_id = _mk_id(f"ver_manual_{label_suffix}")
    execute(
        conn,
        """INSERT INTO skill_versions (
            skill_version_id, skill_id, version_label, is_published,
            created_at, authoring_source, runtime_mode, runtime_adapter
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            version_id, skill_id, f"manual-{label_suffix}", 0,
            utc_now_iso(), "manual", "default", "clinical_case",
        ),
    )
    conn.commit()
    return version_id


def create_smoke_sandbox_passed_run(conn: Any, version_id: str) -> str:
    """造一条 sandbox_runs.passed=1 行，用于 manual path 正例覆盖。"""
    sandbox_run_id = _mk_id("sandbox")
    execute(
        conn,
        """INSERT INTO sandbox_runs (
            sandbox_run_id, skill_version_id, run_mode, passed, response_json, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s)""",
        (
            sandbox_run_id, version_id, "auto", 1,
            json.dumps({"smoke": True, "source": "gate0"}),
            utc_now_iso(),
        ),
    )
    conn.commit()
    return sandbox_run_id


def create_smoke_review_case(conn: Any) -> str:
    """先造 review_cases 行，review_runs.case_id 是 NOT NULL FK。"""
    case_id = _mk_id("case")
    execute(
        conn,
        """INSERT INTO review_cases (
            case_id, case_name, patient_id_masked, created_at
        ) VALUES (%s, %s, %s, %s)""",
        (case_id, "Gate0 smoke case", "SMOKE-PATIENT", utc_now_iso()),
    )
    conn.commit()
    return case_id


def create_smoke_dryrun(
    conn: Any, skill_id: str, version_id: str, case_id: str
) -> str:
    """模拟 POST /skill-normalize/dryrun：写一条 review_runs + 对应 audit_runs。

    真实实现在 PR1-T4 会走 review workflow + 绕 is_published=1 限制。
    smoke 直接写 DB 证明 run_purpose='authoring_dryrun' 语义可落。
    """
    run_id = _mk_id("dryrun")
    now = utc_now_iso()

    execute(
        conn,
        """INSERT INTO review_runs (
            run_id, case_id, review_types_json, runner_scope, status, created_at,
            primary_skill_id,
            run_purpose,
            owner_user_id, visibility_scope
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            run_id,
            case_id,
            json.dumps([]),  # review_types_json NOT NULL (database_pg.py:500)
            "case",
            "completed",
            now,
            skill_id,
            "authoring_dryrun",  # D10/ADR-19
            SMOKE_OWNER,
            "user",
        ),
    )

    # audit_runs 必填：skill_version_bundle_json / kb_snapshot_id / model_name
    # 真实列名是 retrieval_trace_json，不是 trace_json
    execute(
        conn,
        """INSERT INTO audit_runs (
            audit_id, run_id, created_at,
            skill_version_bundle_json, kb_snapshot_id, model_name,
            retrieval_trace_json
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (
            _mk_id("audit"),
            run_id,
            now,
            json.dumps({"version_ids": [version_id]}),
            f"{SMOKE_PREFIX}kbsnap",  # NOT NULL
            "gate0_smoke_model",       # NOT NULL
            json.dumps({"source": "gate0_smoke"}),
        ),
    )
    conn.commit()
    return run_id


def approve_smoke_dryrun(conn: Any, version_id: str, run_id: str) -> None:
    execute(
        conn,
        """UPDATE skill_versions
           SET last_dryrun_run_id = %s, dryrun_approved_at = %s
           WHERE skill_version_id = %s""",
        (run_id, utc_now_iso(), version_id),
    )
    conn.commit()


def create_smoke_production_run(
    conn: Any, skill_id: str, case_id: str
) -> str:
    """模拟 publish 后的 production review run（run_purpose='production_review' default）"""
    run_id = _mk_id("prodrun")
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO review_runs (
            run_id, case_id, review_types_json, runner_scope, status, created_at,
            primary_skill_id,
            run_purpose,
            owner_user_id, visibility_scope
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            run_id,
            case_id,
            json.dumps([]),
            "case",
            "completed",
            now,
            skill_id,
            "production_review",
            SMOKE_OWNER,
            "user",
        ),
    )
    execute(
        conn,
        """INSERT INTO audit_runs (
            audit_id, run_id, created_at,
            skill_version_bundle_json, kb_snapshot_id, model_name,
            retrieval_trace_json
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (
            _mk_id("audit"),
            run_id,
            now,
            json.dumps({"version_ids": []}),
            f"{SMOKE_PREFIX}kbsnap",
            "gate0_smoke_model",
            json.dumps({"source": "gate0_smoke"}),
        ),
    )
    conn.commit()
    return run_id


# ─── Assertions ───────────────────────────────────────────────────────

@dataclass
class AssertionResult:
    name: str
    passed: bool
    detail: str


def assert_all(
    conn: Any,
    *,
    skill_id: str,
    nl_version_id: str,
    dryrun_run_id: str,
    production_run_id: str,
) -> list[AssertionResult]:
    results: list[AssertionResult] = []

    # 签收项 ①：draft dry-run 能跑 —— review_runs 行存在且 run_purpose='authoring_dryrun' + 状态完成
    row = fetch_one(
        conn,
        "SELECT run_purpose, status FROM review_runs WHERE run_id = %s",
        (dryrun_run_id,),
    )
    ok = bool(row) and row.get("run_purpose") == "authoring_dryrun" and row.get("status") == "completed"
    results.append(AssertionResult(
        "① draft dry-run 能跑（review_runs 行存在 + run_purpose=authoring_dryrun + status=completed）",
        ok, f"row={row}",
    ))

    # 签收项 ②：publish_readiness 替代 sandbox gate（NL path 正例）
    readiness = resolve_publish_readiness(conn, skill_id, nl_version_id)
    ok = (
        readiness.kind == "dryrun_required"
        and readiness.approved is True
        and readiness.source_run_id == dryrun_run_id
    )
    results.append(AssertionResult(
        "② NL path: dryrun_required + approved=True + source_run_id 匹配 dryrun_run_id",
        ok, f"readiness={readiness}",
    ))

    # ②-b 回归负例：manual draft 无 sandbox → approved=False
    manual_no_sandbox_ver = create_smoke_manual_version(conn, skill_id, label_suffix="no_sb")
    neg_readiness = resolve_publish_readiness(conn, skill_id, manual_no_sandbox_ver)
    ok = (
        neg_readiness.kind == "sandbox_required"
        and neg_readiness.approved is False
        and neg_readiness.source_run_id is None
    )
    results.append(AssertionResult(
        "②-b manual path 负例：无 sandbox_run → sandbox_required + approved=False",
        ok, f"readiness={neg_readiness}",
    ))

    # ②-c 回归正例：manual draft + sandbox_runs.passed=1 → approved=True（本轮补洞）
    manual_with_sandbox_ver = create_smoke_manual_version(conn, skill_id, label_suffix="with_sb")
    sandbox_run_id = create_smoke_sandbox_passed_run(conn, manual_with_sandbox_ver)
    pos_readiness = resolve_publish_readiness(conn, skill_id, manual_with_sandbox_ver)
    ok = (
        pos_readiness.kind == "sandbox_required"
        and pos_readiness.approved is True
        and pos_readiness.source_run_id == sandbox_run_id
    )
    results.append(AssertionResult(
        "②-c manual path 正例：sandbox_runs.passed=1 → sandbox_required + approved=True + source_run_id 匹配",
        ok, f"readiness={pos_readiness}, expected sandbox_run_id={sandbox_run_id}",
    ))

    # 签收项 ③：production_review_runs_smoke view 只含 production run，不含 dry-run
    view_rows = fetch_all(
        conn,
        "SELECT run_id FROM production_review_runs_smoke WHERE run_id IN (%s, %s)",
        (dryrun_run_id, production_run_id),
    )
    view_ids = {r["run_id"] for r in view_rows}
    ok = (dryrun_run_id not in view_ids) and (production_run_id in view_ids)
    results.append(AssertionResult(
        "③ production view 只返回 production run，不含 dry-run",
        ok,
        f"view_ids={view_ids}, expected only production_run={production_run_id}",
    ))

    # ③-b 底表 review_runs 两条都可查（对 skill_runs_view 重建的最小前置验证）
    base_rows = fetch_all(
        conn,
        "SELECT run_id FROM review_runs WHERE run_id IN (%s, %s)",
        (dryrun_run_id, production_run_id),
    )
    base_ids = {r["run_id"] for r in base_rows}
    ok = base_ids == {dryrun_run_id, production_run_id}
    results.append(AssertionResult(
        "③-b 底表 review_runs 两条都在（skill_runs_view 正式重建在 PR3-T2）",
        ok, f"base_ids={base_ids}",
    ))

    # 签收项 ④（2026-04-19 修订）：run_purpose 可明确区分 dry-run 与 production，作为 method_hash 稳定性的代理信号
    # 原方案塞进 audit_runs.trace_json 不可行（列不存在，且语义不该由 audit 承担）
    # 临时代理：run_purpose='authoring_dryrun' → 非稳定 / 'production_review' → 稳定
    # 最终字段级"method_hash_stable" 设计推迟到 ADR-14 / PR3 范围
    dryrun_purpose = (fetch_one(
        conn, "SELECT run_purpose FROM review_runs WHERE run_id = %s", (dryrun_run_id,),
    ) or {}).get("run_purpose")
    prod_purpose = (fetch_one(
        conn, "SELECT run_purpose FROM review_runs WHERE run_id = %s", (production_run_id,),
    ) or {}).get("run_purpose")
    ok = (
        dryrun_purpose == "authoring_dryrun"
        and prod_purpose == "production_review"
        and dryrun_purpose != prod_purpose
    )
    results.append(AssertionResult(
        "④ run_purpose 可区分 dry-run/production（method_hash 稳定性代理信号，非最终审计字段）",
        ok, f"dryrun_purpose={dryrun_purpose}, prod_purpose={prod_purpose}",
    ))

    return results


# ─── Teardown ─────────────────────────────────────────────────────────

def teardown(conn: Any) -> None:
    """清理本脚本造的所有 GATE0_SMOKE_* 行 + 临时 view。"""
    # 按 FK 依赖顺序倒着删
    steps = [
        # audit_runs → FK review_runs.run_id
        ("audit_runs",
         "DELETE FROM audit_runs WHERE run_id LIKE %s",
         (f"{SMOKE_PREFIX}%",)),
        # review_runs → FK review_cases.case_id
        ("review_runs",
         "DELETE FROM review_runs WHERE run_id LIKE %s OR case_id LIKE %s",
         (f"{SMOKE_PREFIX}%", f"{SMOKE_PREFIX}%")),
        # review_cases
        ("review_cases",
         "DELETE FROM review_cases WHERE case_id LIKE %s",
         (f"{SMOKE_PREFIX}%",)),
        # sandbox_runs → FK skill_versions.skill_version_id
        ("sandbox_runs",
         "DELETE FROM sandbox_runs WHERE sandbox_run_id LIKE %s OR skill_version_id LIKE %s",
         (f"{SMOKE_PREFIX}%", f"{SMOKE_PREFIX}%")),
        # skill_versions → FK skills.skill_id
        ("skill_versions",
         "DELETE FROM skill_versions WHERE skill_version_id LIKE %s OR skill_id = %s",
         (f"{SMOKE_PREFIX}%", SMOKE_SKILL_ID)),
        # skills
        ("skills",
         "DELETE FROM skills WHERE skill_id = %s",
         (SMOKE_SKILL_ID,)),
    ]
    for tname, sql, params in steps:
        try:
            execute(conn, sql, params)
            print(f"  [teardown] cleared {tname}")
        except Exception as exc:  # noqa: BLE001
            print(f"  [teardown WARN] {tname}: {exc}", file=sys.stderr)

    try:
        execute(conn, "DROP VIEW IF EXISTS production_review_runs_smoke")
        print("  [teardown] dropped view production_review_runs_smoke")
    except Exception as exc:  # noqa: BLE001
        print(f"  [teardown WARN] drop view: {exc}", file=sys.stderr)

    conn.commit()
    print("[teardown] done.")


# ─── Main ─────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--apply", action="store_true",
                            help="preflight + DDL + smoke + assertions")
    mode_group.add_argument("--ddl-only", action="store_true",
                            help="preflight + DDL only")
    mode_group.add_argument("--assert-only", action="store_true",
                            help="preflight + smoke + assertions (DDL must already be applied)")
    mode_group.add_argument("--ddl-dry", action="store_true",
                            help="preflight + print DDL (not executed)")
    mode_group.add_argument("--teardown", action="store_true",
                            help="remove smoke rows + drop smoke view")
    args = parser.parse_args()

    with get_conn() as conn:
        if args.teardown:
            teardown(conn)
            return 0

        # Preflight 先于任何写入动作（包括 DDL）——缺列就 fail fast，避免"DDL 改了但 smoke 没跑完"半状态
        ensure_preflight_schema(conn)

        if args.ddl_dry:
            apply_ddl(conn, dry=True)
            return 0

        if args.ddl_only or args.apply:
            try:
                apply_ddl(conn, dry=False)
            except Exception as exc:  # noqa: BLE001
                print(f"[DDL FAIL] {exc}", file=sys.stderr)
                return 1

        if args.ddl_only:
            return 0

        # --apply 或 --assert-only 继续 fixture + 断言
        print("\n[smoke] creating review_case fixture ...")
        case_id = create_smoke_review_case(conn)
        print(f"  case_id={case_id}")

        print("\n[smoke] creating skill + NL draft version ...")
        skill_id, nl_version_id = create_smoke_skill_and_nl_draft(conn)
        print(f"  skill_id={skill_id}")
        print(f"  nl_version_id={nl_version_id}")

        print("\n[smoke] creating authoring_dryrun review_run + audit_run ...")
        dryrun_run_id = create_smoke_dryrun(conn, skill_id, nl_version_id, case_id)
        print(f"  dryrun_run_id={dryrun_run_id}")

        print("\n[smoke] approving dry-run ...")
        approve_smoke_dryrun(conn, nl_version_id, dryrun_run_id)

        print("\n[smoke] creating production review_run ...")
        production_run_id = create_smoke_production_run(conn, skill_id, case_id)
        print(f"  production_run_id={production_run_id}")

        print("\n[assertions] running signed-off checks ...\n")
        results = assert_all(
            conn,
            skill_id=skill_id,
            nl_version_id=nl_version_id,
            dryrun_run_id=dryrun_run_id,
            production_run_id=production_run_id,
        )

        all_passed = True
        for r in results:
            status = "✓" if r.passed else "✗"
            print(f"  [{status}] {r.name}")
            if not r.passed:
                print(f"        detail: {r.detail}")
                all_passed = False

        print()
        if all_passed:
            print("[RESULT] all signed-off items passed. G0-T2 ✓")
            print("[next] PR1-T4 + T4a + T4b + T5 可以开工")
            return 0
        print("[RESULT] at least one item failed. G0-T2 ✗")
        print("[next] 修复失败项后重跑；PR1-T4/T5 不得开工")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
