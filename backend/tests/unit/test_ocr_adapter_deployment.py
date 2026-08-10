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

        self.assertIn("image: medai-ocr-adapter:${OCR_ADAPTER_IMAGE_TAG:-${IMAGE_TAG:-latest}}", section)
        self.assertIn("pull_policy: never", section)
        self.assertIn("OCR_BACKEND: ${OCR_BACKEND:-mineru_api}", section)
        self.assertIn('expose:\n      - "8090"', section)
        self.assertIn("ADAPTER_INTERNAL_TOKEN:", section)
        self.assertIn("ZHIPU_API_KEY:", section)
        self.assertIn("MINERU_API_TOKEN:", section)
        self.assertIn("MINERU_MODEL_VERSION:", section)
        self.assertIn("MINERU_ZIP_MAX_COMPRESSED_MB:", section)
        self.assertIn("MINERU_ZIP_MAX_UNCOMPRESSED_MB:", section)
        self.assertIn("VLLM_URL:", section)
        self.assertIn("VLLM_TOTAL_TIMEOUT_SECONDS:", section)
        self.assertNotIn("build:", section)

    def test_compose_injects_mineru_selfhost_env(self) -> None:
        for compose_path in ("docker-compose.yml", "docker-compose.prod.yml"):
            section = _compose_service_section(_read(compose_path), "ocr-adapter")
            with self.subTest(compose=compose_path):
                self.assertIn("MINERU_SELFHOST_API_BASE: ${MINERU_SELFHOST_API_BASE:-}", section)
                self.assertIn("MINERU_SELFHOST_TOKEN: ${MINERU_SELFHOST_TOKEN:-}", section)
                self.assertIn(
                    "MINERU_SELFHOST_BACKEND: ${MINERU_SELFHOST_BACKEND:-pipeline}",
                    section,
                )

    def test_ocr_backend_env_lib_covers_all_providers(self) -> None:
        lib = _read("scripts/lib/ocr-backend-env.sh")

        # return-style 库（不 die），各 provider 分支 + 兜底齐全。
        self.assertIn("check_ocr_backend_env()", lib)
        self.assertIn("mineru_api)", lib)
        self.assertIn("mineru_selfhost)", lib)
        self.assertIn("zhipu_cloud)", lib)
        self.assertIn("vllm)", lib)
        self.assertIn("*)", lib)
        # 错误信息留在库里（脚本改成 source 后这些断言只能从库读到）。
        self.assertIn("OCR_BACKEND=mineru_api 时 MINERU_API_TOKEN 不能为空", lib)
        self.assertIn("OCR_BACKEND=mineru_selfhost 时 MINERU_SELFHOST_API_BASE 不能为空", lib)
        self.assertIn("ZHIPU_API_KEY 不能为空", lib)
        self.assertIn("OCR_BACKEND=vllm 时 VLLM_URL 不能为空", lib)
        self.assertIn(
            "允许 mineru_api / mineru_selfhost / zhipu_cloud / vllm", lib
        )
        # 三段超时公式 + PYTHON_BIN。
        self.assertIn("VLM_OCR_TIMEOUT_SECONDS 必须 >= MINERU_APPLY+POLL+DOWNLOAD_TIMEOUT_SECONDS + 20", lib)
        self.assertIn("${PYTHON_BIN:-python3}", lib)
        # selfhost 硬下限：POLL>=300 / VLM>=360，防 100/180 三段公式假绿。
        self.assertIn("p>=300 and v>=360", lib)
        self.assertIn("MINERU_POLL_TIMEOUT_SECONDS 必须 >= 300 且 VLM_OCR_TIMEOUT_SECONDS 必须 >= 360", lib)

    def test_hospital_offline_check_env_enforces_selfhost_timeout_floor(self) -> None:
        script = _read("scripts/hospital-offline-check-env.sh")
        # selfhost 分支硬下限：poll >= 300 且 vlm >= 360，与 ocr-backend-env.sh 同步。
        self.assertIn("poll < 300 or vlm < 360", script)
        self.assertIn("MINERU_POLL_TIMEOUT_SECONDS >= 300", script)
        self.assertIn("VLM_OCR_TIMEOUT_SECONDS >= 360", script)

    def test_hospital_env_example_defaults_to_27b_selfhost_without_reranker(self) -> None:
        prepare = _read("scripts/prepare_hospital_offline_delivery.sh")

        self.assertIn("LLM_MODEL_NAME=Qwen3.6-27B", prepare)
        self.assertIn("CHAT_AVAILABLE_MODELS=Qwen3.6-27B", prepare)
        self.assertIn("MODEL_REGISTRY_ENABLED=false", prepare)
        self.assertIn("LLM_FORCE_DEFAULT_MODEL_FOR_TASKS=true", prepare)
        self.assertIn("RERANKER_ENABLED=false", prepare)
        self.assertIn("OCR_BACKEND=mineru_selfhost", prepare)
        self.assertIn("MINERU_SELFHOST_BACKEND=pipeline", prepare)
        self.assertIn("VLM_OCR_BATCH_MAX_PAGES=100", prepare)
        self.assertIn("VLM_OCR_BATCH_MAX_SIZE_MB=50", prepare)

    def test_deploy_scripts_source_ocr_backend_env_lib(self) -> None:
        for script_path in (
            "scripts/deploy.sh",
            "scripts/deploy-main-fast.sh",
            "scripts/post-deploy-check.sh",
            "scripts/healthcheck.sh",
        ):
            script = _read(script_path)
            with self.subTest(script=script_path):
                self.assertIn("lib/ocr-backend-env.sh", script)
                self.assertIn("check_ocr_backend_env", script)

    def test_release_packaging_includes_scripts_lib(self) -> None:
        self.assertIn("scripts/lib", _read("scripts/build.sh"))
        self.assertIn("scripts/lib", _read("scripts/deploy-main-fast.sh"))

    def test_backend_worker_services_receive_timeout_retry_env(self) -> None:
        compose = _read("docker-compose.yml")
        prod = _read("docker-compose.prod.yml")

        self.assertIn("OCR_BACKEND: ${OCR_BACKEND:-mineru_api}", _compose_service_section(compose, "ocr-adapter"))

        for service in ("backend", "worker", "external-worker", "kb-worker", "scheduled-worker"):
            with self.subTest(compose="local", service=service):
                section = _compose_service_section(compose, service)
                self.assertIn("VLM_OCR_RETRY_LOCAL_TIMEOUT: ${VLM_OCR_RETRY_LOCAL_TIMEOUT:-false}", section)
                self.assertIn("OCR_ADAPTER_READY_URL:", section)

        self.assertIn("VLM_OCR_RETRY_LOCAL_TIMEOUT: ${VLM_OCR_RETRY_LOCAL_TIMEOUT:-false}", prod)
        self.assertIn("OCR_ADAPTER_READY_URL:", prod)
        self.assertIn("VLM_OCR_BATCH_MAX_PAGES:", prod)
        self.assertIn("VLM_OCR_BATCH_MAX_SIZE_MB:", prod)

    def test_hospital_document_ir_cutover_mode_reaches_prod_containers(self) -> None:
        prod = _read("docker-compose.prod.yml")
        template = _read(".env.production.template")
        prepare = _read("scripts/prepare_hospital_offline_delivery.sh")

        self.assertIn(
            "DOCUMENT_IR_UNIFIED_INGEST_MODE: ${DOCUMENT_IR_UNIFIED_INGEST_MODE:-shadow}",
            prod,
        )
        self.assertIn("DOCUMENT_IR_UNIFIED_INGEST_MODE=shadow", template)
        self.assertIn("DOCUMENT_IR_UNIFIED_INGEST_MODE=active", prepare)

    def test_build_script_builds_saves_and_records_adapter_image(self) -> None:
        build = _read("scripts/build.sh")

        self.assertIn(
            'docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -t "medai-ocr-adapter:$tag"',
            build,
        )
        self.assertIn("medai-ocr-adapter", build)
        self.assertIn('built = ["medai-backend", "medai-worker", "medai-frontend", "medai-ocr-adapter"]', build)

    def test_deploy_scripts_gate_adapter_env_image_and_ready_state(self) -> None:
        deploy = _read("scripts/deploy.sh")

        # Script-level checks stay in deploy.sh; provider-specific OCR validation is
        # delegated to scripts/lib/ocr-backend-env.sh (covered separately).
        self.assertIn("validate_ocr_adapter_env", deploy)
        self.assertIn("ADAPTER_INTERNAL_TOKEN 不能为空", deploy)
        self.assertIn("check_ocr_backend_env", deploy)
        self.assertIn("ocr-adapter) printf 'medai-ocr-adapter:%s\\n' \"$tag\" ;;", deploy)
        self.assertIn("compose up -d ocr-adapter", deploy)
        self.assertIn("check_ocr_adapter_ready", deploy)

        for script_path in ("scripts/post-deploy-check.sh", "scripts/healthcheck.sh", "scripts/smoke-test.sh"):
            script = _read(script_path)
            with self.subTest(script=script_path):
                self.assertIn("ocr-adapter", script)
                self.assertIn("8090/ready", script)

        # Provider OCR validation lives in the shared lib; deploy scripts only delegate.
        for script_path in ("scripts/deploy-main-fast.sh", "scripts/post-deploy-check.sh"):
            self.assertIn("check_ocr_backend_env", _read(script_path))
        # healthcheck delegates in aggregation style (fail, not die).
        self.assertIn("check_ocr_backend_env", _read("scripts/healthcheck.sh"))


if __name__ == "__main__":
    unittest.main()
