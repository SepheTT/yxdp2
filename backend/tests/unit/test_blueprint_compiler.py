"""Phase E: End-to-end tests for Blueprint Compiler.

Uses the stroke review YAML blueprint from the plan document as golden input.
"""
from __future__ import annotations

import unittest

from app.blueprint.compiler import compile_blueprint
from app.blueprint.parser import BlueprintParseError, parse_blueprint
from app.blueprint.validator import validate_compiled_schema

# Golden input: stroke review blueprint from plan doc §10.3
STROKE_BLUEPRINT_YAML = """\
blueprint_version: "1.0"
review_goal: 卒中住院药学点评
applies_to:
  病种: 缺血性卒中住院病例
  排除: 出血性卒中、TIA 门诊

clinical_lines:
  - name: 住院期抗栓主线与过渡
    judge: 抗栓主线是否与病因和病程阶段匹配，并完成合理过渡
    pass_when:
      - 无明确心源性证据，以抗血小板为主通常合理
      - 大血管闭塞/症状波动时，短期强化后过渡到口服可接受
    needs_plan_when:
      - 方向基本对，但转折节点写得过于模糊
    issue_when:
      - 主线明显与病因不匹配
      - 强化抗栓长期叠加且无理由
    ignore:
      - 不因未写 CHA2DS2-VASc 直接判错
      - 不因房颤筛查资料未写清就给 insufficient
    需要看的病历部分:
      必看: [医嘱单, 病程记录, 用药调整记录]
      参考: [卒中评估, 影像报告, 会诊记录]
    需要看的结构化事实:
      必看: [用药清单, 用药时间线, 用药变更记录, 卒中分型]
      参考: [房颤状态, 诊断列表, 手术/操作记录]

  - name: 出血后恢复与二级预防闭环
    applies_when:
      - 出现真实消化道出血或其他实质性出血
    judge: 是否形成停药-保护-恢复抗栓闭环，并明确责任门诊、监测和时间窗
    pass_when:
      - 及时停高风险抗栓 + PPI保护 + 明确了恢复时间窗/门槛/责任门诊
    needs_plan_when:
      - 恢复方向已写，但时间窗或稳定门槛不具体
    issue_when:
      - 真实出血后仍持续高危叠加抗栓
      - 完全没有保护与恢复思路
    ignore:
      - 活动性出血阶段暂未带抗栓出院不等于 issue
    需要看的病历部分:
      必看: [病程记录, 用药调整记录, 医嘱单, 出院小结, 护理记录]
      参考: [不良事件记录, 会诊记录, 检验报告]
    需要看的结构化事实:
      必看: [不良事件, 用药时间线, 随访计划, 出院计划, 出院带药, 用药清单]
      参考: [消化道出血事件, 卒中分型]

  - name: 调脂与出院二级预防闭环
    judge: 调脂主线及出院后二级预防闭环是否已建立
    pass_when:
      - 调脂主线站住 + 出院后用药/监测/门诊安排基本完整
    needs_plan_when:
      - 方向对，但复查时间/强化条件/门诊责任不够具体
    issue_when:
      - 缺血性卒中二级预防明显不足，无合理解释
    ignore:
      - 活动性出血阶段暂时不完整的出院带药不机械判 issue
    需要看的病历部分:
      必看: [医嘱单, 出院小结, 病程记录]
      参考: [检验报告]
    需要看的结构化事实:
      必看: [用药清单, 出院带药, 随访计划]
      参考: [检验结果, 卒中分型]
"""


