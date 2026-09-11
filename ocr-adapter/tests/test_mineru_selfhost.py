from __future__ import annotations

import asyncio
import base64
import importlib
import os
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import fitz

from app.backends.base import OcrBackendError
from app.backends.mineru_selfhost import MineruSelfhostBackend, _build_layout_details, _structured_content
from app.models.schemas import LayoutParsingRequest

_BASE_ENV = {
    "OCR_BACKEND": "mineru_selfhost",
    "ADAPTER_INTERNAL_TOKEN": "internal-token",
    "MINERU_SELFHOST_API_BASE": "http://10.35.0.2:8000",
    "MINERU_POLL_INTERVAL_SECONDS": "0.001",
}


def _settings(**extra):
    env = {**_BASE_ENV, **extra}
    with patch.dict(os.environ, env, clear=True):
        import app.config as cfg

        importlib.reload(cfg)
        cfg.get_settings.cache_clear()
        return cfg.get_settings()


def _pdf_b64(pages: int) -> str:
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=120, height=120)
        p.insert_text((20, 60), f"page {i + 1}")
    data = doc.tobytes()
    doc.close()
    return "data:application/pdf;base64," + base64.b64encode(data).decode("ascii")


def _resp(status_code: int, payload: dict):
    r = MagicMock()
    r.status_code = status_code
    r.json = MagicMock(return_value=payload)
    r.headers = {}
    return r


def _client_cm(post_resp, get_side_effect):
    client = MagicMock()
    client.post = AsyncMock(return_value=post_resp)
    client.get = AsyncMock(side_effect=get_side_effect)
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm, client


