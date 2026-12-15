"""Ops script: stock repair of parser self-descriptions never drops pages and can be rolled back."""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ops" / "repair_parser_self_description.py"
spec = importlib.util.spec_from_file_location("repair_parser_self_description", SCRIPT)
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)

QR = "[QR Code]"


def state(pairs):
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = [
        {"chunk_id": f"c{i}", "page_no": page, "text": text}
        for i, (page, text) in enumerate(pairs)
    ]
    return ops.snapshot(conn, "d")


class FakeConn:
    def __init__(self, *, active_run="p1", active_projection="v1", stats=None, candidates=()):
        self.active_run, self.active_projection = active_run, active_projection
        self.stats = stats or {}
        self.candidates = list(candidates)

    def execute(self, sql, params=()):
        result = MagicMock()
        if "SELECT DISTINCT c.doc_id" in sql:
            result.fetchall.return_value = [{"doc_id": d} for d in self.candidates]
        elif "stats_json" in sql:
            result.fetchone.return_value = {"stats_json": json.dumps(self.stats)}
        elif "active_parse_run_id FROM kb_documents" in sql:
            result.fetchone.return_value = {"active_parse_run_id": self.active_run}
        elif "active_retrieval_projection_id FROM kb_documents" in sql:
            result.fetchone.return_value = {"active_retrieval_projection_id": self.active_projection}
        return result

    def commit(self):
        pass

    def rollback(self):
        pass


class PrecheckTests(unittest.TestCase):
    def gate(self, conn, quality_pages, **kwargs):
        document = {"active_parse_run_id": conn.active_run, "active_retrieval_projection_id": conn.active_projection,
                    "storage_backend": "local"}
        quality = {"outcome": "unreliable" if quality_pages else "ok",
                   "hits": [{"page": p} for p in quality_pages]}
        with patch("app.services.canonical_ingest_service._load_document", return_value=document), \
                patch("app.services.canonical_ingest_service._source_path", return_value=Path("x.pdf")), \
                patch("app.services.document_ir_repository_service.load_document_ir",
                      return_value={"document_ir": {}}), \
                patch("app.services.document_ocr_quality.check_document_ir", return_value=quality):
            return ops.precheck(conn, "d", **kwargs)

    def test_new_quality_page_skips_document_before_any_request(self):
        gate = self.gate(FakeConn(), [3, 6])
        self.assertFalse(gate["ok"])
        self.assertEqual((gate["reason"], gate["pages"], gate["parse_run_id"]),
                         ("ocr_quality_would_exclude_new_pages", [3, 6], "p1"))

    def test_pages_already_excluded_by_active_projection_pass(self):
        self.assertTrue(self.gate(FakeConn(stats={"ocr_excluded_page_numbers": [3]}), [3])["ok"])
        self.assertTrue(self.gate(FakeConn(), [])["ok"])

    def test_version_change_and_unreadable_ir_skip(self):
        self.assertEqual(self.gate(FakeConn(active_run="p2"), [], expect_parse_run_id="p1")["reason"],
                         "parse_run_changed")
        self.assertEqual(self.gate(FakeConn(active_projection="v9"), [], expect_projection_id="v2")["reason"],
                         "projection_changed")
        with patch("app.services.canonical_ingest_service._load_document",
                   return_value={"active_parse_run_id": "p1", "active_retrieval_projection_id": "v1"}), \
                patch("app.services.canonical_ingest_service._source_path", return_value=Path("x.pdf")), \
                patch("app.services.document_ir_repository_service.load_document_ir",
                      side_effect=ValueError("hash")):
            self.assertTrue(ops.precheck(FakeConn(), "d")["reason"].startswith("ir_unreadable"))


class ListAndManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        path = Path(self.tmp.name) / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_doc_ids_accept_scan_output_and_reject_empty(self):
        scan = '{"doc_id": "a", "precheck": "ok"}\n{"summary": {"to_repair": 1}}\nb\n'
        self.assertEqual(list(ops.read_doc_ids(self.write("scan.jsonl", scan))), ["a", "b"])
        with self.assertRaises(ops.RunError):
            ops.read_doc_ids(self.write("empty.txt", "\n"))

    def test_doc_ids_keep_scan_versions(self):
        scan = ('c\n{"doc_id": "c", "parse_run_id": "p1", "projection_id": "v1"}\nc\n'
                '{"doc_id": "a", "parse_run_id": "p7"}\n')
        self.assertEqual(ops.read_doc_ids(self.write("scan.jsonl", scan)),
                         {"a": {"parse_run_id": "p7"}, "c": {"parse_run_id": "p1", "projection_id": "v1"}})
        conflict = '{"doc_id": "a", "projection_id": "v1"}\n{"doc_id": "a", "projection_id": "v2"}\n'
        with self.assertRaisesRegex(ops.RunError, "doc_id_version_conflict:a:projection_id"):
            ops.read_doc_ids(self.write("conflict.jsonl", conflict))

    def test_manifest_needs_changed_complete_unique_entries(self):
        ok = {"event": "repair", "doc_id": "a", "changed": True, "parse_run_id": "p1",
              "after_projection_id": "v2", "before_total": 3, "before_digest": "sha256:x"}
        for text in ("", json.dumps({**ok, "changed": False}),
                     json.dumps({**ok, "before_digest": ""}),
                     json.dumps(ok) + "\n" + json.dumps(ok)):
            with self.subTest(text=text[:40]), self.assertRaises(ops.RunError):
                ops.read_manifest(self.write("m.jsonl", text))
        self.assertEqual(len(ops.read_manifest(self.write("m.jsonl", json.dumps(ok)))), 1)
        with self.assertRaises(ops.RunError):
            ops.read_manifest(Path(self.tmp.name) / "missing.jsonl")


