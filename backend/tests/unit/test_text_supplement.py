from __future__ import annotations
import copy
import unittest
from pydantic import ValidationError
from app.services.text_supplement_contract import *
from app.services.text_supplement_service import state_for, version_manifest


def ir():
    return {
        "parse_run_id": "p1",
        "ir_hash": "hash",
        "blocks": [
            {
                "block_id": "a",
                "text": "正文😀【禁",
                "page_no": 1,
                "page_order_index": 1,
                "block_kind": "paragraph",
                "role_hint": "body",
                "source_ref": {"source_type": "mineru_document_block"},
            },
            {
                "block_id": "b",
                "text": "忌】后文保留",
                "page_no": 1,
                "page_order_index": 2,
                "block_kind": "paragraph",
                "role_hint": "body",
                "source_ref": {"source_type": "mineru_document_block"},
            },
        ],
        "tables": [],
        "figures": [],
    }


def operation(base=None, text="补录", kind="insert_missing_lines", seq=0):
    base = base or ir()
    units = units_for_page(base, 1)
    return {
        "base": {},
        "page_no": 1,
        "operation_kind": kind,
        "text": text,
        "anchor": {
            "relation": "after",
            "anchor_unit_id": "a",
            "anchor_hash": units[0]["block_hash"],
            "next_unit_id": "b",
            "next_unit_hash": units[1]["block_hash"],
            "sequence": seq,
        },
        "ranges": [],
        "comparison_regions": [{"bbox": [1, 1, 100, 100]}],
        "bbox_space": BBOX_SPACE,
        "small_scope_ack": False,
        "operation_id": "draft:1",
        "draft_id": "draft",
        "revision": 1,
        "confirmation_receipt": {"schema_version": CONFIRMATION_SCHEMA},
    }


def range_for(base, unit, start, end):
    u = next(x for x in units_for_page(base, 1) if x["unit_id"] == unit)
    return {
        "unit_id": unit,
        "start": start,
        "end": end,
        "expected_text": u["text"][start:end],
        "text_hash": u["text_hash"],
        "block_hash": u["block_hash"],
    }