class TestParser(unittest.TestCase):
    """Test blueprint YAML parsing."""

    def test_parse_stroke_blueprint(self):
        ir = parse_blueprint(STROKE_BLUEPRINT_YAML)
        self.assertEqual(ir.blueprint_version, "1.0")
        self.assertEqual(ir.review_goal, "卒中住院药学点评")
        self.assertEqual(ir.applies_to_include, "缺血性卒中住院病例")
        self.assertEqual(ir.applies_to_exclude, "出血性卒中、TIA 门诊")
        self.assertEqual(len(ir.clinical_lines), 3)

    def test_parse_clinical_line_fields(self):
        ir = parse_blueprint(STROKE_BLUEPRINT_YAML)
        line0 = ir.clinical_lines[0]
        self.assertEqual(line0.name, "住院期抗栓主线与过渡")
        self.assertEqual(len(line0.pass_when), 2)
        self.assertEqual(len(line0.issue_when), 2)
        self.assertEqual(len(line0.ignore), 2)
        self.assertIn("医嘱单", line0.sections_required)
        self.assertIn("用药清单", line0.facts_required)

    def test_parse_applies_when(self):
        ir = parse_blueprint(STROKE_BLUEPRINT_YAML)
        line1 = ir.clinical_lines[1]
        self.assertEqual(len(line1.applies_when), 1)
        self.assertIn("出现真实消化道出血", line1.applies_when[0])

    def test_parse_missing_review_goal(self):
        with self.assertRaises(BlueprintParseError):
            parse_blueprint("clinical_lines:\n  - name: test\n    judge: test")

    def test_parse_empty_clinical_lines(self):
        with self.assertRaises(BlueprintParseError):
            parse_blueprint("review_goal: test\nclinical_lines: []")

    def test_parse_invalid_yaml(self):
        with self.assertRaises(BlueprintParseError):
            parse_blueprint("{{invalid yaml")

    def test_parse_non_dict_clinical_line_raises_parse_error(self):
        """clinical_lines 内非 dict 元素应抛 BlueprintParseError（不应冒泡成 AttributeError/500）。"""
        yaml = """\
review_goal: 测试
clinical_lines:
  - just-a-string
"""
        with self.assertRaises(BlueprintParseError):
            parse_blueprint(yaml)

    def test_parse_null_clinical_line_raises_parse_error(self):
        """clinical_lines 内空项（null）同样应走 BlueprintParseError 通道。"""
        yaml = """\
review_goal: 测试
clinical_lines:
  -
"""
        with self.assertRaises(BlueprintParseError):
            parse_blueprint(yaml)


