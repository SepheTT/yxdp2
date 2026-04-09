"""Tests for checkpoint_import_service — MD parser, JSON parser, preview, merge, API."""
import json
import unittest
import unittest.mock
from app.services.checkpoint_import_service import (
    ImportError,
    build_preview,
    decode_content,
    merge_imported_units,
    parse_json_import,
    parse_markdown_dsl,
)

SAMPLE_MD = """\
# 标准名称：山东省病历书写与管理基本规范 2020 版

## 入院记录
- [不合理] 规则0038｜主诉缺失
  引用：第三章第一节第2条
- [严重不合理] 规则0041｜现病史缺关键时间线
  引用：第三章第一节第5条

## 日常病程记录
- [需关注] 规则0102｜病程记录未体现病情变化
  引用：第四章第3条
"""


class TestMarkdownDSLParser(unittest.TestCase):
    """D3: Markdown DSL v1 parsing."""

    def test_normal_parse(self):
        result = parse_markdown_dsl(SAMPLE_MD)
        self.assertEqual(result["standard_name"], "山东省病历书写与管理基本规范 2020 版")
        self.assertEqual(result["source_format"], "markdown")
        self.assertEqual(len(result["categories"]), 2)

        cat0 = result["categories"][0]
        self.assertEqual(cat0["category"], "入院记录")
        self.assertEqual(len(cat0["checkpoints"]), 2)
        self.assertEqual(cat0["checkpoints"][0]["rule_ref"], "规则0038")
        self.assertEqual(cat0["checkpoints"][0]["check"], "主诉缺失")
        self.assertEqual(cat0["checkpoints"][0]["severity"], "不合理")
        self.assertEqual(cat0["checkpoints"][0]["reference"], "第三章第一节第2条")
        self.assertEqual(cat0["checkpoints"][0]["id"], "规则0038")

        self.assertEqual(cat0["checkpoints"][1]["severity"], "严重不合理")

        cat1 = result["categories"][1]
        self.assertEqual(len(cat1["checkpoints"]), 1)
        self.assertEqual(cat1["checkpoints"][0]["severity"], "需关注")

    def test_halfwidth_pipe(self):
        """Both ｜ and | should work."""
        md = "## 入院记录\n- [不合理] 规则0038|主诉缺失\n"
        result = parse_markdown_dsl(md)
        self.assertEqual(result["categories"][0]["checkpoints"][0]["rule_ref"], "规则0038")
        self.assertEqual(result["categories"][0]["checkpoints"][0]["check"], "主诉缺失")

    def test_no_rule_ref(self):
        """Checkpoint without rule_ref (no pipe)."""
        md = "## 入院记录\n- [不合理] 主诉缺失\n"
        result = parse_markdown_dsl(md)
        cp = result["categories"][0]["checkpoints"][0]
        self.assertEqual(cp["rule_ref"], "")
        self.assertEqual(cp["check"], "主诉缺失")
        self.assertTrue(cp["id"].startswith("imported_"))

    def test_severity_alias_normalisation(self):
        md = "## 入院记录\n- [严重] 严重问题\n- [建议优化] 优化建议\n- [提示] 提示内容\n- [medium] medium stuff\n"
        result = parse_markdown_dsl(md)
        cps = result["categories"][0]["checkpoints"]
        self.assertEqual(cps[0]["severity"], "严重不合理")
        self.assertEqual(cps[1]["severity"], "需关注")
        self.assertEqual(cps[2]["severity"], "需关注")
        self.assertEqual(cps[3]["severity"], "需关注")

    def test_unknown_severity_raises(self):
        md = "## 入院记录\n- [unknown] 问题\n"
        with self.assertRaises(ImportError) as ctx:
            parse_markdown_dsl(md)
        self.assertIn("无法识别的严重程度", str(ctx.exception))

    def test_empty_category_raises(self):
        md = "## \n- [不合理] 问题\n"
        with self.assertRaises(ImportError) as ctx:
            parse_markdown_dsl(md)
        self.assertIn("空的类别名", str(ctx.exception))

    def test_no_categories_raises(self):
        md = "# 标准名称：测试\n没有任何类别\n"
        with self.assertRaises(ImportError):
            parse_markdown_dsl(md)

    def test_no_checkpoints_raises(self):
        md = "## 入院记录\n没有检查点\n"
        with self.assertRaises(ImportError):
            parse_markdown_dsl(md)

    def test_reference_with_blank_line_ignored(self):
        """引用 line with blank line between is ignored."""
        md = "## 入院记录\n- [不合理] 规则0038｜主诉缺失\n\n  引用：应该被忽略\n"
        result = parse_markdown_dsl(md)
        # Blank line breaks adjacency — reference not captured
        self.assertEqual(result["categories"][0]["checkpoints"][0]["reference"], "")

    def test_reference_immediately_after(self):
        md = "## 入院记录\n- [不合理] 规则0038｜主诉缺失\n  引用：第一章\n"
        result = parse_markdown_dsl(md)
        self.assertEqual(result["categories"][0]["checkpoints"][0]["reference"], "第一章")

    def test_no_standard_name(self):
        """Missing standard name is allowed (empty string)."""
        md = "## 入院记录\n- [不合理] 问题1\n"
        result = parse_markdown_dsl(md)
        self.assertEqual(result["standard_name"], "")


