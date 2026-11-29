import unittest

from app.services import document_ocr_quality as quality
from app.services.library_document_quality_service import summarize


def block(source_id, page, text, **extra):
    return dict(block_id=source_id, page_no=page, text=text, **extra)


def table(page, texts, *, source="mineru_html", table_id="t1"):
    cells = [dict(cell_id=f"{table_id}-{i}", text=text, source=source) for i, text in enumerate(texts)]
    return dict(
        tables=[dict(table_id=table_id)],
        table_rows=[dict(row_index=1, table_id=table_id, page_no=page, cell_ids=[c["cell_id"] for c in cells])],
        table_cells=cells,
    )


class OcrQualityTests(unittest.TestCase):
    def check(self, **ir):
        return quality.check_document_ir({"parse_strategy": "mineru_table_first", **ir}, is_pdf=True)

    def test_reports_every_page_with_severe_repetition(self):
        result = self.check(blocks=[
            block("a", 1, "识别错误词语连续循环" * 12),
            block("b", 2, "高脂" * 41),
        ])
        self.assertEqual(result["outcome"], quality.UNRELIABLE)
        self.assertEqual({(h["page"], h["reason"]) for h in result["hits"]}, {(1, "repeat_loop"), (2, "repeat_loop")})

    def test_one_severe_page_is_located_without_marking_the_other_page(self):
        broken = "短语片段循环出现" * 18
        result = self.check(blocks=[
            block("a", 1, broken), block("b", 2, "这里可以正常查找原文。"),
        ])
        self.assertEqual(result["outcome"], quality.UNRELIABLE)
        self.assertEqual({h["page"] for h in result["hits"]}, {1})

    def test_same_source_counts_once_in_page_length_and_receipt(self):
        broken = "片段循环" * 17
        result = self.check(blocks=[
            block("a", 1, broken, source_item_id="one"),
            block("b", 1, broken + "。", source_item_id="one"),
            block("c", 1, "".join(chr(0x4E00 + i) for i in range(2000))),
        ])
        self.assertEqual(result["outcome"], quality.UNRELIABLE)
        self.assertEqual(len(result["hits"]), 1)

    def test_moderate_repetition_needs_three_percent_of_page_text(self):
        plain_text = "".join(chr(0x4E00 + i) for i in range(2200))
        for copies, expected in ((17, "ok"), (21, quality.UNRELIABLE)):
            result = self.check(blocks=[block("repeat", 1, "片段循环" * copies), block("plain", 1, plain_text)])
            self.assertEqual(result["outcome"], expected)

    def test_sentence_repetition_requires_six_sentences_half_unique_and_enough_redundancy(self):
        a, b, c, d = ["这是一段足够长且本应只出现一次的原文完整句子编号" + suffix for suffix in "甲乙丙丁"]
        short_sentence = "这是一个简短的句子甲"
        for sentences, expected in (
            ([a, b, c, c, b], "ok"), ([a, b, c, d, b, c], "ok"),
            ([short_sentence] * 6, "ok"),
            ([a, b, c, c, a, b], quality.UNRELIABLE),
        ):
            result = self.check(blocks=[block("a", 1, "。".join(sentences))])
            self.assertEqual(result["outcome"], expected)
            if result["hits"]:
                self.assertEqual(result["hits"][0]["reason"], "repeated_sentences")

    def test_minor_noise_and_latex_markup_do_not_warn(self):
        result = self.check(blocks=[
            block("few", 2, "仍可读，短语出现短语出现短语出现。"),
            block("formula", 2, r"\frac{1}{2}" * 11),
            block("footer", 2, "9" + "0" * 54),
        ])
        self.assertEqual(result, {"outcome": "ok", "hits": []})

    def test_width_without_repetition_does_not_warn(self):
        self.assertEqual(self.check(**table(2, list(map(str, range(395))))), {"outcome": "ok", "hits": []})

    def test_regorafenib_page_3_and_hengrui_frequency_are_detected(self):
        # Minimal reproductions of frozen d6c598aa and 21ef3f59 cells.
        for page, texts in (
            (3, ["指标列开头" + "高脂" * 51 + "肪" + "高脂" * 49, "", ""]),
            (1, ["血液系统", "骨髓抑制白血球减少中性粒细胞减少血小板减少贫血", "十分常见" * 50]),
        ):
            with self.subTest(page=page):
                result = self.check(**table(page, texts))
                self.assertEqual(result["outcome"], quality.UNRELIABLE)
                self.assertEqual(result["hits"], [{"page": page, "source_id": "row:t1:1", "reason": "repeat_loop"}])

    def test_baxter_supported_frequency_and_minor_extra_labels_stay_available(self):
        # 017d35c4 p1 has a real run of 20 repeated frequencies. On p3
        # one extra common label is a local error.
        for page, cells in (
            (1, ["呼吸系统", "各不良反应对应原表的实际项目", "罕见" + "不详" * 20]),
            (3, ["血液系统", "骨髓抑制白血球减少中性粒细胞减少血小板减少", "十分常见" * 9 + "常见"]),
        ):
            with self.subTest(page=page):
                self.assertEqual(self.check(**table(page, cells)), {"outcome": "ok", "hits": []})

    def test_dose_fee_and_reference_range_tables_stay_available(self):
        for data in (
            ["每日1次"] * 20,
            ["检查项目", "常规检查费"] * 10,
            ["项目", "参考范围 3.5–5.5"] * 10,
        ):
            with self.subTest(data=data[:2]):
                self.assertEqual(self.check(**table(1, data))["outcome"], "ok")

    def test_non_pdf_verified_native_and_manual_units_skip_detection(self):
        broken = "识别错误词语连续循环" * 12
        ir = dict(parse_strategy="mineru_table_first", blocks=[block("a", 1, broken), block("b", 1, broken)])
        self.assertEqual(quality.check_document_ir(ir, is_pdf=False)["outcome"], "ok")
        self.assertEqual(self.check(parser_sources=["pymupdf"], blocks=ir["blocks"])["outcome"], "ok")
        self.assertEqual(self.check(blocks=[
            block("a", 1, broken, source_ref={"source_type": "confirmed_document_text"}),
            block("b", 2, broken, source_boundary_status="verified"),
        ], **table(1, [broken] * 2, source="manual_structure_repair"))["outcome"], "ok")

    def test_mixed_pdf_checks_only_known_ocr_pages(self):
        broken = "识别错误词语连续循环" * 12
        result = self.check(parser_sources=["pymupdf", "vlm_ocr"], ocr_page_numbers=[2],
                            blocks=[block("a", 1, broken), block("b", 2, broken)])
        self.assertEqual(result["outcome"], quality.UNRELIABLE)
        self.assertEqual([h["page"] for h in result["hits"]], [2])

    def test_flattened_copy_of_a_structured_table_is_ignored(self):
        text = "十分常见" * 25
        result = self.check(blocks=[
            block("copy", 1, text, source_ref={"source_type": "structured_page_text_fallback"}),
            block("flat-table", 1, text, block_kind="table_like_text_candidate"),
        ], **table(1, [text]))
        self.assertEqual(result, {"outcome": "ok", "hits": []})

    def test_quality_panel_shows_rejected_pages_without_retry(self):
        report = summarize(dict(
            doc_id="d", parse_status="success", index_status="failed", active_chunk_count=0,
            ingest_warning_codes_json=[quality.REJECT_CODE, "ocr_not_authorized"],
            rejected_ocr_quality={"hits": [{"page": 3}, {"page": 3}, {"page": 1}]},
        ))
        self.assertFalse(report["can_mark_reviewed"])
        rejected, = report["issues"]
        self.assertEqual((rejected["action"], rejected["pages"], rejected["reviewable"]),
                         ("upload_clear_copy", [1, 3], False))

    def test_candidate_partial_copy_does_not_claim_service_and_old_review_is_preserved(self):
        import hashlib
        import json

        row = dict(doc_id="d", file_id="f", file_sha256="s", parse_status="success", index_status="success",
                   active_parse_run_id="active", active_retrieval_projection_id="p", identity_card_revision=1,
                   latest_ingest_request_id="req", ingest_warning_codes_json=["table_structure_unverified"])
        result = summarize(row)
        old_version = {key: row[key] for key in ("file_id", "file_sha256", "active_parse_run_id",
                       "active_retrieval_projection_id", "identity_card_revision", "latest_ingest_request_id")}
        old_fingerprint = hashlib.sha256(json.dumps(dict(version=old_version, issues=result["issues"]), sort_keys=True,
            ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        reviewed = summarize({**row, "quality_parse_run_id": None}, {"fingerprint": old_fingerprint})
        self.assertEqual("reviewed_with_limits", reviewed["state"])
        self.assertEqual(old_fingerprint, reviewed["fingerprint"])
        for active in (False, True):
            with self.subTest(active=active):
                state = summarize(dict(doc_id="d", parse_status="success", index_status="success" if active else "failed",
                    active_parse_run_id="a" if active else None, active_retrieval_projection_id="p" if active else None,
                    latest_ingest_request_status="success" if active else "failed",
                    **{"partial_ocr_quality" if active else "candidate_partial_ocr_quality": {"hits": [{"page": 2}]}}))
                issue = next(i for i in state["issues"] if "ocr_quality" in i["code"])
                self.assertEqual([2], issue["pages"])
                self.assertEqual(active, "仍可用于问答" in issue["description"])
                self.assertEqual(not active, "尚未用于问答" in issue["description"])

    def test_replay_classifies_normal_unbound_document_without_action_permission(self):
        from scripts.replay_document_ocr_quality import replay

        row = dict(snapshot=dict(lifecycle_status="active", bindings=[]), doc_type="other", coverage="available",
                   units=[dict(source_id="block", page=1, text="完整可读的原文。", cells=[])])
        self.assertEqual("not_archived_unbound", replay(row)["disposition"])
        self.assertEqual("ok", replay(row)["evidence"])
        row["snapshot"]["bindings"] = ["synthetic-binding"]
        self.assertEqual("bound", replay(row)["disposition"])
