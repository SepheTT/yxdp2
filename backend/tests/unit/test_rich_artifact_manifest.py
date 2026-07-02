from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.rich_artifact_manifest import (
    parse_rich_artifact_manifest,
    split_rich_artifact_sidecar,
)


SESSION_ID = "session-1"
RUN_ID = "run-1"


def artifact_row(
    artifact_id: str,
    path: str,
    *,
    content_type: str = "markdown",
    previewable: bool = True,
    content_text: str = "fallback content",
    downloadable: bool = True,
) -> dict:
    return {
        "artifact_id": artifact_id,
        "session_id": SESSION_ID,
        "source_type": "job_run",
        "source_run_id": RUN_ID,
        "source_artifact_path": path,
        "title": path,
        "content_type": content_type,
        "current_version": 1,
        "previewable": previewable,
        "editable": previewable,
        "content_text": content_text,
        "downloadable": downloadable,
    }


def meta(artifact_id: str, *, content_type: str = "markdown") -> dict:
    return {
        "artifact_id": artifact_id,
        "title": artifact_id,
        "content_type": content_type,
        "current_version": 1,
        "editable": True,
        "source_type": "job_run",
    }


def manifest(entries: list[dict], *, primary_artifact_id: Optional[str] = None) -> str:
    payload = {
        "schema_version": "yxdp2.rich_artifact.v1",
        "producer": "default_agent",
        "artifacts": entries,
    }
    if primary_artifact_id:
        payload["primary_artifact_id"] = primary_artifact_id
    return json.dumps(payload)


def table_entry() -> dict:
    return {
        "id": "medication-table",
        "role": "primary",
        "title": "药品清单",
        "artifact_type": "table",
        "renderer": "table.v1",
        "source": {
            "kind": "inline",
            "spec": {
                "columns": [
                    {"key": "name", "label": "药品名称"},
                    {"key": "dose", "label": "剂量"},
                ],
                "rows": [
                    {"name": "阿司匹林", "dose": "100mg"},
                    {"name": "二甲双胍", "dose": "500mg"},
                ],
            },
        },
        "fallback": {"kind": "path", "path": "medications.md", "required": True},
    }


def chart_entry(kind: str = "bar") -> dict:
    if kind == "pie":
        encoding = {"category": "category", "value": "value"}
    else:
        encoding = {"x": "category", "y": "value"}
    return {
        "id": f"{kind}-chart",
        "role": "primary",
        "title": "药品分类",
        "artifact_type": "chart",
        "renderer": "chart.v1",
        "source": {
            "kind": "inline",
            "spec": {
                "chart_kind": kind,
                "data": [
                    {"category": "降压药", "value": 3},
                    {"category": "降糖药", "value": 2},
                ],
                "encoding": encoding,
            },
        },
        "fallback": {"kind": "path", "path": "chart-data.md", "required": True},
    }