class TestCompiler(unittest.TestCase):
    """Test BlueprintIR → reasoning_schema compilation."""

    def setUp(self):
        self.ir = parse_blueprint(STROKE_BLUEPRINT_YAML)
        self.result = compile_blueprint(self.ir)

    def test_unit_count(self):
        self.assertEqual(self.result.unit_count, 3)
        self.assertEqual(len(self.result.reasoning_schema["reasoning_units"]), 3)

    def test_checkpoint_count(self):
        self.assertEqual(self.result.checkpoint_count, 3)

    def test_clinical_intent(self):
        self.assertEqual(self.result.clinical_intent, "卒中住院药学点评")

    def test_unit_names(self):
        names = [u["unit_name"] for u in self.result.reasoning_schema["reasoning_units"]]
        self.assertIn("住院期抗栓主线与过渡", names)
        self.assertIn("出血后恢复与二级预防闭环", names)
        self.assertIn("调脂与出院二级预防闭环", names)

    def test_unit_ids_unique(self):
        ids = [u["unit_id"] for u in self.result.reasoning_schema["reasoning_units"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_all_units_are_review_type(self):
        for u in self.result.reasoning_schema["reasoning_units"]:
            self.assertEqual(u["unit_type"], "review")

    def test_task_template_contains_judge(self):
        unit0 = self.result.reasoning_schema["reasoning_units"][0]
        self.assertIn("抗栓主线是否与病因和病程阶段匹配", unit0["task_template"])
        self.assertIn("[pass]", unit0["task_template"])
        self.assertIn("[needs_plan]", unit0["task_template"])
        self.assertIn("[issue]", unit0["task_template"])
        self.assertIn("[insufficient]", unit0["task_template"])

    def test_policy_notes_contains_ignore(self):
        unit0 = self.result.reasoning_schema["reasoning_units"][0]
        self.assertIn("CHA2DS2-VASc", unit0["policy_notes"])

    def test_section_selectors_mapped(self):
        """每个 required role 独立一个 selector（role-wise AND），带 display_name。"""
        unit0 = self.result.reasoning_schema["reasoning_units"][0]
        selectors = unit0["section_selectors"]
        req_sel = [s for s in selectors if s.get("required")]

        # 医嘱单 → orders，病程记录 → daily_progress_note 必须各占一个 selector
        req_roles = [s["values"][0] for s in req_sel]
        self.assertIn("orders", req_roles)
        self.assertIn("daily_progress_note", req_roles)

        # 每个 required selector 只承载一个 role（role-wise AND）
        for s in req_sel:
            self.assertEqual(len(s["values"]), 1, f"required selector must carry one role, got {s}")

        # display_name 必须带上原始中文名，方便 runtime 回溯给医生
        orders_sel = [s for s in req_sel if s["values"] == ["orders"]][0]
        self.assertEqual(orders_sel.get("display_name"), "医嘱单")
        prog_sel = [s for s in req_sel if s["values"] == ["daily_progress_note"]][0]
        self.assertEqual(prog_sel.get("display_name"), "病程记录")

    def test_fact_selectors_mapped(self):
        unit0 = self.result.reasoning_schema["reasoning_units"][0]
        selectors = unit0["fact_selectors"]
        paths = [s["path"] for s in selectors]
        self.assertIn("patient_facts.medications", paths)
        self.assertIn("patient_facts.medication_timeline", paths)
        self.assertIn("clinical_facts.clinical_typing.stroke_type", paths)

    def test_precondition_on_bleed_unit(self):
        """Bleed unit should have gi_bleeding_event precondition."""
        units = self.result.reasoning_schema["reasoning_units"]
        bleed_unit = [u for u in units if "出血" in u["unit_name"]][0]
        self.assertIn("preconditions", bleed_unit)
        pc = bleed_unit["preconditions"][0]
        self.assertEqual(pc["path"], "clinical_facts.clinical_typing.gi_bleeding_event")
        self.assertEqual(pc["operator"], "truthy")
        self.assertEqual(pc["on_high_confidence_fail"], "na")
        self.assertEqual(pc["on_low_confidence_fail"], "skipped")

    def test_no_precondition_on_non_conditional_units(self):
        units = self.result.reasoning_schema["reasoning_units"]
        non_bleed = [u for u in units if "出血" not in u["unit_name"]]
        for u in non_bleed:
            self.assertNotIn("preconditions", u)

    def test_completion_policy(self):
        for u in self.result.reasoning_schema["reasoning_units"]:
            cp = u["completion_policy"]
            self.assertTrue(cp["all_checkpoints_required"])
            self.assertTrue(cp["allow_insufficient_info"])


class TestValidator(unittest.TestCase):
    """Test compiled schema validation."""

    def test_valid_schema_no_errors(self):
        ir = parse_blueprint(STROKE_BLUEPRINT_YAML)
        result = compile_blueprint(ir)
        errors = validate_compiled_schema(result.reasoning_schema)
        self.assertEqual(errors, [], f"Unexpected validation errors: {errors}")

    def test_missing_units(self):
        errors = validate_compiled_schema({"reasoning_units": []})
        self.assertTrue(any("non-empty" in e for e in errors))

    def test_duplicate_unit_id(self):
        schema = {
            "reasoning_units": [
                {"unit_id": "dup", "unit_name": "a", "checkpoints": [{"id": "c1"}]},
                {"unit_id": "dup", "unit_name": "b", "checkpoints": [{"id": "c2"}]},
            ]
        }
        errors = validate_compiled_schema(schema)
        self.assertTrue(any("duplicate" in e for e in errors))

    def test_invalid_fact_root(self):
        schema = {
            "reasoning_units": [{
                "unit_id": "u1", "unit_name": "n",
                "checkpoints": [{"id": "c1"}],
                "fact_selectors": [{"path": "bad_root.field", "alias": "f"}],
            }]
        }
        errors = validate_compiled_schema(schema)
        self.assertTrue(any("unknown fact path" in e for e in errors))


class TestWarnings(unittest.TestCase):
    """Test warning generation for unmapped terms."""

    def test_unmapped_section_produces_warning(self):
        yaml = """\
review_goal: 测试
clinical_lines:
  - name: 测试线
    judge: 测试判断
    需要看的病历部分:
      必看: [不存在的病历类型]
"""
        ir = parse_blueprint(yaml)
        result = compile_blueprint(ir)
        self.assertTrue(any("未映射" in w for w in result.warnings))

    def test_unmapped_fact_produces_warning(self):
        yaml = """\
review_goal: 测试
clinical_lines:
  - name: 测试线
    judge: 测试判断
    需要看的结构化事实:
      必看: [不存在的事实类型]
"""
        ir = parse_blueprint(yaml)
        result = compile_blueprint(ir)
        self.assertTrue(any("未映射" in w for w in result.warnings))


class TestPreconditionCompilation(unittest.TestCase):
    """applies_when 的两种写法：结构化 dict（长期）+ 自然语言字面匹配（兼容）。"""

    def _compile_one_line(self, applies_when_yaml: str, *, active_contract_ids=None) -> dict:
        yaml = f"""\
review_goal: 测试
clinical_lines:
  - name: 出血单
    judge: j
    applies_when:
{applies_when_yaml}
"""
        ir = parse_blueprint(yaml)
        result = compile_blueprint(ir, active_contract_ids=active_contract_ids)
        return result.reasoning_schema["reasoning_units"][0], result.warnings

    # --- 结构化写法 ---
    def test_structured_truthy_compiles_directly(self):
        unit, warnings = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.gi_bleeding_event\n"
            "        op: truthy\n"
        )
        self.assertIn("preconditions", unit)
        pc = unit["preconditions"][0]
        self.assertEqual(pc["path"], "clinical_facts.clinical_typing.gi_bleeding_event")
        self.assertEqual(pc["operator"], "truthy")
        # defaults
        self.assertEqual(pc["on_high_confidence_fail"], "na")
        self.assertEqual(pc["on_low_confidence_fail"], "skipped")
        self.assertTrue(pc.get("reason_code"))

    def test_structured_equals_with_value(self):
        unit, _warn = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.af_present\n"
            "        op: equals\n"
            "        value: \"yes\"\n"
        )
        pc = unit["preconditions"][0]
        self.assertEqual(pc["operator"], "equals")
        self.assertEqual(pc.get("value"), "yes")

    def test_structured_typo_in_on_confidence_fail_warns_and_falls_back(self):
        """拼错 on_*_confidence_fail（如 skippped）不能直接透传 —— runtime 会把未知
        status 降级成 'error'，让条件不满足伪装成执行故障。"""
        unit, warnings = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.gi_bleeding_event\n"
            "        op: truthy\n"
            "        on_high_confidence_fail: skippped\n"  # typo
        )
        pc = unit["preconditions"][0]
        self.assertTrue(
            any("skippped" in w or "on_high_confidence_fail" in w for w in warnings),
            f"expected warning about typo, got {warnings}",
        )
        self.assertEqual(pc["on_high_confidence_fail"], "na")

    def test_structured_invalid_on_fail_enum_rejected(self):
        """允许的是 {na, skipped, insufficient}；其他值（即使拼写正确）也应 warning 回退。"""
        unit, warnings = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.gi_bleeding_event\n"
            "        op: truthy\n"
            "        on_low_confidence_fail: pass\n"
        )
        pc = unit["preconditions"][0]
        self.assertTrue(any("on_low_confidence_fail" in w or "pass" in w for w in warnings))
        self.assertEqual(pc["on_low_confidence_fail"], "skipped")

    def test_structured_allowed_on_fail_enum_kept(self):
        """insufficient 也是合法值。"""
        unit, warnings = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.gi_bleeding_event\n"
            "        op: truthy\n"
            "        on_high_confidence_fail: insufficient\n"
        )
        pc = unit["preconditions"][0]
        self.assertEqual(pc["on_high_confidence_fail"], "insufficient")
        self.assertFalse(
            any("on_high_confidence_fail" in w for w in warnings),
            f"should not warn for valid enum value, got {warnings}",
        )

    def test_structured_custom_reason_code_and_fail_modes(self):
        unit, _warn = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.gi_bleeding_event\n"
            "        op: truthy\n"
            "        on_high_confidence_fail: skipped\n"
            "        on_low_confidence_fail: na\n"
            "        reason_code: custom_code\n"
        )
        pc = unit["preconditions"][0]
        self.assertEqual(pc["on_high_confidence_fail"], "skipped")
        self.assertEqual(pc["on_low_confidence_fail"], "na")
        self.assertEqual(pc["reason_code"], "custom_code")

    def test_structured_missing_path_warns_and_skips(self):
        _unit, warnings = self._compile_one_line(
            "      - op: truthy\n"
        )
        self.assertTrue(any("path" in w for w in warnings),
                        f"expected a warning about missing path, got {warnings}")

    def test_structured_contains_without_value_warns_and_skips(self):
        """`contains` 无 value → runtime 会用 '' 比对，空字符串 in 任何非空串 == True，
        本该条件触发的 unit 反而无条件跑。必须 compile-time 拒绝。"""
        unit, warnings = self._compile_one_line(
            "      - path: patient_facts.medications\n"
            "        op: contains\n"
        )
        self.assertTrue(any("value" in w for w in warnings),
                        f"expected warning about missing value, got {warnings}")
        self.assertNotIn("preconditions", unit)

    def test_structured_equals_without_value_warns_and_skips(self):
        unit, warnings = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.af_present\n"
            "        op: equals\n"
        )
        self.assertTrue(any("value" in w for w in warnings))
        self.assertNotIn("preconditions", unit)

    def test_structured_not_equals_without_value_warns_and_skips(self):
        unit, warnings = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.af_present\n"
            "        op: not_equals\n"
        )
        self.assertTrue(any("value" in w for w in warnings))
        self.assertNotIn("preconditions", unit)

    def test_structured_truthy_does_not_require_value(self):
        """truthy 不应该因为没有 value 就被拒 — 只有 equals/not_equals/contains 才要。"""
        unit, warnings = self._compile_one_line(
            "      - path: clinical_facts.clinical_typing.gi_bleeding_event\n"
            "        op: truthy\n"
        )
        self.assertIn("preconditions", unit, f"warnings={warnings}")

    def test_structured_unknown_op_warns_and_skips(self):
        unit, warnings = self._compile_one_line(
            "      - path: patient_facts.medications\n"
            "        op: greater_than\n"
        )
        self.assertTrue(any("greater_than" in w or "op" in w.lower() for w in warnings),
                        f"expected warning about unknown op, got {warnings}")
        self.assertNotIn("preconditions", unit)

    def test_structured_rejects_unknown_fact_path(self):
        """结构化 precondition 也要被 fact path 白名单挡下，和 fact_selectors 一致。"""
        _unit, warnings = self._compile_one_line(
            "      - path: patient_facts.not_a_real_field\n"
            "        op: truthy\n"
        )
        self.assertTrue(any("not_a_real_field" in w for w in warnings),
                        f"expected warning flagging phantom path, got {warnings}")

    def test_structured_pharmacy_path_requires_pharmacy_contract(self):
        unit, warnings = self._compile_one_line(
            "      - path: patient_facts.pharmacy_core.missingness\n"
            "        op: truthy\n"
        )
        self.assertNotIn("preconditions", unit)
        self.assertTrue(any("pharmacy_core" in w for w in warnings), f"warnings={warnings}")

        pharmacy_unit, pharmacy_warnings = self._compile_one_line(
            "      - path: patient_facts.pharmacy_core.missingness\n"
            "        op: truthy\n",
            active_contract_ids=["pharmacy_l1_core_v0_contract"],
        )
        self.assertIn("preconditions", pharmacy_unit, f"warnings={pharmacy_warnings}")
        self.assertEqual(
            pharmacy_unit["preconditions"][0]["path"],
            "patient_facts.pharmacy_core.missingness",
        )

    # --- 自然语言写法：归一化后字面匹配 ---
    def test_nl_trailing_punctuation_still_matches(self):
        """'出现真实消化道出血或其他实质性出血。' 加了句号也应命中字典。"""
        unit, warnings = self._compile_one_line(
            "      - 出现真实消化道出血或其他实质性出血。\n"
        )
        self.assertIn("preconditions", unit, f"warnings={warnings}")
        self.assertEqual(
            unit["preconditions"][0]["path"],
            "clinical_facts.clinical_typing.gi_bleeding_event",
        )

    def test_nl_extra_whitespace_still_matches(self):
        unit, _warn = self._compile_one_line(
            "      - '  出现真实消化道出血或其他实质性出血  '\n"
        )
        self.assertIn("preconditions", unit)

    def test_nl_unknown_phrase_still_warns(self):
        unit, warnings = self._compile_one_line(
            "      - 完全无法识别的条件\n"
        )
        self.assertNotIn("preconditions", unit)
        self.assertTrue(any("未映射" in w or "completely" in w.lower() or "applies_when" in w for w in warnings),
                        f"expected warning about unmapped condition, got {warnings}")