class TextSupplementContractTests(unittest.TestCase):
    def test_json_cannot_self_confirm(self):
        fields = {
            "status": "active",
            "approved": True,
            "confirmer_type": "claude_proxy",
            "confirmation_receipt": {},
            "authorized_by": "admin",
            "confirmed_at": "now",
        }
        for k, v in fields.items():
            with self.subTest(k=k), self.assertRaises(ValidationError):
                DraftInput.model_validate({k: v})

    def test_legacy_bbox_normalizes_without_accepting_authority(self):
        p = operation()
        p = {k: v for k, v in p.items() if k in DraftInput.model_fields}
        p["base"] = {
            "file_id": "f",
            "source_file_sha256": "s",
            "base_parse_run_id": "p",
            "base_projection_id": "v",
            "base_document_ir_hash": "h",
            "raw_artifact_hash": "r",
        }
        p.pop("comparison_regions")
        p["bbox"] = [1, 1, 100, 100]
        normalized = DraftInput.model_validate(p).model_dump()
        self.assertEqual(normalized["comparison_regions"], [{"bbox": [1, 1, 100, 100], "range_index": None}])
        self.assertNotIn("bbox", normalized)
        with self.assertRaises(ValidationError):
            DraftInput.model_validate({**p, "status": "confirmed"})
        with self.assertRaises(ValidationError):
            DraftInput.model_validate({**p, "comparison_regions": [{"bbox": [2, 2, 90, 90]}]})

    def test_exact_whitespace_and_unicode_codepoints(self):
        base = ir()
        base["blocks"][0]["text"] = " 空 😀\n正文 "
        u = units_for_page(base, 1)[0]
        self.assertEqual(u["text"], " 空 😀\n正文 ")
        p = operation(base, text="禁")
        p["anchor"] = None
        p["operation_kind"] = "correct_text"
        p["ranges"] = [range_for(base, "a", 3, 4)]
        result = apply_operations(base, [p])
        self.assertEqual(result["blocks"][0]["text"], " 空 禁\n正文 ")
        self.assertEqual(base["blocks"][0]["text"], " 空 😀\n正文 ")

    def test_between_uses_after_and_next(self):
        p = operation()
        validate_operation(ir(), p)
        p["anchor"]["next_unit_id"] = None
        with self.assertRaisesRegex(SupplementError, "gap_not_canonical"):
            validate_operation(ir(), p)

    def test_margins_not_anchors(self):
        base = ir()
        base["blocks"][0]["role_hint"] = "header"
        with self.assertRaises(SupplementError):
            validate_operation(base, operation())

    def test_unknown_coordinates_not_drawn(self):
        base = ir()
        base["blocks"][0]["bbox"] = [1, 1, 99, 99]
        base["blocks"][0]["bbox_space"] = "mineru_normalized_1000"
        self.assertIsNone(units_for_page(base, 1)[0]["bbox"])

    def test_empty_page_requires_file_replacement(self):
        base = ir()
        base["blocks"] = []
        with self.assertRaisesRegex(SupplementError, "without_body"):
            validate_operation(base, operation())

    def test_insert_order_and_no_base_mutation(self):
        base = ir()
        p = operation()
        q = operation(text="第二", seq=1)
        q["operation_id"] = "q:1"
        result = apply_operations(base, [q, p])
        self.assertEqual([x["text"] for x in result["blocks"]], ["正文😀【禁", "补录", "第二", "忌】后文保留"])
        self.assertNotIn(MANIFEST_KEY, base)

    def test_second_edit_keeps_zero_based_first_unit_in_reading_order(self):
        result = apply_operations(ir(), [operation()])
        units = units_for_page(result, 1)
        self.assertEqual([u["text"] for u in units], ["正文😀【禁", "补录", "忌】后文保留"])
        self.assertEqual([u["page_order_index"] for u in units], [0, 1, 2])
        second = operation(result)
        second["anchor"].update(next_unit_id=units[1]["unit_id"], next_unit_hash=units[1]["block_hash"])
        validate_operation(result, second)

    def test_insert_on_table_only_continuation_page_is_preserved(self):
        base = ir()
        base["blocks"] = []
        base["tables"] = [
            {
                "table_id": "t",
                "page_no": 1,
                "page_numbers": [1, 2],
                "page_order_index": 0,
                "order_index": 100000,
                "page_order_index_by_page": {"1": 0, "2": 0},
            }
        ]
        unit = units_for_page(base, 2)[0]
        p = operation()
        p["page_no"] = 2
        p["anchor"] = {
            "relation": "after",
            "anchor_unit_id": "t",
            "anchor_hash": unit["block_hash"],
            "next_unit_id": None,
            "next_unit_hash": None,
            "sequence": 0,
        }
        result = apply_operations(base, [p])
        self.assertEqual([u["unit_id"] for u in units_for_page(result, 2)], ["t", result["blocks"][0]["block_id"]])
        self.assertEqual(result["blocks"][0]["text"], "补录")
        self.assertEqual(result["blocks"][0]["page_no"], 2)

    def test_partially_replaced_supplement_reports_only_remaining_effective_text(self):
        p = operation(text="原补录文字")
        first = apply_operations(ir(), [p])
        block = next(b for b in first["blocks"] if b["text"] == "原补录文字")
        q = operation(first, text="更正", kind="correct_text")
        q["operation_id"] = "q:1"
        q["anchor"] = None
        q["ranges"] = [range_for(first, block["block_id"], 0, 2)]
        second = apply_operations(first, [q])
        active = {op["operation_id"]: op for op in effective_operations(second)}
        self.assertEqual(active[p["operation_id"]]["effective_text"], "录文字")
        self.assertEqual(active["q:1"]["effective_text"], "更正")

    def test_duplicate_and_missing_sequence_rejected(self):
        for sequence in (0, 2):
            p = operation()
            q = operation(seq=sequence)
            with self.assertRaisesRegex(SupplementError, "sequence_not_contiguous"):
                validate_batch(ir(), [p, q])

    def test_overlapping_replacements_and_inside_insert_rejected(self):
        base = ir()
        p = operation(kind="correct_text")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "a", 1, 4)]
        q = copy.deepcopy(p)
        q["ranges"] = [range_for(base, "a", 3, 5)]
        with self.assertRaisesRegex(SupplementError, "ranges_overlap"):
            validate_batch(base, [p, q])
        q = operation()
        q["anchor"].update(
            relation="inside",
            offset=2,
            next_unit_id=None,
            next_unit_hash=None,
            context_hash=inside_context_hash(base["blocks"][0]["text"], 2),
        )
        with self.assertRaisesRegex(SupplementError, "insert_overlaps"):
            validate_batch(base, [p, q])

    def test_heading_two_explicit_fragments_preserves_remaining_text(self):
        base = ir()
        p = operation(text="【禁忌】", kind="restore_heading")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "a", 3, 5), range_for(base, "b", 0, 2)]
        p["comparison_regions"] = [
            {"bbox": [1, 1, 100, 100], "range_index": 0},
            {"bbox": [200, 1, 300, 100], "range_index": 1},
        ]
        result = apply_operations(base, [p])
        self.assertEqual([b["text"] for b in result["blocks"]], ["正文😀", "【禁忌】", "后文保留"])
        self.assertEqual(result["blocks"][1]["block_kind"], "section_heading")
        self.assertEqual(len(effective_operations(result)), 1)

    def test_table_between_heading_fragments_blocks_merge(self):
        base = ir()
        base["tables"] = [{"table_id": "t", "page_no": 1, "page_order_index": 1.5}]
        # integer reading positions are required by real IR; place table explicitly.
        base["blocks"][1]["page_order_index"] = 3
        base["tables"][0]["page_order_index"] = 2
        p = operation(base, text="标题", kind="restore_heading")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "a", 3, 5), range_for(base, "b", 0, 2)]
        p["comparison_regions"] = [
            {"bbox": [1, 1, 100, 100], "range_index": 0},
            {"bbox": [200, 1, 300, 100], "range_index": 1},
        ]
        with self.assertRaisesRegex(SupplementError, "heading_not_adjacent"):
            validate_operation(base, p)

    def test_bbox_union_not_bounding_rectangle(self):
        self.assertAlmostEqual(bbox_union_area([[0, 0, 100, 100], [900, 900, 1000, 1000]]), 0.02)
        self.assertAlmostEqual(bbox_union_area([[0, 0, 100, 100], [0, 0, 100, 100]]), 0.01)

    def test_hard_limits_and_soft_ack(self):
        for text in ("x" * 81, "x" * 257):
            with self.assertRaises(SupplementError):
                check_limits([operation(text=text)])
        p = operation(text="x" * 81)
        p["small_scope_ack"] = True
        self.assertTrue(check_limits([p]))
        p = operation()
        p["comparison_regions"] = [{"bbox": [0, 0, 500, 500]}]
        with self.assertRaisesRegex(SupplementError, "limit_exceeded"):
            check_limits([p])

    def test_cumulative_limits_cannot_split_batches(self):
        old = [{**operation(), "operation_id": str(i), "small_scope_ack": True} for i in range(20)]
        p = operation()
        p["small_scope_ack"] = True
        with self.assertRaisesRegex(SupplementError, "limit_exceeded"):
            check_limits([*old, p])

    def test_inverse_precise_range_restores_old_source(self):
        base = ir()
        p = operation(text="改", kind="correct_text")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "a", 0, 1)]
        first = apply_operations(base, [p])
        original = first[MANIFEST_KEY][0]
        q = operation(first, text="后改", kind="correct_text")
        q["operation_id"] = "q:1"
        q["anchor"] = None
        q["ranges"] = [range_for(first, "a", 1, 2)]
        second = apply_operations(first, [q])
        undo = {
            "operation_kind": "revert",
            "operation_id": "undo:1",
            "page_no": 1,
            "text": "",
            "ranges": [],
            "bbox_space": BBOX_SPACE,
            "comparison_regions": p["comparison_regions"],
            "reverts_operation_id": p["operation_id"],
            "inverse": original["inverse"],
        }
        result = apply_operations(second, [undo])
        self.assertTrue(result["blocks"][0]["text"].startswith("正后改"))
        self.assertNotIn(p["operation_id"], [x["operation_id"] for x in effective_operations(result)])
        self.assertIn("q:1", [x["operation_id"] for x in effective_operations(result)])

    def test_inverse_overlap_rejected(self):
        base = ir()
        p = operation(text="改", kind="correct_text")
        p["anchor"] = None
        p["ranges"] = [range_for(base, "a", 0, 1)]
        first = apply_operations(base, [p])
        original = first[MANIFEST_KEY][0]
        q = operation(first, text="又改", kind="correct_text")
        q["anchor"] = None
        q["operation_id"] = "q:1"
        q["ranges"] = [range_for(first, "a", 0, 1)]
        second = apply_operations(first, [q])
        undo = {
            **p,
            "operation_kind": "revert",
            "operation_id": "undo:1",
            "reverts_operation_id": p["operation_id"],
            "inverse": original["inverse"],
            "ranges": [],
        }
        with self.assertRaisesRegex(SupplementError, "inverse_conflict"):
            apply_operations(second, [undo])

    def test_active_survives_later_repair_and_stale_draft_is_distinct(self):
        d = {"draft_id": "draft", "revision": 1, "payload": operation()}
        op = {"operation_id": "draft:1"}
        args = dict(
            draft=d,
            base_matches=False,
            active=[op],
            history=[op],
            request=None,
            rejected=None,
            confirmed=None,
            writable=True,
        )
        self.assertEqual(state_for(**args)["ui_state"], "active")
        args["active"] = []
        self.assertEqual(state_for(**args)["ui_state"], "superseded")
        args["history"] = []
        self.assertEqual(state_for(**args)["ui_state"], "needs_reanchor")

    def test_all_eight_states_always_counted(self):
        self.assertEqual(len(empty_counts()), 8)

    def test_no_region_draft_allowed_but_not_confirmation(self):
        p = operation()
        p["comparison_regions"] = []
        validate_operation(ir(), p)
        with self.assertRaisesRegex(SupplementError, "region_required"):
            validate_operation(ir(), p, confirm=True)

    def test_non_finite_bbox_rejected(self):
        p = operation()
        p["comparison_regions"][0]["bbox"][0] = float("nan")
        with self.assertRaises(SupplementError):
            validate_operation(ir(), p)

    def test_page_union_limit_rejects_split_small_boxes(self):
        ops = []
        for i in range(3):
            p = operation(seq=i)
            p["small_scope_ack"] = True
            p["comparison_regions"] = [{"bbox": [i * 300, 0, (i + 1) * 300, 300]}]
            ops.append(p)
        with self.assertRaises(SupplementError) as error:
            check_limits(ops)
        self.assertEqual(error.exception.detail["dimension"], "max_page_bbox_union_ratio")


