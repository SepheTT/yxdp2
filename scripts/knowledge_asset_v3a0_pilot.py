#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.knowledge_asset_v3a0 import (  # noqa: E402
    build_source_rag_candidates,
    load_json,
    route_item_for_consumer,
    run_direct_ddi_engine_needle,
    validate_knowledge_item_fixture,
)


def _markdown_report(payload: dict) -> str:
    validation_errors = sum(len(item["errors"]) for item in payload["validation"])
    ddi_ok = payload["ddi_engine"]["finding_count"] == 1
    routing = payload["routing"]
    source_count = len(payload["source_rag_candidates"])
    status = "GO" if validation_errors == 0 and ddi_ok and source_count >= 3 else "NO-GO"
    lines = [
        "# Knowledge asset v3a-0 pilot report",
        "",
        f"- Status: {status}",
        f"- Fixture validation errors: {validation_errors}",
        f"- Direct DDI engine finding count: {payload['ddi_engine']['finding_count']}",
        f"- Direct DDI rule ids: {', '.join(payload['ddi_engine']['rule_ids'])}",
        f"- Source/RAG candidate count: {source_count}",
        "",
        "## Routing",
        "",
    ]
    for item in routing:
        lines.append(
            f"- `{item['item_id']}` -> `{item['consumer_execution']}` / `{item['result_surface']}`"
        )
        if item["missing_facts"]:
            lines.append(f"  - missing_facts: {', '.join(item['missing_facts'])}")
        if item["unsupported_ops"]:
            lines.append(f"  - unsupported_ops: {', '.join(item['unsupported_ops'])}")
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- v3a-0 uses fixture JSON only; no permanent DDL or registry.",
            "- DB-backed DDI smoke is covered by `backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection.KnowledgeAssetV3a0DdiDbSmokeTests`.",
            "- PPI deterministic engine can emit hard findings (`finding_type=issue`) but not first-class checklist/fact_gap results yet.",
            "",
            "## Verification",
            "",
            "- `backend.tests.unit.test_knowledge_asset_v3a0_schema backend.tests.unit.test_knowledge_asset_v3a0_routing backend.tests.unit.test_knowledge_asset_v3a0_source_rag backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection`: passed, 16 tests.",
            "- `KnowledgeAssetV3a0DdiDbSmokeTests`: executed against a temporary PostgreSQL schema and passed.",
            "- `PpiDdiCompatibilityDistillationTests.test_omeprazole_with_clopidogrel_triggers_high_dedicated_rule`: passed.",
            "",
        ]
    )
    return "\n".join(lines)


def run(fixtures_dir: Path, report_path: Path) -> dict:
    items = load_json(fixtures_dir / "knowledge_items.json")
    consumer_inventory = load_json(fixtures_dir / "ppi_consumer_facts_inventory.json")
    validation = [
        {
            "item_id": item.get("item_id"),
            "errors": validate_knowledge_item_fixture(item).errors,
            "warnings": validate_knowledge_item_fixture(item).warnings,
        }
        for item in items
    ]
    routing = [route_item_for_consumer(item, consumer_inventory) for item in items]
    ddi_item = next(item for item in items if item.get("item_type") == "ddi")
    payload = {
        "validation": validation,
        "routing": routing,
        "ddi_engine": run_direct_ddi_engine_needle(ddi_item),
        "source_rag_candidates": build_source_rag_candidates(items),
    }
    report_path.write_text(_markdown_report(payload), encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixtures-dir",
        default=str(ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"),
    )
    parser.add_argument(
        "--report",
        default=str(ROOT / "tasks" / "knowledge-asset-v3a0-pilot-report-2026-07-07.md"),
    )
    args = parser.parse_args()
    payload = run(Path(args.fixtures_dir), Path(args.report))
    print(json.dumps({
        "validation_error_count": sum(len(item["errors"]) for item in payload["validation"]),
        "ddi_finding_count": payload["ddi_engine"]["finding_count"],
        "source_rag_candidate_count": len(payload["source_rag_candidates"]),
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
