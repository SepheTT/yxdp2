#!/usr/bin/env bash
# Focused regression runner for the Case Platform V1/V1.5 delivery line.
# Scope:
# - targeted backend unit tests for PR-1 ~ PR-10 core slices
# - frontend typecheck for the unified run page path
# - sample-skill end-to-end acceptance
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN="${CASE_PLATFORM_PYTHON_BIN:-}"
PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-/tmp/pycache}"
SKIP_ACCEPTANCE="${CASE_PLATFORM_SKIP_ACCEPTANCE:-0}"
SKIP_FRONTEND_TSC="${CASE_PLATFORM_SKIP_FRONTEND_TSC:-0}"

pick_python_bin() {
  if [[ -n "${PYTHON_BIN}" ]]; then
    echo "${PYTHON_BIN}"
    return
  fi
  if [[ -x "${ROOT_DIR}/backend/.venv/bin/python" ]]; then
    echo "${ROOT_DIR}/backend/.venv/bin/python"
    return
  fi
  if command -v python3 >/dev/null 2>&1; then
    echo "python3"
    return
  fi
  echo "python"
}

PYTHON_CMD="$(pick_python_bin)"

BACKEND_TEST_MODULES=(
  tests.unit.test_skill_run_service
  tests.unit.test_skill_runs_api
  tests.unit.test_general_engine
  tests.unit.test_skill_config_service
  tests.unit.test_extract_patient_facts_schema
  tests.unit.test_extract_clinical_facts_v1
  tests.unit.test_case_retrieval_key_migration
  tests.unit.test_case_runner_resource_service
  tests.unit.test_case_runner_resource_context
  tests.unit.test_rule_asset_service
  tests.unit.test_rule_assets_api
  tests.unit.test_derive_skill_views
  tests.unit.test_derived_views_reasoning
  tests.unit.test_sample_skill_bootstrap
  tests.unit.test_portable_method_package_contract
  tests.unit.test_portable_method_package_export_service
  tests.integration.test_portable_method_package_export_service
  tests.unit.test_local_skill_package_service
  tests.unit.test_portable_method_package_roundtrip
  tests.unit.test_skills_portable_package_api
  tests.unit.test_skill_normalizer_method_registry
  tests.unit.test_skill_normalizer_dryrun
  tests.unit.test_skill_normalizer_publish_gate
  tests.unit.test_skill_normalizer_nl_pipeline
  tests.unit.test_skill_normalizer_api
  tests.unit.test_skill_normalizer_capability_catalog
  tests.unit.test_phase8_stroke_golden_regression
  tests.unit.test_nl_authoring_fixtures_schema
  tests.integration.test_nl_authored_skill_publish
)

echo "=== Case Platform V1/V1.5 regression ==="
echo "python: ${PYTHON_CMD}"

echo ""
echo "=== 1) Targeted backend regression tests ==="
cd "${ROOT_DIR}/backend"
PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX}" "${PYTHON_CMD}" -m unittest "${BACKEND_TEST_MODULES[@]}" -v

if [[ "${SKIP_FRONTEND_TSC}" != "1" ]]; then
  echo ""
  echo "=== 2) Frontend typecheck ==="
  cd "${ROOT_DIR}/frontend"
  ./node_modules/.bin/tsc --noEmit
fi

if [[ "${SKIP_ACCEPTANCE}" != "1" ]]; then
  echo ""
  echo "=== 3) Sample-skill acceptance ==="
  cd "${ROOT_DIR}"
  ./scripts/run-case-platform-v15-acceptance.sh
fi

echo ""
echo "=== Regression complete ==="