class TestRichArtifactManifest(unittest.TestCase):
    def test_split_rich_artifact_sidecar_hides_manifest(self):
        split = split_rich_artifact_sidecar(raw_artifacts=[
            {"path": "artifact_manifest.json", "content": "{\"ok\":true}"},
            {"path": "medications.md", "size_bytes": 20},
        ])

        self.assertEqual(split["manifest_content"], "{\"ok\":true}")
        self.assertEqual(split["hidden_sidecar_paths"], ["artifact_manifest.json"])
        self.assertEqual(split["user_artifacts"], [{"path": "medications.md", "size_bytes": 20}])

    def test_split_rich_artifact_sidecar_uses_loader_for_runtime_file_shape(self):
        split = split_rich_artifact_sidecar(
            raw_artifacts=[
                {"path": "artifact_manifest.json", "name": "artifact_manifest.json", "size_bytes": 123, "stored_path": "/tmp/manifest.json"},
                {"path": "medications.md", "name": "medications.md", "size_bytes": 20},
            ],
            read_sidecar_content=lambda artifact: f"loaded:{artifact['stored_path']}",
        )

        self.assertEqual(split["manifest_content"], "loaded:/tmp/manifest.json")
        self.assertEqual(split["errors"], [])
        self.assertEqual(split["user_artifacts"], [{"path": "medications.md", "name": "medications.md", "size_bytes": 20}])

    def test_duplicate_sidecar_errors_make_validation_invalid_when_forwarded(self):
        split = split_rich_artifact_sidecar(raw_artifacts=[
            {"path": "artifact_manifest.json", "content": manifest([table_entry()])},
            {"path": "/output/artifact_manifest.json", "content": "{}"},
            {"path": "medications.md"},
        ])

        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=split["manifest_content"],
            sidecar_artifact=split["sidecar_artifact"],
            raw_artifacts=split["user_artifacts"],
            tool_result_data={},
            artifact_metas=[meta("art-med")],
            artifact_rows=[artifact_row("art-med", "medications.md")],
            sidecar_errors=split["errors"],
        )

        self.assertFalse(result["valid"])
        self.assertIn("sidecar_duplicate", {e["code"] for e in result["errors"]})

    def test_valid_table_manifest_selects_primary_with_readable_fallback(self):
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([table_entry()]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "medications.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-med")],
            artifact_rows=[artifact_row("art-med", "medications.md", content_text="# 药品清单\n\n| 药品 |")],
        )

        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["primary_id"], "medication-table")
        self.assertEqual(result["entries"][0]["renderer"], "table.v1")
        self.assertEqual(result["entries"][0]["fallback"]["artifact_id"], "art-med")

    def test_table_path_source_is_rejected_because_v1_never_parses_markdown_tables(self):
        entry = table_entry()
        entry["source"] = {"kind": "path", "path": "medications.md"}
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "medications.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-med")],
            artifact_rows=[artifact_row("art-med", "medications.md")],
        )

        self.assertFalse(result["valid"])
        self.assertIn("table_source_invalid", {e["code"] for e in result["errors"]})

    def test_chart_requires_finite_numeric_values_and_kind_specific_encoding(self):
        entry = chart_entry("bar")
        entry["source"]["spec"]["data"][0]["value"] = "3"
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "chart-data.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-chart")],
            artifact_rows=[artifact_row("art-chart", "chart-data.md")],
        )

        self.assertFalse(result["valid"])
        self.assertIn("chart_encoding_invalid", {e["code"] for e in result["errors"]})

    def test_table_rejects_non_finite_numeric_cells(self):
        entry = table_entry()
        entry["source"]["spec"]["columns"].append({"key": "amount", "label": "数量", "type": "number"})
        entry["source"]["spec"]["rows"][0]["amount"] = float("nan")
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "medications.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-med")],
            artifact_rows=[artifact_row("art-med", "medications.md")],
        )

        self.assertFalse(result["valid"])
        self.assertIn("table_shape_invalid", {e["code"] for e in result["errors"]})

    def test_pie_chart_rejects_negative_values(self):
        entry = chart_entry("pie")
        entry["source"]["spec"]["data"][0]["value"] = -1
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "chart-data.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-chart")],
            artifact_rows=[artifact_row("art-chart", "chart-data.md")],
        )

        self.assertFalse(result["valid"])
        self.assertIn("chart_encoding_invalid", {e["code"] for e in result["errors"]})

    def test_chart_capabilities_advertise_fallback_download_only(self):
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([chart_entry("bar")]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "chart-data.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-chart")],
            artifact_rows=[artifact_row("art-chart", "chart-data.md")],
        )

        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["entries"][0]["capabilities"]["download"], "fallback")
        self.assertEqual(result["entries"][0]["capabilities"]["export"], ["json"])

    def test_file_artifact_can_be_download_only_without_text_resolution(self):
        file_entry = {
            "id": "raw-file",
            "role": "primary",
            "title": "原始明细",
            "artifact_type": "file",
            "renderer": "file.v1",
            "source": {"kind": "path", "path": "details.xlsx"},
        }
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([file_entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "details.xlsx"}],
            tool_result_data={},
            artifact_metas=[meta("art-file", content_type="code")],
            artifact_rows=[
                artifact_row(
                    "art-file",
                    "details.xlsx",
                    content_type="code",
                    previewable=False,
                    content_text="",
                )
            ],
            is_artifact_downloadable=lambda row: True,
        )

        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["primary_id"], "raw-file")
        self.assertEqual(result["entries"][0]["capabilities"]["download"], "fallback")

    def test_file_artifact_requires_explicit_downloadability_checker(self):
        file_entry = {
            "id": "raw-file",
            "role": "primary",
            "title": "原始明细",
            "artifact_type": "file",
            "renderer": "file.v1",
            "source": {"kind": "path", "path": "details.xlsx"},
        }
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([file_entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "details.xlsx"}],
            tool_result_data={},
            artifact_metas=[meta("art-file", content_type="code")],
            artifact_rows=[
                artifact_row(
                    "art-file",
                    "details.xlsx",
                    content_type="code",
                    previewable=False,
                    content_text="",
                )
            ],
        )

        self.assertFalse(result["valid"])
        self.assertIn("file_download_check_missing", {e["code"] for e in result["errors"]})

    def test_file_artifact_requires_downloadability(self):
        file_entry = {
            "id": "raw-file",
            "role": "primary",
            "title": "原始明细",
            "artifact_type": "file",
            "renderer": "file.v1",
            "source": {"kind": "path", "path": "details.xlsx"},
        }
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([file_entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "details.xlsx"}],
            tool_result_data={},
            artifact_metas=[meta("art-file", content_type="code")],
            artifact_rows=[
                artifact_row(
                    "art-file",
                    "details.xlsx",
                    content_type="code",
                    previewable=False,
                    content_text="",
                    downloadable=False,
                )
            ],
            is_artifact_downloadable=lambda row: bool(row.get("downloadable")),
        )

        self.assertFalse(result["valid"])
        self.assertIn("file_not_downloadable", {e["code"] for e in result["errors"]})

    def test_path_traversal_is_rejected(self):
        entry = table_entry()
        entry["fallback"] = {"kind": "path", "path": "../secret.md", "required": True}
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([entry]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "medications.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-med")],
            artifact_rows=[artifact_row("art-med", "medications.md")],
        )

        self.assertFalse(result["valid"])
        self.assertIn("path_outside_output", {e["code"] for e in result["errors"]})

    def test_duplicate_primary_blocks_auto_selection(self):
        first = table_entry()
        second = chart_entry("pie")
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([first, second]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[
                {"path": "artifact_manifest.json"},
                {"path": "medications.md"},
                {"path": "chart-data.md"},
            ],
            tool_result_data={},
            artifact_metas=[meta("art-med"), meta("art-chart")],
            artifact_rows=[
                artifact_row("art-med", "medications.md"),
                artifact_row("art-chart", "chart-data.md"),
            ],
        )

        self.assertFalse(result["valid"])
        self.assertIsNone(result["primary_id"])
        self.assertIn("duplicate_primary", {e["code"] for e in result["errors"]})

    def test_row_must_match_current_session_run_path_and_meta(self):
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([table_entry()]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "medications.md"}],
            tool_result_data={},
            artifact_metas=[meta("art-other")],
            artifact_rows=[artifact_row("art-med", "medications.md")],
        )

        self.assertFalse(result["valid"])
        self.assertIn("artifact_row_missing", {e["code"] for e in result["errors"]})

    def test_artifact_metas_are_required_to_prove_current_bridge_output(self):
        result = parse_rich_artifact_manifest(
            session_id=SESSION_ID,
            run_id=RUN_ID,
            manifest_content=manifest([table_entry()]),
            sidecar_artifact={"path": "artifact_manifest.json"},
            raw_artifacts=[{"path": "artifact_manifest.json"}, {"path": "medications.md"}],
            tool_result_data={},
            artifact_metas=[],
            artifact_rows=[artifact_row("art-med", "medications.md")],
        )

        self.assertFalse(result["valid"])
        self.assertIn("artifact_row_missing", {e["code"] for e in result["errors"]})


if __name__ == "__main__":
    unittest.main()