class TestJSONParser(unittest.TestCase):
    """D3: JSON import parsing."""

    def test_normal_parse(self):
        data = {
            "standard_name": "测试标准",
            "categories": [{
                "category": "入院记录",
                "checkpoints": [
                    {"id": "QC-001", "check": "主诉缺失", "severity": "不合理", "rule_ref": "规则0038"},
                ],
            }],
        }
        result = parse_json_import(json.dumps(data))
        self.assertEqual(result["standard_name"], "测试标准")
        self.assertEqual(result["source_format"], "json")
        self.assertEqual(result["categories"][0]["checkpoints"][0]["id"], "QC-001")

    def test_invalid_json(self):
        with self.assertRaises(ImportError):
            parse_json_import("not json")

    def test_missing_categories(self):
        with self.assertRaises(ImportError):
            parse_json_import(json.dumps({"standard_name": "test"}))

    def test_severity_normalised(self):
        data = {
            "standard_name": "测试",
            "categories": [{
                "category": "入院记录",
                "checkpoints": [
                    {"check": "问题", "severity": "建议优化"},
                ],
            }],
        }
        result = parse_json_import(json.dumps(data))
        self.assertEqual(result["categories"][0]["checkpoints"][0]["severity"], "需关注")


class TestDecodeContent(unittest.TestCase):
    """D3: Encoding handling."""

    def test_utf8(self):
        text = "你好世界"
        decoded = decode_content(text.encode("utf-8"))
        self.assertEqual(decoded, text)

    def test_utf8_bom(self):
        text = "你好世界"
        bom_bytes = b"\xef\xbb\xbf" + text.encode("utf-8")
        decoded = decode_content(bom_bytes)
        self.assertEqual(decoded, text)

    def test_gbk_fallback(self):
        text = "你好世界"
        decoded = decode_content(text.encode("gbk"))
        self.assertEqual(decoded, text)

    def test_unsupported_encoding(self):
        with self.assertRaises(ImportError) as ctx:
            decode_content(b"\xff\xfe\x00\x00invalid")
        self.assertIn("编码不支持", str(ctx.exception))


