from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[3]


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def _compose_service_section(compose: str, service_name: str) -> str:
    pattern = re.compile(rf"^  {re.escape(service_name)}:\n", re.MULTILINE)
    match = pattern.search(compose)
    if not match:
        raise AssertionError(f"service not found: {service_name}")
    next_match = re.search(r"^  [A-Za-z0-9_-]+:\n", compose[match.end() :], re.MULTILINE)
    end = match.end() + next_match.start() if next_match else len(compose)
    return compose[match.start() : end]


class RerankerOfflineDeploymentTests(unittest.TestCase):
    def test_backend_dependency_declares_flag_embedding(self) -> None:
        pyproject = _read("backend/pyproject.toml")
        self.assertIn('"FlagEmbedding==1.4.0"', pyproject)
        self.assertIn('"transformers==4.57.6"', pyproject)
        self.assertIn('"huggingface-hub>=0.23.0"', pyproject)

    def test_shared_backend_runtime_image_prefetches_bge_model(self) -> None:
        dockerfile = _read("backend/Dockerfile")
        self.assertIn("ARG RERANKER_MODEL_REPO=BAAI/bge-reranker-v2-m3", dockerfile)
        self.assertIn('RERANKER_MODEL_REPO="$RERANKER_MODEL_REPO"', dockerfile)
        self.assertIn('RERANKER_MODEL_LOCAL_PATH="$RERANKER_MODEL_LOCAL_PATH"', dockerfile)
        self.assertIn("snapshot_download(repo_id=repo", dockerfile)
        self.assertIn("COPY --from=deps /opt/medai /opt/medai", dockerfile)
        self.assertIn("RERANKER_MODEL_NAME=/opt/medai/models/bge-reranker-v2-m3", dockerfile)
        self.assertIn("RERANKER_USE_FP16=false", dockerfile)
        self.assertIn("EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false", dockerfile)
        self.assertFalse((REPO_ROOT / "backend/Dockerfile.worker").exists())

    def test_prod_compose_uses_baked_model_and_disables_llm_fallback(self) -> None:
        compose = _read("docker-compose.prod.yml")
        self.assertIn(
            "RERANKER_MODEL_NAME: ${RERANKER_MODEL_NAME:-/opt/medai/models/bge-reranker-v2-m3}",
            compose,
        )
        self.assertIn(
            "EVIDENCE_RERANK_LLM_FALLBACK_ENABLED: ${EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:-false}",
            compose,
        )
        self.assertIn("RERANKER_USE_FP16: ${RERANKER_USE_FP16:-false}", compose)
        self.assertIn("HF_HUB_OFFLINE: ${HF_HUB_OFFLINE:-1}", compose)
        self.assertIn("TRANSFORMERS_OFFLINE: ${TRANSFORMERS_OFFLINE:-1}", compose)

    def test_dev_compose_injects_reranker_env_to_runtime_services(self) -> None:
        compose = _read("docker-compose.yml")
        self.assertGreaterEqual(compose.count("RERANKER_MODEL_NAME:"), 4)
        for service in ("backend", "worker", "external-worker", "kb-worker"):
            with self.subTest(service=service):
                section = _compose_service_section(compose, service)
                self.assertIn("RERANKER_MODEL_NAME:", section)
                self.assertIn("EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:", section)
                self.assertIn("HF_HUB_OFFLINE:", section)

    def test_release_build_and_deploy_scripts_gate_reranker_readiness(self) -> None:
        build = _read("scripts/build.sh")
        self.assertIn("verify_reranker_image", build)
        self.assertIn("python -m app.cli.reranker_check --load-model", build)
        self.assertIn('docker run --rm "medai-backend:$tag"', build)
        self.assertIn('docker tag "medai-backend:$tag" "medai-worker:$tag"', build)
        self.assertIn("prepare-reranker-offline-assets.sh install-reranker-offline-assets.sh", build)

        deploy = _read("scripts/deploy.sh")
        self.assertIn("validate_reranker_env", deploy)
        self.assertIn("check_reranker_ready", deploy)
        self.assertIn("EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false", deploy)

        post_deploy = _read("scripts/post-deploy-check.sh")
        self.assertIn("check_reranker_ready", post_deploy)
        self.assertIn("python -m app.cli.reranker_check --load-model", post_deploy)

        healthcheck = _read("scripts/healthcheck.sh")
        self.assertIn("BGE Reranker", healthcheck)
        self.assertIn("python -m app.cli.reranker_check --load-model", healthcheck)

        smoke = _read("scripts/smoke-test.sh")
        self.assertIn("python -m app.cli.reranker_check --load-model", smoke)
        self.assertIn('env_true "${EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:-false}"', smoke)
        self.assertNotIn('[[ "${EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:-false}" != "true" ]]', smoke)

    def test_offline_asset_scripts_and_runbook_exist(self) -> None:
        self.assertTrue((REPO_ROOT / "scripts/prepare-reranker-offline-assets.sh").exists())
        self.assertTrue((REPO_ROOT / "scripts/install-reranker-offline-assets.sh").exists())
        env_example = _read("backend/.env.example")
        self.assertIn("RERANKER_MODEL_NAME=BAAI/bge-reranker-v2-m3", env_example)
        self.assertNotIn("RERANKER_MODEL_NAME=/opt/medai/models/bge-reranker-v2-m3", env_example)
        prepare = _read("scripts/prepare-reranker-offline-assets.sh")
        self.assertIn("transformers==4.57.6", prepare)
        self.assertIn("--platform \"$RERANKER_TARGET_PLATFORM\"", prepare)
        self.assertIn("--only-binary=:all:", prepare)
        install = _read("scripts/install-reranker-offline-assets.sh")
        self.assertIn('"transformers==4.57.6"', install)
        self.assertIn("validate_target_model_dir", install)
        self.assertIn("bge-reranker", install)
        self.assertIn("unsafe TARGET_MODEL_DIR", install)
        doc = _read("docs/RERANKER_OFFLINE_DEPLOYMENT.md")
        self.assertIn("FlagEmbedding==1.4.0", doc)
        self.assertIn("transformers==4.57.6", doc)
        self.assertIn("BAAI/bge-reranker-v2-m3", doc)
        self.assertIn("EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false", doc)
        self.assertIn("RERANKER_TARGET_PLATFORM=manylinux2014_x86_64", doc)

    def test_install_offline_assets_rejects_dangerous_target_model_dir(self) -> None:
        env = dict(os.environ)
        env.update(
            {
                "PYTHON_BIN": sys.executable,
                "TARGET_MODEL_DIR": "/",
            }
        )
        result = subprocess.run(
            [str(REPO_ROOT / "scripts/install-reranker-offline-assets.sh"), "/tmp/nonexistent-reranker-assets"],
            cwd=str(REPO_ROOT),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TARGET_MODEL_DIR 不安全", result.stderr)

    def test_reranker_check_cli_disabled_json(self) -> None:
        env = dict(os.environ)
        env.update(
            {
                "PYTHONPATH": str(REPO_ROOT / "backend"),
                "RERANKER_ENABLED": "false",
            }
        )
        result = subprocess.run(
            [sys.executable, "-m", "app.cli.reranker_check", "--json"],
            cwd=str(REPO_ROOT),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"ready": true', result.stdout)
        self.assertIn('"enabled": false', result.stdout)


class RerankerStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        import app.retrieval.reranker as mod

        self._mod = mod
        self._orig_reranker = mod._reranker
        self._orig_failed = mod._reranker_load_failed
        self._orig_last_error = mod._reranker_last_error
        self._orig_scoring_ready = mod._reranker_scoring_ready
        mod._reranker = None
        mod._reranker_load_failed = False
        mod._reranker_last_error = ""
        mod._reranker_scoring_ready = False

    def tearDown(self) -> None:
        self._mod._reranker = self._orig_reranker
        self._mod._reranker_load_failed = self._orig_failed
        self._mod._reranker_last_error = self._orig_last_error
        self._mod._reranker_scoring_ready = self._orig_scoring_ready

    @patch("app.retrieval.reranker.get_settings")
    def test_assert_ready_returns_when_disabled(self, mock_settings) -> None:
        from types import SimpleNamespace

        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=False,
            reranker_model_name="BAAI/bge-reranker-v2-m3",
            reranker_use_fp16=False,
        )
        status = self._mod.assert_reranker_ready(load_model=True)
        self.assertFalse(status["enabled"])
        self.assertFalse(status["load_attempted"])

    @patch("app.retrieval.reranker.importlib_util.find_spec", return_value=None)
    @patch("app.retrieval.reranker.get_settings")
    def test_assert_ready_fails_when_package_missing(self, mock_settings, _mock_find_spec) -> None:
        from types import SimpleNamespace

        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="BAAI/bge-reranker-v2-m3",
            reranker_use_fp16=False,
        )
        with self.assertRaisesRegex(RuntimeError, "FlagEmbedding is not installed"):
            self._mod.assert_reranker_ready(load_model=True)
        self.assertFalse(self._mod._reranker_load_failed)

    @patch("app.retrieval.reranker.importlib_util.find_spec", return_value=object())
    @patch("app.retrieval.reranker.get_settings")
    def test_assert_ready_fails_when_local_model_path_missing(self, mock_settings, _mock_find_spec) -> None:
        from types import SimpleNamespace

        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="/tmp/medai-missing/bge-reranker-v2-m3",
            reranker_use_fp16=False,
        )
        with self.assertRaisesRegex(RuntimeError, "local reranker model path does not exist"):
            self._mod.assert_reranker_ready(load_model=True)
        self.assertFalse(self._mod._reranker_load_failed)

    @patch("app.retrieval.reranker.importlib_util.find_spec", return_value=object())
    @patch("app.retrieval.reranker.get_settings")
    def test_get_status_treats_tilde_model_name_as_local_path(self, mock_settings, _mock_find_spec) -> None:
        from types import SimpleNamespace

        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="~/definitely-missing-medai-bge-reranker-v2-m3",
            reranker_use_fp16=False,
        )

        status = self._mod.get_reranker_status(load_model=False)

        self.assertTrue(status["model_is_local_path"])
        self.assertFalse(status["model_path_exists"])

    @patch("app.retrieval.reranker.importlib_util.find_spec", return_value=object())
    @patch("app.retrieval.reranker.get_settings")
    def test_assert_ready_fails_with_last_error_when_load_fails(self, mock_settings, _mock_find_spec) -> None:
        from types import SimpleNamespace

        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="BAAI/bge-reranker-v2-m3",
            reranker_use_fp16=False,
        )
        with patch("app.retrieval.reranker._get_reranker", return_value=None):
            self._mod._reranker_last_error = "ImportError: broken"
            with self.assertRaisesRegex(RuntimeError, "ImportError: broken"):
                self._mod.assert_reranker_ready(load_model=True)

    @patch("app.retrieval.reranker.importlib_util.find_spec", return_value=object())
    @patch("app.retrieval.reranker.get_settings")
    def test_assert_ready_runs_real_scoring_probe(self, mock_settings, _mock_find_spec) -> None:
        from types import SimpleNamespace

        class FakeReranker:
            def compute_score(self, pairs, *, normalize):
                self.pairs = pairs
                self.normalize = normalize
                return [0.75]

        fake = FakeReranker()
        self._mod._reranker = fake
        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="BAAI/bge-reranker-v2-m3",
            reranker_use_fp16=False,
        )
        status = self._mod.assert_reranker_ready(load_model=True)

        self.assertTrue(status["scoring_checked"])
        self.assertTrue(status["scoring_ready"])
        self.assertTrue(self._mod.is_reranker_ready_in_process())
        self.assertEqual(status["scoring_probe_score"], 0.75)
        self.assertTrue(fake.normalize)
        self.assertEqual(len(fake.pairs), 1)

    @patch("app.retrieval.reranker.importlib_util.find_spec", return_value=object())
    @patch("app.retrieval.reranker.get_settings")
    def test_assert_ready_fails_when_scoring_api_is_incompatible(
        self,
        mock_settings,
        _mock_find_spec,
    ) -> None:
        from types import SimpleNamespace

        class BrokenReranker:
            def compute_score(self, _pairs, *, normalize):
                del normalize
                raise AttributeError("prepare_for_model")

        mock_settings.return_value = SimpleNamespace(
            reranker_enabled=True,
            reranker_model_name="BAAI/bge-reranker-v2-m3",
            reranker_use_fp16=False,
        )
        with patch(
            "app.retrieval.reranker._get_reranker",
            return_value=BrokenReranker(),
        ):
            with self.assertRaisesRegex(RuntimeError, "prepare_for_model"):
                self._mod.assert_reranker_ready(load_model=True)

    def test_fast_answer_warmup_uses_one_realistic_eighteen_pair_batch(self) -> None:
        class FakeReranker:
            def compute_score(self, pairs, *, normalize):
                self.pairs = pairs
                self.normalize = normalize
                return [0.5] * len(pairs)

        fake = FakeReranker()
        with patch("app.retrieval.reranker._get_reranker", return_value=fake):
            result = self._mod.warm_fast_answer_reranker_batch()

        self.assertEqual(result["batch_probe_pair_count"], 18)
        self.assertEqual(len(fake.pairs), 18)
        self.assertTrue(fake.normalize)
        lengths = [len(pair[1]) for pair in fake.pairs]
        self.assertGreater(max(lengths), 500)
        self.assertLess(min(lengths), 100)


if __name__ == "__main__":
    unittest.main()