class ExecuteAndRollbackTests(unittest.TestCase):
    def setUp(self):
        self.before = [(1, "Keep dry."), (1, QR), (2, "Dose 5 mg.")]
        self.gate = {"doc_id": "d", "parse_run_id": "p1", "projection_id": "v1", "ok": True}

    def run_execute(self, after_pairs, conn):
        manifest = io.StringIO()
        snaps = iter([state(self.before), state(after_pairs)])
        with patch.object(ops, "snapshot", side_effect=lambda *_: next(snaps)), \
                patch.object(ops, "run_repair", return_value={"status": "success", "new_projection_id": "v2"}), \
                patch.object(ops, "missing_vectors", return_value=0):
            entry = ops.execute_one(conn, self.gate, manifest)
        return entry, json.loads(manifest.getvalue())

    def test_execute_records_rollback_information(self):
        entry, line = self.run_execute([(1, "Keep dry."), (2, "Dose 5 mg.")], FakeConn(active_projection="v2"))
        self.assertTrue(entry["ok"])
        self.assertEqual((line["changed"], line["parse_run_id"], line["before_total"], line["before_digest"]),
                         (True, "p1", 3, ops.digest(self.before)))

    def test_changed_non_target_chunk_fails_check(self):
        entry, line = self.run_execute([(1, "Keep dry.")], FakeConn(active_projection="v2"))
        self.assertFalse(entry["ok"])
        self.assertFalse(entry["checks"]["other_chunks_unchanged"])
        self.assertTrue(line["changed"])  # kept for rollback

    def test_execute_ignores_only_boundary_whitespace_in_non_target_text(self):
        conn = FakeConn(active_projection="v2")
        entry, line = self.run_execute([(1, "\tKeep dry.\n"), (2, "Dose 5 mg.")], conn)
        self.assertTrue(entry["ok"])
        self.assertEqual(line["before_digest"], ops.digest(self.before))
        self.assertNotEqual(state([(1, "Keep dry.\n")])["digest"], state([(1, "Keep dry.")])["digest"])

        for page, text in [(1, "Keep\ndry."), (2, "Keep dry.\n")]:
            with self.subTest(page=page, text=text):
                entry, _ = self.run_execute([(page, text), (2, "Dose 5 mg.")], conn)
                self.assertFalse(entry["checks"]["other_chunks_unchanged"])

    def test_execute_stops_after_first_failed_document(self):
        conn = FakeConn()
        calls = []

        def fake_execute(_conn, gate, _manifest):
            calls.append(gate["doc_id"])
            return {"doc_id": gate["doc_id"], "ok": False, "status": "success"}

        with tempfile.TemporaryDirectory() as tmp, \
                patch("app.core.config.get_settings"), \
                patch("app.services.document_ingest_contract.unified_ingest_mode", return_value="active"), \
                patch("app.services.document_ingest_contract.MODE_ACTIVE", "active"), \
                patch("app.core.database.get_conn", return_value=contextlib.nullcontext(conn)), \
                patch.object(conn, "execute", return_value=MagicMock(
                    fetchall=MagicMock(return_value=[{"doc_id": "a"}, {"doc_id": "b"}]))), \
                patch.object(ops, "snapshot", return_value=state(self.before)), \
                patch.object(ops, "precheck", side_effect=lambda _c, d, **_kw: {**self.gate, "doc_id": d}), \
                patch.object(ops, "execute_one", side_effect=fake_execute), \
                contextlib.redirect_stdout(io.StringIO()):
            code = ops.main(["--execute", "--manifest", str(Path(tmp) / "m.jsonl")])
        self.assertEqual((code, calls), (1, ["a"]))

    def rollback(self, conn, restored_pairs):
        entry = {"doc_id": "d", "parse_run_id": "p1", "after_projection_id": "v2", "before_total": 3,
                 "before_digest": ops.digest(self.before)}
        with patch.object(ops, "precheck", wraps=lambda c, d, **kw: {
                    "ok": c.active_run == kw["expect_parse_run_id"]
                    and c.active_projection == kw["expect_projection_id"], "doc_id": d, "reason": "changed"}), \
                patch.object(ops, "run_repair", return_value={"status": "success"}), \
                patch.object(ops, "snapshot", return_value=state(restored_pairs)), \
                patch.object(ops, "missing_vectors", return_value=0):
            return ops.rollback_one(conn, entry)

    def test_rollback_requires_original_text_back(self):
        self.assertTrue(self.rollback(FakeConn(active_projection="v2"), self.before)["ok"])
        # Old backend without the matcher: digest still catches a different restore.
        with patch.object(ops, "_matcher", return_value=None):
            bad = self.rollback(FakeConn(active_projection="v2"), [(1, "Keep dry."), (2, "Dose 5 mg.")])
        self.assertFalse(bad["ok"])
        self.assertFalse(bad["checks"]["original_text_back"])

    def test_rollback_refuses_changed_version(self):
        self.assertFalse(self.rollback(FakeConn(active_run="p2", active_projection="v2"), self.before)["ok"])
        self.assertFalse(self.rollback(FakeConn(active_projection="v3"), self.before)["ok"])