class TestUnitIdCollision(unittest.TestCase):
    """unit_id 必须让 slug 相同的短名区分开，但非碰撞的条目要保留稳定 id
    以免让跨版本 snapshot diff 假阳（`diff_reasoning_schemas` 按 unit_id 匹配）。
    """

    def _unit_ids(self, line_names: list[str]) -> list[str]:
        body = "\n".join(f"  - name: {n}\n    judge: j" for n in line_names)
        ir = parse_blueprint(f"review_goal: g\nclinical_lines:\n{body}\n")
        result = compile_blueprint(ir)
        return [u["unit_id"] for u in result.reasoning_schema["reasoning_units"]]

    def test_short_name_collision_disambiguated_on_compile(self):
        """A/B、A-B、A B 在 slug 都塌成 a_b — 仅当同一蓝图里真的撞了才加 hash。"""
        ids = self._unit_ids(["A/B", "A-B", "A B"])
        self.assertEqual(len(set(ids)), 3, f"expected 3 distinct ids, got {ids}")

    def test_non_colliding_names_keep_stable_id(self):
        """slug 不重复时不加 hash —— 跨补丁 snapshot diff 按 unit_id 匹配，加 hash
        会让未变更的 unit 全部变成 removed+added。
        """
        ids = self._unit_ids(["抗栓主线", "调脂闭环"])
        for uid in ids:
            # 稳定形态：goal_slug + '_' + name_slug，无 hash 后缀
            self.assertNotRegex(
                uid, r"_[0-9a-f]{4}$",
                f"unit_id 不该挂 hash 后缀（只有碰撞才应加）: {uid}",
            )

    def test_identical_input_is_deterministic(self):
        ids_first = self._unit_ids(["同名A", "同名B"])
        ids_second = self._unit_ids(["同名A", "同名B"])
        self.assertEqual(ids_first, ids_second)

    def test_long_non_colliding_names_keep_legacy_hash_suffix(self):
        """pre-patch 对长 id（>60 char）会挂 6 位 hash 后缀；这个格式必须保留，
        否则跨补丁 snapshot diff 会假阳。Hash 用的是 slug 本身（不是 raw text）。"""
        import hashlib

        from app.blueprint.compiler import _make_unit_id, _slugify

        goal = "g" * 50
        name = "a" * 30
        uid = _make_unit_id(goal, name)

        slug = f"{_slugify(goal)}_{_slugify(name)}"
        self.assertGreater(len(slug), 60, "测试前置条件：slug 必须 >60 才覆盖到被测分支")

        expected_suffix = hashlib.md5(slug.encode()).hexdigest()[:6]
        self.assertTrue(
            uid.endswith(f"_{expected_suffix}"),
            f"历史格式：slug[:53] + '_' + md5(slug)[:6]，实际 {uid}",
        )
        self.assertEqual(len(uid), 60)

    def test_two_distinct_long_names_do_not_collapse(self):
        """两个只在末尾字符不同的长名必须拿到不同 unit_id。
        之前的 slug[:60] 截断会让它们塌到同一个 id。"""
        from app.blueprint.compiler import _make_unit_id

        goal = "g" * 50
        uid_uv = _make_unit_id(goal, "a" * 20 + "UV")
        uid_wx = _make_unit_id(goal, "a" * 20 + "WX")
        self.assertNotEqual(uid_uv, uid_wx, "long names collapsed via truncation")
        self.assertLessEqual(len(uid_uv), 60)
        self.assertLessEqual(len(uid_wx), 60)

    def test_long_colliding_names_still_disambiguated(self):
        """长 goal + 同一 slug 的碰撞场景下仍要区分开。"""
        from app.blueprint.compiler import _make_unit_id

        goal = "g" * 80
        uid_slash = _make_unit_id(goal, "A/B", disambiguate=True)
        uid_dash = _make_unit_id(goal, "A-B", disambiguate=True)
        self.assertNotEqual(uid_slash, uid_dash)
        self.assertLessEqual(len(uid_slash), 60)
        self.assertLessEqual(len(uid_dash), 60)

    def test_long_and_colliding_names_pass_validator_together(self):
        """端到端守护：蓝图里既有两条只差末尾字符的长名、又有 slug 碰撞的短名，
        跑 compile_blueprint + validate_compiled_schema 应完全没有 duplicate_unit_id。"""
        long_prefix = "第一条极长临床线名" + "再写一些字" * 10  # 中文字符拉长到 >60
        yaml = f"""\
review_goal: 测试碰撞
clinical_lines:
  - name: {long_prefix}UV
    judge: j1
  - name: {long_prefix}WX
    judge: j2
  - name: A/B
    judge: j3
  - name: A-B
    judge: j4
"""
        ir = parse_blueprint(yaml)
        result = compile_blueprint(ir)
        ids = [u["unit_id"] for u in result.reasoning_schema["reasoning_units"]]

        self.assertEqual(len(set(ids)), 4, f"unit_ids collided: {ids}")
        for uid in ids:
            self.assertLessEqual(len(uid), 60, f"unit_id too long: {uid}")

        errors = validate_compiled_schema(result.reasoning_schema)
        self.assertFalse(
            any("duplicate" in e for e in errors),
            f"validator should not see duplicates, errors={errors}",
        )


