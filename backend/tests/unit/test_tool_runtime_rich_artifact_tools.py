from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class FakeSession:
    def __init__(self):
        self.files: dict[str, str] = {}
        self.fail_writes: set[str] = set()

    def write_text_file(self, path: str, content: str, append: bool = False):
        if path in self.fail_writes:
            return False, "forced write failure"
        if append:
            self.files[path] = self.files.get(path, "") + content
        else:
            self.files[path] = content
        return True, ""

    def delete_runtime_file(self, path: str):
        self.files.pop(path, None)
        return True, ""

    def list_directory(self, path: str, *, recursive: bool = False, max_entries: int = 200):
        base = path.rstrip("/") or "/"
        prefix = base + "/"
        entries: list[dict[str, str]] = []
        seen_dirs: set[str] = set()
        for runtime_file in sorted(self.files):
            if not runtime_file.startswith(prefix):
                continue
            relative = runtime_file[len(prefix):]
            if not relative:
                continue
            parts = relative.split("/")
            if recursive:
                for depth in range(1, len(parts)):
                    directory = "/".join(parts[:depth])
                    if directory not in seen_dirs:
                        seen_dirs.add(directory)
                        entries.append({"path": directory, "type": "dir"})
                entries.append({"path": relative, "type": "file"})
            else:
                entry = parts[0]
                if len(parts) > 1:
                    if entry in seen_dirs:
                        continue
                    seen_dirs.add(entry)
                    entries.append({"path": entry, "type": "dir"})
                else:
                    entries.append({"path": entry, "type": "file"})
            if len(entries) >= max_entries:
                break
        return True, entries[:max_entries], ""


class FakeDispatchContext:
    def __init__(self):
        self.session = FakeSession()

    def require_session(self, _reason: str):
        return self.session


def chart_args(**overrides):
    payload = {
        "artifact_type": "chart",
        "title": "药品分类统计",
        "fallback_path": "/output/medication-category-report.md",
        "fallback_markdown": "# 药品分类统计\n\n完整数据。",
        "chart": {
            "chart_kind": "bar",
            "data": [
                {"category": "抗血小板药", "value": 5},
                {"category": "降脂药", "value": 4},
            ],
            "encoding": {"x": "category", "y": "value"},
        },
    }
    payload.update(overrides)
    return payload


