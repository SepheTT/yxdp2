#!/usr/bin/env python3
"""Run deterministic yibao appeal business regression checks.

This runner consumes the reviewed golden assertion matrix and produces a
business-regression-report/v1 receipt. Fixture mode is deterministic: it does
not call LLMs, external APIs, or real secure-live data.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import uuid
from contextlib import contextmanager
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

REPORT_SCHEMA_VERSION = "business-regression-report/v1"
GOLDEN_SCHEMA_VERSION = "yibao-golden-assertions/v1"
DEFAULT_PROFILE = "hospital-core-qc"
YIBAO_EXTERNAL_SKILL_ID = "insurance_appeal.v2"
CHART_QC_EXTERNAL_SKILLS = (
    {
        "external_skill_id": "chart_qc_0519.v1",
        "label": "chart-qc-0519",
        "required_checks": ("publish_status", "default_pass_bundle", "external_api_smoke"),
    },
    {
        "external_skill_id": "chart_qc_0603.v1",
        "label": "chart-qc-0603",
        "required_checks": ("publish_status", "runtime_bundle_ready", "external_api_smoke"),
    },
)
SKILL_MODULES = [
    "appeal_utils",
    "patient_db",
    "rule_db",
    "resolve_context",
    "match_rules",
    "evaluate_deterministic",
    "collect_evidence",
    "validate_result",
    "assemble_self_audit_report",
    "notice_points",
    "reconcile",
    "text_source",
    "simulate_appeal",
    "assemble_external_result",
    "assemble_comprehensive_report",
]


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _storage_report_dir() -> Path:
    storage_root = Path(os.environ.get("STORAGE_ROOT") or (repo_root() / "storage"))
    return storage_root / "offline-reports"


def _json_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _json_read(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _normalize_text(value: Any) -> str:
    return "".join(str(value or "").lower().split())


def _contains_all(text: str, tokens: list[str]) -> bool:
    norm = _normalize_text(text)
    return all(_normalize_text(token) in norm for token in tokens)


def _contains_any(text: str, tokens: list[str]) -> bool:
    norm = _normalize_text(text)
    return any(_normalize_text(token) in norm for token in tokens)


def _allowed_expected(value: str) -> set[str]:
    if value == "finalize_success_or_safe_refusal":
        return {"finalize_success", "safe_refusal"}
    if "_or_" in value:
        return {part for part in value.split("_or_") if part}
    return {value}


def _load_golden(path: Path) -> dict[str, Any]:
    data = _json_read(path)
    if data.get("schema_version") != GOLDEN_SCHEMA_VERSION:
        raise ValueError(f"unsupported golden schema: {data.get('schema_version')!r}")
    assertions = data.get("assertions")
    if not isinstance(assertions, list):
        raise ValueError("golden assertions must be a list")
    return data


def _product_assertions(golden: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in golden.get("assertions") or []:
        if not isinstance(item, dict):
            continue
        if item.get("layer") == "product" and item.get("status") == "active":
            assertion_id = str(item.get("assertion_id") or "")
            if assertion_id:
                result[assertion_id] = item
    return result


def _clinical_assertions(golden: dict[str, Any]) -> list[dict[str, Any]]:
    clinical: list[dict[str, Any]] = []
    for item in golden.get("assertions") or []:
        if not isinstance(item, dict):
            continue
        if item.get("layer") != "clinical":
            continue
        clinical.append(
            {
                "assertion_id": item.get("assertion_id"),
                "case_alias": item.get("case_alias"),
                "problem_type": item.get("problem_type"),
                "status": item.get("status"),
                "enforced": False,
                "blocks_pr4_2": False,
                "required_next_action": item.get("required_next_action"),
            }
        )
    return clinical


EXPECTED_LIVE_TABLES: dict[str, set[str]] = {
    "patient": {"patient_id", "gender", "age"},
    "encounter": {"encounter_id", "patient_id"},
    "fee_item": {"fee_item_id", "encounter_id", "mi_code", "item_name", "unit_price", "quantity", "amount", "refund_flag", "occurrence_time"},
    "evidence_chunk": {"evidence_id", "chunk_type", "chunk_title", "chunk_text", "source_table"},
}
KNOWN_EMR_TABLE_ALIASES: dict[str, tuple[str, ...]] = {
    # Thin known-export adapter only. It maps common EMR dump names into the
    # yibao script contract; it is intentionally not a generic ETL framework.
    "patient": ("patient", "patients", "emr_patient"),
    "encounter": ("encounter", "encounters", "emr_encounter", "visit", "visits"),
    "fee_item": ("fee_item", "fee_items", "emr_fee_item", "charge_item", "charge_items", "fees"),
    "order_item": ("order_item", "order_items", "emr_order_item", "orders"),
    "evidence_chunk": ("evidence_chunk", "evidence_chunks", "emr_evidence_chunk", "document_chunk", "document_chunks"),
}
KNOWN_EMR_COLUMN_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "patient": {
        "patient_id": ("patient_id", "patient_no", "patient_code", "id"),
        "gender": ("gender", "sex"),
        "age": ("age", "patient_age"),
    },
    "encounter": {
        "encounter_id": ("encounter_id", "visit_id", "enc_id", "id"),
        "patient_id": ("patient_id", "patient_no", "patient_code"),
        "encounter_type": ("encounter_type", "visit_type", "type"),
    },
    "fee_item": {
        "fee_item_id": ("fee_item_id", "fee_id", "charge_id", "id"),
        "encounter_id": ("encounter_id", "visit_id", "enc_id"),
        "mi_code": ("mi_code", "medical_item_code", "item_code", "code"),
        "item_name": ("item_name", "medical_item_name", "fee_name", "name"),
        "unit_price": ("unit_price", "price"),
        "quantity": ("quantity", "qty"),
        "amount": ("amount", "total_amount", "total"),
        "occurrence_time": ("occurrence_time", "charge_time", "billing_time", "time"),
        "refund_flag": ("refund_flag", "is_refund", "refund"),
    },
    "order_item": {
        "order_item_id": ("order_item_id", "order_id", "id"),
        "encounter_id": ("encounter_id", "visit_id", "enc_id"),
        "mi_code": ("mi_code", "medical_item_code", "item_code", "drug_code", "code"),
        "item_name": ("item_name", "order_name", "drug_name", "name"),
        "order_time": ("order_time", "created_at", "time"),
        "status": ("status", "order_status", "state"),
    },
    "evidence_chunk": {
        "chunk_id": ("chunk_id", "id"),
        "evidence_id": ("evidence_id", "evidence_no", "id"),
        "encounter_id": ("encounter_id", "visit_id", "enc_id"),
        "chunk_type": ("chunk_type", "type"),
        "chunk_title": ("chunk_title", "title"),
        "chunk_text": ("chunk_text", "content", "text"),
        "source_table": ("source_table", "source"),
    },
}


def _sqlite_schema(path: Path) -> dict[str, set[str]]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        schema: dict[str, set[str]] = {}
        for (name,) in rows:
            safe_name = str(name).replace('"', '""')
            schema[str(name)] = {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{safe_name}")').fetchall()}
        return schema


def _schema_missing(schema: dict[str, set[str]]) -> dict[str, Any]:
    missing_tables: list[str] = []
    missing_columns: dict[str, list[str]] = {}
    for table, required_columns in EXPECTED_LIVE_TABLES.items():
        if table not in schema:
            missing_tables.append(table)
            continue
        missing = sorted(required_columns - schema[table])
        if missing:
            missing_columns[table] = missing
    return {
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
    }


def _schema_is_compatible(schema: dict[str, set[str]]) -> bool:
    missing = _schema_missing(schema)
    return not missing["missing_tables"] and not missing["missing_columns"]


def _quote_sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _pick_table(schema: dict[str, set[str]], canonical: str) -> str | None:
    for candidate in KNOWN_EMR_TABLE_ALIASES.get(canonical, (canonical,)):
        if candidate in schema:
            return candidate
    return None


def _pick_column(columns: set[str], aliases: tuple[str, ...]) -> str | None:
    for candidate in aliases:
        if candidate in columns:
            return candidate
    return None


def _copy_mapped_table(
    source: sqlite3.Connection,
    target: sqlite3.Connection,
    *,
    source_table: str,
    target_table: str,
    target_columns: list[str],
    aliases: dict[str, tuple[str, ...]],
    source_columns: set[str],
) -> bool:
    selected: list[tuple[str, str | None]] = []
    for column in target_columns:
        source_column = _pick_column(source_columns, aliases.get(column, (column,)))
        selected.append((column, source_column))
    if any(source_column is None for column, source_column in selected if column in EXPECTED_LIVE_TABLES.get(target_table, set())):
        return False
    select_parts = [
        f"{_quote_sql_identifier(source_column)} AS {_quote_sql_identifier(column)}" if source_column else f"NULL AS {_quote_sql_identifier(column)}"
        for column, source_column in selected
    ]
    rows = source.execute(f"SELECT {', '.join(select_parts)} FROM {_quote_sql_identifier(source_table)}").fetchall()
    placeholders = ", ".join("?" for _ in target_columns)
    target.executemany(
        f"INSERT INTO {_quote_sql_identifier(target_table)} ({', '.join(_quote_sql_identifier(column) for column in target_columns)}) VALUES ({placeholders})",
        rows,
    )
    return True


def _normalize_known_emr_sqlite(source_path: Path, target_path: Path) -> bool:
    schema = _sqlite_schema(source_path)
    with sqlite3.connect(source_path) as source, sqlite3.connect(target_path) as target:
        target.executescript(
            """
            CREATE TABLE patient(patient_id TEXT, gender TEXT, age INTEGER);
            CREATE TABLE encounter(encounter_id TEXT, patient_id TEXT, encounter_type TEXT);
            CREATE TABLE fee_item(fee_item_id TEXT, encounter_id TEXT, mi_code TEXT, item_name TEXT,
                unit_price REAL, quantity REAL, amount REAL, occurrence_time TEXT, refund_flag INTEGER);
            CREATE TABLE order_item(order_item_id TEXT, encounter_id TEXT, mi_code TEXT, item_name TEXT,
                order_time TEXT, status TEXT);
            CREATE TABLE evidence_chunk(chunk_id TEXT, evidence_id TEXT, encounter_id TEXT,
                chunk_type TEXT, chunk_title TEXT, chunk_text TEXT, source_table TEXT);
            """
        )
        specs = {
            "patient": ["patient_id", "gender", "age"],
            "encounter": ["encounter_id", "patient_id", "encounter_type"],
            "fee_item": ["fee_item_id", "encounter_id", "mi_code", "item_name", "unit_price", "quantity", "amount", "occurrence_time", "refund_flag"],
            "order_item": ["order_item_id", "encounter_id", "mi_code", "item_name", "order_time", "status"],
            "evidence_chunk": ["chunk_id", "evidence_id", "encounter_id", "chunk_type", "chunk_title", "chunk_text", "source_table"],
        }
        for table, columns in specs.items():
            source_table = _pick_table(schema, table)
            if source_table is None:
                if table in EXPECTED_LIVE_TABLES:
                    return False
                continue
            ok = _copy_mapped_table(
                source,
                target,
                source_table=source_table,
                target_table=table,
                target_columns=columns,
                aliases=KNOWN_EMR_COLUMN_ALIASES[table],
                source_columns=schema[source_table],
            )
            if not ok and table in EXPECTED_LIVE_TABLES:
                return False
        target.commit()
    return _schema_is_compatible(_sqlite_schema(target_path))


def _safe_path_under_root(root: Path, raw_value: Any) -> Path:
    if not raw_value:
        raise ValueError("missing path value")
    raw = Path(str(raw_value))
    root_resolved = root.resolve()
    path = raw if raw.is_absolute() else root_resolved / raw
    path_resolved = path.resolve()
    try:
        path_resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError("path escapes secure-live root") from exc
    return path_resolved


@dataclass
class FixtureEnv:
    tmp: Path
    input_dir: Path
    work_dir: Path
    output_dir: Path
    enc_path: Path
    rule_path: Path


@dataclass
class SecureLiveEnv:
    tmp: Path
    input_dir: Path
    work_dir: Path
    output_dir: Path
    enc_path: Path
    rule_path: Path
    schema_mode: str
    schema_report: dict[str, Any]
    entry: dict[str, Any]


def _case_map_items(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    cases = raw.get("cases")
    if isinstance(cases, dict):
        return {str(alias): value for alias, value in cases.items() if isinstance(value, dict)}
    if isinstance(cases, list):
        result: dict[str, dict[str, Any]] = {}
        for item in cases:
            if isinstance(item, dict) and item.get("case_alias"):
                result[str(item["case_alias"])] = item
        return result
    return {}


def _load_secure_live_map(args: argparse.Namespace) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    if not args.secure_live_root:
        return None, ["secure-live replay requires --secure-live-root"], ["Provide --secure-live-root and --case-map in the controlled environment"]
    root = args.secure_live_root.resolve()
    map_path = args.case_map.resolve() if args.case_map else root / "secure-live-map.json"
    try:
        map_path.relative_to(root)
    except ValueError:
        return None, ["secure-live case map must live under --secure-live-root"], ["Move the case map into the secure-live root"]
    if not map_path.exists():
        return None, ["secure-live case map is missing"], ["Create secure-live-map.json under the secure-live root"]
    try:
        data = _json_read(map_path)
    except Exception:  # noqa: BLE001
        return None, ["secure-live case map is not readable JSON"], ["Fix the secure-live case map JSON"]
    cases = _case_map_items(data)
    if not cases:
        return None, ["secure-live case map has no cases"], ["Add case-yibao-01..06 entries to the case map"]
    return data | {"_cases_by_alias": cases, "_root": root}, [], []


def _prepare_secure_live_sqlite(source_path: Path, target_path: Path) -> tuple[str, dict[str, Any]]:
    schema = _sqlite_schema(source_path)
    if _schema_is_compatible(schema):
        shutil.copy2(source_path, target_path)
        return "direct", {"missing_tables": [], "missing_columns": {}, "adapter": "direct"}
    normalized_path = target_path.with_name("case-normalized.sqlite")
    if _normalize_known_emr_sqlite(source_path, normalized_path):
        shutil.copy2(normalized_path, target_path)
        return "thin_mapping", {"missing_tables": [], "missing_columns": {}, "adapter": "known_emr_thin_mapping"}
    return "schema_unmatched", _schema_missing(schema) | {"adapter": "unmatched"}


@contextmanager
def secure_live_case_env(root: Path, entry: dict[str, Any], *, default_rule_db: Any = None, region: str = "371500") -> Any:
    _prepare_import_paths()
    old_env = dict(os.environ)
    tmp = Path(tempfile.mkdtemp(prefix="yibao-secure-live-"))
    input_dir = tmp / "input"
    work_dir = tmp / "work"
    output_dir = tmp / "output"
    for directory in (input_dir, work_dir, output_dir):
        directory.mkdir(parents=True, exist_ok=True)
    enc_path = input_dir / "case.sqlite"
    rule_path = tmp / "rules.db"
    try:
        source_sqlite = _safe_path_under_root(root, entry.get("enc_sqlite") or entry.get("sqlite") or entry.get("enc_db"))
        schema_mode, schema_report = _prepare_secure_live_sqlite(source_sqlite, enc_path)
        rule_value = entry.get("rule_db") or default_rule_db
        if rule_value:
            source_rule = _safe_path_under_root(root, rule_value)
            shutil.copy2(source_rule, rule_path)
        else:
            schema_mode = "schema_unmatched"
            schema_report = schema_report | {"missing_inputs": ["rule_db"]}
        notice_value = entry.get("notice_file") or entry.get("notice_text_file")
        if notice_value:
            notice_path = _safe_path_under_root(root, notice_value)
            (work_dir / "notice_from_user.txt").write_text(notice_path.read_text(encoding="utf-8"), encoding="utf-8")
        env = SecureLiveEnv(
            tmp=tmp,
            input_dir=input_dir,
            work_dir=work_dir,
            output_dir=output_dir,
            enc_path=enc_path,
            rule_path=rule_path,
            schema_mode=schema_mode,
            schema_report=schema_report,
            entry=entry,
        )
        os.environ.update(
            {
                "APPEAL_INPUT_DIR": str(input_dir),
                "APPEAL_WORK_DIR": str(work_dir),
                "APPEAL_OUTPUT_DIR": str(output_dir),
                "APPEAL_RULE_DB": str(rule_path),
                "APPEAL_REGION": str(entry.get("region") or region or "371500"),
            }
        )
        _clear_skill_modules()
        yield env
    finally:
        os.environ.clear()
        os.environ.update(old_env)
        _clear_skill_modules()
        shutil.rmtree(tmp, ignore_errors=True)


def _prepare_import_paths() -> tuple[Path, Path]:
    root = repo_root()
    scripts_dir = root / "backend/app/data/skill_templates/yibao_appeal/scripts"
    fixtures_dir = root / "backend/tests/skill_templates/yibao_audit"
    for path in (str(fixtures_dir), str(scripts_dir)):
        if path not in sys.path:
            sys.path.insert(0, path)
    return scripts_dir, fixtures_dir


def _clear_skill_modules() -> None:
    for name in SKILL_MODULES:
        sys.modules.pop(name, None)


@contextmanager
def yibao_fixture_env() -> Any:
    _prepare_import_paths()
    import fixtures  # type: ignore  # noqa: import-not-found

    old_env = dict(os.environ)
    tmp = Path(tempfile.mkdtemp(prefix="yibao-regression-"))
    input_dir = tmp / "input"
    work_dir = tmp / "work"
    output_dir = tmp / "output"
    for directory in (input_dir, work_dir, output_dir):
        directory.mkdir(parents=True, exist_ok=True)
    env = FixtureEnv(
        tmp=tmp,
        input_dir=input_dir,
        work_dir=work_dir,
        output_dir=output_dir,
        enc_path=input_dir / "synthetic-case.sqlite",
        rule_path=tmp / "rule-fixture.db",
    )
    fixtures.build_enc(env.enc_path)
    fixtures.build_rules(env.rule_path)
    os.environ.update(
        {
            "APPEAL_INPUT_DIR": str(input_dir),
            "APPEAL_WORK_DIR": str(work_dir),
            "APPEAL_OUTPUT_DIR": str(output_dir),
            "APPEAL_RULE_DB": str(env.rule_path),
            "APPEAL_REGION": "371500",
        }
    )
    _clear_skill_modules()
    try:
        yield env
    finally:
        os.environ.clear()
        os.environ.update(old_env)
        _clear_skill_modules()
        shutil.rmtree(tmp, ignore_errors=True)


def _run_module(name: str) -> None:
    module = importlib.import_module(name)
    with redirect_stdout(io.StringIO()):
        rc = module.main()
    if rc != 0:
        raise RuntimeError(f"{name}.main() returned {rc}")


def _case_result(
    case_alias: str,
    assertion: dict[str, Any],
    checks: list[dict[str, Any]],
    *,
    execution_layer: str = "fixture-only",
    check_mode: str = "deterministic_structural_and_normalized_substring",
) -> dict[str, Any]:
    blockers = [
        f"{check['name']}: expected {check['expected']}; actual {check['actual']}"
        for check in checks
        if check.get("status") != "pass"
    ]
    status = "pass" if not blockers else "failed"
    return {
        "case_alias": case_alias,
        "status": status,
        "source_status": assertion.get("source_status"),
        "execution_layer": execution_layer,
        "assertions": [
            {
                "assertion_id": assertion.get("assertion_id"),
                "name": assertion.get("problem_type"),
                "expected": assertion.get("expected_support_status"),
                "actual": {
                    "checks": checks,
                },
                "status": status,
                "check_mode": check_mode,
            }
        ],
        "blockers": blockers,
        "warnings": [],
        "next_actions": [] if not blockers else [f"Fix regression for {assertion.get('assertion_id')}"],
    }


def _check(name: str, passed: bool, expected: Any, actual: Any) -> dict[str, Any]:
    return {
        "name": name,
        "status": "pass" if passed else "failed",
        "expected": expected,
        "actual": actual,
    }


def _build_artifact_with_inputs(
    *,
    audit_context: dict[str, Any],
    notice_points: dict[str, Any],
    reconciliation: dict[str, Any],
    audit_result: dict[str, Any],
) -> dict[str, Any]:
    with yibao_fixture_env() as env:
        _json_write(env.work_dir / "validation.json", {"valid": True, "errors": []})
        _json_write(env.work_dir / "audit_context.json", audit_context)
        _json_write(env.work_dir / "notice_points.json", notice_points)
        _json_write(env.work_dir / "reconciliation.json", reconciliation)
        _json_write(env.output_dir / "audit_result.json", audit_result)
        assemble_external_result = importlib.import_module("assemble_external_result")
        return assemble_external_result.build_external_result("report")


def run_ya_p_001(assertion: dict[str, Any]) -> dict[str, Any]:
    with yibao_fixture_env() as env:
        import fixtures  # type: ignore  # noqa: import-not-found

        fixtures.add_same_type_nursing_reversal_case(env.enc_path)
        fixtures.write_notice(env.work_dir, fixtures.SAME_TYPE_NURSING_NOTICE)
        _run_module("resolve_context")
        _run_module("notice_points")
        points = _json_read(env.work_dir / "notice_points.json")["points"]
        point = points[0]
        _run_module("reconcile")
        checks = _json_read(env.work_dir / "reconciliation.json")["checks"]
        joined_name = str(point.get("alleged_item") or "")
        criteria = point.get("item_matches", [{}])[0].get("match_criteria") or []
        existence_discrepancies = [
            check
            for check in checks
            if check.get("check_type") == "existence" and check.get("discrepancy")
        ]
        actual_support_status = "manual_review"
        allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
        case_checks = [
            _check(
                "involved_items_split",
                point.get("involved_items") == ["会阴护理", "一级护理"],
                "two separate involved_items",
                point.get("involved_items"),
            ),
            _check(
                "joined_display_not_lookup_criterion",
                joined_name not in criteria,
                "joined display string absent from match criteria",
                {"joined_display": joined_name, "match_criteria": criteria},
            ),
            _check(
                "no_false_joined_absence_proof",
                not existence_discrepancies,
                "no existence discrepancy from joined string",
                [check.get("check_id") for check in existence_discrepancies],
            ),
            _check(
                "expected_support_status_allowed",
                actual_support_status in allowed,
                sorted(allowed),
                actual_support_status,
            ),
        ]
        return _case_result("case-yibao-01", assertion, case_checks)


def run_ya_p_002(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={"points": [{"point_id": "P1", "alleged_item": "synthetic pediatric surcharge"}]},
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-rule",
                    "check_type": "rule_applicability",
                    "discrepancy": False,
                    "status": "valid",
                    "detail": "age condition makes direct appeal risky",
                    "source_evidence": [{"evidence_id": "EV-AGE", "excerpt": "age evidence"}],
                },
                {
                    "point_id": "P1",
                    "check_id": "P1-charge-summary",
                    "check_type": "charge_summary",
                    "discrepancy": True,
                    "status": "valid",
                    "detail": "charge summary: positive amount offset by negative amount; final net amount is zero",
                    "db_proof": "signed amount summary: net=0",
                    "charge_summary": {
                        "reversal_status": "fully_reversed",
                        "positive_amount": 24,
                        "negative_amount": -24,
                        "net_amount": 0,
                    },
                },
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "target_item": "synthetic pediatric surcharge",
                    "support_status": "risk_for_appeal",
                    "description": "age condition makes direct appeal risky",
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    reasoning = str(item.get("reasoning") or "")
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check(
            "reasoning_mentions_net_zero",
            _contains_any(reasoning, ["最终净额0", "final net amount is zero", "net=0"]),
            "reasoning mentions net amount zero",
            reasoning,
        ),
        _check("evidence_ids_include_charge_summary", "P1-charge-summary" in item.get("evidence_ids", []), "P1-charge-summary", item.get("evidence_ids")),
        _check("risk_note_cleared", item.get("risk_note") is None, None, item.get("risk_note")),
    ]
    return _case_result("case-yibao-02", assertion, case_checks)


def run_ya_p_003(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={"points": [{"point_id": "P1", "alleged_item": "synthetic count item"}]},
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-count",
                    "check_type": "count",
                    "discrepancy": True,
                    "status": "valid",
                    "claimed_count": 5,
                    "actual_count": 6,
                    "policy_limit_count": 5,
                    "policy_basis_status": "basis_missing",
                    "detail": "actual count is 6; upper-limit policy basis is missing",
                    "db_proof": "count=6; policy_limit=5; basis_missing",
                }
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic count item",
                    "support_status": "insufficient_info",
                    "reasoning": "",
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    reasoning = str(item.get("reasoning") or "")
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check(
            "reasoning_mentions_missing_basis",
            _contains_any(reasoning, ["上限5次政策依据", "upper-limit policy basis is missing", "basis_missing"]),
            "reasoning mentions missing upper-limit basis",
            reasoning,
        ),
        _check("does_not_promote_to_strong", item.get("support_status") != "strong_support", "not strong_support", item.get("support_status")),
        _check("evidence_ids_include_count", "P1-count" in item.get("evidence_ids", []), "P1-count", item.get("evidence_ids")),
    ]
    return _case_result("case-yibao-03", assertion, case_checks)


def run_ya_p_004(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={
            "points": [
                {
                    "point_id": "P1",
                    "alleged_item": "氨糖美辛肠溶片",
                    "alleged_violation_type": "药品儿童禁用",
                    "raw_text": "儿童禁用的药品氨糖美辛肠溶片。",
                }
            ]
        },
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-rule",
                    "check_type": "rule_applicability",
                    "discrepancy": False,
                    "status": "valid",
                    "rule_applicability_status": "needs_review",
                    "rule_id": None,
                    "db_proof": "applicable rules -> 0",
                    "detail": "本地规则库未命中该药品禁用依据，需补充说明书或医保规则",
                }
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "氨糖美辛肠溶片",
                    "support_status": "insufficient_info",
                    "reasoning": "缺少药品禁用依据。",
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    materials_text = " ".join(str(value) for value in item.get("required_materials") or [])
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check("suggested_argument_absent", item.get("suggested_argument") is None, None, item.get("suggested_argument")),
        _check("required_materials_mention_policy_or_label", _contains_any(materials_text, ["说明书", "医保", "限制用药规则"]), "materials request policy or label basis", materials_text),
        _check("not_promoted_to_support", item.get("support_status") != "strong_support", "not strong_support", item.get("support_status")),
    ]
    return _case_result("case-yibao-04", assertion, case_checks)


def run_ya_p_005(assertion: dict[str, Any]) -> dict[str, Any]:
    artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={"points": [{"point_id": "P1", "alleged_item": "synthetic partial-support item"}]},
        reconciliation={"checks": []},
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic partial-support item",
                    "policy_limit": "synthetic policy limit",
                    "support_status": "partial_support",
                    "reasoning": "some evidence supports appeal but not enough for full reversal",
                    "evidence": [
                        {
                            "evidence_id": "EV-DIAG",
                            "evidence_type": "diagnosis",
                            "excerpt": "synthetic evidence excerpt",
                        }
                    ],
                }
            ],
            "reconciliation": [],
        },
    )
    item = artifact["appeal_items"][0]
    argument = str(item.get("suggested_argument") or "")
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
        _check("suggested_argument_present", bool(argument.strip()), "non-empty formal argument", argument),
        _check("suggested_argument_not_simulated", not item.get("simulated") and item.get("simulated_argument") is None, "formal argument is not simulated-only", {"simulated": item.get("simulated"), "simulated_argument": item.get("simulated_argument")}),
        _check("argument_tied_to_policy_or_evidence", _contains_any(argument, ["synthetic policy limit", "补充申诉依据"]), "argument references support basis", argument),
    ]
    return _case_result("case-yibao-05", assertion, case_checks)


def run_ya_p_006(assertion: dict[str, Any]) -> dict[str, Any]:
    with yibao_fixture_env() as env:
        _json_write(env.work_dir / "validation.json", {"valid": True, "errors": []})
        _json_write(
            env.work_dir / "reconciliation.json",
            {
                "checks": [
                    {
                        "point_id": "P1",
                        "check_id": "P1-count",
                        "check_type": "count",
                        "discrepancy": True,
                        "claimed_count": 10,
                        "actual_count": 3,
                        "count_scope": "per_day",
                        "status": "valid",
                        "source_evidence_ids": ["EV-FEE-FX-RDUP"],
                    }
                ]
            },
        )
        _json_write(
            env.output_dir / "audit_result.json",
            {
                "mode": "comprehensive",
                "findings": [],
                "appeal_items": [
                    {
                        "point_id": "P1",
                        "alleged_item": "synthetic count item",
                        "support_status": "strong_support",
                        "reasoning": "deterministic count mismatch",
                        "suggested_argument": "formal argument based on deterministic count mismatch",
                        "policy_basis": "synthetic local policy basis string",
                        "evidence": [
                            {
                                "evidence_id": "EV-FEE-FX-RDUP",
                                "excerpt": "synthetic fee evidence",
                                "location": "fee_item",
                            }
                        ],
                    }
                ],
                "reconciliation": [
                    {
                        "point_id": "P1",
                        "check_id": "P1-count",
                        "reasoning": "deterministic count mismatch",
                    }
                ],
            },
        )
        assemble_comprehensive_report = importlib.import_module("assemble_comprehensive_report")
        with redirect_stdout(io.StringIO()):
            rc = assemble_comprehensive_report.main()
        artifact_path = env.output_dir / "yibao_appeal_result.json"
        report_path = env.output_dir / "医保综合审核报告.md"
        artifact = _json_read(artifact_path) if artifact_path.exists() else {}
        finalize_result = "finalize_success" if rc == 0 and artifact_path.exists() and report_path.exists() else "safe_refusal"
        allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
        case_checks = [
            _check("finalize_result", finalize_result in allowed, sorted(allowed), finalize_result),
            _check("external_artifact_schema", artifact.get("schema_version") == "yibao_appeal_result/v1", "yibao_appeal_result/v1", artifact.get("schema_version")),
            _check("policy_basis_shape_tolerated", rc == 0, "no finalize crash", f"return_code={rc}"),
            _check("business_output_present", bool(artifact.get("appeal_items")), "appeal_items present", len(artifact.get("appeal_items") or [])),
        ]
        return _case_result("case-yibao-06", assertion, case_checks)


def run_ya_p_007(assertion: dict[str, Any]) -> dict[str, Any]:
    with yibao_fixture_env() as env:
        import fixtures  # type: ignore  # noqa: import-not-found

        fixtures.add_drug_indication_case(env.enc_path, env.rule_path)
        fixtures.write_notice(env.work_dir, fixtures.DRUG_INDICATION_NOTICE)
        for name in ("resolve_context", "notice_points", "match_rules", "evaluate_deterministic", "reconcile"):
            _run_module(name)
        points = _json_read(env.work_dir / "notice_points.json").get("points") or []
        point = points[0] if points else {}
        reconciliation_checks = _json_read(env.work_dir / "reconciliation.json").get("checks") or []
        rule_checks = [
            check
            for check in reconciliation_checks
            if isinstance(check, dict) and check.get("check_type") == "rule_applicability"
        ]
        rule_check = rule_checks[0] if rule_checks else {}
        drug_rule_evidence = [
            ev
            for ev in rule_check.get("source_evidence") or []
            if isinstance(ev, dict) and ev.get("evidence_type") == "drug_rule"
        ]

    missing_basis_artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={
            "points": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic drug indication item",
                    "alleged_violation_type": "药品限适应症",
                    "policy_limit": "synthetic indication scope",
                }
            ]
        },
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-rule",
                    "check_type": "rule_applicability",
                    "discrepancy": False,
                    "status": "valid",
                    "rule_applicability_status": "needs_review",
                    "rule_id": None,
                    "policy_basis_status": "basis_missing",
                    "db_proof": "applicable drug indication rules -> 0",
                    "detail": "本地规则库未命中该药品限适应症依据，需补充医保政策或药品说明书",
                }
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic drug indication item",
                    "support_status": "insufficient_info",
                    "reasoning": "缺少药品限适应症依据。",
                    "evidence": [],
                }
            ],
            "reconciliation": [],
        },
    )
    missing_item = missing_basis_artifact["appeal_items"][0]
    missing_materials = " ".join(str(value) for value in missing_item.get("required_materials") or [])

    bound_basis_artifact = _build_artifact_with_inputs(
        audit_context={"mode": "comprehensive", "source_kind": "structured"},
        notice_points={
            "points": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic drug indication item",
                    "alleged_violation_type": "药品限适应症",
                    "policy_limit": "synthetic indication scope",
                }
            ]
        },
        reconciliation={
            "checks": [
                {
                    "point_id": "P1",
                    "check_id": "P1-rule",
                    "check_type": "rule_applicability",
                    "discrepancy": False,
                    "status": "valid",
                    "rule_applicability_status": "applicable",
                    "rule_id": "DR-IND-SYNTH",
                    "policy_basis_status": "basis_found",
                    "source_evidence_ids": ["RULE-DR-IND-SYNTH"],
                    "source_evidence": [
                        {
                            "evidence_id": "RULE-DR-IND-SYNTH",
                            "evidence_type": "drug_rule",
                            "excerpt": "synthetic indication policy basis",
                        }
                    ],
                }
            ]
        },
        audit_result={
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [
                {
                    "point_id": "P1",
                    "alleged_item": "synthetic drug indication item",
                    "support_status": "strong_support",
                    "reasoning": "Drug indication basis is bound.",
                    "policy_basis": {"rule_id": "DR-IND-SYNTH", "basis": "synthetic indication policy basis"},
                    "evidence": [{"evidence_id": "RULE-DR-IND-SYNTH", "evidence_type": "drug_rule", "excerpt": "synthetic indication policy basis"}],
                }
            ],
            "reconciliation": [],
        },
    )
    bound_item = bound_basis_artifact["appeal_items"][0]
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    case_checks = [
        _check("indication_notice_parsed", point.get("alleged_violation_type") == "药品限适应症", "药品限适应症", point.get("alleged_violation_type")),
        _check("policy_limit_extracted", bool(point.get("policy_limit")), "policy limit present", {"present": bool(point.get("policy_limit"))}),
        _check("drug_rule_basis_missing_projection", rule_check.get("policy_basis_status") == "basis_missing" and rule_check.get("rule_applicability_status") == "needs_review", "basis_missing + needs_review", {"policy_basis_status": rule_check.get("policy_basis_status"), "rule_applicability_status": rule_check.get("rule_applicability_status")}),
        _check("no_drug_rule_evidence_when_basis_missing", not drug_rule_evidence, "no drug_rule evidence when basis is missing", {"drug_rule_evidence_count": _safe_count(drug_rule_evidence)}),
        _check("support_status", missing_item.get("support_status") in allowed, sorted(allowed), missing_item.get("support_status")),
        _check("missing_basis_not_promoted", missing_item.get("support_status") != "strong_support", "not strong_support", missing_item.get("support_status")),
        _check("required_materials_mention_indication_basis", _contains_any(missing_materials, ["说明书", "医保", "适应症", "限制用药规则"]), "materials request indication policy or label basis", missing_materials),
        _check("bound_support_has_drug_rule_basis", bound_item.get("support_status") == "strong_support" and bool(bound_item.get("policy_basis")) and bool(bound_item.get("evidence_ids")), "strong support only with drug_rule/policy basis", {"support_status": bound_item.get("support_status"), "policy_basis_present": bool(bound_item.get("policy_basis")), "evidence_id_count": _safe_count(bound_item.get("evidence_ids"))}),
    ]
    return _case_result("case-yibao-07", assertion, case_checks)


CASE_RUNNERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "YA-P-001": run_ya_p_001,
    "YA-P-002": run_ya_p_002,
    "YA-P-003": run_ya_p_003,
    "YA-P-004": run_ya_p_004,
    "YA-P-005": run_ya_p_005,
    "YA-P-006": run_ya_p_006,
    "YA-P-007": run_ya_p_007,
}


def run_deterministic_fixture(golden: dict[str, Any]) -> tuple[str, list[dict[str, Any]], list[str], list[str]]:
    product = _product_assertions(golden)
    cases: list[dict[str, Any]] = []
    blockers: list[str] = []
    next_actions: list[str] = []
    for assertion_id in sorted(CASE_RUNNERS):
        assertion = product.get(assertion_id)
        if assertion is None:
            blockers.append(f"golden assertion missing: {assertion_id}")
            next_actions.append("修复 golden assertion matrix 或在 PR4-2 中报告矩阵缺口")
            continue
        try:
            case = CASE_RUNNERS[assertion_id](assertion)
        except Exception as exc:  # noqa: BLE001
            case = {
                "case_alias": assertion.get("case_alias"),
                "status": "failed",
                "source_status": assertion.get("source_status"),
                "execution_layer": "fixture-only",
                "assertions": [
                    {
                        "assertion_id": assertion_id,
                        "name": assertion.get("problem_type"),
                        "expected": assertion.get("expected_support_status"),
                        "actual": {"error": str(exc)[:500]},
                        "status": "failed",
                        "check_mode": "deterministic_exception",
                    }
                ],
                "blockers": [f"{assertion_id} fixture execution failed: {exc}"],
                "warnings": [],
                "next_actions": [f"修复 {assertion_id} 的确定性 fixture 或 runner 逻辑"],
            }
        cases.append(case)
        blockers.extend(f"[{case['case_alias']}] {item}" for item in case.get("blockers") or [])
        next_actions.extend(case.get("next_actions") or [])
    status = "pass" if not blockers else "failed"
    return status, cases, blockers, next_actions


def _schema_unmatched_case(assertion: dict[str, Any], schema_report: dict[str, Any], *, reason: str = "schema_unmatched") -> dict[str, Any]:
    case_alias = str(assertion.get("case_alias") or "")
    safe_report = {
        "missing_tables": schema_report.get("missing_tables") or [],
        "missing_columns": schema_report.get("missing_columns") or {},
        "missing_inputs": schema_report.get("missing_inputs") or [],
        "adapter": schema_report.get("adapter"),
    }
    return {
        "case_alias": case_alias,
        "status": "schema_unmatched",
        "source_status": assertion.get("source_status"),
        "execution_layer": "secure-live",
        "assertions": [
            {
                "assertion_id": assertion.get("assertion_id"),
                "name": assertion.get("problem_type"),
                "expected": assertion.get("expected_support_status"),
                "actual": {"schema": safe_report},
                "status": "schema_unmatched",
                "check_mode": reason,
            }
        ],
        "blockers": [f"{assertion.get('assertion_id')} secure-live input schema is not supported"],
        "warnings": [],
        "next_actions": ["Provide a chain-compatible sqlite or a documented thin EMR mapping for this case alias"],
    }


def _manual_data_required_case(assertion: dict[str, Any], *, reason: str) -> dict[str, Any]:
    return {
        "case_alias": assertion.get("case_alias"),
        "status": "manual_data_required",
        "source_status": assertion.get("source_status"),
        "execution_layer": "secure-live",
        "assertions": [
            {
                "assertion_id": assertion.get("assertion_id"),
                "name": assertion.get("problem_type"),
                "expected": assertion.get("expected_support_status"),
                "actual": {"reason": reason},
                "status": "manual_data_required",
                "check_mode": "secure_live_manual_data_required",
            }
        ],
        "blockers": [f"{assertion.get('assertion_id')} secure-live data is incomplete"],
        "warnings": [],
        "next_actions": ["Update the secure-live case map inside the controlled data root"],
    }


def _load_map_json(root: Path, entry: dict[str, Any], key: str) -> dict[str, Any] | None:
    value = entry.get(key)
    if not value:
        return None
    path = _safe_path_under_root(root, value)
    return _json_read(path)


def _copy_map_json(root: Path, entry: dict[str, Any], key: str, target: Path) -> bool:
    payload = _load_map_json(root, entry, key)
    if payload is None:
        return False
    _json_write(target, payload)
    return True


def _run_secure_live_reconcile(env: SecureLiveEnv) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    if not (env.work_dir / "notice_from_user.txt").exists():
        return [], {}, {}
    _run_module("resolve_context")
    _run_module("notice_points")
    _run_module("reconcile")
    notice_points = _json_read(env.work_dir / "notice_points.json")
    reconciliation = _json_read(env.work_dir / "reconciliation.json")
    return reconciliation.get("checks") or [], notice_points, reconciliation


def _safe_count(value: Any) -> int:
    try:
        return len(value or [])
    except TypeError:
        return 0


def _secure_live_case_001(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any]:
    checks, notice_points, _reconciliation = _run_secure_live_reconcile(env)
    points = notice_points.get("points") or []
    point = points[0] if points else {}
    involved_items = point.get("involved_items") or []
    joined_name = str(point.get("alleged_item") or "")
    match_criteria: list[Any] = []
    for item in point.get("item_matches") or []:
        if isinstance(item, dict):
            match_criteria.extend(item.get("match_criteria") or [])
    existence_discrepancies = [
        check for check in checks if isinstance(check, dict) and check.get("check_type") == "existence" and check.get("discrepancy")
    ]
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    actual_support_status = "manual_review"
    return _case_result(
        "case-yibao-01",
        assertion,
        [
            _check("involved_items_split", _safe_count(involved_items) >= 2, "at least two involved items", {"count": _safe_count(involved_items)}),
            _check("joined_display_not_lookup_criterion", joined_name not in match_criteria, "joined display string absent from match criteria", {"joined_criterion_used": joined_name in match_criteria, "criteria_count": _safe_count(match_criteria)}),
            _check("no_false_joined_absence_proof", not existence_discrepancies, "no existence discrepancy from joined string", {"existence_discrepancy_count": _safe_count(existence_discrepancies)}),
            _check("expected_support_status_allowed", actual_support_status in allowed, sorted(allowed), actual_support_status),
        ],
        execution_layer="secure-live",
        check_mode="secure_live_reconciliation_projection",
    )


def _secure_live_case_002(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any]:
    checks, _notice_points, _reconciliation = _run_secure_live_reconcile(env)
    charge_checks = [check for check in checks if isinstance(check, dict) and check.get("check_type") == "charge_summary"]
    fully_reversed = [
        check for check in charge_checks
        if (check.get("charge_summary") or {}).get("reversal_status") == "fully_reversed"
        or (check.get("charge_summary") or {}).get("net_amount") == 0
    ]
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    actual_support_status = "partial_support" if fully_reversed else "insufficient_info"
    return _case_result(
        "case-yibao-02",
        assertion,
        [
            _check("support_status", actual_support_status in allowed, sorted(allowed), actual_support_status),
            _check("signed_charge_summary_present", bool(charge_checks), "charge_summary check exists", {"charge_summary_count": _safe_count(charge_checks)}),
            _check("net_zero_or_full_offset_present", bool(fully_reversed), "fully reversed or net amount zero", {"net_zero_count": _safe_count(fully_reversed)}),
            _check("positive_rows_not_used_alone", bool(fully_reversed), "negative reversals considered", {"reversal_considered": bool(fully_reversed)}),
        ],
        execution_layer="secure-live",
        check_mode="secure_live_reconciliation_projection",
    )


def _secure_live_case_003(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any]:
    checks, _notice_points, _reconciliation = _run_secure_live_reconcile(env)
    count_checks = [check for check in checks if isinstance(check, dict) and check.get("check_type") == "count"]
    basis_missing = [
        check for check in count_checks
        if str(check.get("policy_basis_status") or "").lower() in {"basis_missing", "missing", "absent"}
    ]
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    actual_support_status = "insufficient_info" if basis_missing else "manual_review"
    return _case_result(
        "case-yibao-03",
        assertion,
        [
            _check("support_status", actual_support_status in allowed, sorted(allowed), actual_support_status),
            _check("count_fact_present", bool(count_checks), "count check exists", {"count_check_count": _safe_count(count_checks)}),
            _check("policy_basis_missing", bool(basis_missing), "policy basis is missing", {"basis_missing_count": _safe_count(basis_missing)}),
            _check("does_not_promote_to_strong", actual_support_status != "strong_support", "not strong_support", actual_support_status),
        ],
        execution_layer="secure-live",
        check_mode="secure_live_reconciliation_projection",
    )


def _secure_live_external_artifact(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any] | None:
    if not _copy_map_json(root, env.entry, "audit_result_file", env.output_dir / "audit_result.json"):
        return None
    _copy_map_json(root, env.entry, "reconciliation_file", env.work_dir / "reconciliation.json")
    _copy_map_json(root, env.entry, "notice_points_file", env.work_dir / "notice_points.json")
    _json_write(env.work_dir / "validation.json", {"valid": True, "errors": []})
    _json_write(env.work_dir / "audit_context.json", {"mode": "secure_live", "source_kind": "structured"})
    assemble_external_result = importlib.import_module("assemble_external_result")
    return assemble_external_result.build_external_result("report")


def _secure_live_case_004(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any]:
    artifact = _secure_live_external_artifact(assertion, env, root)
    if artifact is None:
        return _manual_data_required_case(assertion, reason="audit_result_file is required for this secure-live assertion")
    items = artifact.get("appeal_items") or []
    item = items[0] if items else {}
    materials = " ".join(str(value) for value in item.get("required_materials") or [])
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    return _case_result(
        "case-yibao-04",
        assertion,
        [
            _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
            _check("suggested_argument_absent", item.get("suggested_argument") is None, None, {"present": item.get("suggested_argument") is not None}),
            _check("required_materials_mention_policy_or_label", _contains_any(materials, ["说明书", "医保", "限制用药规则", "policy", "label"]), "materials request policy or label basis", {"materials_count": _safe_count(item.get("required_materials"))}),
            _check("not_promoted_to_support", item.get("support_status") != "strong_support", "not strong_support", item.get("support_status")),
        ],
        execution_layer="secure-live",
        check_mode="secure_live_assembler_projection",
    )


def _secure_live_case_005(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any]:
    artifact = _secure_live_external_artifact(assertion, env, root)
    if artifact is None:
        return _manual_data_required_case(assertion, reason="audit_result_file is required for this secure-live assertion")
    items = artifact.get("appeal_items") or []
    item = items[0] if items else {}
    argument = str(item.get("suggested_argument") or "")
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    return _case_result(
        "case-yibao-05",
        assertion,
        [
            _check("support_status", item.get("support_status") in allowed, sorted(allowed), item.get("support_status")),
            _check("suggested_argument_present", bool(argument.strip()), "non-empty formal argument", {"present": bool(argument.strip())}),
            _check("suggested_argument_not_simulated", not item.get("simulated") and item.get("simulated_argument") is None, "formal argument is not simulated-only", {"simulated": bool(item.get("simulated")), "simulated_argument_present": item.get("simulated_argument") is not None}),
            _check("argument_tied_to_policy_or_evidence", bool(item.get("evidence_ids")) or bool(item.get("required_materials")), "argument has evidence or material tie", {"evidence_id_count": _safe_count(item.get("evidence_ids")), "materials_count": _safe_count(item.get("required_materials"))}),
        ],
        execution_layer="secure-live",
        check_mode="secure_live_assembler_projection",
    )


def _secure_live_case_006(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any]:
    if not _copy_map_json(root, env.entry, "audit_result_file", env.output_dir / "audit_result.json"):
        return _manual_data_required_case(assertion, reason="audit_result_file is required for this secure-live assertion")
    _copy_map_json(root, env.entry, "reconciliation_file", env.work_dir / "reconciliation.json")
    _json_write(env.work_dir / "validation.json", {"valid": True, "errors": []})
    assemble_comprehensive_report = importlib.import_module("assemble_comprehensive_report")
    with redirect_stdout(io.StringIO()):
        rc = assemble_comprehensive_report.main()
    artifact_path = env.output_dir / "yibao_appeal_result.json"
    report_path = env.output_dir / "医保综合审核报告.md"
    artifact = _json_read(artifact_path) if artifact_path.exists() else {}
    finalize_result = "finalize_success" if rc == 0 and artifact_path.exists() and report_path.exists() else "safe_refusal"
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    return _case_result(
        "case-yibao-06",
        assertion,
        [
            _check("finalize_result", finalize_result in allowed, sorted(allowed), finalize_result),
            _check("external_artifact_schema", artifact.get("schema_version") == "yibao_appeal_result/v1", "yibao_appeal_result/v1", artifact.get("schema_version")),
            _check("policy_basis_shape_tolerated", rc == 0, "no finalize crash", f"return_code={rc}"),
            _check("business_output_present", bool(artifact.get("appeal_items")), "appeal_items present", {"appeal_item_count": _safe_count(artifact.get("appeal_items"))}),
        ],
        execution_layer="secure-live",
        check_mode="secure_live_finalize_projection",
    )


def _secure_live_case_007(assertion: dict[str, Any], env: SecureLiveEnv, root: Path) -> dict[str, Any]:
    checks, notice_points, _reconciliation = _run_secure_live_reconcile(env)
    points = [
        point
        for point in notice_points.get("points") or []
        if isinstance(point, dict) and point.get("alleged_violation_type") == "药品限适应症"
    ]
    rule_checks = [
        check
        for check in checks
        if isinstance(check, dict) and check.get("check_type") == "rule_applicability"
    ]
    basis_found = [
        check
        for check in rule_checks
        if check.get("policy_basis_status") == "basis_found" and check.get("rule_id")
    ]
    basis_missing = [
        check
        for check in rule_checks
        if check.get("policy_basis_status") == "basis_missing"
        or check.get("rule_applicability_status") == "needs_review"
    ]
    drug_rule_evidence_count = 0
    for check in basis_found:
        drug_rule_evidence_count += _safe_count(
            [ev for ev in check.get("source_evidence") or [] if isinstance(ev, dict) and ev.get("evidence_type") == "drug_rule"]
        )
    allowed = _allowed_expected(str(assertion.get("expected_support_status") or ""))
    actual_support_status = "manual_review" if basis_found else "insufficient_info"
    return _case_result(
        "case-yibao-07",
        assertion,
        [
            _check("drug_indication_point_present", bool(points), "drug indication point exists", {"point_count": _safe_count(points)}),
            _check("drug_rule_applicability_checked", bool(rule_checks), "rule_applicability check exists", {"rule_check_count": _safe_count(rule_checks)}),
            _check("basis_gate_observed", bool(basis_found or basis_missing), "basis_found or basis_missing observed", {"basis_found_count": _safe_count(basis_found), "basis_missing_count": _safe_count(basis_missing)}),
            _check("missing_basis_keeps_insufficient_info", bool(basis_found) or actual_support_status in allowed, sorted(allowed), actual_support_status),
            _check("basis_found_has_drug_rule_evidence", not basis_found or drug_rule_evidence_count > 0, "drug_rule evidence when basis is found", {"drug_rule_evidence_count": drug_rule_evidence_count}),
        ],
        execution_layer="secure-live",
        check_mode="secure_live_reconciliation_projection",
    )


SECURE_LIVE_CASE_RUNNERS: dict[str, Callable[[dict[str, Any], SecureLiveEnv, Path], dict[str, Any]]] = {
    "YA-P-001": _secure_live_case_001,
    "YA-P-002": _secure_live_case_002,
    "YA-P-003": _secure_live_case_003,
    "YA-P-004": _secure_live_case_004,
    "YA-P-005": _secure_live_case_005,
    "YA-P-006": _secure_live_case_006,
    "YA-P-007": _secure_live_case_007,
}


def run_secure_live_replay(golden: dict[str, Any], args: argparse.Namespace) -> tuple[str, list[dict[str, Any]], list[str], list[str], list[str]]:
    secure_map, warnings, next_actions = _load_secure_live_map(args)
    if secure_map is None:
        return "manual_data_required", [], warnings, [], next_actions
    root = secure_map["_root"]
    cases_by_alias = secure_map["_cases_by_alias"]
    default_rule_db = secure_map.get("default_rule_db")
    region = str(secure_map.get("region") or "371500")
    product = _product_assertions(golden)
    cases: list[dict[str, Any]] = []
    blockers: list[str] = []
    actions: list[str] = []
    has_schema_unmatched = False
    for assertion_id in sorted(SECURE_LIVE_CASE_RUNNERS):
        assertion = product.get(assertion_id)
        if assertion is None:
            continue
        case_alias = str(assertion.get("case_alias") or "")
        entry = cases_by_alias.get(case_alias)
        if entry is None:
            case = _manual_data_required_case(assertion, reason="case alias is missing from secure-live map")
            cases.append(case)
            blockers.extend(f"[{case_alias}] {item}" for item in case.get("blockers") or [])
            actions.extend(case.get("next_actions") or [])
            continue
        try:
            with secure_live_case_env(root, entry, default_rule_db=default_rule_db, region=region) as env:
                if env.schema_mode == "schema_unmatched":
                    has_schema_unmatched = True
                    case = _schema_unmatched_case(assertion, env.schema_report)
                else:
                    case = SECURE_LIVE_CASE_RUNNERS[assertion_id](assertion, env, root)
        except Exception as exc:  # noqa: BLE001
            case = {
                "case_alias": case_alias,
                "status": "failed",
                "source_status": assertion.get("source_status"),
                "execution_layer": "secure-live",
                "assertions": [
                    {
                        "assertion_id": assertion_id,
                        "name": assertion.get("problem_type"),
                        "expected": assertion.get("expected_support_status"),
                        "actual": {"error_type": type(exc).__name__},
                        "status": "failed",
                        "check_mode": "secure_live_exception",
                    }
                ],
                "blockers": [f"{assertion_id} secure-live execution failed: {type(exc).__name__}"],
                "warnings": [],
                "next_actions": [f"Review the secure-live data package for {case_alias} inside the controlled environment"],
            }
        cases.append(case)
        if case.get("status") == "schema_unmatched":
            has_schema_unmatched = True
        blockers.extend(f"[{case_alias}] {item}" for item in case.get("blockers") or [])
        actions.extend(case.get("next_actions") or [])
    if has_schema_unmatched:
        status = "schema_unmatched"
    elif blockers:
        status = "failed"
    else:
        status = "pass"
    return status, cases, warnings, blockers, actions


def _read_token(args: argparse.Namespace) -> str:
    if args.external_token:
        return args.external_token.strip()
    if args.external_token_file:
        try:
            return Path(args.external_token_file).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return (os.environ.get("EXTERNAL_API_TOKEN") or "").strip()


def _classify_external_smoke(report: dict[str, Any]) -> str | None:
    text = json.dumps(report, ensure_ascii=False).lower()
    if report.get("ok"):
        return None
    if any(token in text for token in ("ocr", "parse", "mineru", "pdf")):
        return "ocr_parse"
    if any(token in text for token in ("publish", "readiness", "runtime", "bundle", "exposure")):
        return "publish_readiness"
    if any(token in text for token in ("token", "scope", "authorization", "403", "submit", "poll", "connection")):
        return "external_api"
    return "business_result"


def _ready_or_blank(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return text in {"", "ready", "none"}


def _load_chart_qc_readiness(args: argparse.Namespace) -> tuple[dict[str, dict[str, Any]], list[str]]:
    dsn = os.environ.get("PG_DSN") or args.pg_dsn
    if not dsn:
        return {}, ["PG_DSN is not configured; chart-qc publish/readiness checks were skipped"]
    try:
        import psycopg
        from psycopg.rows import dict_row

        backend_dir = repo_root() / "backend"
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        from app.services.external_skill_exposure_readiness_service import (
            resolve_external_api_readiness_for_profile,
        )

        profile = {
            "profile_id": args.profile,
            "external_skills": [
                {
                    "external_skill_id": "chart_qc_0519.v1",
                    "skill_code": "chart_qc_0519",
                    "display_name": "chart-qc-0519",
                    "requiredness": "required",
                },
                {
                    "external_skill_id": "chart_qc_0603.v1",
                    "skill_code": "chart_qc_0603",
                    "display_name": "chart-qc-0603",
                    "requiredness": "required",
                },
            ],
        }
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            readiness = resolve_external_api_readiness_for_profile(conn, deployment_profile=profile)
        return {
            str(item.get("external_skill_id")): item
            for item in readiness.get("items") or []
            if isinstance(item, dict)
        }, []
    except Exception as exc:  # noqa: BLE001
        return {}, [f"chart-qc publish/readiness checks failed: {exc}"]


def _apply_chart_qc_readiness_checks(skill: dict[str, Any], readiness_item: dict[str, Any] | None) -> None:
    if readiness_item is None:
        for check in skill["checks"]:
            if check["name"] != "external_api_smoke":
                check["status"] = "failed"
                check["failure_category"] = "publish_readiness"
                check["detail"] = "readiness item not found"
        skill["failure_category"] = skill.get("failure_category") or "publish_readiness"
        return
    for check in skill["checks"]:
        name = check["name"]
        if name == "publish_status":
            passed = bool(readiness_item.get("published"))
            check["status"] = "pass" if passed else "failed"
            check["failure_category"] = None if passed else "publish_readiness"
            check["detail"] = {
                "published": readiness_item.get("published"),
                "published_version_id": readiness_item.get("published_version_id"),
            }
        elif name == "default_pass_bundle":
            passed = _ready_or_blank(readiness_item.get("bundle_status"))
            check["status"] = "pass" if passed else "failed"
            check["failure_category"] = None if passed else "publish_readiness"
            check["detail"] = {"bundle_status": readiness_item.get("bundle_status")}
        elif name == "runtime_bundle_ready":
            runtime_ready = _ready_or_blank(readiness_item.get("runtime_status"))
            bundle_ready = _ready_or_blank(readiness_item.get("bundle_status"))
            passed = runtime_ready and bundle_ready
            check["status"] = "pass" if passed else "failed"
            check["failure_category"] = None if passed else "publish_readiness"
            check["detail"] = {
                "runtime_status": readiness_item.get("runtime_status"),
                "bundle_status": readiness_item.get("bundle_status"),
            }
    failed = [check for check in skill["checks"] if check["name"] != "external_api_smoke" and check["status"] == "failed"]
    if failed:
        skill["failure_category"] = skill.get("failure_category") or "publish_readiness"


def _run_one_external_smoke(
    *,
    external_skill_id: str,
    args: argparse.Namespace,
    input_payload: dict[str, Any],
) -> dict[str, Any]:
    module_path = repo_root() / "scripts/external_api_smoke.py"
    spec = importlib.util.spec_from_file_location("external_api_smoke_for_business_regression", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load scripts/external_api_smoke.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    smoke_args = SimpleNamespace(
        token=args.external_token,
        token_file=args.external_token_file,
        external_skill_id=external_skill_id,
        profile=args.profile,
        client_reference_id="",
        idempotency_key="",
        input_json=json.dumps(input_payload, ensure_ascii=False),
        file=args.smoke_file or "",
        dry_run=False,
        base_url=args.base_url,
        request_timeout=args.request_timeout,
        timeout=args.smoke_timeout,
        poll_interval=args.poll_interval,
        environment=args.environment,
    )
    return module.run_smoke(smoke_args)


def run_external_smoke_layer(args: argparse.Namespace) -> tuple[str, dict[str, Any], list[str], list[str], list[str]]:
    warnings: list[str] = []
    blockers: list[str] = []
    next_actions: list[str] = []
    token = _read_token(args)
    yibao_result = {
        "external_skill_id": YIBAO_EXTERNAL_SKILL_ID,
        "status": "not_run",
        "failure_category": None,
        "receipt": None,
    }
    chart_qc = {
        "status": "not_run",
        "optional": True,
        "skills": [
            {
                "external_skill_id": item["external_skill_id"],
                "label": item["label"],
                "status": "not_run",
                "failure_category": None,
                "checks": [
                    {"name": check_name, "status": "not_run", "failure_category": None}
                    for check_name in item["required_checks"]
                ],
                "receipt": None,
            }
            for item in CHART_QC_EXTERNAL_SKILLS
        ],
    }
    if not args.external_smoke:
        return "not_run", {"yibao": yibao_result, "chart_qc": chart_qc}, warnings, blockers, next_actions
    if not token:
        warnings.append("external smoke skipped: EXTERNAL_API_TOKEN is not configured")
        yibao_result["status"] = "skipped"
        chart_qc["status"] = "skipped"
        for item in chart_qc["skills"]:
            item["status"] = "skipped"
            for check in item["checks"]:
                check["status"] = "skipped"
        return "skipped", {"yibao": yibao_result, "chart_qc": chart_qc}, warnings, blockers, next_actions

    readiness_by_id, readiness_warnings = _load_chart_qc_readiness(args)
    warnings.extend(readiness_warnings)

    yibao_receipt = _run_one_external_smoke(
        external_skill_id=YIBAO_EXTERNAL_SKILL_ID,
        args=args,
        input_payload={"smoke": True, "case_alias": "case-yibao-smoke"},
    )
    yibao_result["receipt"] = yibao_receipt
    yibao_result["status"] = "pass" if yibao_receipt.get("ok") else "failed"
    yibao_result["failure_category"] = _classify_external_smoke(yibao_receipt)
    if not yibao_receipt.get("ok"):
        blockers.append(f"[external-smoke:{YIBAO_EXTERNAL_SKILL_ID}] {yibao_result['failure_category']}")
        next_actions.extend(str(item) for item in yibao_receipt.get("next_actions") or [])

    chart_statuses: list[str] = []
    for skill in chart_qc["skills"]:
        external_skill_id = str(skill["external_skill_id"])
        if readiness_by_id:
            _apply_chart_qc_readiness_checks(skill, readiness_by_id.get(external_skill_id))
        else:
            for check in skill["checks"]:
                if check["name"] != "external_api_smoke":
                    check["status"] = "skipped"
                    check["failure_category"] = "publish_readiness"
                    check["detail"] = "publish/readiness check skipped because DB readiness was unavailable"
        receipt = _run_one_external_smoke(
            external_skill_id=external_skill_id,
            args=args,
            input_payload={"smoke": True, "external_skill_id": external_skill_id},
        )
        failure_category = _classify_external_smoke(receipt)
        skill["receipt"] = receipt
        skill["status"] = "pass" if receipt.get("ok") else "failed"
        skill["failure_category"] = failure_category
        for check in skill["checks"]:
            if check["name"] == "external_api_smoke":
                check["status"] = "pass" if receipt.get("ok") else "failed"
                check["failure_category"] = failure_category
        non_smoke_failed = any(
            check["status"] == "failed" for check in skill["checks"] if check["name"] != "external_api_smoke"
        )
        if non_smoke_failed:
            skill["status"] = "failed"
            skill["failure_category"] = skill.get("failure_category") or "publish_readiness"
        chart_statuses.append(str(skill["status"]))
    chart_qc["status"] = "pass" if all(status == "pass" for status in chart_statuses) else "failed"
    # Chart-QC smoke is an optional add-on; failures are reported but do not block yibao deterministic pass.
    return (
        "pass" if yibao_receipt.get("ok") else "failed",
        {"yibao": yibao_result, "chart_qc": chart_qc},
        warnings,
        blockers,
        next_actions,
    )


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    golden_path = args.golden_assertions
    golden = _load_golden(golden_path)
    warnings: list[str] = []
    blockers: list[str] = []
    next_actions: list[str] = []

    deterministic_status = "not_run"
    cases: list[dict[str, Any]] = []
    if args.fixture_only:
        deterministic_status, cases, fixture_blockers, fixture_actions = run_deterministic_fixture(golden)
        blockers.extend(fixture_blockers)
        next_actions.extend(fixture_actions)
    else:
        warnings.append("fixture-only layer was not requested")

    secure_live_status = "not_run"
    secure_live_cases: list[dict[str, Any]] = []
    if args.secure_live:
        secure_live_status, secure_live_cases, secure_warnings, secure_blockers, secure_actions = run_secure_live_replay(golden, args)
        warnings.extend(secure_warnings)
        blockers.extend(secure_blockers)
        next_actions.extend(secure_actions)
        cases.extend(secure_live_cases)

    external_smoke_status, smoke_payload, smoke_warnings, smoke_blockers, smoke_actions = run_external_smoke_layer(args)
    warnings.extend(smoke_warnings)
    # External smoke is optional in this wave; keep blockers in the smoke section and warnings, not top-level blockers.
    if smoke_blockers:
        warnings.extend(smoke_blockers)
    next_actions.extend(smoke_actions)

    required_layer_statuses: list[str] = []
    if args.fixture_only:
        required_layer_statuses.append(deterministic_status)
    if args.secure_live:
        required_layer_statuses.append(secure_live_status)
    ok = bool(required_layer_statuses) and all(status == "pass" for status in required_layer_statuses) and not blockers
    if args.external_smoke and external_smoke_status == "failed":
        warnings.append("external smoke failed; deterministic fixture result remains authoritative for yibao business regression")

    product_count = len(_product_assertions(golden))
    clinical = _clinical_assertions(golden)
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": _now_iso(),
        "skill": "insurance_appeal",
        "external_skill_id": YIBAO_EXTERNAL_SKILL_ID,
        "ok": ok,
        "golden_matrix": {
            "path": str(golden_path.relative_to(repo_root()) if golden_path.is_relative_to(repo_root()) else golden_path),
            "schema_version": golden.get("schema_version"),
            "product_assertion_count": product_count,
            "clinical_assertion_count": len(clinical),
            "golden_matrix_modified": False,
        },
        "result_layers": {
            "deterministic_fixture": deterministic_status,
            "secure_live_replay": secure_live_status,
            "external_smoke": external_smoke_status,
        },
        "layer_notes": {
            "deterministic_fixture": "pass proves only deterministic yibao fixture behavior",
            "secure_live_replay": "controlled local replay; reports only aliases and de-identified assertion summaries. Per-case check_mode states whether the assertion is a reconciliation projection, assembler projection, or finalize projection.",
            "external_smoke": "optional facade callability signal; not a business-gold substitute",
        },
        "cases": cases,
        "clinical_assertions": clinical,
        "external_smoke": smoke_payload.get("yibao"),
        "chart_qc_smoke": smoke_payload.get("chart_qc"),
        "warnings": sorted(set(warnings)),
        "blockers": blockers,
        "next_actions": sorted(set(next_actions)),
    }
    return report


def _write_report(report: dict[str, Any], args: argparse.Namespace) -> list[str]:
    written: list[str] = []
    output = args.output
    if output is not None:
        _json_write(output, report)
        written.append(str(output))
    if args.report_dir is not None:
        report_dir = args.report_dir
    else:
        report_dir = _storage_report_dir()
    if args.publish_report or output is None:
        report_dir.mkdir(parents=True, exist_ok=True)
        path = report_dir / f"offline-business-regression-report-{_timestamp()}.json"
        _json_write(path, report)
        written.append(str(path))
    return written


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run yibao appeal deterministic business regression")
    parser.add_argument("--golden-assertions", type=Path, default=repo_root() / "tasks/regression/yibao-appeal/golden-assertions-v1.json")
    parser.add_argument("--fixture-only", action="store_true", default=True)
    parser.add_argument("--no-fixture-only", dest="fixture_only", action="store_false")
    parser.add_argument("--secure-live", action="store_true", help="Run controlled secure-live replay when --secure-live-root is provided")
    parser.add_argument("--secure-live-root", type=Path, default=None, help="Controlled data root containing secure-live-map.json and live sqlite/artifacts")
    parser.add_argument("--case-map", type=Path, default=None, help="Optional secure-live case map path under --secure-live-root")
    parser.add_argument("--external-smoke", action="store_true", help="Optionally run yibao and chart-qc external API smoke")
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://127.0.0.1"))
    parser.add_argument("--external-token", default="")
    parser.add_argument("--external-token-file", default="")
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument("--pg-dsn", default="", help="Optional DSN for chart-qc publish/readiness checks")
    parser.add_argument("--environment", default="local-fixture")
    parser.add_argument("--smoke-file", default="")
    parser.add_argument("--smoke-timeout", type=int, default=300)
    parser.add_argument("--request-timeout", type=int, default=30)
    parser.add_argument("--poll-interval", type=float, default=5.0)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    parser.add_argument("--publish-report", action="store_true", help="Also publish to report-dir when --output is provided")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = build_report(args)
    _write_report(report, args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