class TestBuildPreview(unittest.TestCase):
    """D4-D6: Preview logic."""

    def _payload(self, **kw):
        base = {
            "standard_name": "测试标准",
            "source_format": "markdown",
            "categories": [{
                "category": "入院记录",
                "checkpoints": [
                    {"id": "QC-001", "check": "主诉缺失", "severity": "不合理", "rule_ref": "规则0038", "reference": ""},
                ],
            }],
        }
        base.update(kw)
        return base

    def test_basic_preview(self):
        p = build_preview(
            self._payload(),
            existing_schema=None,
            section_schema=None,
            base_version_id="ver_abc",
        )
        self.assertEqual(p["base_version_id"], "ver_abc")
        self.assertEqual(p["units_to_create"], 1)
        self.assertEqual(p["checkpoints_to_create"], 1)
        self.assertFalse(p["existing_standard"])

    def test_id_conflict_rename(self):
        existing = {
            "reasoning_units": [{
                "unit_name": "existing",
                "checkpoints": [{"id": "QC-001"}],
            }],
        }
        p = build_preview(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
            base_version_id="ver_abc",
        )
        self.assertIn("QC-001", p["id_conflicts"])
        self.assertIn("QC-001", p["id_renamed"])
        self.assertEqual(p["id_renamed"]["QC-001"], "QC-001__2")

    def test_existing_standard_detected(self):
        existing = {
            "reasoning_units": [{
                "unit_id": "u1",
                "unit_name": "existing",
                "import_meta": {"standard_name": "测试标准"},
                "checkpoints": [],
            }],
        }
        p = build_preview(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
            base_version_id="ver_abc",
        )
        self.assertTrue(p["existing_standard"])
        self.assertEqual(p["affected_unit_ids"], ["u1"])

    def test_unmapped_category_warning(self):
        """Known category but section_schema doesn't have the role."""
        p = build_preview(
            self._payload(),
            existing_schema=None,
            section_schema={"sections": [{"section_type": "orders", "semantic_roles": ["orders"]}]},
            base_version_id="ver_abc",
        )
        self.assertIn("入院记录", p["unmapped_categories"])
        self.assertTrue(any("切分方案未覆盖" in w for w in p["warnings"]))

    def test_mapped_category_no_warning(self):
        p = build_preview(
            self._payload(),
            existing_schema=None,
            section_schema={"sections": [
                {"section_type": "admission", "semantic_roles": ["admission_record"]},
            ]},
            base_version_id="ver_abc",
        )
        self.assertEqual(p["unmapped_categories"], [])

    def test_unknown_category_warning(self):
        payload = self._payload(categories=[{
            "category": "输血记录",
            "checkpoints": [{"id": "X1", "check": "问题", "severity": "不合理", "rule_ref": "", "reference": ""}],
        }])
        p = build_preview(
            payload,
            existing_schema=None,
            section_schema=None,
            base_version_id="ver_abc",
        )
        self.assertIn("输血记录", p["unmapped_categories"])
        self.assertTrue(any("未识别的文书类型" in w for w in p["warnings"]))

    def test_exceeds_checkpoint_limit(self):
        cats = [{
            "category": f"cat_{i}",
            "checkpoints": [
                {"id": f"cp_{i}_{j}", "check": "x", "severity": "不合理", "rule_ref": "", "reference": ""}
                for j in range(10)
            ],
        } for i in range(25)]
        payload = {"standard_name": "big", "source_format": "markdown", "categories": cats}
        # 25 * 10 = 250 > 200
        with self.assertRaises(ImportError) as ctx:
            build_preview(payload, existing_schema=None, section_schema=None, base_version_id="v1")
        self.assertIn("超过上限", str(ctx.exception))