class TestMappingConsistency(unittest.TestCase):
    """Mappings must only reference identifiers the runtime actually produces.

    Source of truth is the section preset + extractor schema, not the compiler.
    """

    def _load_preset_roles(self) -> set[str]:
        import json
        from pathlib import Path

        preset = Path(__file__).resolve().parents[2] / (
            "app/chart_platform/presets/sections/inpatient_cn_base_v1.json"
        )
        data = json.loads(preset.read_text(encoding="utf-8"))
        roles: set[str] = set()
        for sec in data.get("sections") or []:
            for r in sec.get("semantic_roles") or []:
                roles.add(str(r))
        return roles

    def test_section_name_map_values_are_real_preset_roles(self):
        """SECTION_NAME_MAP 的右侧必须全部是真实 preset 的 semantic_role。"""
        from app.blueprint.mappings import SECTION_NAME_MAP

        preset_roles = self._load_preset_roles()
        invented = set(SECTION_NAME_MAP.values()) - preset_roles
        self.assertFalse(
            invented,
            f"SECTION_NAME_MAP 不能发明新 role 来倒逼 runtime 适配。phantom roles = {sorted(invented)}",
        )

    def test_phantom_section_names_removed(self):
        """phantom role 对应的中文别名应被删除，不留 mapping 欺骗 compiler。"""
        from app.blueprint.mappings import SECTION_NAME_MAP

        for name in ("用药调整记录", "卒中评估", "会诊记录", "不良事件记录"):
            self.assertNotIn(name, SECTION_NAME_MAP)

    def test_imaging_and_lab_retargeted_to_diagnostic_report(self):
        """影像报告/检验报告在当前 preset 里都归在 diagnostic_report。"""
        from app.blueprint.mappings import SECTION_NAME_MAP

        self.assertEqual(SECTION_NAME_MAP.get("影像报告"), "diagnostic_report")
        self.assertEqual(SECTION_NAME_MAP.get("检验报告"), "diagnostic_report")

    def test_fact_name_map_has_no_phantom_paths(self):
        """FACT_NAME_MAP 不能指向 extractor 当前不产出的 path。"""
        from app.blueprint.mappings import FACT_NAME_MAP

        for bad_name in ("出院计划", "并发症"):
            self.assertNotIn(bad_name, FACT_NAME_MAP)

    def test_fact_name_map_keeps_real_paths(self):
        from app.blueprint.mappings import FACT_NAME_MAP

        self.assertEqual(FACT_NAME_MAP.get("用药时间线"), "patient_facts.medication_timeline")
        self.assertEqual(FACT_NAME_MAP.get("用药清单"), "patient_facts.medications")
        self.assertEqual(FACT_NAME_MAP.get("卒中分型"), "clinical_facts.clinical_typing.stroke_type")

    def test_validator_role_set_matches_preset(self):
        """validator 的已知 role 集必须覆盖 preset 真实输出的 role，不能 drift。"""
        from app.blueprint.validator import _KNOWN_SEMANTIC_ROLES

        preset_roles = self._load_preset_roles()
        missing = preset_roles - set(_KNOWN_SEMANTIC_ROLES)
        self.assertFalse(
            missing,
            f"validator 缺了 preset 里真实存在的 role: {sorted(missing)}",
        )

    def test_validator_rejects_unknown_full_fact_path(self):
        """validator 必须校验完整 fact path，不是只看 root。"""
        from app.blueprint.validator import validate_compiled_schema

        schema = {
            "reasoning_units": [{
                "unit_id": "u1", "unit_name": "n",
                "checkpoints": [{"id": "c1"}],
                "fact_selectors": [
                    {"path": "patient_facts.this_key_does_not_exist", "alias": "x"},
                ],
            }]
        }
        errors = validate_compiled_schema(schema)
        self.assertTrue(
            any("this_key_does_not_exist" in e or "unknown fact path" in e for e in errors),
            f"未知 patient_facts.<key> 必须被 validator 挡下，实际 errors={errors}",
        )

    def test_validator_accepts_known_full_fact_paths(self):
        """真实 extractor 产出的 fact path 要能通过 validator。"""
        from app.blueprint.validator import validate_compiled_schema

        schema = {
            "reasoning_units": [{
                "unit_id": "u1", "unit_name": "n",
                "checkpoints": [{"id": "c1"}],
                "fact_selectors": [
                    {"path": "patient_facts.medication_timeline", "alias": "t"},
                    {"path": "patient_facts.discharge_medications", "alias": "dm"},
                    {"path": "clinical_facts.clinical_typing.stroke_type", "alias": "st"},
                ],
            }]
        }
        errors = validate_compiled_schema(schema)
        self.assertEqual(errors, [])


