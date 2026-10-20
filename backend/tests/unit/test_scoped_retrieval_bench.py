import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from scripts.dev import scoped_retrieval_bench as bench


class ScopedRetrievalBenchTests(unittest.TestCase):
    def report(self, **changes):
        row = dict(question_index=1, question_sha256="hash", elapsed_ms=10,
                   chunk_ids=["c1", "c2"], scores=[.5, .25], retrieval_status="complete", deadline_exceeded=False)
        row.update(changes)
        return dict(format="scoped_retrieval_bench/v1", doc_ids=["d"],
                    options=dict(candidate_budget=20, lexical_only=False, actor_user_id="admin"), results=[row])

    def test_inputs_accept_strings_and_question_objects_reject_empty_or_malformed(self):
        self.assertTrue(bench.load_questions(["甲", {"id": 2, "query": "乙"}]) == ["甲", "乙"], "question objects invalid")
        self.assertTrue(bench.load_questions({"questions": [{"question": "甲"}]}) == ["甲"], "question container invalid")
        for raw in ([], [""], [None], [{"id": 1}], "question"):
            with self.assertRaises(ValueError):
                bench.load_questions(raw)

    def test_gateway_uses_admin_identity_explicit_docs_default_deadline_and_read_only_per_question(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = {"user_id": "admin"}
        bundle = SimpleNamespace(trace=dict(retrieval_status="complete", deadline_exceeded=False),
                                 candidates=[dict(chunk_id="c", retrieval_score=.125)])
        with patch("app.core.database.get_conn") as get_conn, \
             patch("app.services.document_retrieval_gateway.search", return_value=bundle) as search:
            get_conn.return_value.__enter__.return_value = conn
            report = bench.benchmark(["甲", "乙"], ["d", "d"])
        self.assertTrue(conn.transaction.call_count == 3, "transaction boundary changed")
        sql_calls = [c.args[0] for c in conn.execute.call_args_list]
        self.assertTrue(sql_calls.count("SET TRANSACTION READ ONLY") == 3, "read-only guard missing")
        self.assertTrue(all(sql.startswith(("SET TRANSACTION READ ONLY", "SELECT user_id")) for sql in sql_calls),
                        "benchmark writes database state")
        for call in search.call_args_list:
            kw = call.kwargs
            self.assertTrue(kw["authorization_context"].kind == "admin_diagnostic", "wrong identity")
            self.assertTrue(kw["authorization_context"].actor_user_id == "admin", "wrong actor")
            self.assertTrue(kw["requested_scope"].requested_doc_ids == ("d",), "wrong scope")
            self.assertTrue("deadline_monotonic" not in kw, "default gateway deadline overridden")
        self.assertTrue(report["results"][0]["scores"] == [.125], "score discarded")
        self.assertTrue(report["results"][0]["chunk_ids"] == ["c"], "candidate discarded")
        self.assertTrue("甲" not in json.dumps(report, ensure_ascii=False), "question text exported")

    def test_failed_question_rolls_back_and_next_question_runs_without_retry(self):
        conn = MagicMock()
        bundle = SimpleNamespace(trace=dict(retrieval_status="degraded", deadline_exceeded=True), candidates=[])
        with patch("app.core.database.get_conn") as get_conn, \
             patch("app.services.document_retrieval_gateway.search", side_effect=[ValueError("private detail"), bundle]) as search:
            get_conn.return_value.__enter__.return_value = conn
            report = bench.benchmark(["甲", "乙"], ["d"], actor_user_id="admin", lexical_only=True)
        self.assertTrue(search.call_count == 2, "question retried or skipped")
        self.assertTrue(all(not c.kwargs["semantic_enabled"] for c in search.call_args_list), "lexical-only ignored")
        self.assertTrue(report["results"][0]["error_type"] == "ValueError", "failure type lost")
        self.assertTrue(report["results"][1]["deadline_exceeded"] is True, "deadline flag lost")
        self.assertTrue("private detail" not in json.dumps(report), "exception details leaked")

    def test_compare_detects_score_order_question_scope_and_status_changes(self):
        before = self.report()
        self.assertTrue(not bench.compare(before, self.report())["result_mismatched_indices"], "identical report differs")
        for changes in [dict(scores=[.6, .25]), dict(chunk_ids=["c2", "c1"]), dict(question_sha256="different")]:
            result = bench.compare(before, self.report(**changes))
            self.assertTrue(result["result_mismatched_indices"] == [1], "result drift hidden")
        result = bench.compare(before, self.report(retrieval_status="degraded", deadline_exceeded=True))
        self.assertTrue(result["status_changed_indices"] == [1], "status drift hidden")
        changed = self.report()
        changed["doc_ids"] = ["other"]
        self.assertTrue(not bench.compare(before, changed)["same_scope_and_options"], "scope drift hidden")
        changed = self.report()
        changed["results"] = []
        self.assertTrue(bench.compare(before, changed)["result_mismatched_indices"] == [1], "missing question hidden")
        with self.assertRaises(ValueError):
            bench.compare(before, {**before, "results": before["results"] * 2})

    def test_summary_counts_failures_and_uses_nearest_rank_p95(self):
        rows = [self.report(elapsed_ms=i * 100)["results"][0] for i in range(1, 21)]
        rows[0]["retrieval_status"] = "failed"
        rows[1]["retrieval_status"] = "degraded"
        result = bench.summary(rows)
        self.assertTrue(result["p95_ms"] == 1900 and result["complete_within_1500ms"] == 13, "p95 or success count wrong")

    def test_cli_compare_and_output_failure_redact_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "before.json", root / "after.json"
            a.write_text(json.dumps(self.report()))
            b.write_text(json.dumps(self.report(scores=[.6, .25])))
            with contextlib.redirect_stdout(io.StringIO()), \
                 patch.object(bench, "benchmark", side_effect=AssertionError("unexpected DB access")):
                self.assertTrue(bench.main(["--compare", str(a), str(b)]) == 1, "compare drift exit wrong")
            questions = root / "q.json"
            questions.write_text('["private question"]')
            with contextlib.redirect_stderr(io.StringIO()) as output, \
                 patch.object(bench, "benchmark", side_effect=ValueError("private connection detail")):
                status = bench.main(["--questions", str(questions), "--doc-ids", "d", "--out", str(root / "out.json")])
            self.assertTrue(status == 2 and output.getvalue() == "scoped_retrieval_bench failed: ValueError\n", "failure details leaked")