class TestMergeImportedUnits(unittest.TestCase):
    """D5: Merge/replace logic."""

    def _payload(self, standard_name="测试标准"):
        return {
            "standard_name": standard_name,
            "source_format": "markdown",
            "categories": [{
                "category": "入院记录",
                "checkpoints": [
                    {"id": "QC-001", "check": "主诉缺失", "severity": "不合理", "rule_ref": "规则0038", "reference": "第一章"},
                ],
            }],
        }

    def test_append_to_empty(self):
        schema = merge_imported_units(
            self._payload(),
            existing_schema=None,
            section_schema=None,
        )
        units = schema["reasoning_units"]
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["unit_type"], "review")
        self.assertEqual(units[0]["checkpoints"][0]["source"], "imported")
        self.assertEqual(units[0]["checkpoints"][0]["rule_ref"], "规则0038")
        self.assertEqual(units[0]["checkpoints"][0]["reference"], "第一章")
        self.assertIn("import_meta", units[0])
        self.assertEqual(units[0]["import_meta"]["import_kind"], "quality_standard")
        self.assertIn("import_batch_id", units[0]["import_meta"])

    def test_append_preserves_existing(self):
        existing = {
            "reasoning_units": [
                {"unit_name": "existing_unit", "unit_type": "review", "checkpoints": [{"id": "E1"}]},
            ],
        }
        schema = merge_imported_units(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
        )
        self.assertEqual(len(schema["reasoning_units"]), 2)
        self.assertEqual(schema["reasoning_units"][0]["unit_name"], "existing_unit")

    def test_replace_standard_removes_same_standard(self):
        existing = {
            "reasoning_units": [
                {"unit_name": "manual_unit", "unit_type": "review", "checkpoints": []},
                {
                    "unit_name": "imported_old",
                    "unit_type": "review",
                    "checkpoints": [],
                    "import_meta": {"standard_name": "测试标准"},
                },
            ],
        }
        schema = merge_imported_units(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
            conflict_strategy="replace_standard",
        )
        names = [u["unit_name"] for u in schema["reasoning_units"]]
        self.assertIn("manual_unit", names)
        self.assertNotIn("imported_old", names)
        self.assertEqual(len(schema["reasoning_units"]), 2)  # manual + new imported

    def test_replace_keeps_different_standard(self):
        existing = {
            "reasoning_units": [
                {
                    "unit_name": "other_standard",
                    "unit_type": "review",
                    "checkpoints": [],
                    "import_meta": {"standard_name": "其他标准"},
                },
            ],
        }
        schema = merge_imported_units(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
            conflict_strategy="replace_standard",
        )
        self.assertEqual(len(schema["reasoning_units"]), 2)

    def test_section_selectors_mapped(self):
        section_schema = {
            "sections": [
                {"section_type": "admission", "semantic_roles": ["admission_record"]},
            ],
        }
        schema = merge_imported_units(
            self._payload(),
            existing_schema=None,
            section_schema=section_schema,
        )
        unit = schema["reasoning_units"][0]
        self.assertEqual(len(unit["section_selectors"]), 1)
        self.assertIn("admission_record", unit["section_selectors"][0]["values"])

    def test_old_version_not_mutated(self):
        """Existing schema should not be mutated."""
        existing = {
            "reasoning_units": [
                {"unit_name": "existing", "unit_type": "review", "checkpoints": []},
            ],
        }
        original_len = len(existing["reasoning_units"])
        merge_imported_units(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
        )
        self.assertEqual(len(existing["reasoning_units"]), original_len)

    def test_append_duplicate_unit_id_dedup(self):
        """P1 fix: Append same standard/category twice must produce unique unit_ids."""
        existing = merge_imported_units(
            self._payload(),
            existing_schema=None,
            section_schema=None,
        )
        # Second append of the same standard
        schema = merge_imported_units(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
            conflict_strategy="append",
        )
        unit_ids = [u["unit_id"] for u in schema["reasoning_units"]]
        # All unit_ids must be unique
        self.assertEqual(len(unit_ids), len(set(unit_ids)), f"Duplicate unit_ids: {unit_ids}")
        # Should have 2 units
        self.assertEqual(len(unit_ids), 2)

    def test_append_duplicate_unit_name_dedup(self):
        """Append same standard twice must produce unique unit_names."""
        existing = merge_imported_units(
            self._payload(),
            existing_schema=None,
            section_schema=None,
        )
        schema = merge_imported_units(
            self._payload(),
            existing_schema=existing,
            section_schema=None,
            conflict_strategy="append",
        )
        unit_names = [u["unit_name"] for u in schema["reasoning_units"]]
        self.assertEqual(len(unit_names), len(set(unit_names)), f"Duplicate unit_names: {unit_names}")

    def test_replace_standard_no_stale_unit_ids(self):
        """replace_standard removes old imported units, no stale IDs left."""
        existing = merge_imported_units(
            self._payload(),
            existing_schema=None,
            section_schema=None,
        )
        # Replace with updated version
        updated_payload = self._payload()
        updated_payload["categories"][0]["checkpoints"][0]["check"] = "更新后的检查内容"
        schema = merge_imported_units(
            updated_payload,
            existing_schema=existing,
            section_schema=None,
            conflict_strategy="replace_standard",
        )
        self.assertEqual(len(schema["reasoning_units"]), 1)
        self.assertEqual(schema["reasoning_units"][0]["checkpoints"][0]["check"], "更新后的检查内容")


