"""Offline coverage for the document page text review and repair commands."""

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/ops/repair_document_page_text.py"
SPEC = importlib.util.spec_from_file_location("repair_document_page_text", SCRIPT)
ops = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ops)

PAGE_PNG = b"frozen original page image"
CURRENT = "不得超过 15 mg。\n下行正文"
CANDIDATE = "不得低于 5 μg。\n修复后正文"


def identity(doc_id):
    return {
        "doc_id": doc_id,
        "file_id": f"file-{doc_id}",
        "source_sha256": "pdf-sha",
        "parse_run_id": f"parse-{doc_id}",
        "projection_id": f"projection-{doc_id}",
        "ir_hash": "ir-sha",
    }


class RepairError(Exception):
    def __init__(self, code):
        self.code = code


class Connection:
    def __init__(self):
        self.read_only = False
        self.isolation = None

    def execute(self, sql):
        isolation = sql.removeprefix("SET TRANSACTION ISOLATION LEVEL ").removesuffix(" READ ONLY")
        assert isolation in {"REPEATABLE READ", "READ COMMITTED"}
        self.isolation = isolation
        self.read_only = True


@contextlib.contextmanager
def connect():
    yield Connection()


class Service:
    PageTextRepairError = RepairError

    def __init__(self):
        self.state = {}
        self.fail_once = set()
        self.calls = []
        self.preflight_error = None
        self.current_text = CURRENT
        self.old_body_blocks = []

    @staticmethod
    def text_sha256(text):
        return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    @classmethod
    def confirmation_hash(cls, approval):
        fields = {key: value for key, value in approval.items() if key != "confirmation_hash"}
        return cls.text_sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True))

    def scan_document(self, conn, doc_id):
        assert conn.read_only
        if doc_id == "supplement":
            return {"status": "skipped", "reason": ops.ACTIVE_SUPPLEMENT}
        return {"status": "eligible", "identity": identity(doc_id), "page_count": 8}

    def load_review_page(self, conn, binding, page):
        assert conn.read_only
        return {"source_path": binding["file_id"], "current_text": self.current_text,
                "old_body_blocks": self.old_body_blocks}

    def render_page_for_review(self, source, page, source_sha256):
        return {
            "page_no": page, "source_sha256": source_sha256, "channel": "rgb",
            "image_sha256": "sha256:" + hashlib.sha256(PAGE_PNG).hexdigest(),
        }, PAGE_PNG

    def preflight_document(self, conn, approval):
        assert conn.read_only
        if self.preflight_error:
            raise RepairError(self.preflight_error)
        return {"status": "ready"}

    def execute_document(self, conn, approval):
        assert not conn.read_only
        doc_id = approval["identity"]["doc_id"]
        self.calls.append(("execute", doc_id))
        if doc_id in self.fail_once:
            self.fail_once.remove(doc_id)
            raise RepairError("activation_failed")
        state = self.state.get(doc_id)
        self.state.setdefault(doc_id, "active")
        return {"status": {"active": "already_activated", "rolled_back": "already_rolled_back"}.get(state, "activated")}

    def verify_document(self, conn, approval):
        assert conn.read_only and conn.isolation == "READ COMMITTED"
        doc_id = approval["identity"]["doc_id"]
        self.calls.append(("verify", doc_id))
        state = self.state.get(doc_id)
        return {"status": {"active": "verified", "rolled_back": "already_rolled_back"}.get(state, "pending")}

    def rollback_document(self, conn, approval):
        assert not conn.read_only
        doc_id = approval["identity"]["doc_id"]
        self.calls.append(("rollback", doc_id))
        state = self.state.get(doc_id)
        if state == "active":
            self.state[doc_id] = "rolled_back"
        return {"status": {"active": "rolled_back", "rolled_back": "already_rolled_back"}.get(state, "not_activated")}


class FileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.service = Service()

    def write(self, name, text):
        path = self.base / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_selects_only_physical_pages_from_frozen_csv(self):
        source = self.write(
            "selection.csv", '\ufeffdoc_id,份名,丢失页\nsecond,"名称,含逗号",4、2\nfirst,名称,1\nsecond,名称,4\n',
        )
        self.assertEqual(ops.read_selection(source), [
            {"doc_id": "second", "pages": [2, 4], "identity": None},
            {"doc_id": "first", "pages": [1], "identity": None},
        ])

    def test_scan_is_read_only_keeps_frozen_pair_and_does_not_reopen_previous_skips(self):
        expected = {**identity("a"), "projection_id": "old-projection"}
        source = self.write("scan.jsonl", "\n".join(map(json.dumps, [
            {"event": "scan", "doc_id": "a", "pages": [2], "status": "eligible", "identity": expected},
            {"event": "scan", "doc_id": "b", "pages": [3], "status": "skipped", "reason": ops.ACTIVE_SUPPLEMENT},
            {"event": "summary", "counts": {"eligible": 1, "skipped": 1}},
        ])))
        outcomes = list(ops.scan_selection(ops.read_selection(source), connect, self.service))
        self.assertEqual([row["reason"] for row in outcomes], [
            "frozen_document_identity_changed", ops.ACTIVE_SUPPLEMENT,
        ])

    def test_v2_scan_preserves_risk_and_checks_frozen_projection_hash(self):
        original = "sha256:" + "a" * 64
        record = {"doc_id": "a", "pages": [2], "identity": identity("a"),
                  "base_projection_hash": original, "historical_risk": False}
        source = self.write("selection.jsonl", json.dumps(record))
        selected = ops.read_selection(source)
        with patch.object(self.service, "scan_document", return_value={
            "status": "eligible", "identity": identity("a"), "page_count": 4,
            "base_projection_hash": original,
        }) as scan:
            outcome, = ops.scan_selection(selected, connect, self.service, v2=True)
            self.assertIs(outcome["historical_risk"], False)
            scan.return_value["base_projection_hash"] = "sha256:" + "b" * 64
            outcome, = ops.scan_selection(selected, connect, self.service, v2=True)
            self.assertEqual(outcome["reason"], "frozen_document_projection_changed")

    def test_manifest_rejects_invalid_or_duplicate_documents_and_pages(self):
        approval = {"identity": identity("a"), "pages": [{"page_no": 2}]}
        for docs, reason in (
            ([approval, approval], "duplicate_manifest_document"),
            ([{**approval, "pages": [{"page_no": 2}, {"page_no": 2}]}], "duplicate_manifest_page"),
            ([{**approval, "pages": [{"page_no": True}]}], "invalid_page_numbers"),
            ([{**approval, "identity": identity("../outside")}], "invalid_doc_id"),
            ([{**approval, "identity": {}}], "invalid_document_identity"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ops.RunError, reason):
                ops.read_manifest(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": docs}))
        with self.assertRaisesRegex(ops.RunError, "json_duplicate_field"):
            ops.read_manifest('{"schema":"other","schema":"document-page-text-repair/v1","documents":[]}')

    def build(self, *, complete=True):
        root = self.base / "review"
        response = ({"status": "complete", "text": CANDIDATE, "engine_version": "rapidocr-test"}
                    if complete else {"status": "incomplete", "reason": "adapter_timeout"})
        with contextlib.redirect_stdout(io.StringIO()):
            counts = ops.build_candidates(
                root, [{"doc_id": "a", "pages": [2]}, {"doc_id": "supplement", "pages": [1]}],
                connect, self.service, lambda _png: response, red_channel=True,
            )
        return root, counts

    def test_review_pack_exports_frozen_page_and_separates_small_supplements(self):
        root, counts = self.build()
        self.assertEqual(counts, {"complete_pages": 1, "skipped_documents": 1, "active_supplements": 1})
        page = root / "a/page-0002"
        self.assertEqual((page / "original.png").read_bytes(), PAGE_PNG)
        self.assertEqual((page / "current.txt").read_text(), CURRENT)
        self.assertEqual((page / "candidate.txt").read_text(), CANDIDATE)
        diff = (page / "diff.txt").read_text()
        self.assertIn("-下行正文\n\\ No newline at end of file\n+不得低于 5 μg。\n+修复后正文\n", diff)
        critical = json.loads((page / "critical-diff.json").read_text())["changes"][0]
        self.assertEqual([item["text"] for item in critical["current"]], ["15", "mg"])
        self.assertEqual([item["text"] for item in critical["candidate"]], ["5", "μg"])
        skipped = json.loads((root / "skipped_active_supplements.jsonl").read_text())
        self.assertEqual(skipped["doc_id"], "supplement")
        manifest = ops.read_manifest((root / "manifest.json").read_bytes())
        self.assertIsNone(manifest["documents"][0]["confirmation_hash"])
        with self.assertRaisesRegex(ops.RunError, "no_confirmed_documents"):
            ops.approved_documents(manifest, self.service)

    def edit(self, root, *, source="rapidocr_candidate_verified"):
        path = root / "manifest.json"
        manifest = ops.read_manifest(path.read_bytes())
        manifest["documents"][0]["pages"][0].update(
            source=source, mode="insert", confirmed_text="原图确认新增内容。",
            before_anchor="15 mg。", after_anchor="下行正文",
        )
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def test_confirmation_binds_image_candidate_approved_text_and_reviewer(self):
        root, _ = self.build()
        path = self.edit(root)
        receipt = ops.confirm_document(path, "a", "核对人", connect, self.service)
        manifest = ops.read_manifest(path.read_bytes())
        approval, = ops.approved_documents(manifest, self.service)
        page, = approval["pages"]
        self.assertEqual(page["confirmed_by"], "核对人")
        self.assertEqual(page["confirmed_sha256"], self.service.text_sha256("原图确认新增内容。"))
        self.assertEqual(page["candidate_sha256"], self.service.text_sha256(CANDIDATE))
        self.assertEqual(page["candidate_source"], "rapidocr_candidate_verified")
        self.assertEqual(page["engine_version"], "rapidocr-test")
        self.assertEqual(page["ocr_config"], {"red_channel": True})
        self.assertEqual(receipt["confirmation_hash"], approval["confirmation_hash"])
        self.assertEqual(self.service.calls, [])
        page["ocr_config"]["red_channel"] = False
        with self.assertRaisesRegex(ops.RunError, "invalid_confirmation_hash"):
            ops.approved_documents(manifest, self.service)

    def test_confirmation_failure_leaves_unsigned_manifest(self):
        root, _ = self.build()
        path = self.edit(root)
        original = path.read_bytes()
        self.service.preflight_error = "frozen_binding_changed"
        with self.assertRaises(RepairError):
            ops.confirm_document(path, "a", "核对人", connect, self.service)
        self.assertEqual(path.read_bytes(), original)
        (root / "a/page-0002/original.png").write_bytes(b"wrong")
        with self.assertRaisesRegex(ops.RunError, "review_package_content_changed"):
            ops.confirm_document(path, "a", "核对人", connect, self.service)
        self.assertEqual(path.read_bytes(), original)

    def test_incomplete_ocr_keeps_original_for_explicit_manual_review(self):
        root, counts = self.build(complete=False)
        self.assertEqual(counts["incomplete_pages"], 1)
        page = root / "a/page-0002"
        self.assertEqual((page / "original.png").read_bytes(), PAGE_PNG)
        self.assertEqual((page / "diff.txt").read_text(), "")
        self.assertEqual(json.loads((page / "metadata.json").read_text())["candidate"]["reason"], "adapter_timeout")
        path = self.edit(root)
        with self.assertRaisesRegex(ops.RunError, "review_package_candidate_changed_or_incomplete"):
            ops.confirm_document(path, "a", "核对人", connect, self.service)
        self.edit(root, source="manual_transcription")
        ops.confirm_document(path, "a", "核对人", connect, self.service)
        manifest = ops.read_manifest(path.read_bytes())
        approved, = ops.approved_documents(manifest, self.service)
        confirmed_page, = approved["pages"]
        self.assertEqual(confirmed_page["source"], "manual_transcription")
        self.assertEqual(confirmed_page["candidate_source"], "rapidocr_candidate_verified")
        self.assertEqual(confirmed_page["candidate_text"], "")
        self.assertEqual(confirmed_page["candidate_sha256"], self.service.text_sha256(""))
        self.assertEqual(confirmed_page["confirmed_text"], "原图确认新增内容。")
        self.assertIsNone(confirmed_page.get("engine_version"))

    def test_existing_rapidocr_package_remains_confirmable(self):
        root, _ = self.build()
        metadata = root / "a/page-0002/metadata.json"
        value = json.loads(metadata.read_text())
        value["ocr"] = value.pop("candidate")
        value.pop("candidate_source")
        value.pop("old_body_blocks")
        metadata.write_text(json.dumps(value))
        path = self.edit(root)
        self.assertEqual(ops.confirm_document(path, "a", "核对人", connect, self.service)["status"], "confirmed")

    def test_replace_manifest_records_only_reviewed_old_body_dispositions(self):
        self.service.old_body_blocks = [
            {"block_id": "a1", "block_sha256": "first-hash", "text": "原库OCR错文"},
            {"block_id": "a2", "block_sha256": "second-hash", "text": "原库有效正文"},
        ]
        root, _ = self.build()
        metadata = json.loads((root / "a/page-0002/metadata.json").read_text())
        self.assertEqual(metadata["old_body_blocks"], self.service.old_body_blocks)
        path = self.edit(root)
        manifest = ops.read_manifest(path.read_bytes())
        page = manifest["documents"][0]["pages"][0]
        page.update(mode="replace", before_anchor="", after_anchor="", whole_page_reviewed=True,
                    near_total_loss_confirmed=True)
        review = page["replace_old_blocks"][0]
        review.update(disposition="ocr_error_confirmed", reason="原图在该位置没有这段文字。")
        review["block_sha256"] = "changed-hash"
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ops.RunError, "review_package_old_block_changed"):
            ops.confirm_document(path, "a", "核对人", connect, self.service)
        review["block_sha256"] = "first-hash"
        path.write_text(json.dumps(manifest))
        ops.confirm_document(path, "a", "核对人", connect, self.service)
        approved, = ops.approved_documents(ops.read_manifest(path.read_bytes()), self.service)
        self.assertEqual(approved["pages"][0]["replace_old_blocks"], [review])

    def test_new_active_supplement_during_export_drops_document_from_unsigned_manifest(self):
        class SupplementService(Service):
            def load_review_page(self, conn, binding, page):
                if page == 2:
                    raise RepairError(ops.ACTIVE_SUPPLEMENT)
                return super().load_review_page(conn, binding, page)

        root = self.base / "review"
        with contextlib.redirect_stdout(io.StringIO()):
            counts = ops.build_candidates(
                root, [{"doc_id": "a", "pages": [1, 2]}], connect, SupplementService(),
                lambda _png: {"status": "complete", "text": CANDIDATE, "engine_version": "rapidocr-test"},
                red_channel=True,
            )
        self.assertEqual(counts["active_supplements"], 1)
        self.assertEqual(ops.read_manifest((root / "manifest.json").read_bytes())["documents"], [])
        self.assertEqual(json.loads((root / "skipped_active_supplements.jsonl").read_text())["doc_id"], "a")

    def test_real_confirmation_rejects_relabeling_rapidocr_but_retains_original_for_transcription(self):
        import fitz
        from app.services import document_page_text_repair_service as real

        source = self.base / "sample.pdf"
        with fitz.open() as pdf:
            pdf.new_page().insert_text((50, 50), "Synthetic page for offline test")
            pdf.save(source)
        frozen = {**identity("a"), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
        service = SimpleNamespace(
            PageTextRepairError=real.PageTextRepairError,
            scan_document=lambda _conn, _doc_id: {"status": "eligible", "identity": frozen, "page_count": 1},
            load_review_page=lambda _conn, _identity, _page_no: {"source_path": source, "current_text": CURRENT},
            render_page_for_review=real.render_page_for_review,
            text_sha256=real.text_sha256,
            confirmation_hash=real.confirmation_hash,
            preflight_document=real.preflight_document,
        )
        root = self.base / "review"
        with contextlib.redirect_stdout(io.StringIO()):
            ops.build_candidates(
                root, [{"doc_id": "a", "pages": [1]}], connect, service,
                lambda _png: {"status": "complete", "text": CANDIDATE, "engine_version": "rapidocr-test"},
                red_channel=True,
            )
        path = self.edit(root, source="manual_transcription")
        manifest = ops.read_manifest(path.read_bytes())
        draft = manifest["documents"][0]["pages"][0]
        draft["confirmed_text"] = CANDIDATE
        path.write_text(json.dumps(manifest), encoding="utf-8")
        unsigned = path.read_bytes()
        with patch.object(real, "_document", return_value={}), patch.object(real, "_prepare", return_value=(frozen, {})):
            with self.assertRaisesRegex(real.PageTextRepairError, "page_repair_manual_matches_candidate"):
                ops.confirm_document(path, "a", "核对人", connect, service)
            self.assertEqual(path.read_bytes(), unsigned)
            draft["confirmed_text"] = "原图逐字转写的不同正文。"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            ops.confirm_document(path, "a", "核对人", connect, service)
        approved, = ops.approved_documents(ops.read_manifest(path.read_bytes()), real)
        page, = approved["pages"]
        self.assertEqual(page["render"]["channel"], "rgb")
        self.assertEqual(page["source"], "manual_transcription")
        self.assertEqual(page["candidate_source"], "rapidocr_candidate_verified")
        self.assertEqual(page["candidate_text"], CANDIDATE)
        self.assertEqual(page["candidate_sha256"], real.text_sha256(CANDIDATE))
        self.assertEqual(page["engine_version"], "rapidocr-test")
        self.assertEqual(page["ocr_config"], {"red_channel": True})
        self.assertTrue((root / "a/page-0001/original.png").read_bytes().startswith(b"\x89PNG"))

    def test_native_package_signs_visible_source_using_real_service_recheck(self):
        import fitz
        from app.services import document_page_text_repair_service as real

        source = self.base / "native.pdf"
        literal = "Source text uniquely visible on this page"
        with fitz.open() as pdf:
            pdf.new_page().insert_text((50, 50), literal)
            pdf.new_page().insert_text((50, 50), "Hidden OCR overlay", render_mode=3)
            pdf.save(source)
        frozen = {**identity("a"), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
        service = SimpleNamespace(
            PageTextRepairError=real.PageTextRepairError,
            scan_document=lambda _conn, _doc_id: {"status": "eligible", "identity": frozen, "page_count": 2},
            load_review_page=lambda _conn, _identity, _page_no: {"source_path": source, "current_text": CURRENT},
            render_page_for_review=real.render_page_for_review,
            native_text_for_review=real.native_text_for_review,
            text_sha256=real.text_sha256,
            confirmation_hash=real.confirmation_hash,
            preflight_document=real.preflight_document,
        )
        root = self.base / "review"
        with contextlib.redirect_stdout(io.StringIO()):
            counts = ops.build_candidates(
                root, [{"doc_id": "a", "pages": [1, 2]}], connect, service,
                None, red_channel=False, native_text=True,
            )
        self.assertEqual((counts["complete_pages"], counts["incomplete_pages"]), (1, 1))
        self.assertEqual((root / "a/page-0001/candidate.txt").read_text(), literal)
        hidden = json.loads((root / "a/page-0002/metadata.json").read_text())
        self.assertEqual(hidden["candidate"]["reason"], "page_repair_native_layer_not_visible")
        path = self.edit(root, source="pdf_native_text")
        manifest = ops.read_manifest(path.read_bytes())
        manifest["documents"][0]["pages"] = manifest["documents"][0]["pages"][:1]
        path.write_text(json.dumps(manifest))
        with patch.object(real, "_document", return_value={}), (
            patch.object(real, "_baseline", return_value=(frozen, {"document_ir": {}}, {}))
        ), patch.object(real, "_load_projection", return_value={}), (
            patch.object(real, "_source_path", return_value=source)
        ), patch.object(real, "_derive_ir"):
            with self.assertRaisesRegex(real.PageTextRepairError, "page_repair_native_text_not_unique"):
                ops.confirm_document(path, "a", "核对人", connect, service)
            manifest["documents"][0]["pages"][0]["confirmed_text"] = "uniquely visible"
            path.write_text(json.dumps(manifest))
            ops.confirm_document(path, "a", "核对人", connect, service)
        approved, = ops.approved_documents(ops.read_manifest(path.read_bytes()), real)
        page, = approved["pages"]
        self.assertEqual(page["engine_version"], "pymupdf/" + fitz.VersionBind)
        self.assertNotIn("ocr_config", page)


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.service = Service()
        documents = [
            {"identity": identity(doc_id), "pages": [{"page_no": 1, "confirmed_text": "已核正文"}]}
            for doc_id in ("a", "b", "c")
        ]
        for approved in documents[:2]:
            approved["confirmation_hash"] = self.service.confirmation_hash(approved)
        self.manifest = {"schema": ops.MANIFEST_SCHEMA, "documents": documents}

    def run_mode(self, mode):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            status = ops.run_approved(mode, self.manifest, connect, self.service)
        return status, [json.loads(line) for line in stdout.getvalue().splitlines()]

    def test_stops_on_failure_then_resumes_via_durable_service_state(self):
        self.service.fail_once.add("b")
        status, report = self.run_mode("execute")
        self.assertEqual(status, 1)
        self.assertEqual([row.get("status") for row in report[:-1]], ["activated", "failed"])
        self.assertEqual(report[-1]["counts"]["unsigned_documents"], 1)
        status, report = self.run_mode("verify")
        self.assertEqual(status, 1)
        self.assertEqual([row.get("status") for row in report[:-1]], ["verified", "pending"])
        status, report = self.run_mode("execute")
        self.assertEqual(status, 0)
        self.assertEqual([row.get("status") for row in report[:-1]], ["already_activated", "activated"])
        self.assertNotIn("c", self.service.state)
        self.assertEqual(self.run_mode("verify")[0], 0)

    def test_rollback_recovers_prior_activation_and_skips_unstarted_signed_documents(self):
        self.service.state["a"] = "active"
        status, report = self.run_mode("rollback")
        self.assertEqual(status, 0)
        self.assertEqual([(row["doc_id"], row["status"]) for row in report[:-1]], [
            ("b", "not_activated"), ("a", "rolled_back"),
        ])
        status, report = self.run_mode("rollback")
        self.assertEqual(status, 0)
        self.assertEqual(report[1]["status"], "already_rolled_back")
        status, report = self.run_mode("execute")
        self.assertEqual(status, 1)
        self.assertEqual(report[0]["status"], "already_rolled_back")
        self.assertEqual(self.service.state["a"], "rolled_back")
        self.assertNotIn("b", self.service.state)

    def test_tampered_later_document_fails_before_first_database_mutation(self):
        self.manifest = copy.deepcopy(self.manifest)
        self.manifest["documents"][1]["pages"][0]["confirmed_text"] = "changed"
        with self.assertRaisesRegex(ops.RunError, "invalid_confirmation_hash:b"):
            self.run_mode("execute")
        self.assertEqual(self.service.calls, [])


class AdapterTests(unittest.TestCase):
    def test_override_requires_separate_token_and_disallows_public_targets(self):
        settings = SimpleNamespace(
            vlm_ocr_api_base="http://ocr-adapter:8090/api/paas/v4", vlm_ocr_internal_token="deployed",
        )
        self.assertEqual(ops.adapter_connection(settings, None), (
            "http://ocr-adapter:8090/internal/page-text-candidate", "deployed",
        ))
        with patch.dict(ops.os.environ, {ops.ADAPTER_DEV_TOKEN: ""}):
            with self.assertRaisesRegex(ops.RunError, "adapter_override_token_required"):
                ops.adapter_connection(settings, "http://127.0.0.1:8090")
        with patch.dict(ops.os.environ, {ops.ADAPTER_DEV_TOKEN: "development"}):
            self.assertEqual(ops.adapter_connection(settings, "http://192.168.1.8:8090"), (
                "http://192.168.1.8:8090/internal/page-text-candidate", "development",
            ))
            for bad in ("https://example.org", "http://8.8.8.8", "http://ocr-adapter:8090",
                        "http://external@localhost", "http://127.0.0.1:8090/other"):
                with self.subTest(bad=bad), self.assertRaises(ops.RunError):
                    ops.adapter_connection(settings, bad)

    def test_adapter_request_sends_raw_png_and_only_development_credential_to_endpoint(self):
        def reply(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, ops.ADAPTER_PATH)
            self.assertEqual(request.url.params["red_channel"], "true")
            self.assertEqual(request.headers["Authorization"], "Bearer development")
            self.assertEqual(request.headers["Content-Type"], "image/png")
            self.assertEqual(request.content, PAGE_PNG)
            return httpx.Response(200, json={"status": "complete", "text": CANDIDATE, "engine_version": "rapidocr-test"})

        with httpx.Client(transport=httpx.MockTransport(reply), follow_redirects=False, trust_env=False) as client:
            result = ops.request_candidate(
                client, "http://127.0.0.1" + ops.ADAPTER_PATH, "development", PAGE_PNG, red_channel=True,
            )
        self.assertEqual(result["text"], CANDIDATE)

    def test_adapter_timeout_and_redirect_do_not_yield_approved_text(self):
        def timeout(request):
            raise httpx.ReadTimeout("private details", request=request)

        for transport, reason in (
            (timeout, "adapter_timeout"),
            (lambda _request: httpx.Response(302, headers={"Location": "https://example.org"}), "adapter_http_302"),
        ):
            with httpx.Client(transport=httpx.MockTransport(transport), follow_redirects=False, trust_env=False) as client:
                result = ops.request_candidate(
                    client, "http://127.0.0.1" + ops.ADAPTER_PATH, "development", PAGE_PNG, red_channel=False,
                )
            self.assertEqual(result, {"status": "incomplete", "reason": reason})


if __name__ == "__main__":
    unittest.main()