class SelfhostCallTest(unittest.TestCase):
    def test_flat_v2_list_preserves_nested_text_and_table_structure(self):
        structured = _structured_content(
            [
                {"type": "text", "page_idx": 0, "content": {"text": "正文内容"}},
                {
                    "type": "table",
                    "page_idx": 0,
                    "bbox": [1, 2, 30, 40],
                    "content": {
                        "html": "<table><tr><td>A</td></tr></table>",
                        "table_caption": ["表 1"],
                    },
                },
            ],
            {},
        )
        self.assertEqual(structured["content_list_version"], "v2")
        self.assertEqual(structured["pages"][0]["items"][0]["content"]["text"], "正文内容")
        self.assertIn("<table>", structured["tables"][0]["content"]["html"])
        page_items = structured["pages"][0]["items"]
        self.assertEqual([item["order_index"] for item in page_items], [0, 1])
        self.assertEqual(len({item["item_id"] for item in page_items}), 2)

    def test_structured_content_marks_only_validated_pagination_as_trusted(self):
        content_list = [{"type": "text", "page_index": 0, "content": {"text": "正文内容"}}]
        trusted = _structured_content(
            content_list,
            {"pagination_mode": "content_list", "fallback_reason": None},
        )
        fallback = _structured_content(
            content_list,
            {
                "pagination_mode": "content_list_fallback",
                "fallback_reason": "ordered_coverage_below_threshold",
            },
        )

        self.assertTrue(trusted["pagination_trusted"])
        self.assertFalse(fallback["pagination_trusted"])
        self.assertEqual(fallback["fallback_reason"], "ordered_coverage_below_threshold")
        self.assertEqual(trusted["pages"][0]["items"][0]["page_idx_source"], "explicit")

    def test_multipage_md_only_builds_n_pages(self):
        s = _settings()
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(3))
        submit = _resp(200, {"task_id": "t1", "status": "pending"})
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {
                "backend": "hybrid-auto-engine",
                "version": "3.2.3",
                "results": {"sample": {"md_content": "全文ABC"}},
            }),
        ]
        cm, _ = _client_cm(submit, gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={"X-Request-Id": "r1"}))
        self.assertEqual(out["md_results"], "全文ABC")
        self.assertEqual(len(out["layout_details"]), 3)  # == 物理页数
        self.assertTrue(all(isinstance(p, list) for p in out["layout_details"]))
        self.assertEqual(out["layout_details"][0][0]["content"], "全文ABC")  # 纯A: 全文归page1
        self.assertEqual(out["layout_details"][1], [])
        self.assertEqual(out["layout_details"][2], [])
        self.assertEqual(out["data_info"]["backend"], "mineru_selfhost")
        self.assertEqual(out["data_info"]["task_id"], "t1")
        self.assertEqual(out["data_info"]["physical_page_count"], 3)
        self.assertEqual(out["data_info"]["pagination_mode"], "pure_a")

    def test_failed_status_raises(self):
        s = _settings()
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(1))
        cm, _ = _client_cm(
            _resp(200, {"task_id": "t", "status": "pending"}),
            [_resp(200, {"status": "failed", "error": "boom"})],
        )
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            with self.assertRaises(OcrBackendError):
                asyncio.run(backend.call(req, trace_headers={}))

    def test_poll_timeout_raises_504(self):
        # status 始终 processing → 轮询超时 → 504 backend_timeout, retryable=False
        s = _settings(MINERU_POLL_TIMEOUT_SECONDS="0.001")
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(1))
        cm, _ = _client_cm(
            _resp(200, {"task_id": "t", "status": "pending"}),
            [_resp(200, {"status": "processing"})] * 50,
        )
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            with self.assertRaises(OcrBackendError) as ctx:
                asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(ctx.exception.status_code, 504)
        self.assertIs(ctx.exception.retryable, False)

    def test_auth_header_present_and_absent(self):
        # 设 token → 请求带 Authorization；不设 → 不带
        req = LayoutParsingRequest(model="x", file=_pdf_b64(1))
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": "x"}}}),
        ]

        s_tok = _settings(MINERU_SELFHOST_TOKEN="secret-token")
        cm, client = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), list(gets))
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            asyncio.run(MineruSelfhostBackend(s_tok).call(req, trace_headers={}))
        self.assertEqual(client.post.call_args.kwargs["headers"]["Authorization"], "Bearer secret-token")
        self.assertEqual(client.get.call_args_list[0].kwargs["headers"]["Authorization"], "Bearer secret-token")

        s_none = _settings()  # no token
        cm2, client2 = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), list(gets))
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm2):
            asyncio.run(MineruSelfhostBackend(s_none).call(req, trace_headers={}))
        self.assertNotIn("Authorization", client2.post.call_args.kwargs["headers"])
        self.assertNotIn("Authorization", client2.get.call_args_list[0].kwargs["headers"])

    def test_ab_disabled_by_default_pure_a(self):
        # 默认不设 MINERU_SELFHOST_AB_ENABLED → A+B 关；即便给本该能 A+B 的合法 0-based
        # content_list（覆盖全文），也直接走纯 A：fallback_reason=="ab_disabled"。
        s = _settings()  # 不开 flag
        self.assertFalse(s.mineru_selfhost_ab_enabled)
        backend = MineruSelfhostBackend(s)
        n = 3
        req = LayoutParsingRequest(model="x", file=_pdf_b64(n))
        cl = [{"type": "text", "text": f"第{i}页内容", "page_idx": i} for i in range(n)]
        md = "".join(f"第{i}页内容" for i in range(n))
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": md, "content_list": cl}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(out["data_info"]["pagination_mode"], "pure_a")
        self.assertEqual(out["data_info"]["fallback_reason"], "ab_disabled")
        self.assertEqual(len(out["layout_details"]), n)  # == 物理页数
        self.assertEqual(out["layout_details"][0][0]["content"], md)  # page1 含完整 md
        self.assertEqual(out["layout_details"][1], [])
        self.assertEqual(out["layout_details"][2], [])

    def test_content_list_real_pagination(self):
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(3))
        content_list = [
            {"type": "text", "text": "第一页内容", "page_idx": 0},
            {"type": "text", "text": "第三页内容", "page_idx": 2},
        ]
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {
                "backend": "hybrid-auto-engine",
                "version": "3.2.3",
                "results": {"sample": {"md_content": "第一页内容\n\n第三页内容", "content_list": content_list}},
            }),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(len(out["layout_details"]), 3)
        self.assertEqual(out["layout_details"][0][0]["content"], "第一页内容")
        self.assertEqual(out["layout_details"][1], [])  # 第2页无内容
        self.assertEqual(out["layout_details"][2][0]["content"], "第三页内容")
        self.assertEqual(out["data_info"]["pagination_mode"], "content_list")
        self.assertEqual(out["data_info"]["content_list_pages"], 3)
        self.assertGreaterEqual(out["data_info"]["ordered_prefix_coverage"], _COVERAGE_FLOOR)

    def test_low_coverage_content_list_falls_back_to_pure_A(self):
        # content_list 只覆盖一小段 → 必须回退纯 A，保证 full_text == 完整 md_content（防 P0 丢正文）
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(3))
        big_md = "完整正文内容" * 200
        thin_cl = [{"type": "text", "text": "仅一句", "page_idx": 1}]  # 覆盖率远 < 95%
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": big_md, "content_list": thin_cl}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(len(out["layout_details"]), 3)
        self.assertEqual(out["layout_details"][0][0]["content"], big_md)  # 全文归 page1，不丢
        self.assertEqual(out["layout_details"][1], [])
        self.assertEqual(out["data_info"]["pagination_mode"], "content_list_fallback")
        self.assertEqual(out["data_info"]["fallback_reason"], "ordered_coverage_below_threshold")

    def test_table_serialization_difference_requires_exact_cells_and_full_text(self):
        mode_layout, mode_info = _build_layout_details(
            "Field | Value\n--- | ---\nMarker | CB-29",
            [
                {
                    "type": "table",
                    "page_idx": 0,
                    "content": {
                        "html": "<table><tr><td>Field</td><td>Value</td></tr>"
                        "<tr><td>Marker</td><td>CB-29</td></tr></table>"
                    },
                }
            ],
            1,
            ab_enabled=True,
        )
        self.assertEqual(mode_info["pagination_mode"], "content_list")
        self.assertIsNone(mode_info["fallback_reason"])
        self.assertEqual(len(mode_layout), 1)
        self.assertTrue(mode_layout[0])
        self.assertEqual(mode_info["ordered_prefix_coverage"], 0.0)
        self.assertTrue(mode_info["table_equivalence_verified"])
        structured = _structured_content(
            [{"type": "table", "page_idx": 0, "content": {
                "html": "<table><tr><td>Field</td><td>Value</td></tr>"
                        "<tr><td>Marker</td><td>CB-29</td></tr></table>"
            }}],
            mode_info,
        )
        self.assertTrue(structured["pagination_trusted"])

    def test_single_page_missing_or_replaced_text_keeps_complete_markdown(self):
        for md, text in [
            ("适用对象：成年人。前提：仅在检验合格后使用。操作：启动设备。", "操作：启动设备。"),
            ("仅允许蓝色设备进入仓库。", "所有红色设备均可进入仓库。"),
            ("背景说明。" * 100 + "不建议停药", "背景说明。" * 100 + "建议停药"),
            ("背景说明。" * 100 + "条件：成年人。", "背景说明。" * 100),
        ]:
            with self.subTest(md=md[-30:], text=text[-30:]):
                content = [{"type": "text", "page_idx": 0, "text": text}]
                layout, info = _build_layout_details(md, content, 1, ab_enabled=True)
                self.assertEqual(layout[0][0]["content"], md)
                self.assertEqual(info["fallback_reason"], "ordered_coverage_below_threshold")
                self.assertFalse(_structured_content(content, info)["pagination_trusted"])

    def test_table_comparison_rejects_changed_values_boundaries_and_unknown_html(self):
        valid = "<table><tr><td>Field</td><td>Value</td></tr><tr><td>Marker</td><td>CB-29</td></tr></table>"
        md = "Field | Value\n--- | ---\nMarker | CB-29"
        for html in [
            valid.replace("CB-29", "WRONG-99"),
            valid.replace("Marker</td><td>CB-29", "Marker CB-29</td><td>"),
            valid.replace("<td>Marker", '<td colspan="2">Marker'),
            valid.replace("CB-29", "<b>CB-29</b>"),
            valid.replace("<table>", '<table style="display:none">'),
            valid.replace("</table>", "<script>hidden</script></table>"),
            valid.replace("CB-29", "<!--not-->CB-29"),
        ]:
            with self.subTest(html=html):
                content = [{"type": "table", "page_idx": 0, "content": {"html": html}}]
                layout, info = _build_layout_details(md, content, 1, ab_enabled=True)
                self.assertEqual(layout[0][0]["content"], md)
                self.assertFalse(_structured_content(content, info)["pagination_trusted"])

    def test_table_equivalence_preserves_surrounding_conditions_and_page_order(self):
        html = "<table><tr><td>Field</td><td>Value</td></tr><tr><td>Marker</td><td>CB-29</td></tr></table>"
        table_md = "| Field | Value |\n| :--- | ---: |\n| Marker | CB-29 |"
        condition = "仅限通过检验的设备。"
        note = "注：不得省略复核。"
        content = [
            {"type": "text", "text": condition, "page_idx": 0},
            {"type": "table", "page_idx": 0, "table_body": html},
            {"type": "text", "text": note, "page_idx": 1},
        ]
        md = condition + "\n\n" + table_md + "\n\n" + note
        layout, info = _build_layout_details(md, content, 2, ab_enabled=True)
        self.assertEqual(info["pagination_mode"], "content_list")
        self.assertTrue(info["table_equivalence_verified"])
        self.assertIn(condition, layout[0][0]["content"])
        self.assertEqual(layout[1][0]["content"], note)
        for bad in [content[1:], content[:-1], [dict(item, page_idx=1-item["page_idx"]) for item in content]]:
            with self.subTest(content=bad):
                layout, info = _build_layout_details(md, bad, 2, ab_enabled=True)
                self.assertEqual(layout[0][0]["content"], md)
                self.assertFalse(_structured_content(bad, info)["pagination_trusted"])

    def test_table_sidecar_context_is_not_silently_ignored_by_cell_comparison(self):
        md = "Field | Value\n--- | ---\nMarker | CB-29"
        html = "<table><tr><td>Field</td><td>Value</td></tr><tr><td>Marker</td><td>CB-29</td></tr></table>"
        for key in ("table_caption", "table_footnote"):
            with self.subTest(key=key):
                content = [{"type": "table", "page_idx": 0,
                            "content": {"html": html, key: ["仅限已完成复核的设备。"]}}]
                layout, info = _build_layout_details(md, content, 1, ab_enabled=True)
                self.assertEqual(layout[0][0]["content"], md)
                self.assertFalse(_structured_content(content, info)["pagination_trusted"])

    def test_two_page_swap_falls_back_to_pure_A(self):
        # P1 回归（codex）：content_list 两页内容互换（page_idx=0 给 page1 文本、
        # page_idx=1 给 page0 文本）。order-blind 集合覆盖率会误判 0.98+ 通过；
        # 有序 offset 覆盖必须 catch 顺序错乱 → 回退纯 A，full_text 顺序正确。
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(2))
        page0 = "ALPHA病历第一段XYZ" * 20  # 高唯一度
        page1 = "BETA病历第二段QWE" * 20
        md = page0 + page1  # 正确顺序拼接
        swapped = [
            {"type": "text", "text": page1, "page_idx": 0},  # 对调
            {"type": "text", "text": page0, "page_idx": 1},
        ]
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": md, "content_list": swapped}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        # 回退纯 A：全文归 page0，顺序正确
        self.assertEqual(out["layout_details"][0][0]["content"], md)
        self.assertEqual(out["layout_details"][1], [])
        self.assertIn("fallback", out["data_info"]["pagination_mode"])
        self.assertEqual(out["data_info"]["fallback_reason"], "ordered_coverage_below_threshold")
        full_text = "".join(
            el["content"] for page in out["layout_details"] for el in page
        )
        self.assertEqual(full_text, md)  # 顺序正确，未错乱

    def test_equal_length_unrelated_content_list_falls_back(self):
        # content_list 与 md 长度接近但内容完全无关 → 有序覆盖 find 不到 → 必须回退纯 A
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(2))
        md = "正确的病历正文内容" * 50
        unrelated = [{"type": "text", "text": "完全无关乱码XYZ" * 40, "page_idx": 0}]
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": md, "content_list": unrelated}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(out["layout_details"][0][0]["content"], md)  # 回退纯 A，正文不被无关内容替换
        self.assertEqual(out["data_info"]["pagination_mode"], "content_list_fallback")
        self.assertEqual(out["data_info"]["fallback_reason"], "ordered_coverage_below_threshold")

    def test_page_idx_overflow_truncates_then_falls_back(self):
        # page_idx 越界（超过物理页数）→ 截断损失 → 覆盖率不足 → 回退纯 A，不污染/不膨胀页数
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        req = LayoutParsingRequest(model="x", file=_pdf_b64(2))
        md = "第一页内容第二页内容"
        cl = [
            {"type": "text", "text": "第一页内容", "page_idx": 0},
            {"type": "text", "text": "第二页内容", "page_idx": 9},  # 越界
        ]
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": md, "content_list": cl}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(len(out["layout_details"]), 2)  # 不因 page_idx=9 膨胀到 10 页
        self.assertEqual(out["layout_details"][0][0]["content"], md)  # 覆盖不足 → 回退纯 A
        self.assertEqual(out["data_info"]["pagination_mode"], "content_list_fallback")
        self.assertEqual(out["data_info"]["fallback_reason"], "page_idx_overflow")

    def test_one_based_page_idx_last_page_overflow_falls_back(self):
        # 50 页 PDF，content_list 用 1-based（page_idx 1..50）→ 末页 idx==page_count 触发 overflow
        # → 回退纯 A：page0 == 完整 md，pagination_mode 含 fallback。
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        n = 50
        req = LayoutParsingRequest(model="x", file=_pdf_b64(n))
        cl = [{"type": "text", "text": f"第{i}页内容", "page_idx": i} for i in range(1, n + 1)]
        md = "".join(f"第{i}页内容" for i in range(1, n + 1))
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": md, "content_list": cl}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(len(out["layout_details"]), n)  # 不膨胀
        self.assertEqual(out["layout_details"][0][0]["content"], md)  # 纯 A：全文归 page0
        self.assertEqual(out["layout_details"][1], [])
        self.assertIn("fallback", out["data_info"]["pagination_mode"])
        self.assertEqual(out["data_info"]["fallback_reason"], "page_idx_overflow")

    def test_one_based_page_idx_no_overflow_leading_empty_falls_back(self):
        # 1-based 但内容未触达末物理页（page_idx 1..40 / 50 页）→ 无 overflow，但全文右移、
        # layout[0] 空 → leading_empty_suspected_1based 兜底回退纯 A。
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        n = 50
        req = LayoutParsingRequest(model="x", file=_pdf_b64(n))
        cl = [{"type": "text", "text": f"第{i}页内容", "page_idx": i} for i in range(1, 41)]
        md = "".join(f"第{i}页内容" for i in range(1, 41))
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": md, "content_list": cl}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(len(out["layout_details"]), n)
        self.assertEqual(out["layout_details"][0][0]["content"], md)  # 纯 A
        self.assertEqual(out["data_info"]["fallback_reason"], "leading_empty_suspected_1based")

    def test_zero_based_full_coverage_stays_content_list(self):
        # 0-based 正确分页 + 全文覆盖 → 保持 content_list，不误伤。
        s = _settings(MINERU_SELFHOST_AB_ENABLED="true")
        backend = MineruSelfhostBackend(s)
        n = 5
        req = LayoutParsingRequest(model="x", file=_pdf_b64(n))
        cl = [{"type": "text", "text": f"第{i}页内容", "page_idx": i} for i in range(n)]
        md = "".join(f"第{i}页内容" for i in range(n))
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(200, {"results": {"sample": {"md_content": md, "content_list": cl}}}),
        ]
        cm, _ = _client_cm(_resp(200, {"task_id": "t", "status": "pending"}), gets)
        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            out = asyncio.run(backend.call(req, trace_headers={}))
        self.assertEqual(out["data_info"]["pagination_mode"], "content_list")
        self.assertIsNone(out["data_info"]["fallback_reason"])
        self.assertEqual(out["layout_details"][0][0]["content"], "第0页内容")

    def test_build_layout_details_performance_long_repetitive(self):
        # 性能回归：~10k 字符高重复 md + 接近的 content_list（旧 difflib autojunk=False 会 ~20s）。
        # 新有序 offset 单次实现应 < 1s，给宽松 2s 上限。
        unit = "重复重复重复ABCD"  # 8 chars
        md = unit * 1250  # ~10k chars
        cl = [{"type": "text", "text": unit * 625, "page_idx": 0},
              {"type": "text", "text": unit * 625, "page_idx": 1}]
        t0 = time.monotonic()
        layout, mode = _build_layout_details(md, cl, page_count=2, ab_enabled=True)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 2.0, f"_build_layout_details too slow: {elapsed:.2f}s")
        # 高重复内容覆盖应判定为 content_list（全文都在）。
        self.assertEqual(mode["pagination_mode"], "content_list")

    def test_ordered_coverage_fast_path_equal(self):
        # 归一化后完全相等走快速路径，coverage==1.0。
        from app.backends.mineru_selfhost import _ordered_coverage

        ok, cov = _ordered_coverage(["正文  内容\n段落"], "正文内容段落")
        self.assertTrue(ok)
        self.assertEqual(cov, 1.0)