class TestImportCheckpointsEndpoint(unittest.TestCase):
    """API-layer tests for import-checkpoints endpoint (mocked DB)."""

    SAMPLE_MD_CONTENT = (
        "# 标准名称：测试标准\n\n"
        "## 入院记录\n"
        "- [不合理] 规则001｜主诉缺失\n"
    )

    @unittest.mock.patch("app.api.v1.chart_studio.create_skill_version", return_value="ver_new")
    @unittest.mock.patch("app.api.v1.chart_studio.utc_now_iso", return_value="2026-04-09")
    @unittest.mock.patch("app.api.v1.chart_studio.fetch_one")
    @unittest.mock.patch("app.api.v1.chart_studio._check_skill_write_access")
    def test_confirm_rejects_cross_skill_base_version_id(
        self,
        mock_check_access,
        mock_fetch_one,
        mock_utc,
        mock_create_version,
    ):
        """P0: confirm with base_version_id belonging to a different skill must be rejected."""
        from fastapi import HTTPException
        from app.api.v1.chart_studio import import_checkpoints
        from app.schemas.chart_studio import ImportCheckpointsRequest

        mock_check_access.return_value = None

        # First call: skill lookup (skill A exists)
        # Second call: latest version for preview (not used in confirm path but called for parsing)
        # Third call: base_version_id lookup — returns None because skill_id doesn't match
        mock_fetch_one.side_effect = [
            {"skill_id": "skill_A", "skill_name": "Skill A"},  # skill lookup
            {  # latest version (for preview path, skipped in confirm)
                "skill_version_id": "ver_of_A",
                "reasoning_schema_json": None,
                "section_schema_json": None,
            },
            None,  # base_version_id lookup with AND skill_id = skill_A → not found
        ]

        payload = ImportCheckpointsRequest(
            mode="confirm",
            source_format="markdown",
            file_name="test.md",
            content=self.SAMPLE_MD_CONTENT,
            conflict_strategy="append",
            base_version_id="ver_of_B",  # belongs to skill B, not A
        )

        with self.assertRaises(HTTPException) as ctx:
            import_checkpoints("skill_A", payload, conn=None, current_user=None)

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertIn("不存在或不属于当前技能", ctx.exception.detail)

    @unittest.mock.patch("app.api.v1.chart_studio.create_skill_version", return_value="ver_new")
    @unittest.mock.patch("app.api.v1.chart_studio.utc_now_iso", return_value="2026-04-09")
    @unittest.mock.patch("app.api.v1.chart_studio.fetch_one")
    @unittest.mock.patch("app.api.v1.chart_studio._check_skill_write_access")
    def test_confirm_accepts_same_skill_base_version_id(
        self,
        mock_check_access,
        mock_fetch_one,
        mock_utc,
        mock_create_version,
    ):
        """Confirm with valid base_version_id for the same skill should succeed."""
        from app.api.v1.chart_studio import import_checkpoints
        from app.schemas.chart_studio import ImportCheckpointsRequest

        mock_check_access.return_value = None

        mock_fetch_one.side_effect = [
            {"skill_id": "skill_A", "skill_name": "Skill A"},  # skill lookup
            {  # latest version
                "skill_version_id": "ver_A1",
                "reasoning_schema_json": None,
                "section_schema_json": None,
            },
            {  # base_version_id lookup — found, belongs to skill_A
                "skill_version_id": "ver_A1",
                "reasoning_schema_json": None,
                "section_schema_json": None,
            },
        ]

        payload = ImportCheckpointsRequest(
            mode="confirm",
            source_format="markdown",
            file_name="test.md",
            content=self.SAMPLE_MD_CONTENT,
            conflict_strategy="append",
            base_version_id="ver_A1",
        )

        result = import_checkpoints("skill_A", payload, conn=None, current_user=None)
        # Should succeed — result is an ok() wrapper
        self.assertIn("imported", result.get("data", result))