class TestBlueprintCompileEndpoint(unittest.TestCase):
    """API-layer tests for POST /api/v1/chart-studio/blueprint/compile."""

    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.v1.chart_studio import router as chart_studio_router
        from app.api.deps import get_current_user, get_db
        from app.schemas.auth import CurrentUser

        self.app = FastAPI()
        self.app.include_router(chart_studio_router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)

        self._member = CurrentUser(
            user_id="member-1", role="member", display_name="Member",
            auth_method="test", department=None, is_department_head=False,
        )
        self._viewer = CurrentUser(
            user_id="viewer-1", role="viewer", display_name="Viewer",
            auth_method="test", department=None, is_department_head=False,
        )
        self.app.dependency_overrides[get_db] = lambda: None

    def _authed(self):
        from app.api.deps import get_current_user
        self.app.dependency_overrides[get_current_user] = lambda: self._member

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def test_viewer_role_rejected_with_403(self):
        """require_role('member') 应挂在路由上：viewer 身份必须被 403 拒绝。"""
        from app.api.deps import get_current_user
        self.app.dependency_overrides[get_current_user] = lambda: self._viewer
        resp = self.client.post(
            "/api/v1/chart-studio/blueprint/compile",
            json={"blueprint_yaml": "review_goal: x\nclinical_lines:\n  - name: n\n    judge: j"},
        )
        self.assertEqual(resp.status_code, 403, f"expected 403, got {resp.status_code}: {resp.text[:200]}")

    def test_malformed_clinical_line_returns_422(self):
        """parser 层 BlueprintParseError 应落到 422。"""
        self._authed()
        resp = self.client.post(
            "/api/v1/chart-studio/blueprint/compile",
            json={"blueprint_yaml": "review_goal: x\nclinical_lines:\n  - just-a-string"},
        )
        self.assertEqual(resp.status_code, 422, f"got {resp.status_code}: {resp.text[:200]}")

    def test_duplicate_unit_id_fails_compilation_with_422(self):
        """validator 硬错（重复 unit_id）应返 422，不应降级成 warning + 200。"""
        self._authed()
        yaml = """\
review_goal: 测试
clinical_lines:
  - name: 同名线
    judge: 判断 A
  - name: 同名线
    judge: 判断 B
"""
        resp = self.client.post(
            "/api/v1/chart-studio/blueprint/compile",
            json={"blueprint_yaml": yaml},
        )
        self.assertEqual(resp.status_code, 422, f"got {resp.status_code}: {resp.text[:200]}")
        self.assertIn("duplicate", resp.text.lower())

    def test_compile_endpoint_threads_active_contract_ids_to_preconditions(self):
        self._authed()
        yaml = """\
review_goal: 药学检查
clinical_lines:
  - name: 缺失肾功能时阻断
    judge: 判断是否缺少肾功能
    applies_when:
      - path: patient_facts.pharmacy_core.missingness
        op: truthy
"""
        resp = self.client.post(
            "/api/v1/chart-studio/blueprint/compile",
            json={
                "blueprint_yaml": yaml,
                "active_contract_ids": ["pharmacy_l1_core_v0_contract"],
            },
        )

        self.assertEqual(resp.status_code, 200, f"got {resp.status_code}: {resp.text[:200]}")
        payload = resp.json()["data"]
        unit = payload["reasoning_schema"]["reasoning_units"][0]
        self.assertEqual(
            unit["preconditions"][0]["path"],
            "patient_facts.pharmacy_core.missingness",
        )


if __name__ == "__main__":
    unittest.main()
