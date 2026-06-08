#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
import tarfile
from collections import Counter
from pathlib import Path
from typing import Any

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.config import get_settings  # noqa: E402


def _extract_missing_file_ids(package: Path) -> tuple[list[str], list[str]]:
    with tarfile.open(package, "r:gz") as tar:
        seed = json.load(tar.extractfile("runtime_seed.json"))
    warnings = seed.get("stats", {}).get("warnings") or []
    file_ids: list[str] = []
    missing_warnings: list[str] = []
    for warning in warnings:
        if not str(warning).startswith("file asset missing:"):
            continue
        missing_warnings.append(str(warning))
        match = re.search(r"file_id=([0-9a-f-]+)", str(warning))
        if match:
            file_ids.append(match.group(1))
    return file_ids, missing_warnings


def _query_rows(file_ids: list[str]) -> list[dict[str, Any]]:
    if not file_ids:
        return []
    import psycopg
    from psycopg.rows import dict_row

    settings = get_settings()
    with psycopg.connect(settings.pg_dsn, row_factory=dict_row) as conn:
        rows = conn.execute(
            """
            SELECT f.file_id, f.original_name, f.source_channel, f.visibility_scope,
                   f.lifecycle_status, f.storage_status, f.storage_key, f.stored_path,
                   f.file_sha256, f.file_size_bytes,
                   d.doc_id, d.doc_title, d.parse_status, d.index_status, d.is_searchable,
                   d.kb_tier, d.visibility_scope AS doc_visibility, d.owner_user_id,
                   COALESCE(bind.binding_count, 0) AS binding_count,
                   COALESCE(bind.bound_skill_names, '') AS bound_skill_names,
                   COALESCE(src.rule_source_count, 0) AS rule_source_count,
                   COALESCE(src.rule_names, '') AS rule_names
            FROM files f
            LEFT JOIN kb_documents d ON d.source_file_id = f.file_id
            LEFT JOIN LATERAL (
              SELECT COUNT(*) AS binding_count,
                     string_agg(DISTINCT s.skill_name, '；' ORDER BY s.skill_name) AS bound_skill_names
              FROM skill_kb_bindings b
              LEFT JOIN skills s ON s.skill_id = b.skill_id
              WHERE b.doc_id = d.doc_id AND b.enabled
            ) bind ON true
            LEFT JOIN LATERAL (
              SELECT COUNT(*) AS rule_source_count,
                     string_agg(DISTINCT ra.rule_name, '；' ORDER BY ra.rule_name) AS rule_names
              FROM rule_asset_sources ras
              LEFT JOIN rule_assets ra ON ra.rule_id = ras.rule_id
              WHERE ras.source_file_id = f.file_id OR ras.kb_doc_id = d.doc_id
            ) src ON true
            WHERE f.file_id = ANY(%s)
            ORDER BY
              CASE WHEN f.lifecycle_status = 'active' THEN 0 ELSE 1 END,
              CASE WHEN COALESCE(bind.binding_count,0) > 0 THEN 0 ELSE 1 END,
              CASE WHEN COALESCE(src.rule_source_count,0) > 0 THEN 0 ELSE 1 END,
              d.doc_title NULLS LAST,
              f.file_id
            """,
            (file_ids,),
        ).fetchall()
    return [dict(row) for row in rows]


def _suggest_action(row: dict[str, Any]) -> str:
    lifecycle = str(row.get("lifecycle_status") or "")
    bound = int(row.get("binding_count") or 0) > 0
    rule = int(row.get("rule_source_count") or 0) > 0
    tier = str(row.get("kb_tier") or "")
    visibility = str(row.get("doc_visibility") or row.get("visibility_scope") or "")
    if lifecycle == "active" and (bound or rule or tier == "system" or visibility == "system"):
        return "补齐源文件；若确认废弃，再禁用绑定/规则引用后从 seed 范围排除"
    if lifecycle == "deleted" and (bound or rule):
        return "清理失效绑定/规则引用，或恢复源文件后改回 active"
    if lifecycle == "deleted":
        return "从 seed 范围排除或清理废弃 KB/file 记录"
    return "人工确认是否仍需交付"


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    lifecycle = Counter(str(row.get("lifecycle_status") or "unknown") for row in rows)
    tier = Counter(str(row.get("kb_tier") or "none") for row in rows)
    bound = Counter("bound" if int(row.get("binding_count") or 0) > 0 else "unbound" for row in rows)
    rule = Counter("rule_ref" if int(row.get("rule_source_count") or 0) > 0 else "no_rule_ref" for row in rows)
    return {
        "missing_files": len(rows),
        "by_lifecycle": dict(lifecycle),
        "by_kb_tier": dict(tier),
        "by_binding": dict(bound),
        "by_rule_reference": dict(rule),
    }


def _write_markdown(path: Path, *, package: Path, rows: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    lines = [
        "# Runtime Seed 缺失资产报告",
        "",
        f"- Package: `{package}`",
        f"- Missing file rows: `{summary['missing_files']}`",
        f"- By lifecycle: `{json.dumps(summary['by_lifecycle'], ensure_ascii=False)}`",
        f"- By KB tier: `{json.dumps(summary['by_kb_tier'], ensure_ascii=False)}`",
        f"- By binding: `{json.dumps(summary['by_binding'], ensure_ascii=False)}`",
        f"- By rule reference: `{json.dumps(summary['by_rule_reference'], ensure_ascii=False)}`",
        "",
        "## 明细",
        "",
        "| # | file_id | 文件 | KB 文档 | 状态 | 绑定/规则 | 建议 |",
        "|---:|---|---|---|---|---|---|",
    ]
    for idx, row in enumerate(rows, start=1):
        status = "/".join(
            str(row.get(key) or "-")
            for key in ("lifecycle_status", "storage_status", "kb_tier", "doc_visibility")
        )
        refs = []
        if int(row.get("binding_count") or 0) > 0:
            refs.append(f"绑定 {row.get('binding_count')}：{row.get('bound_skill_names') or '-'}")
        if int(row.get("rule_source_count") or 0) > 0:
            refs.append(f"规则 {row.get('rule_source_count')}：{row.get('rule_names') or '-'}")
        refs_text = "<br>".join(refs) if refs else "-"
        lines.append(
            "| {idx} | `{file_id}` | {file} | {doc} | {status} | {refs} | {action} |".format(
                idx=idx,
                file_id=row.get("file_id") or "",
                file=str(row.get("original_name") or "").replace("|", "\\|"),
                doc=str(row.get("doc_title") or "").replace("|", "\\|"),
                status=status.replace("|", "\\|"),
                refs=refs_text.replace("|", "\\|"),
                action=_suggest_action(row).replace("|", "\\|"),
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report missing runtime seed assets with DB context.")
    parser.add_argument("--package", required=True)
    parser.add_argument("--output-json")
    parser.add_argument("--output-md")
    args = parser.parse_args(argv)

    package = Path(args.package)
    file_ids, warnings = _extract_missing_file_ids(package)
    rows = _query_rows(file_ids)
    for row in rows:
        row["suggested_action"] = _suggest_action(row)
    summary = _summarize(rows)
    payload = {
        "package": str(package),
        "warning_count": len(warnings),
        "file_id_count": len(file_ids),
        "summary": summary,
        "rows": rows,
    }
    if args.output_json:
        Path(args.output_json).write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    if args.output_md:
        _write_markdown(Path(args.output_md), package=package, rows=rows, summary=summary)
    if not args.output_json and not args.output_md:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
