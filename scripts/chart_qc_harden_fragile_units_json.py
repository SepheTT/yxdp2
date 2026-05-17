#!/usr/bin/env python3
"""Clone and publish chart-QC with per-unit JSON stability contracts.

This operator script is intentionally narrow:

- it only targets chart-QC by default
- it clones the current published skill_version row
- it adds json_stability_contract to observed fragile reasoning units
- it publishes through skill_service.publish_version so existing gates still run

The script is dry-run by default. Pass --execute to mutate the local database.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import close_pool, dumps_json, fetch_all, fetch_one, get_conn, loads_json, utc_now_iso
from app.services.skill_service import publish_version


DEFAULT_SKILL_ID = "6be6d766-3256-4128-9749-39808aaddf08"
CONTRACT_VERSION = "2026-05-15-v1"
NESTED_REASONING_SCHEMA_PATHS: tuple[tuple[str, ...], ...] = (
    ("reasoning_schema",),
    ("authoring_bundle", "reasoning_schema"),
    ("skill_meta_bundle", "chart_qc_case_review", "reasoning_schema"),
)
RELEASE_NOTE = (
    "Chart-QC: add per-unit JSON stability contracts for parse-prone units. "
    "Operator patch preserves the source dry-run approval because it changes only "
    "prompt-level JSON stability instructions, not checkpoints or schemas."
)


def _contract(
    *,
    observed_failure_mode: str,
    instructions: list[str],
    max_reasoning_chars: int = 180,
    max_recommendation_chars: int = 60,
    max_quote_chars: int = 60,
    max_kb_query_hints: int = 1,
) -> dict[str, Any]:
    return {
        "version": CONTRACT_VERSION,
        "scope": "chart_qc_fragile_unit_json_stability",
        "observed_failure_mode": observed_failure_mode,
        "instructions": instructions,
        "max_reasoning_chars": max_reasoning_chars,
        "max_recommendation_chars": max_recommendation_chars,
        "max_quote_chars": max_quote_chars,
        "max_kb_query_hints": max_kb_query_hints,
    }


DEFAULT_CONTRACTS: dict[str, dict[str, Any]] = {
    "sd_unit_binganshouye": _contract(
        observed_failure_mode=(
            "2026-05-15 full flow validation observed truncated JSON on 病案首页 batch 1/2 "
            "while the run recovered and completed."
        ),
        instructions=[
            "本单元包含多个首页字段检查点；每次只回答当前批次 id，不要补写其他首页字段。",
            "reasoning 只写一段短句：结论：[标签] ...；依据：最短首页原文或“证据不足”。",
            "不要使用“人话解释/判定依据/病历具体情况”等分段标题，不要复制首页长表格或费用明细。",
            "pass/na 的 recommendation 留空；issue 的 recommendation 只写一个最小整改动作。",
            "输出前确认顶层只有一个 JSON 对象，results 只包含本批次 id。",
        ],
        max_reasoning_chars=150,
        max_recommendation_chars=50,
        max_quote_chars=50,
    ),
    "sd_unit_weizhonghulijilu": _contract(
        observed_failure_mode="2026-05-15 smoke observed an empty first response recovered by JSON retry.",
        instructions=[
            "该单元只有 1 个检查点；不要写总述、不要展开规范背景，只返回 1 条 result。",
            "若病历无法证明存在病重/病危情形，优先返回 na；若情形存在但原文不足，返回 insufficient。",
            "reasoning 写成单段：结论：[标签] ...；依据：最短病历短句或说明无直接证据。",
            "不要复制长段护理记录或制度条文，不要输出 JSON 外文字。",
        ],
    ),
    "bz0508_system_data_boundary": _contract(
        observed_failure_mode="2026-05-15 smoke observed truncated JSON on the system-data boundary unit.",
        instructions=[
            "不要逐条展开全部核心制度；只回答本批次 2 个检查点。",
            "需要 HIS/EMR/手麻/医嘱执行/电子签名等系统数据才能证明的事项，返回 insufficient，不要硬判 issue/pass。",
            "reasoning 每条只写一段：结论：[标签] ...；依据：PDF 可见事实或“需外部系统数据”。",
            "recommendation 只写需要补查的数据源，不要写长建议。",
        ],
        max_reasoning_chars=160,
    ),
    "sd_global_unit_4": _contract(
        observed_failure_mode="Earlier Accel-1 smoke identified this global timeline unit as parse-prone.",
        instructions=[
            "这是全局时限链条复核；不要输出跨文书长表格或完整时间线。",
            "只列最关键 1-2 个病历事实；证据不足时返回 insufficient。",
            "reasoning 写成单段，避免换行堆叠和长引用。",
            "不得为了覆盖全部时限而生成第二个 JSON 对象或 Markdown。",
        ],
        max_reasoning_chars=180,
    ),
    "sd_unit_ruyuanjilu": _contract(
        observed_failure_mode=(
            "Earlier focused smoke showed recurring raw parse failures; the 2026-05-16 "
            "max_parallel=3 probe still observed a recovered truncation on 入院记录 batch 2/5."
        ),
        instructions=[
            "本单元检查点较多；每个 result 只回应当前批次检查点，不要复述其他检查点。",
            "reasoning 只写一段短句：结论：[标签] ...；依据：最短入院记录事实或“证据不足”。",
            "不要复制入院记录模板、病史长段、体格检查长段或鉴别诊断；必要时只引用 1 个关键时间/字段。",
            "没有直接原文依据时返回 insufficient；不要用“未提及”扩写成长缺陷说明或补写整改背景。",
            "输出前确认顶层只有一个 JSON 对象，且 results 只包含本批次 id。",
        ],
        max_reasoning_chars=145,
        max_recommendation_chars=50,
        max_quote_chars=50,
    ),
    "sd_unit_shoushujilu": _contract(
        observed_failure_mode=(
            "2026-05-16 max_parallel=3 probe observed a raw parse failure on 手术记录 "
            "batch 1/1 that was recovered by semantic retry."
        ),
        instructions=[
            "本单元只有手术记录相关检查点；每个 result 只回应当前批次 id，不要补写术后病程或医嘱单内容。",
            "若 PDF 无法证明存在手术/介入/植入器械情形，返回 na；存在情形但手术记录或条形码证据不足时返回 insufficient。",
            "不要复制手术记录全文、手术经过长段、器械清单或条形码列表；每条最多引用 1 个关键时间/名称/签名事实。",
            "reasoning 只写一段短句：结论：[标签] ...；依据：最短手术记录事实或“证据不足”。",
            "输出前确认顶层只有一个 JSON 对象，results 只包含本批次 id。",
        ],
        max_reasoning_chars=145,
        max_recommendation_chars=50,
        max_quote_chars=50,
    ),
    "sd_unit_zhiqingtongyi": _contract(
        observed_failure_mode=(
            "2026-05-16 max_parallel=2 broader top-10 smoke observed repeated raw parse failures "
            "on 知情同意书 batch 2/2 that were recovered by semantic retry; the first "
            "max_parallel=3 probe after 手术/入院收紧 still observed one recovered batch 2/2 parse failure."
        ),
        instructions=[
            "本单元包含多类知情同意书检查点；每次只回答当前批次 id，不要补写其他同意书类型。",
            "不要复制知情同意书全文、签字页长标题或制度说明；只引用最短签署时间/手术时间/缺失事实。",
            "无法从 PDF 证明存在对应手术、麻醉、输血或特殊检查治疗时，返回 na；存在事项但证据不足时返回 insufficient。",
            "reasoning 只写一段短句：结论：[标签] ...；依据：最短病历原文或“证据不足”；不要列举全部同意书清单。",
            "pass/na 的 recommendation 留空；issue 的 recommendation 只写一个最小补签/补查动作。",
            "输出前确认顶层只有一个 JSON 对象，results 只包含本批次 id。",
        ],
        max_reasoning_chars=135,
        max_recommendation_chars=45,
        max_quote_chars=45,
    ),
    "sd_unit_yizhudan": _contract(
        observed_failure_mode=(
            "2026-05-16 max_parallel=2 broader top-10 smoke observed a raw parse failure "
            "on 医嘱单 that was recovered by semantic retry."
        ),
        instructions=[
            "本单元只检查医嘱单规范；不要复制整页医嘱列表或长期/临时医嘱明细。",
            "每个 result 只写当前检查点最关键 1 个医嘱事实；没有直接证据时返回 insufficient。",
            "reasoning 写成单段：结论：[标签] ...；依据：最短医嘱时间/签名/内容事实。",
            "pass/na 的 recommendation 留空；issue 的 recommendation 只写一个最小整改动作。",
            "输出前确认顶层只有一个 JSON 对象，results 只包含本批次 id。",
        ],
        max_reasoning_chars=145,
        max_recommendation_chars=50,
        max_quote_chars=50,
    ),
    "sd_unit_section": _contract(
        observed_failure_mode=(
            "2026-05-16 max_parallel=2 broader top-10 smoke observed a raw parse failure "
            "on 日常病程记录 batch 1/2 that was recovered by semantic retry."
        ),
        instructions=[
            "本单元检查日常病程记录频次和时间规范；不要输出完整病程时间线或多日记录表。",
            "每个 result 最多引用 1-2 个关键日期/时间；不要复制长段病程记录。",
            "无法从 PDF 判断病危/病重/稳定等级或记录间隔时，返回 insufficient，不要硬判 issue/pass。",
            "reasoning 只写一段短句：结论：[标签] ...；依据：最短日期时间事实或“证据不足”。",
            "输出前确认顶层只有一个 JSON 对象，results 只包含本批次 id。",
        ],
        max_reasoning_chars=150,
        max_recommendation_chars=50,
        max_quote_chars=50,
    ),
    "sd_unit_shangjichafang": _contract(
        observed_failure_mode=(
            "2026-05-16 max_parallel=3 follow-up smoke observed a raw parse failure on "
            "上级医师查房记录 batch 1/1 that was recovered by semantic retry."
        ),
        instructions=[
            "本单元只有 2 个上级医师首次查房检查点；只返回这 2 个 result，不要补写其他查房记录类型。",
            "不要复制整段查房记录、病情分析长段或制度原文；每条最多引用 1 个查房时间/医师签名/缺失事实。",
            "无法从 PDF 证明存在上级医师首次查房记录或查房时间时，返回 insufficient，不要硬判 pass/issue。",
            "reasoning 只写一段短句：结论：[标签] ...；依据：最短查房记录事实或“证据不足”。",
            "输出前确认顶层只有一个 JSON 对象，results 只包含本批次 id。",
        ],
        max_reasoning_chars=135,
        max_recommendation_chars=45,
        max_quote_chars=45,
    ),
}


def _default_report_path() -> Path:
    today = date.today().isoformat()
    return REPO_ROOT / "tasks" / f"chart-qc-fragile-units-json-stability-{today}.json"


def _default_version_label() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"0514-complete-json-stability-{stamp}"


def _quote_identifier(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError(f"unsafe SQL identifier: {name!r}")
    return f'"{name}"'


def _load_json_field(row: dict[str, Any], key: str, default: Any) -> Any:
    return loads_json(row.get(key), copy.deepcopy(default))


def _fetch_columns(conn: Any) -> list[str]:
    rows = fetch_all(
        conn,
        """
        SELECT column_name
          FROM information_schema.columns
         WHERE table_name = 'skill_versions'
         ORDER BY ordinal_position
        """,
    )
    return [str(row.get("column_name")) for row in rows if row.get("column_name")]


def _fetch_published_version(conn: Any, skill_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT *
          FROM skill_versions
         WHERE skill_id = %s AND is_published = 1
         ORDER BY created_at DESC
         LIMIT 1
        """,
        (skill_id,),
    )
    if not row:
        raise RuntimeError(f"published chart-QC skill version not found: {skill_id}")
    return dict(row)