class TestImportedSchemaValidateCompatibility(unittest.TestCase):
    """Verify imported schemas pass the validate endpoint's duplicate checks."""

    def _payload(self):
        return {
            "standard_name": "测试标准",
            "source_format": "markdown",
            "categories": [
                {
                    "category": "入院记录",
                    "checkpoints": [
                        {"id": "QC-001", "check": "主诉缺失", "severity": "不合理", "rule_ref": "规则0038", "reference": "第一章"},
                        {"id": "QC-002", "check": "现病史不完整", "severity": "严重不合理", "rule_ref": "规则0039", "reference": ""},
                    ],
                },
                {
                    "category": "出院记录",
                    "checkpoints": [
                        {"id": "QC-010", "check": "出院诊断缺失", "severity": "不合理", "rule_ref": "规则0100", "reference": ""},
                    ],
                },
            ],
        }

    def test_no_duplicate_unit_ids_after_double_append(self):
        """Double append must not produce duplicate unit_ids (validate would block)."""
        first = merge_imported_units(self._payload(), existing_schema=None, section_schema=None)
        second = merge_imported_units(self._payload(), existing_schema=first, section_schema=None, conflict_strategy="append")
        unit_ids = [u["unit_id"] for u in second["reasoning_units"]]
        self.assertEqual(len(unit_ids), len(set(unit_ids)))

    def test_no_duplicate_checkpoint_ids_after_double_append(self):
        """Double append must not produce duplicate checkpoint IDs."""
        first = merge_imported_units(self._payload(), existing_schema=None, section_schema=None)
        # On second import, preview renames conflicting IDs
        build_preview(
            self._payload(),
            existing_schema=first,
            section_schema=None,
            base_version_id="v1",
        )
        # After preview, IDs in payload are renamed — merge uses these
        second = merge_imported_units(self._payload(), existing_schema=first, section_schema=None, conflict_strategy="append")
        all_cp_ids: list[str] = []
        for u in second["reasoning_units"]:
            for cp in u.get("checkpoints") or []:
                all_cp_ids.append(cp["id"])
        self.assertEqual(len(all_cp_ids), len(set(all_cp_ids)), f"Duplicate checkpoint IDs: {all_cp_ids}")

    def test_replace_standard_produces_clean_schema(self):
        """replace_standard should produce schema with no duplicates."""
        first = merge_imported_units(self._payload(), existing_schema=None, section_schema=None)
        replaced = merge_imported_units(self._payload(), existing_schema=first, section_schema=None, conflict_strategy="replace_standard")
        unit_ids = [u["unit_id"] for u in replaced["reasoning_units"]]
        self.assertEqual(len(unit_ids), len(set(unit_ids)))
        all_cp_ids: list[str] = []
        for u in replaced["reasoning_units"]:
            for cp in u.get("checkpoints") or []:
                all_cp_ids.append(cp["id"])
        self.assertEqual(len(all_cp_ids), len(set(all_cp_ids)))

    def test_imported_checkpoints_have_required_fields(self):
        """Imported checkpoints must have source, rule_ref, reference."""
        schema = merge_imported_units(self._payload(), existing_schema=None, section_schema=None)
        for u in schema["reasoning_units"]:
            self.assertIn("import_meta", u)
            for cp in u.get("checkpoints") or []:
                self.assertEqual(cp["source"], "imported")
                self.assertIn("rule_ref", cp)
                self.assertIn("reference", cp)


import unittest.mock


if __name__ == "__main__":
    unittest.main()