class MainListTests(unittest.TestCase):
    """main() with --doc-ids: scan versions are enforced, listed documents without a match fail the run."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.with_qr = state([(1, "Keep dry."), (1, QR)])
        self.without_qr = state([(1, "Keep dry.")])

    def run_main(self, conn, argv, *, states, fake_precheck=None):
        """Real precheck (version checks against conn) unless fake_precheck is given; execute_one is a mock."""
        execute_one = MagicMock(side_effect=lambda _c, gate, _m: {"doc_id": gate["doc_id"], "ok": True,
                                                                  "status": "success"})
        out = io.StringIO()
        with patch("app.core.config.get_settings"), \
                patch("app.services.document_ingest_contract.unified_ingest_mode", return_value="active"), \
                patch("app.services.document_ingest_contract.MODE_ACTIVE", "active"), \
                patch("app.core.database.get_conn", return_value=contextlib.nullcontext(conn)), \
                patch("app.services.canonical_ingest_service._load_document",
                      side_effect=lambda c, _d: {"active_parse_run_id": c.active_run,
                                                 "active_retrieval_projection_id": c.active_projection}), \
                patch("app.services.canonical_ingest_service._source_path", return_value=Path("x.pdf")), \
                patch("app.services.document_ir_repository_service.load_document_ir",
                      return_value={"document_ir": {}}), \
                patch("app.services.document_ocr_quality.check_document_ir",
                      return_value={"outcome": "ok", "hits": []}), \
                patch.object(ops, "snapshot", side_effect=lambda _c, d: states[d]), \
                patch.object(ops, "execute_one", execute_one), \
                contextlib.redirect_stdout(out):
            if fake_precheck:
                with patch.object(ops, "precheck", side_effect=fake_precheck):
                    code = ops.main(argv)
            else:
                code = ops.main(argv)
        return code, [json.loads(line) for line in out.getvalue().splitlines()], execute_one

    def test_execute_from_scan_skips_document_whose_version_changed(self):
        conn = FakeConn(candidates=["d"])
        code, lines, _ = self.run_main(conn, ["--scan"], states={"d": self.with_qr})
        self.assertEqual(code, 0)
        self.assertEqual((lines[0]["parse_run_id"], lines[0]["projection_id"]), ("p1", "v1"))
        scan = self.dir / "scan.jsonl"
        scan.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")

        for run, projection, reason in (("p2", "v1", "parse_run_changed"), ("p1", "v9", "projection_changed")):
            with self.subTest(reason=reason):
                conn.active_run, conn.active_projection = run, projection
                code, lines, execute_one = self.run_main(
                    conn, ["--execute", "--manifest", str(self.dir / "m.jsonl"), "--doc-ids", str(scan)],
                    states={"d": self.with_qr})
                execute_one.assert_not_called()
                skipped = [line for line in lines if line.get("event") == "skipped"]
                self.assertEqual((code, len(skipped), skipped[0]["doc_id"], skipped[0]["reason"]),
                                 (0, 1, "d", reason))
                self.assertEqual(lines[-1]["summary"], {"skipped:" + reason: 1})

    def test_listed_document_without_match_fails_run(self):
        states = {"a": self.with_qr, "b": self.without_qr}

        def ok_gate(_conn, doc_id, **_kw):
            return {"doc_id": doc_id, "parse_run_id": "p1", "projection_id": "v1", "ok": True}

        ids = self.dir / "ids.txt"
        ids.write_text("a\nb\n", encoding="utf-8")
        for argv in (["--scan", "--doc-ids", str(ids)],
                     ["--execute", "--manifest", str(self.dir / "m.jsonl"), "--doc-ids", str(ids)]):
            with self.subTest(mode=argv[0]):
                code, lines, execute_one = self.run_main(FakeConn(candidates=["a", "b"]), argv, states=states,
                                                         fake_precheck=ok_gate)
                missed = [line for line in lines if line.get("event") == "not_matched"]
                self.assertEqual((code, [(m["doc_id"], m["reason"]) for m in missed]),
                                 (1, [("b", "no_self_description")]))
                self.assertTrue(lines[-1]["failed"])
                if argv[0] == "--execute":
                    self.assertEqual([c.args[1]["doc_id"] for c in execute_one.call_args_list], ["a"])
        # A full scan passes over candidates without a match.
        code, lines, _ = self.run_main(FakeConn(candidates=["a", "b"]), ["--scan"], states=states,
                                       fake_precheck=ok_gate)
        self.assertEqual((code, [line.get("doc_id") for line in lines[:-1]]), (0, ["a"]))


if __name__ == "__main__":
    unittest.main()
