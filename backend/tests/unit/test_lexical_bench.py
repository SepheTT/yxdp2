import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from scripts.dev import lexical_bench as bench


class LexicalBenchTests(unittest.TestCase):
    @staticmethod
    def row(index=1, elapsed=10, ids=None, digest="same", scores=None):
        return {"question_index": index, "question_sha256": digest,
                "elapsed_ms": elapsed, "chunk_ids": ids or ["c1", "c2"],
                "lexical_scores": scores or [0.2, 0.1]}

    def test_compare_checks_order_hash_scores_missing_questions_and_percentiles(self):
        before = {"results": [self.row(), self.row(2, 30), self.row(3, 50)]}
        after = {"results": [self.row(elapsed=5), self.row(2, 15, ids=["c2", "c1"]),
                             self.row(3, 25, digest="changed"), self.row(4)]}
        result = bench.compare(before, after)
        self.assertEqual(result["identical_questions"], 1)
        self.assertEqual(result["mismatched_indices"], [2, 3, 4])
        self.assertEqual(result["before"], {"p50_ms": 30, "p95_ms": 48})
        self.assertEqual(bench.compare({"results": []}, {"results": []})["before"],
                         {"p50_ms": None, "p95_ms": None})

    def test_compare_reports_score_drift_with_identical_candidates(self):
        result = bench.compare({"results": [self.row()]},
                               {"results": [self.row(scores=[0.3, 0.1])]})
        self.assertEqual(result["identical_questions"], 1)
        self.assertEqual(result["score_mismatched_indices"], [1])

    def test_benchmark_uses_one_read_only_transaction_and_current_scope(self):
        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = [{"doc_id": "d1"}, {"doc_id": "d2"}]
        scope = object()
        questions = ["中文问题", "another question"]
        with patch("app.core.database.get_conn") as get_conn, \
             patch("app.retrieval.pg_qdrant_stack._resolve_kb_version_scope", return_value=scope) as resolve, \
             patch("app.retrieval.pg_qdrant_stack._grouped_lexical_candidates",
                   return_value=[{"chunk_id": "c", "_lexical_score": 0.25}]) as search:
            get_conn.return_value.__enter__.return_value = conn
            report = bench.benchmark(questions)
            get_conn.assert_called_once_with()
            conn.transaction.assert_called_once_with()
            resolve.assert_called_once_with(conn, ["d1", "d2"])
            calls = conn.execute.call_args_list
            self.assertEqual(calls[0].args, ("SET TRANSACTION READ ONLY",))
            self.assertIn("default_retrieval_excluded IS NOT TRUE", calls[1].args[0])
            self.assertIn("SELECT doc_id FROM kb_documents", calls[1].args[0])
            self.assertIn("ORDER BY doc_id", calls[1].args[0])
            for call in search.call_args_list:
                self.assertIs(call.kwargs["conn"], conn)
                self.assertIs(call.kwargs["scope"], scope)
                self.assertEqual(call.kwargs["candidate_limit"], 40)
                self.assertTrue(call.kwargs["require_searchable"])
                self.assertTrue(call.kwargs["prioritize_query_terms"])
                self.assertFalse(call.kwargs["query_facet_ranking"])
                self.assertTrue(call.kwargs["query_title_context"])
            for i, row in enumerate(report["results"]):
                self.assertEqual(row["question_index"], i + 1)
                self.assertEqual(row["question_sha256"], hashlib.sha256(questions[i].encode()).hexdigest())
                self.assertEqual(row["chunk_ids"], ["c"])
                self.assertEqual(row["lexical_scores"], [0.25])
                self.assertGreaterEqual(row["elapsed_ms"], 0)
                self.assertNotIn(questions[i], json.dumps(report, ensure_ascii=False))

    def test_compare_cli_never_connects_and_returns_drift_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / "a.json", Path(tmp) / "b.json"]
            for p in paths:
                p.write_text(json.dumps({"results": [self.row()]}))
            with contextlib.redirect_stdout(io.StringIO()) as output, \
                 patch("app.core.database.get_conn", side_effect=AssertionError("unexpected database access")):
                self.assertEqual(bench.main(["--compare", *map(str, paths)]), 0)
            self.assertEqual(json.loads(output.getvalue())["identical_questions"], 1)
            paths[1].write_text(json.dumps({"results": [self.row(ids=["changed"])]}))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bench.main(["--compare", *map(str, paths)]), 1)

    def test_failure_does_not_print_exception_details_or_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            questions, out = Path(tmp) / "q.json", Path(tmp) / "out.json"
            questions.write_text('["private question"]')
            with patch.object(bench, "benchmark", side_effect=ValueError("private question connection detail")), \
                 contextlib.redirect_stderr(io.StringIO()) as error:
                self.assertEqual(bench.main(["--questions", str(questions), "--out", str(out)]), 2)
            self.assertEqual(error.getvalue(), "lexical_bench failed: ValueError\n")
            self.assertFalse(out.exists())

    def test_compare_generated_v1_files_with_home_relative_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            questions = root / "questions.json"
            questions.write_text('["问题"]')
            report = {"format": "lexical_bench/v1", "results": [self.row()]}
            for name in ["before.json", "after.json"]:
                with patch.object(bench, "benchmark", return_value=report):
                    self.assertEqual(bench.main(["--questions", str(questions),
                                                 "--out", str(root / name)]), 0)
            # Reproduce FileNotFoundError: argparse Path does not expand ~.
            with patch("os.path.expanduser", side_effect=lambda path: str(root / path[2:])), \
                 patch.object(bench, "benchmark", side_effect=AssertionError("database access")), \
                 contextlib.redirect_stdout(io.StringIO()) as output, \
                 contextlib.redirect_stderr(io.StringIO()):
                status = bench.main(["--compare", "~/before.json", "~/after.json"])
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(output.getvalue())["identical_questions"], 1)