class RoundTwoContractTests(unittest.TestCase):
    def test_cross_page_table_does_not_reassign_inserted_block_page_order(self):
        for relation in ("before", "after"):
            with self.subTest(relation=relation):
                base = ir()
                base["blocks"].append({**base["blocks"][1], "block_id": "c", "page_no": 2, "page_order_index": 2})
                base["tables"] = [
                    {
                        "table_id": "t",
                        "page_no": 1,
                        "page_numbers": [1, 2],
                        "page_order_index": 3,
                        "page_order_index_by_page": {"1": 3, "2": 0},
                    }
                ]
                body = [u for u in units_for_page(base, 1) if u["anchor_allowed"]]
                p = operation(base)
                p["anchor"] = {
                    "relation": relation,
                    "anchor_unit_id": "t",
                    "anchor_hash": body[-1]["block_hash"],
                    "sequence": 0,
                }
                if relation == "before":
                    p["anchor"].update(prev_unit_id="b", prev_unit_hash=body[1]["block_hash"])
                result = apply_operations(base, [p])
                page1 = units_for_page(result, 1)
                page2 = units_for_page(result, 2)
                new = next(b for b in result["blocks"] if b.get("text_supplement_segments"))
                self.assertEqual(new["page_order_index"], 2 if relation == "before" else 3)
                self.assertEqual(new["order_index"], 100000 + new["page_order_index"])
                self.assertEqual(
                    [u["unit_id"] for u in page1],
                    ["a", "b", new["block_id"], "t"] if relation == "before" else ["a", "b", "t", new["block_id"]],
                )
                self.assertEqual([u["page_order_index"] for u in page2], [0, 2])
                self.assertEqual(result["tables"][0]["page_order_index"], 3)

    def test_before_gap_validates_both_sides_and_cannot_duplicate_after_spelling(self):
        base = ir()
        p = operation()
        q = copy.deepcopy(p)
        q["anchor"] = {
            "relation": "before",
            "anchor_unit_id": "b",
            "anchor_hash": units_for_page(base, 1)[1]["block_hash"],
            "prev_unit_id": "a",
            "prev_unit_hash": units_for_page(base, 1)[0]["block_hash"],
            "sequence": 0,
        }
        validate_operation(base, q)
        with self.assertRaisesRegex(SupplementError, "gap_not_canonical"):
            validate_batch(base, [p, q])
        for field in ("prev_unit_id", "prev_unit_hash"):
            bad = copy.deepcopy(q)
            bad["anchor"][field] = "wrong"
            with self.assertRaisesRegex(SupplementError, "gap_not_canonical"):
                validate_operation(base, bad)

    def test_inside_context_hash_binds_codepoint_offset(self):
        base = ir()
        p = operation(base)
        p["anchor"].update(
            relation="inside",
            offset=3,
            next_unit_id=None,
            next_unit_hash=None,
            context_hash=inside_context_hash(base["blocks"][0]["text"], 3),
        )
        validate_operation(base, p)
        for offset, context in [(4, p["anchor"]["context_hash"]), (3, None)]:
            q = copy.deepcopy(p)
            q["anchor"].update(offset=offset, context_hash=context)
            with self.assertRaisesRegex(SupplementError, "inside_context_changed"):
                validate_operation(base, q)

    def test_inverse_rejects_later_insert_enclosed_by_original_segments(self):
        base = ir()
        p = operation(base, text="甲乙", kind="correct_text")
        p.update(anchor=None, ranges=[range_for(base, "a", 0, 1)])
        first = apply_operations(base, [p])
        q = operation(first, text="后插入")
        q["operation_id"] = "later:1"
        q["anchor"].update(
            relation="inside",
            offset=1,
            next_unit_id=None,
            next_unit_hash=None,
            context_hash=inside_context_hash(first["blocks"][0]["text"], 1),
        )
        second = apply_operations(first, [q])
        undo = {
            **p,
            "operation_kind": "revert",
            "operation_id": "undo:1",
            "ranges": [],
            "reverts_operation_id": p["operation_id"],
            "inverse": first[MANIFEST_KEY][0]["inverse"],
        }
        with self.assertRaisesRegex(SupplementError, "inverse_conflict") as caught:
            apply_operations(second, [undo])
        self.assertEqual(caught.exception.detail["dependencies"], ["later:1"])

    def test_table_caption_is_explicitly_rejected(self):
        base = ir()
        base["blocks"][0]["block_kind"] = "table_caption"
        p = operation(base, kind="correct_text")
        p.update(anchor=None, ranges=[range_for(base, "a", 0, 1)])
        self.assertFalse(units_for_page(base, 1)[0]["editable"])
        with self.assertRaises(SupplementError) as caught:
            validate_operation(base, p)
        self.assertEqual(caught.exception.detail["message"], "表格标题和表格内容请用表格修复")

    def real_sample(self, prefix):
        import json
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "fixtures/text_supplement"
        offline = json.loads((root / (prefix + "-draft.json")).read_text())
        draft = offline["items"][0]
        base = json.loads((root / (prefix + "-ir.json")).read_text())
        p = operation(text=draft["new_text"], kind=draft["operation_kind"])
        p.update(
            page_no=draft["page_no"],
            anchor=copy.deepcopy(draft.get("anchor")),
            ranges=copy.deepcopy(draft["ranges"]),
            comparison_regions=[
                {k: v for k, v in r.items() if k in {"bbox", "range_index"}} for r in draft["comparison_regions"]
            ],
        )
        frozen = offline["frozen_identity"]
        p["base"] = {
            "file_id": Path(frozen["source_stored_path"]).stem,
            **{
                key: frozen[key]
                for key in ("source_file_sha256", "base_parse_run_id", "base_projection_id", "base_document_ir_hash")
            },
            "raw_artifact_hash": base.get("raw_artifact_hash") or "",
        }
        # The actual offline draft converts to the public input shape, without
        # treating any offline fields as a confirmation authority.
        DraftInput.model_validate({key: value for key, value in p.items() if key in DraftInput.model_fields})
        return base, p

    def test_m25_reversed_real_heading_fragments_preserve_both_remaining_bodies(self):
        base, p = self.real_sample("e57feb4e")
        units = {u["unit_id"]: u for u in units_for_page(base, 1)}
        self.assertGreater(
            units[p["ranges"][0]["unit_id"]]["body_order_index"], units[p["ranges"][1]["unit_id"]]["body_order_index"]
        )
        # Actual offline hashes must agree with the untouched full IR fixture.
        for r in p["ranges"]:
            self.assertEqual(r["block_hash"], units[r["unit_id"]]["block_hash"])
        public = {key: value for key, value in p.items() if key in DraftInput.model_fields}
        with self.assertRaises(ValidationError):
            DraftInput.model_validate({**public, "ranges": [*p["ranges"], p["ranges"][0]]})
        cross_page = copy.deepcopy(base)
        next(block for block in cross_page["blocks"] if block["block_id"] == p["ranges"][1]["unit_id"])["page_no"] = 2
        with self.assertRaises(SupplementError):
            validate_operation(cross_page, p)
        result = apply_operations(base, [p])
        first = p["ranges"][1]
        second = p["ranges"][0]
        heading = next(b for b in result["blocks"] if b["text"] == p["text"])
        idx = result["blocks"].index(heading)
        self.assertEqual(result["blocks"][idx + 1]["text"], units[first["unit_id"]]["text"][first["end"] :])
        self.assertFalse(any(b["block_id"] == second["unit_id"] for b in result["blocks"]))
        # A later fragment's remaining body must stay in its original position.
        later = next(b for b in base["blocks"] if b["block_id"] == second["unit_id"])
        later["text"] += "另一块剩余正文"
        p["ranges"][0] = range_for(base, second["unit_id"], 0, 2)
        changed = apply_operations(base, [p])
        self.assertEqual(
            next(b for b in changed["blocks"] if b["block_id"] == second["unit_id"])["text"], "另一块剩余正文"
        )

    def test_m32_real_before_anchor_section_contains_only_new_line(self):
        from app.services.document_structure_annotation_service import build_document_structure_annotation

        base, p = self.real_sample("f43048a1")
        units = [u for u in units_for_page(base, 1) if u["anchor_allowed"]]
        target = next(u for u in units if u["text"] == "【注意事项】")
        prev = units[units.index(target) - 1]
        p["anchor"] = {
            "relation": "before",
            "anchor_unit_id": target["unit_id"],
            "anchor_hash": target["block_hash"],
            "prev_unit_id": prev["unit_id"],
            "prev_unit_hash": prev["block_hash"],
            "sequence": 0,
        }
        DraftInput.model_validate({key: value for key, value in p.items() if key in DraftInput.model_fields})
        result = apply_operations(base, [p])
        result["parse_run_id"] = "p2"
        annotation = build_document_structure_annotation(
            result, source_document_id="doc", parse_run_id="p2", annotation_id="a2"
        )
        new = next(b for b in result["blocks"] if b["text"] == p["text"])
        ann = next(a for a in annotation["unit_annotations"] if a["unit_id"].startswith(new["block_id"]))
        same = [a["unit_id"] for a in annotation["unit_annotations"] if a["section_node_id"] == ann["section_node_id"]]
        self.assertTrue(same)
        self.assertTrue(all(unit.startswith(new["block_id"]) for unit in same))