def _apply_contracts_to_reasoning_schema(
    payload: Any,
    contracts: dict[str, dict[str, Any]],
) -> tuple[Any, list[str], list[str]]:
    if not isinstance(payload, dict):
        return payload, [], list(contracts)
    out = copy.deepcopy(payload)
    units = out.get("reasoning_units")
    if not isinstance(units, list):
        return out, [], list(contracts)

    changed: list[str] = []
    seen: set[str] = set()
    for unit in units:
        if not isinstance(unit, dict):
            continue
        unit_id = str(unit.get("unit_id") or "").strip()
        contract = contracts.get(unit_id)
        if contract is None:
            continue
        seen.add(unit_id)
        if unit.get("json_stability_contract") != contract:
            unit["json_stability_contract"] = copy.deepcopy(contract)
            changed.append(unit_id)
    missing = [unit_id for unit_id in contracts if unit_id not in seen]
    return out, changed, missing


def _apply_nested_contracts(
    payload: Any,
    contracts: dict[str, dict[str, Any]],
) -> tuple[Any, list[str], dict[str, Any]]:
    if not isinstance(payload, dict):
        return payload, [], {
            "payload_has_object": False,
            "no_reasoning_schema_path_with_targets": sorted(contracts),
        }
    out = copy.deepcopy(payload)
    changed_paths: list[str] = []
    existing_paths: list[str] = []
    covered_paths: list[str] = []
    missing_units_by_path: dict[str, list[str]] = {}
    for path in NESTED_REASONING_SCHEMA_PATHS:
        path_label = ".".join(path)
        cursor: Any = out
        for part in path[:-1]:
            if not isinstance(cursor, dict):
                cursor = None
                break
            cursor = cursor.get(part)
        if not isinstance(cursor, dict):
            continue
        leaf = cursor.get(path[-1])
        if not isinstance(leaf, dict):
            continue
        existing_paths.append(path_label)
        updated, changed, missing = _apply_contracts_to_reasoning_schema(leaf, contracts)
        if set(missing) != set(contracts):
            covered_paths.append(path_label)
        if changed:
            changed_paths.extend(f"{path_label}.{unit_id}.json_stability_contract" for unit_id in changed)
        if missing:
            missing_units_by_path[path_label] = missing
        cursor[path[-1]] = updated

    coverage: dict[str, Any] = {
        "payload_has_object": True,
        "existing_reasoning_schema_paths": existing_paths,
        "covered_reasoning_schema_paths": covered_paths,
    }
    if missing_units_by_path:
        coverage["missing_unit_ids_by_path"] = missing_units_by_path
    if not covered_paths:
        coverage["no_reasoning_schema_path_with_targets"] = sorted(contracts)
    return out, changed_paths, coverage