# 覆盖率门槛（与实现 _COVERAGE_THRESHOLD 同步）；coverage 字段不应 < 它才算达标
_COVERAGE_FLOOR = 0.95


class SelfhostEndpointRetryableTest(unittest.TestCase):
    """endpoint 级：经 main exception handler，断言 HTTP JSON 带 error.retryable is False。
    main.py 仅在 retryable is not None 才写该字段，故 submit_attempted 必须已置 True。"""

    def setUp(self):
        env = {
            "OCR_BACKEND": "mineru_selfhost",
            "ADAPTER_INTERNAL_TOKEN": "internal-token",
            "MINERU_SELFHOST_API_BASE": "http://10.35.0.2:8000",
            "MINERU_POLL_INTERVAL_SECONDS": "0.001",
        }
        self.env_patch = patch.dict(os.environ, env, clear=True)
        self.env_patch.start()
        from app.config import get_settings

        get_settings.cache_clear()

    def tearDown(self):
        from app.config import get_settings

        get_settings.cache_clear()
        self.env_patch.stop()

    def _client(self):
        from fastapi.testclient import TestClient
        import app.main as main

        importlib.reload(main)
        return TestClient(main.app)

    def test_post_submit_timeout_endpoint_marks_not_retryable(self):
        import httpx

        # submit 成功 → 取得 task_id；之后 /tasks/{id}（poll GET）抛 TimeoutException
        submit = _resp(200, {"task_id": "t", "status": "pending"})
        client = MagicMock()
        client.post = AsyncMock(return_value=submit)
        client.get = AsyncMock(side_effect=httpx.ReadTimeout("boom"))
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=client)
        cm.__aexit__ = AsyncMock(return_value=False)

        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            with self._client() as tc:
                resp = tc.post(
                    "/api/paas/v4/layout_parsing",
                    json={"model": "x", "file": _pdf_b64(1)},
                    headers={"Authorization": "Bearer internal-token"},
                )
        self.assertEqual(resp.status_code, 504)
        self.assertIs(resp.json()["error"]["retryable"], False)

    def test_post_submit_result_5xx_endpoint_marks_not_retryable(self):
        # submit 成功 → poll completed → /result 返回 5xx → 经 common 抛 502，submit_attempted 已 True → retryable False
        submit = _resp(200, {"task_id": "t", "status": "pending"})
        gets = [
            _resp(200, {"status": "completed"}),
            _resp(500, {"error": "boom"}),
        ]
        client = MagicMock()
        client.post = AsyncMock(return_value=submit)
        client.get = AsyncMock(side_effect=gets)
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=client)
        cm.__aexit__ = AsyncMock(return_value=False)

        with patch("app.backends.mineru_selfhost.httpx.AsyncClient", return_value=cm):
            with self._client() as tc:
                resp = tc.post(
                    "/api/paas/v4/layout_parsing",
                    json={"model": "x", "file": _pdf_b64(1)},
                    headers={"Authorization": "Bearer internal-token"},
                )
        self.assertEqual(resp.status_code, 502)
        self.assertIs(resp.json()["error"]["retryable"], False)


if __name__ == "__main__":
    unittest.main()
