"""Safety boundaries of affected selection, sharding and read-only nightly runs."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

DEV = Path(__file__).resolve().parents[3] / "scripts/dev"
with patch.object(sys, "path", [str(DEV), *sys.path]):
    import affected_tests as selection
    import suite_runner as runner
    import test_nightly as nightly


class SelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.put("scripts/dev/test_policy.json", selection.POLICY.read_text())
        self.put("frontend/package.json", '{"scripts":{"test:a":"node --import tsx src/a.test.ts"}}')
        self.put("backend/tests/unit/test_a.py", "from app.services import leaf\n")
        self.put("backend/tests/unit/test_b.py", "from backend.app.services import parent\n")
        self.put("backend/tests/unit/test_other.py", "import math\n")
        self.put("backend/app/services/leaf.py", "x = 1\n")
        self.put("backend/app/services/parent.py", "from .leaf import x\n")

    def put(self, path, value):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value)

    def plan(self, *paths):
        return selection.build_plan(list(paths), self.root)

    def test_transitive_imports_select_consumers_and_keep_unrelated_out(self):
        plan = self.plan("backend/app/services/leaf.py")
        self.assertFalse(plan["full"])
        self.assertIn("unit.test_a", plan["modules"])
        self.assertIn("unit.test_b", plan["modules"])
        self.assertNotIn("unit.test_other", plan["modules"])
        self.assertEqual(plan["reasons"]["unit.test_b"], ["backend/app/services/leaf.py",
                         "backend/app/services/parent.py", "backend/tests/unit/test_b.py"])

    def test_literal_patch_and_source_text_references_are_edges(self):
        self.put("backend/tests/unit/test_literal.py", 'patch("app.services.parent.run")\nPath("services/leaf.py")\n')
        plan = self.plan("backend/app/services/leaf.py")
        self.assertIn("unit.test_literal", plan["modules"])

    def test_deleted_or_uncovered_production_file_falls_back(self):
        for path in ("backend/app/services/deleted.py", "backend/app/services/new.py"):
            with self.subTest(path=path):
                self.assertTrue(self.plan(path)["full"])

    def test_shared_core_schema_support_and_frontend_api_fall_back(self):
        for path in ("backend/app/core/config.py", "backend/app/schemas/new.py",
                     "backend/tests/support/helper.py", "frontend/src/lib/api.ts",
                     "frontend/src/lib/product-capability-registry.json", ".env.production.template",
                     "frontend/package-lock.json", "backend/app/services/__init__.py"):
            with self.subTest(path=path):
                plan = self.plan(path)
                self.assertTrue(plan["full"])
                self.assertEqual(plan["modules"], selection.backend_modules(self.root))
                self.assertTrue(plan["typecheck"])

    def test_unparseable_code_fails_conservatively(self):
        self.put("backend/app/services/broken.py", "this is ???")
        self.assertTrue(self.plan("backend/app/services/leaf.py")["full"])

    def test_changed_test_and_docs_keep_smoke(self):
        plan = self.plan("backend/tests/unit/test_other.py")
        self.assertIn("unit.test_other", plan["modules"])
        for module in json.loads(selection.POLICY.read_text())["smoke_modules"]:
            self.assertIn(module, self.plan("docs/readme.md")["modules"])

    def test_frontend_alias_transitive_import_and_script_selection(self):
        self.put("frontend/src/leaf.ts", "export const x=1;")
        self.put("frontend/src/parent.ts", "export {x} from '@/leaf';")
        self.put("frontend/src/a.test.ts", "import {x} from './parent';")
        self.put("frontend/src/other.test.ts", "const x=1;")
        self.put("frontend/src/routes.json", '{"sourceFiles":["src/leaf.ts"]}')
        self.put("frontend/src/other.test.ts", "import routes from './routes.json';")
        self.put("frontend/package.json", '{"scripts":{"test:a":"node --import tsx src/a.test.ts","test:b":"node src/other.test.ts"}}')
        plan = self.plan("frontend/src/leaf.ts")
        self.assertEqual(plan["frontend_scripts"], ["test:a"])
        self.assertTrue(plan["typecheck"])
        self.assertFalse(plan["full"])

    def test_unregistered_frontend_test_runs_explicitly(self):
        self.put("frontend/src/unregistered.test.ts", "const x=1;")
        plan = self.plan("frontend/src/unregistered.test.ts")
        self.assertEqual(plan["frontend_commands"][0]["argv"],
                         ["node", "--import", "tsx", "src/unregistered.test.ts"])

    def test_frontend_source_reads_select_python_contract_and_dom_wrappers(self):
        self.put("frontend/src/leaf.ts", "export const x=1;")
        self.put("frontend/src/parent.ts", "export {x} from '@/leaf';")
        self.put("frontend/src/a.test.ts", "import {x} from './parent';")
        self.put("backend/tests/unit/test_frontend_contract.py", "Path('frontend/src/parent.ts').read_text()")
        self.put("backend/tests/unit/test_dom_wrapper.py", "subprocess.run(['node', 'src/a.test.ts'])")
        plan = self.plan("frontend/src/leaf.ts")
        self.assertFalse(plan["full"])
        self.assertIn("unit.test_frontend_contract", plan["modules"])
        self.assertIn("unit.test_dom_wrapper", plan["modules"])
        self.assertNotIn("unit.test_other", plan["modules"])
        self.assertEqual(plan["frontend_scripts"], ["test:a"])

    def test_nested_frontend_scripts_expand_without_duplicate_commands(self):
        self.put("frontend/package.json", json.dumps(dict(scripts={
            "test:a": "node src/a.test.ts", "test:b": "npm run test:a && node src/b.test.ts",
            "test:e2e": "playwright test"})))
        plan = self.plan("frontend/package.json")
        self.assertEqual([c["argv"] for c in plan["frontend_commands"]],
                         [["node", "src/a.test.ts"], ["node", "src/b.test.ts"]])


class RunnerSafetyTests(unittest.TestCase):
    def test_shards_keep_each_module_once_and_use_historical_durations(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "timings.json"
            path.write_text(json.dumps(dict(modules=dict(a=9, b=8, c=2, d=1))))
            with patch.object(runner, "TIMINGS", path):
                groups = runner.shards(["a", "b", "c", "d"], 2)
        self.assertEqual(groups, [["a", "d"], ["b", "c"]])

    def test_generated_databases_are_unique_and_business_or_remote_targets_rejected(self):
        with patch.dict(os.environ, {"TEST_PG_DSN":"postgresql://postgres@127.0.0.1/any_test"}):
            env = runner.isolated_env("yxdp2_suite_synthetic_test", Path("/tmp/synthetic"))
            self.assertIn("/yxdp2_suite_synthetic_test", env["TEST_PG_DSN"])
            self.assertEqual(env["TEST_PG_DSN"], env["AGENT_RUNTIME_TEST_PG_DSN"])
        for dsn in ("postgresql://postgres@127.0.0.1/pharmacy_review",
                    "postgresql://postgres@192.0.2.1/any_test"):
            with self.subTest(dsn=dsn), patch.dict(os.environ, {"TEST_PG_DSN":dsn}):
                with self.assertRaises(ValueError):
                    runner.isolated_env("yxdp2_suite_synthetic_test", Path("/tmp/synthetic"))

    def test_inherited_asset_paths_feature_flags_and_keys_are_not_forwarded(self):
        changes = dict(TEST_PG_DSN="postgresql://postgres@127.0.0.1/any_test",
                       LABEL_LIBRARY_PACKAGE="/synthetic/business-package", NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED="true",
                       OPENAI_API_KEY="synthetic-only", DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED="true")
        with patch.dict(os.environ, changes):
            env = runner.isolated_env("yxdp2_suite_synthetic_test", Path("/tmp/synthetic"))
        for key in set(changes) - {"TEST_PG_DSN"}:
            self.assertNotIn(key, env)
        self.assertEqual(env["LLM_MOCK_MODE"], "true")

    def test_business_database_cannot_be_dropped(self):
        with self.assertRaises(ValueError):
            runner.drop_owned_database({"TEST_PG_DSN":"postgresql://postgres@127.0.0.1/pharmacy_review"}, "pharmacy_review")

    def test_cleanup_waits_for_sessions_and_blocks_if_they_remain(self):
        env = {"TEST_PG_DSN": "postgresql://postgres@127.0.0.1/yxdp2_suite_cleanup_test"}
        connection = unittest.mock.MagicMock()
        connection.__enter__.return_value = connection
        connection.execute.return_value.fetchone.side_effect = [(1,), (0,)]
        with patch("psycopg.connect", return_value=connection), patch.object(runner.time, "sleep"):
            runner.drop_owned_database(env, "yxdp2_suite_cleanup_test")
        self.assertEqual(connection.execute.call_count, 3)
        self.assertIn("DROP DATABASE", str(connection.execute.call_args.args[0]))
        connection.reset_mock()
        connection.execute.return_value.fetchone.side_effect = None
        connection.execute.return_value.fetchone.return_value = (1,)
        with patch("psycopg.connect", return_value=connection), self.assertRaises(TimeoutError):
            runner.drop_owned_database(env, "yxdp2_suite_cleanup_test", wait_seconds=0)
        self.assertEqual(connection.execute.call_count, 1)

    def test_result_identity_survives_test_fixture_shadowing_id(self):
        class Case(unittest.TestCase):
            def test_business_id(self):
                self.id = "business-record"
        result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=runner.RecordedResult).run(
            unittest.TestSuite([Case("test_business_id")]))
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(len(result.events), 1)
        self.assertTrue(result.events[0]["id"].endswith("Case.test_business_id"))

    def test_class_fixture_error_is_reported(self):
        class Case(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise RuntimeError("synthetic fixture error")
            def test_never_ran(self):
                self.fail("must not execute")
        result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=runner.RecordedResult).run(
            unittest.TestSuite([Case("test_never_ran")]))
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(result.events[0]["status"], "error")
        self.assertTrue(result.events[0]["fixture"])

    def test_subtest_skip_identity_and_reason_are_part_of_comparison(self):
        class Case(unittest.TestCase):
            def runTest(self):
                for name in ("one", "two"):
                    with self.subTest(name=name):
                        self.skipTest("synthetic unavailable fixture")
        result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=runner.RecordedResult).run(
            unittest.TestSuite([Case()]))
        skips = [event for event in result.events if event.get("subtest")]
        self.assertEqual(len({event["id"] for event in skips}), 2)
        self.assertTrue(all("Case.runTest (name=" in event["id"] for event in skips))
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            left, right = Path(directory) / "left.json", Path(directory) / "right.json"
            data = dict(backend=dict(results=[dict(lane="active", events=result.events)]))
            runner.write_json(left, data)
            runner.write_json(right, data)
            self.assertEqual(runner.compare(left, right), 0)
            skips[0]["details"] = ["different skip reason"]
            runner.write_json(right, data)
            self.assertEqual(runner.compare(left, right), 1)

    def test_quarantine_does_not_accept_additional_or_changed_failures(self):
        entry = dict(failure_contains=["old failure"])
        self.assertTrue(runner.quarantine_matches(dict(status="failed", failure_messages=["old failure"]), entry))
        self.assertFalse(runner.quarantine_matches(dict(status="error", failure_messages=["old failure"]), entry))
        self.assertFalse(runner.quarantine_matches(dict(status="failed", failure_messages=["old failure", "new failure"]), entry))
        self.assertFalse(runner.quarantine_matches(dict(status="unexpected_success", failure_messages=[]), entry))
        class ChainedFailure(unittest.TestCase):
            def runTest(self):
                try:
                    raise AssertionError("old failure")
                except AssertionError:
                    raise AssertionError("new failure")
        result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=runner.RecordedResult).run(
            unittest.TestSuite([ChainedFailure()]))
        self.assertIn("old failure", result.events[0]["details"][0])
        self.assertFalse(runner.quarantine_matches(result.events[0], entry))

    def test_worker_crash_cannot_report_green(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = unittest.mock.Mock(returncode=7)
            proc.poll.return_value = 7
            with patch.object(runner.subprocess, "Popen", return_value=proc), \
                 patch.object(runner, "drop_owned_database"), \
                 patch.dict(os.environ, {"TEST_PG_DSN":"postgresql://postgres@127.0.0.1/any_test"}):
                result = runner.run_backend(dict(modules=["unit.synthetic"]), 1, Path(directory), 1)
            self.assertFalse(result["successful"])
            self.assertIn("no result", result["problems"][0])

    def test_stale_worker_receipt_cannot_report_green(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner.write_json(root / "active-1.json", dict(lane="active", modules=["unit.synthetic"],
                planned=["unit.synthetic.Case.test_case"], events=[dict(id="unit.synthetic.Case.test_case",
                status="passed", details=[], seconds=0)], missing=[], extra=[], tests=1, seconds=0,
                successful=True, database="old_test"))
            proc = unittest.mock.Mock(returncode=0)
            proc.poll.return_value = 0
            with patch.object(runner.subprocess, "Popen", return_value=proc), \
                 patch.object(runner, "drop_owned_database"), \
                 patch.dict(os.environ, {"TEST_PG_DSN":"postgresql://postgres@127.0.0.1/any_test"}):
                result = runner.run_backend(dict(modules=["unit.synthetic"]), 1, root, 1)
            self.assertFalse(result["successful"])

    def test_dist_gate_rejects_no_emit_even_with_previous_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            committed = root / "source/agent-runtime/dist"
            previous = root / "report/agent-runtime-dist"
            for folder in (committed, previous):
                folder.mkdir(parents=True)
                (folder / "a.js").write_text("previous compilation")
            with patch.object(runner, "ROOT", root / "source"), \
                 patch.object(runner.subprocess, "run", return_value=unittest.mock.Mock(returncode=0)):
                result = runner.check_runtime_dist(root / "report")
            self.assertNotEqual(result["code"], 0)


class NightlySafetyTests(unittest.TestCase):
    def invoke(self, state, *extra):
        with tempfile.TemporaryDirectory() as directory, patch.object(nightly, "source_state", return_value=state), \
                patch.object(nightly.subprocess, "Popen") as spawn, \
                patch.object(sys, "argv", ["nightly", "--logs", directory, *extra]), contextlib.redirect_stdout(io.StringIO()):
            code = nightly.main()
            receipt = json.loads(next(Path(directory).glob("*/receipt.json")).read_text())
            spawn.assert_not_called()
        return code, receipt

    def test_dirty_main_skips_without_touching_repo_or_starting_tests(self):
        code, receipt = self.invoke(("main", "a" * 40, " M synthetic.txt"))
        self.assertEqual(code, 0)
        self.assertEqual(receipt["reason"], "source_has_changes")

    def test_non_main_skips(self):
        _, receipt = self.invoke(("feature", "a" * 40, ""))
        self.assertEqual(receipt["reason"], "source_is_not_on_main")

    def test_predeploy_dirty_or_wrong_revision_blocks(self):
        for state in (("main", "a" * 40, " M x"), ("main", "a" * 40, "")):
            with self.subTest(state=state):
                code, receipt = self.invoke(state, "--purpose", "predeploy", "--revision", "b" * 40)
                self.assertEqual(code, 1)
                self.assertNotEqual(receipt["status"], "passed")
        with patch.object(Path, "is_file", return_value=True):
            code, receipt = self.invoke(("main", "a" * 40, ""), "--purpose", "predeploy",
                                        "--revision", "a" * 40, "--dry-run")
        self.assertEqual(code, 1)
        self.assertEqual(receipt["status"], "dry_run")


if __name__ == "__main__":
    unittest.main()
