#!/usr/bin/env python3
"""Fixed-fixture deep_agent verification for nsjail-dev mode.

Runs inside the backend-nsjail container. Verifies the full deep_agent
path through NsjailSandboxSession.

Usage:
    docker compose exec backend-nsjail python3 scripts/verify-nsjail-deep-agent.py

Prerequisites:
    - LLM_API_KEY / LLM_MODEL_NAME configured in .env
    - backend-nsjail container running with SANDBOX_BACKEND=nsjail

If LLM is not configured, the script exits with code 2 (skip, not fail).
"""
import os
import sys
import uuid

# Ensure we're in the right directory
if os.path.exists("/app/app"):
    os.chdir("/app")
sys.path.insert(0, ".")


def main():
    # ── Pre-checks ──
    from app.core.config import get_settings
    settings = get_settings()

    # Check sandbox backend
    from app.services.sandbox_backend_adapter import resolve_effective_backend
    backend = resolve_effective_backend()
    if backend != "nsjail":
        print(f"SKIP: effective backend is '{backend}', not 'nsjail'")
        print("This script must run in the nsjail-dev container.")
        sys.exit(2)
    print(f"OK: effective backend = {backend}")

    # Check LLM config — mock mode and disabled LLM are NOT acceptable.
    # Mock/disabled returns plain text (not code blocks), so run_deep_agent
    # would never execute code → false pass on all assertions.
    if os.getenv("LLM_MOCK_MODE", "").lower() in ("1", "true"):
        print("SKIP: LLM_MOCK_MODE=true produces plain text, not code blocks.")
        print("Gate 3 requires a real LLM. Disable mock mode and set LLM_API_KEY.")
        sys.exit(2)
    if os.getenv("LLM_ENABLED", "").lower() in ("0", "false"):
        print("SKIP: LLM_ENABLED=false — LLM is explicitly disabled.")
        print("Gate 3 requires a real LLM. Set LLM_ENABLED=true and LLM_API_KEY.")
        sys.exit(2)
    if hasattr(settings, "llm_enabled") and not settings.llm_enabled:
        print("SKIP: settings.llm_enabled=false — LLM is disabled in config.")
        print("Gate 3 requires a real LLM.")
        sys.exit(2)
    if not settings.llm_api_key:
        print("SKIP: LLM_API_KEY not set.")
        print("Gate 3 requires a real LLM to generate executable code blocks.")
        sys.exit(2)

    # ── Run deep_agent with fixed fixture ──
    from app.services.general_agent_runtime_service import run_deep_agent

    run_id = f"nsjail-verify-{uuid.uuid4().hex[:8]}"
    system_prompt = (
        "你是一个测试助手。请执行以下任务：\n"
        "1. 用 Python 代码把字符串 'fixture-ok' 写入 /output/fixture.txt\n"
        "2. 同时把 'fixture-ok' 打印到 stdout\n"
        "只输出一个 ```python 代码块，不要解释。"
    )
    user_input = "请执行上述任务。"

    print(f"Running deep_agent fixture (run_id={run_id})...")
    try:
        result = run_deep_agent(
            run_id=run_id,
            system_prompt=system_prompt,
            user_input=user_input,
            bound_files=[],
            agent_policy={
                "allow_code_execution": True,
                "max_steps": 3,
                "network_enabled": False,
            },
            version_meta={},
            llm_config={
                "model": settings.llm_model_name,
                "max_tokens": 2000,
            },
        )
    except Exception as e:
        print(f"FAIL: run_deep_agent raised {type(e).__name__}: {e}")
        sys.exit(1)

    # ── Assertions ──
    trace = result.get("trace", {})
    artifacts = result.get("artifacts", [])
    warnings = result.get("warnings", [])
    output = result.get("output", "")

    print(f"  output length: {len(output)}")
    print(f"  trace steps: {len(trace.get('steps', []))}")
    print(f"  artifacts: {[a.get('name') for a in artifacts]}")
    print(f"  warnings: {warnings}")
    print(f"  sandbox_backend: {trace.get('sandbox_backend')}")
    print(f"  sandbox_exit_reason: {trace.get('sandbox_exit_reason')}")
    print(f"  exec_count: {trace.get('exec_count')}")

    errors = []

    # Assert sandbox backend
    if trace.get("sandbox_backend") != "nsjail":
        errors.append(f"sandbox_backend={trace.get('sandbox_backend')}, expected 'nsjail'")

    # Assert exit reason
    if trace.get("sandbox_exit_reason") != "success":
        errors.append(f"sandbox_exit_reason={trace.get('sandbox_exit_reason')}, expected 'success'")

    # Assert at least one exec step
    if (trace.get("exec_count") or 0) < 1:
        errors.append(f"exec_count={trace.get('exec_count')}, expected >= 1")

    # Assert fixture artifact
    artifact_names = [a.get("name") for a in artifacts]
    if "fixture.txt" not in artifact_names:
        errors.append(f"fixture.txt not in artifacts: {artifact_names}")

    if errors:
        print("\nFAILED assertions:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)

    print("\nPASS: full deep_agent nsjail path verified.")
    print(f"  sandbox_backend: nsjail")
    print(f"  exit_reason: success")
    print(f"  exec_count: {trace.get('exec_count')}")
    print(f"  artifact fixture.txt: present")


if __name__ == "__main__":
    main()