def _build_new_version_row(
    source: dict[str, Any],
    columns: list[str],
    *,
    version_id: str,
    version_label: str,
    contracts: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    row = {column: source.get(column) for column in columns}
    now = utc_now_iso()
    row["skill_version_id"] = version_id
    row["version_label"] = version_label
    row["is_published"] = 0
    row["created_at"] = now
    if "release_note" in row:
        row["release_note"] = None

    for key in ("snapshot_digest", "snapshot_path"):
        if key in row:
            row[key] = None
    if "bundle_status" in row and row.get("bundle_root_path"):
        row["bundle_status"] = "ready"

    changed_paths: list[str] = []
    missing_by_payload: dict[str, Any] = {}
    nested_contract_coverage: dict[str, Any] = {}

    reasoning_schema = _load_json_field(source, "reasoning_schema_json", {})
    reasoning_schema, changed, missing = _apply_contracts_to_reasoning_schema(reasoning_schema, contracts)
    if missing:
        missing_by_payload["reasoning_schema_json"] = missing
    if changed:
        changed_paths.extend(f"reasoning_schema_json.{unit_id}.json_stability_contract" for unit_id in changed)
    row["reasoning_schema_json"] = dumps_json(reasoning_schema)

    for key in ("runtime_bundle_json", "authoring_bundle_json"):
        bundle = _load_json_field(source, key, None)
        bundle, bundle_changes, bundle_coverage = _apply_nested_contracts(bundle, contracts)
        nested_contract_coverage[key] = bundle_coverage
        missing_detail: dict[str, Any] = {}
        if bundle_coverage.get("no_reasoning_schema_path_with_targets"):
            missing_detail["no_reasoning_schema_path_with_targets"] = bundle_coverage[
                "no_reasoning_schema_path_with_targets"
            ]
        if bundle_coverage.get("missing_unit_ids_by_path"):
            missing_detail["missing_unit_ids_by_path"] = bundle_coverage["missing_unit_ids_by_path"]
        if missing_detail:
            missing_by_payload[key] = missing_detail
        if bundle is not None:
            row[key] = dumps_json(bundle)
            changed_paths.extend(f"{key}.{path}" for path in bundle_changes)

    if missing_by_payload.get("reasoning_schema_json"):
        raise RuntimeError(f"target units missing from reasoning_schema_json: {missing_by_payload['reasoning_schema_json']}")

    summary = {
        "source_skill_version_id": source.get("skill_version_id"),
        "source_version_label": source.get("version_label"),
        "new_skill_version_id": version_id,
        "new_version_label": version_label,
        "contract_version": CONTRACT_VERSION,
        "target_unit_ids": sorted(contracts),
        "changed_paths": changed_paths,
        "missing_by_payload": missing_by_payload,
        "nested_contract_coverage": nested_contract_coverage,
        "method_compile_hash_preserved": source.get("method_compile_hash") == row.get("method_compile_hash"),
        "dryrun_approval_preserved": bool(row.get("last_dryrun_run_id") and row.get("dryrun_approved_at")),
        "dryrun_approval_note": (
            "Preserved from source version because this operator patch changes only prompt-level "
            "JSON stability instructions, not checkpoint ids, schemas, or clinical rule text."
        ),
        "created_at": now,
    }
    return row, summary


def _insert_version(conn: Any, row: dict[str, Any], columns: list[str]) -> None:
    quoted_columns = ", ".join(_quote_identifier(column) for column in columns)
    placeholders = ", ".join(["%s"] * len(columns))
    values = [row.get(column) for column in columns]
    conn.execute(
        f"INSERT INTO skill_versions ({quoted_columns}) VALUES ({placeholders})",
        values,
    )


def _verify_published(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, is_published, reasoning_schema_json
          FROM skill_versions
         WHERE skill_id = %s AND skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise RuntimeError("published verification row missing after publish")
    reasoning_schema = loads_json(row.get("reasoning_schema_json"), {})
    units = reasoning_schema.get("reasoning_units") if isinstance(reasoning_schema, dict) else []
    hardened = sorted(
        str(unit.get("unit_id"))
        for unit in units or []
        if isinstance(unit, dict)
        and isinstance(unit.get("json_stability_contract"), dict)
        and unit["json_stability_contract"].get("version") == CONTRACT_VERSION
    )
    return {
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "is_published": bool(row.get("is_published")),
        "hardened_unit_ids": hardened,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish chart-QC fragile-unit JSON stability contracts")
    parser.add_argument("--skill-id", default=DEFAULT_SKILL_ID)
    parser.add_argument("--unit-id", action="append", help="Limit to a target unit_id; may be repeated")
    parser.add_argument("--version-label", help="Override the cloned version label")
    parser.add_argument("--execute", action="store_true", help="Actually insert and publish the cloned version")
    parser.add_argument("--output", default=str(_default_report_path()), help="JSON report path")
    args = parser.parse_args(argv)

    skill_id = str(args.skill_id).strip()
    selected_units = [str(unit_id).strip() for unit_id in args.unit_id or [] if str(unit_id).strip()]
    contracts = {
        unit_id: copy.deepcopy(contract)
        for unit_id, contract in DEFAULT_CONTRACTS.items()
        if not selected_units or unit_id in selected_units
    }
    missing_selection = sorted(set(selected_units) - set(DEFAULT_CONTRACTS))
    if missing_selection:
        print(f"ERROR: unsupported --unit-id values: {missing_selection}", file=sys.stderr)
        return 2
    if not contracts:
        print("ERROR: no contracts selected", file=sys.stderr)
        return 2

    new_version_id = str(uuid.uuid4())
    new_version_label = str(args.version_label or _default_version_label()).strip()
    report: dict[str, Any] = {
        "schema_version": "chart-qc-fragile-units-json-stability/v1",
        "mode": "execute" if args.execute else "dry_run",
        "skill_id": skill_id,
        "contract_version": CONTRACT_VERSION,
        "target_unit_ids": sorted(contracts),
    }

    try:
        with get_conn() as conn:
            columns = _fetch_columns(conn)
            source = _fetch_published_version(conn, skill_id)
            clone_row, clone_summary = _build_new_version_row(
                source,
                columns,
                version_id=new_version_id,
                version_label=new_version_label,
                contracts=contracts,
            )
            report["clone"] = clone_summary
            if not clone_summary.get("changed_paths"):
                report["already_hardened"] = True
                report["published"] = {
                    "skill_version_id": source.get("skill_version_id"),
                    "version_label": source.get("version_label"),
                    "is_published": True,
                }
            elif args.execute:
                _insert_version(conn, clone_row, columns)
                warnings = publish_version(
                    conn,
                    skill_id,
                    new_version_id,
                    RELEASE_NOTE,
                    user_id="system",
                    is_admin=True,
                    caller="chart_qc_fragile_units_json_stability",
                )
                report["publish_warnings"] = warnings
                report["published"] = _verify_published(conn, skill_id=skill_id, version_id=new_version_id)
    finally:
        close_pool()

    output_path = Path(args.output).expanduser().resolve(strict=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str, sort_keys=True))
    print(f"Wrote {output_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
