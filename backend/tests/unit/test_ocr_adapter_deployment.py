from __future__ import annotations

import re
import unittest
from pathlib import Path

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


class OcrAdapterDeploymentTests(unittest.TestCase):
    def test_prod_compose_uses_packaged_adapter_image(self) -> None:
        section = _compose_service_section(_read("docker-compose.prod.yml"), "ocr-adapter")

        self.assertIn("image: medai-ocr-adapter:${IMAGE_TAG:-latest}", section)
        self.assertIn("pull_policy: never", section)
        self.assertIn('expose:\n      - "8090"', section)
        self.assertIn("ADAPTER_INTERNAL_TOKEN:", section)
        self.assertIn("ZHIPU_API_KEY:", section)
        self.assertIn("VLLM_URL:", section)
        self.assertIn("VLLM_TOTAL_TIMEOUT_SECONDS:", section)
        self.assertNotIn("build:", section)

    def test_build_script_builds_saves_and_records_adapter_image(self) -> None:
        build = _read("scripts/build.sh")

        self.assertIn('docker build -t "medai-ocr-adapter:$tag"', build)
        self.assertIn("medai-ocr-adapter", build)
        self.assertIn('built = ["medai-backend", "medai-worker", "medai-frontend", "medai-ocr-adapter"]', build)

    def test_deploy_scripts_gate_adapter_env_image_and_ready_state(self) -> None:
        deploy = _read("scripts/deploy.sh")

        self.assertIn("validate_ocr_adapter_env", deploy)
        self.assertIn("ADAPTER_INTERNAL_TOKEN 不能为空", deploy)
        self.assertIn("ZHIPU_API_KEY 不能为空", deploy)
        self.assertIn("OCR_BACKEND=vllm 时 VLLM_URL 不能为空", deploy)
        self.assertIn("OCR_BACKEND=glmocr_sdk 尚未在当前发布切片实现", deploy)
        self.assertIn("ocr-adapter) printf 'medai-ocr-adapter:%s\\n' \"$tag\" ;;", deploy)
        self.assertIn("compose up -d ocr-adapter", deploy)
        self.assertIn("check_ocr_adapter_ready", deploy)

        for script_path in ("scripts/post-deploy-check.sh", "scripts/healthcheck.sh", "scripts/smoke-test.sh"):
            script = _read(script_path)
            with self.subTest(script=script_path):
                self.assertIn("ocr-adapter", script)
                self.assertIn("8090/ready", script)


if __name__ == "__main__":
    unittest.main()
