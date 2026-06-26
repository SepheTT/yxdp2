#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-}"

if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x "$ROOT/backend/.venv/bin/python" ]]; then
    PYTHON_BIN="$ROOT/backend/.venv/bin/python"
  else
    PYTHON_BIN="python3"
  fi
fi

TEST_TARGETS=(
  backend.tests.unit.test_default_agent_preflight_service
  backend.tests.unit.test_chat_reference_retrieval
  backend.tests.unit.test_tool_runtime_schema_golden
  backend.tests.unit.test_tool_runtime_orchestration_tools
  backend.tests.unit.test_tool_runtime_network_tools
  backend.tests.unit.test_sandbox_dispatch_context
  backend.tests.unit.test_deep_agent_runtime.TestAgentNetworkPolicyPermissions
  backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner
  backend.tests.unit.test_deep_agent_runtime.TestAgentLoopContextPreservation
)

if [[ "${1:-}" == "--list" ]]; then
  printf '%s\n' "${TEST_TARGETS[@]}"
  exit 0
fi

cd "$ROOT"
PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-/tmp/pycache}" \
PYTHONPATH="$ROOT/backend" \
  "$PYTHON_BIN" -m unittest "${TEST_TARGETS[@]}" -v