class TestRichArtifactTool(unittest.TestCase):
    def test_tool_schema_describes_downloadable_file_surface(self):
        from app.services.tool_runtime.rich_artifact_tools import CREATE_RICH_ARTIFACT_SCHEMA

        schema_text = json.dumps(CREATE_RICH_ARTIFACT_SCHEMA, ensure_ascii=False)

        self.assertIn("downloadable file outputs", schema_text)
        self.assertIn("CSV", schema_text)
        self.assertIn("artifact_type='file'", schema_text)
        self.assertIn("medication-details.csv", schema_text)
        self.assertIn("line for trends", schema_text)
        self.assertIn("encoding.series", schema_text)

    def test_tool_schema_accepts_safe_relative_paths_used_by_executor(self):
        from app.services.tool_runtime.rich_artifact_tools import CREATE_RICH_ARTIFACT_SCHEMA

        variants = CREATE_RICH_ARTIFACT_SCHEMA["function"]["parameters"]["oneOf"]
        document_pattern = variants[0]["properties"]["fallback_path"]["pattern"]
        file_pattern = variants[3]["properties"]["output_path"]["pattern"]

        self.assertIsNotNone(re.fullmatch(document_pattern, "reports/summary.md"))
        self.assertIsNotNone(re.fullmatch(document_pattern, "/output/reports/summary.md"))
        self.assertIsNone(re.fullmatch(document_pattern, "../summary.md"))
        self.assertIsNone(re.fullmatch(document_pattern, "/output/reports/../summary.md"))
        self.assertIsNotNone(re.fullmatch(file_pattern, "exports/medications.csv"))
        self.assertIsNotNone(re.fullmatch(file_pattern, "/output/exports/medications.csv"))
        self.assertIsNone(re.fullmatch(file_pattern, "/tmp/medications.csv"))

    def test_create_chart_writes_fallback_and_internal_manifest(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor(chart_args()).payload

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["artifact_type"], "chart")
        self.assertEqual(result["renderer"], "chart.v1")
        self.assertIn("/output/medication-category-report.md", ctx.session.files)
        manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(manifest["schema_version"], "yxdp2.rich_artifact.v1")
        self.assertEqual(manifest["producer"], "default_agent")
        self.assertEqual(manifest["primary_artifact_id"], manifest["artifacts"][0]["id"])
        entry = manifest["artifacts"][0]
        self.assertEqual(entry["role"], "primary")
        self.assertEqual(entry["fallback"]["path"], "medication-category-report.md")

    def test_rejects_text_fallback_outside_previewable_extensions(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor(chart_args(fallback_path="/output/chart-data.csv")).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "fallback_ext_unsupported")
        self.assertNotIn("/output/artifact_manifest.json", ctx.session.files)

    def test_accepts_safe_relative_output_paths(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor(chart_args(fallback_path="reports/chart.md")).payload

        self.assertTrue(result["ok"], result)
        self.assertIn("/output/reports/chart.md", ctx.session.files)
        manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(manifest["artifacts"][0]["fallback"]["path"], "reports/chart.md")

    def test_rejects_absolute_paths_outside_output(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor(chart_args(fallback_path="/tmp/chart.md")).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "path_outside_output")
        self.assertNotIn("/output/artifact_manifest.json", ctx.session.files)

    def test_rejects_sidecar_as_user_content(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor(chart_args(fallback_path="/output/artifact_manifest.json")).payload

        self.assertFalse(result["ok"])
        self.assertIn(result["error"], {"path_is_internal_sidecar", "fallback_ext_unsupported"})

    def test_rejects_quoted_chart_numbers(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        args = chart_args()
        args["chart"]["data"][0]["value"] = "5"
        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor(args).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "chart_encoding_invalid")

    def test_accepts_table_and_chart_specs_as_json_strings(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        chart_payload = chart_args()
        chart_payload["chart"] = json.dumps(chart_payload["chart"], ensure_ascii=False)

        chart_result = executor(chart_payload).payload

        self.assertTrue(chart_result["ok"], chart_result)
        chart_manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(chart_manifest["artifacts"][0]["source"]["spec"]["chart_kind"], "bar")

        table_payload = {
            "artifact_type": "table",
            "title": "药品清单",
            "fallback_path": "/output/medications.md",
            "fallback_markdown": "# 药品清单\n",
            "table": json.dumps({
                "columns": [{"key": "name", "label": "药品名称"}],
                "rows": [{"name": "阿司匹林"}],
            }, ensure_ascii=False),
        }
        table_result = executor(table_payload).payload

        self.assertTrue(table_result["ok"], table_result)
        table_manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(table_manifest["artifacts"][0]["source"]["spec"]["rows"][0]["name"], "阿司匹林")

    def test_table_rejects_undeclared_columns(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        args = {
            "artifact_type": "table",
            "title": "药品清单",
            "fallback_path": "/output/medications.md",
            "fallback_markdown": "# 药品清单\n",
            "table": {
                "columns": [{"key": "name", "label": "药品名称"}],
                "rows": [{"name": "阿司匹林", "dose": "100mg"}],
            },
        }
        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor(args).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "table_shape_invalid")

    def test_file_branch_is_download_oriented(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor({
            "artifact_type": "file",
            "title": "原始数据",
            "output_path": "/output/data.csv",
            "file_content": "name,count\nA,1\n",
        }).payload

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["renderer"], "file.v1")
        self.assertIn("/output/data.csv", ctx.session.files)
        manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(manifest["artifacts"][0]["artifact_type"], "file")
        self.assertEqual(manifest["artifacts"][0]["source"]["path"], "data.csv")

    def test_file_content_accepts_tsv(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor({
            "artifact_type": "file",
            "title": "TSV 数据",
            "output_path": "/output/data.tsv",
            "file_content": "name\tcount\nA\t1\n",
        }).payload

        self.assertTrue(result["ok"], result)
        self.assertIn("/output/data.tsv", ctx.session.files)
        manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(manifest["artifacts"][0]["source"]["path"], "data.tsv")

    def test_file_content_rejects_binary_extension(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor({
            "artifact_type": "file",
            "title": "伪 PPT",
            "output_path": "/output/deck.pptx",
            "file_content": "download the real artifact elsewhere",
        }).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "binary_extension_requires_existing_file")
        self.assertNotIn("/output/deck.pptx", ctx.session.files)
        self.assertNotIn("/output/artifact_manifest.json", ctx.session.files)

    def test_rolls_back_new_file_when_manifest_write_fails(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        ctx.session.fail_writes.add("/output/artifact_manifest.json")
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor({
            "artifact_type": "file",
            "title": "原始数据",
            "output_path": "/output/data.csv",
            "file_content": "name,count\nA,1\n",
        }).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "write_failed")
        self.assertNotIn("/output/data.csv", ctx.session.files)
        self.assertNotIn("/output/artifact_manifest.json", ctx.session.files)

    def test_file_path_requires_existing_output_file(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor({
            "artifact_type": "file",
            "title": "原始 PDF",
            "file_path": "/output/source.pdf",
        }).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "file_not_found")
        self.assertNotIn("/output/artifact_manifest.json", ctx.session.files)

    def test_file_path_existing_output_file_writes_manifest_only(self):
        from app.services.tool_runtime.rich_artifact_tools import (
            CREATE_RICH_ARTIFACT_TOOL_NAME,
            build_rich_artifact_tool_catalog,
        )

        ctx = FakeDispatchContext()
        ctx.session.files["/output/source.pdf"] = "%PDF-1.4"
        executor = build_rich_artifact_tool_catalog()[CREATE_RICH_ARTIFACT_TOOL_NAME].build_executor(None, ctx)
        result = executor({
            "artifact_type": "file",
            "title": "原始 PDF",
            "file_path": "/output/source.pdf",
        }).payload

        self.assertTrue(result["ok"], result)
        self.assertEqual(ctx.session.files["/output/source.pdf"], "%PDF-1.4")
        self.assertIn("/output/artifact_manifest.json", ctx.session.files)
        manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(manifest["artifacts"][0]["source"]["path"], "source.pdf")

    def test_redacts_large_arguments_for_observability(self):
        from app.services.tool_runtime.rich_artifact_tools import redact_create_rich_artifact_args

        redacted = redact_create_rich_artifact_args({
            **chart_args(fallback_markdown="x" * 1234),
            "file_content": "y" * 99,
        })

        self.assertEqual(redacted["fallback_markdown"], {"chars": 1234})
        self.assertEqual(redacted["file_content"], {"chars": 99})
        self.assertEqual(redacted["chart"]["data"], {"point_count": 2})

        redacted_string_specs = redact_create_rich_artifact_args({
            "table": json.dumps({"columns": [], "rows": [{"secret": "hidden"}]}, ensure_ascii=False),
            "chart": json.dumps({"chart_kind": "bar", "data": [{"category": "secret-row", "value": 1}]}, ensure_ascii=False),
        })
        self.assertEqual(redacted_string_specs["table"], {"row_count": 1})
        self.assertEqual(redacted_string_specs["chart"], {"point_count": 1})
        observed = json.dumps(redacted_string_specs, ensure_ascii=False)
        self.assertNotIn("secret", observed)
        self.assertNotIn("secret-row", observed)


if __name__ == "__main__":
    unittest.main()
