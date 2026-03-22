#!/usr/bin/env python3
"""Gate 1 + Gate 4: Verify nsjail sandbox adapter works correctly.

Runs inside the backend-nsjail container. Tests the actual
NsjailSandboxSession code path used by deep_agent.

Usage:
    docker compose exec backend-nsjail python3 scripts/verify-nsjail-adapter.py
    # OR
    docker compose run --rm --entrypoint python3 nsjail-verify scripts/verify-nsjail-adapter.py

Exit codes: 0=all pass, 1=failure
"""
import os
import sys
import tempfile

if os.path.exists("/app/app"):
    os.chdir("/app")
sys.path.insert(0, ".")

PASS = 0
FAIL = 0


def check(num, desc, result):
    global PASS, FAIL
    if result:
        PASS += 1
        print(f"  [✓] #{num} {desc}")
    else:
        FAIL += 1
        print(f"  [✗] #{num} {desc}")


def main():
    print()
    print("═" * 50)
    print("  nsjail Adapter Verification (Gate 1 + Gate 4)")
    print("═" * 50)

    # ── Pre-check: backend must be nsjail ──
    from app.services.sandbox_backend_adapter import (
        resolve_effective_backend,
        create_sandbox_session,
        classify_exit,
    )

    backend = resolve_effective_backend()
    print(f"\n  effective backend: {backend}")
    if backend != "nsjail":
        print(f"\n  SKIP: backend is '{backend}', not 'nsjail'")
        sys.exit(2)
    check(0, f"effective backend = nsjail", True)

    # ── Create sandbox session ──
    inp = tempfile.mkdtemp(prefix="nsjail-verify-input-")
    # Write a test file to input
    with open(os.path.join(inp, "test.txt"), "w") as f:
        f.write("input-data\n")

    with create_sandbox_session(image="skill-runtime:latest", input_dir=inp) as s:
        print(f"  session backend: {s.backend_name}")
        check(1, f"session created (backend={s.backend_name})", s.backend_name == "nsjail")

        # ── #2: Basic execution ──
        rc, out, err = s.execute_command("echo hello-nsjail", timeout=10)
        check(2, "basic execution", rc == 0 and "hello-nsjail" in out)
        if rc != 0:
            print(f"    stderr: {err[:500]}")

        # ── #3: User identity (uid=1000 per cfg) ──
        rc, out, err = s.execute_command("id", timeout=10)
        check(3, f"user namespace (uid=1000)", rc == 0 and "uid=1000" in out)
        if rc == 0:
            print(f"    id: {out.strip()}")

        # ── #4: Python + packages ──
        rc, out, err = s.execute_command(
            "python3 -c \"import duckdb,pandas,openpyxl; print('packages-ok')\"",
            timeout=30,
        )
        check(4, "Python + packages (duckdb,pandas,openpyxl)", rc == 0 and "packages-ok" in out)

        # ── #5: Node.js ──
        rc, out, err = s.execute_command("node -e \"console.log('node-ok')\"", timeout=10)
        check(5, "Node.js", rc == 0 and "node-ok" in out)

        # ── #6: /input readable + truly read-only ──
        rc, out, err = s.execute_command("cat /input/test.txt", timeout=5)
        input_readable = rc == 0 and "input-data" in out
        # Verify write fails — capture exit code explicitly
        rc2, out2, _ = s.execute_command(
            "touch /input/forbidden 2>/dev/null; echo EXIT:$?", timeout=5)
        input_readonly = "EXIT:0" not in out2  # touch should return non-zero
        check(6, "/input readable + read-only",
              input_readable and input_readonly)

        # ── #7: /work writable + cross-step persistence ──
        rc, out, err = s.execute_command("echo step1 > /work/state.txt && cat /work/state.txt", timeout=5)
        step1_ok = rc == 0 and "step1" in out
        rc, out, err = s.execute_command("cat /work/state.txt", timeout=5)
        check(7, "/work cross-step persistence", step1_ok and rc == 0 and "step1" in out)

        # ── #8: /output writable + collection ──
        rc, out, err = s.execute_command("echo result > /output/result.txt", timeout=5)
        check(8, "/output writable", rc == 0)

        # ── #9: Network isolation ──
        rc, out, err = s.execute_command(
            "python3 -c \"import urllib.request; urllib.request.urlopen('http://1.1.1.1',timeout=2)\" 2>&1; echo EXIT:$?",
            timeout=10,
        )
        # Should fail (network isolated)
        check(9, "network isolation", "EXIT:0" not in out)

        # ── #10: Timeout enforcement ──
        rc, out, err = s.execute_command("sleep 30", timeout=2)
        exit_reason = classify_exit(rc, err)
        check(10, f"timeout enforcement (classify_exit={exit_reason})", exit_reason == "timeout")

        # ── #11: Artifact collection ──
        artifacts = s.collect_output_artifacts(tempfile.mkdtemp(prefix="nsjail-verify-output-"))
        artifact_names = [a.get("name") for a in artifacts]
        check(11, f"artifact collection ({artifact_names})", "result.txt" in artifact_names)

    print()
    print("═" * 50)
    print(f"  Results: {PASS} passed, {FAIL} failed (of {PASS + FAIL})")
    print("═" * 50)
    print()

    sys.exit(1 if FAIL > 0 else 0)


if __name__ == "__main__":
    main()
