#!/usr/bin/env python3
"""Bounded acceptance harness for the document-grounded Chat V2 repair.

Implements the four subcommands frozen by
`tasks/document-grounded-chat-v2-answer-projection-and-coverage-repair-plan-2026-08-02.md`:

    fingerprint  record the sanitized dependency/import identity
    test         run the frozen backend module list and emit a structured result
    serve        launch the isolated loopback candidate backend (no lifespan)
    run          drive the real API gate and write an external sanitized receipt

Nothing here writes inside the candidate worktree except the caller-named temp
directory, and no secret, credential, header value, or raw env value is ever
persisted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "document_grounded_chat_v2_acceptance_v1"
BASELINE_COMMIT = "a238d978dee9a0fdb1e64e8d603ce0463d982a90"
CANDIDATE_BRANCH = "codex/document-grounded-chat-v2-repair"
RECEIPT_DIR_REQUIRED = "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks"

# Section 8.1 — frozen, not discretionary.
FROZEN_TEST_MODULES = (
    "backend.tests.unit.test_document_grounded_dual_layer_rag",
    "backend.tests.unit.test_document_grounded_chat_service",
    "backend.tests.unit.test_unified_chat_artifacts",
    "backend.tests.unit.test_default_agent_kb_grounding_v2",
    "backend.tests.unit.test_default_agent_kb_grounding_smoke",
    "backend.tests.unit.test_chat_artifact_knowledge_grounding",
    "backend.tests.unit.test_document_distillation_lifecycle_service",
    "backend.tests.unit.test_default_agent_kb_scope_integration",
    "backend.tests.unit.test_default_agent_kb_scope_service",
    "backend.tests.unit.test_chat_message_knowledge_source_service",
    "backend.tests.unit.test_chat",
)

# Section 6.1 — the Git-derived delta may contain nothing else.
CHANGE_UNIVERSE = frozenset({
    "backend/app/services/document_grounded_chat_service.py",
    "backend/app/services/document_dual_layer_rag_service.py",
    "backend/app/services/chat_message_adapter.py",
    "backend/app/services/document_distillation_lifecycle_service.py",
    "backend/app/api/v1/chat.py",
    "backend/app/llm/prompts/tasks/document_rag_answerability_v2.md",
    "backend/tests/unit/test_document_grounded_chat_service.py",
    "backend/tests/unit/test_document_grounded_dual_layer_rag.py",
    "backend/tests/unit/test_unified_chat_artifacts.py",
    "backend/tests/unit/test_default_agent_kb_grounding_v2.py",
    "backend/tests/unit/test_document_distillation_lifecycle_service.py",
    "frontend/src/lib/document-grounded-chat.ts",
    "frontend/src/lib/document-grounded-chat.test.ts",
    "frontend/src/components/chat/DocumentGroundedAnswer.tsx",
    "frontend/src/components/chat/DocumentGroundedAnswer.test.tsx",
    "backend/tests/fixtures/document_grounded_chat_v2_regression_2026_08_02.json",
    "scripts/document_grounded_chat_v2_acceptance.py",
})

# Section 1.6 — the only extra keys a returned context may carry.
CONTEXT_EXTRA_KEY_ALLOWLIST = frozenset({"document_title", "source_title"})

# Section 4.4 — the persisted/streamed answer allowlist.
PUBLIC_ANSWER_FIELDS = frozenset({
    "contract_version", "decision_status", "answerability", "answer_status",
    "answer_text", "answer_markdown", "evidence_tier", "clarifying_question",
    "missing_information", "knowledge_citations", "raw_block_matches",
    "document_groups", "absence_proven", "answer_interpretation", "limitations",
    "safe_actions", "audit", "retrieval_path", "retrieval_mode",
    "reranker_applied", "retrieval_meta", "timings_ms", "checked_candidate_ids",
    "fast_checked_candidate_ids", "deep_checked_candidate_ids",
    "checked_candidate_count", "omitted_candidate_count",
})
FORBIDDEN_ANSWER_FIELDS = ("candidate_records", "conflict_candidates", "resolved_claims")
ANSWER_MAX_BYTES = 128 * 1024

# Section 8.3 — the child process only inherits these OS variables.
OS_ENV_ALLOWLIST = (
    "PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
)


class AcceptanceError(RuntimeError):
    """A gate failed; no success receipt may be produced."""


# ── identity ────────────────────────────────────────────────────────────


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=str(root), capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise AcceptanceError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def candidate_identity(root: Path) -> dict[str, Any]:
    """Git-derived candidate delta plus a content hash map (section 0.2)."""
    root = root.resolve()
    changed = _git(root, "diff", "--name-only", BASELINE_COMMIT, "--").split("\n")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard").split("\n")
    delta = sorted({path.strip() for path in [*changed, *untracked] if path.strip()})

    outside = [path for path in delta if path not in CHANGE_UNIVERSE]
    if outside:
        raise AcceptanceError(f"candidate delta outside the fixed universe: {outside}")

    hashes: dict[str, str] = {}
    for rel in delta:
        target = root / rel
        if target.is_symlink() or not target.is_file():
            raise AcceptanceError(f"delta path is not an existing regular file: {rel}")
        hashes[rel] = _sha256_file(target)
    if set(hashes) != set(delta):
        raise AcceptanceError("candidate hash map does not equal the delta set")

    return {
        "baseline_commit": BASELINE_COMMIT,
        "branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip(),
        "delta_paths": delta,
        "file_sha256": hashes,
        "tree_identity": _sha256_bytes(_canonical_json(hashes).encode("utf-8")),
    }


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    tmp.write_text(_canonical_json(payload) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ── fingerprint ─────────────────────────────────────────────────────────


def build_fingerprint(root: Path) -> dict[str, Any]:
    root = root.resolve()
    freeze = subprocess.run(
        [sys.executable, "-m", "pip", "freeze", "--disable-pip-version-check"],
        capture_output=True, text=True, check=False,
    )
    if freeze.returncode != 0:
        raise AcceptanceError("pip freeze failed")
    packages = sorted(line.strip() for line in freeze.stdout.splitlines() if line.strip())

    sys.path.insert(0, str(root / "backend"))
    import app  # noqa: PLC0415 - deliberately imported from the candidate root

    app_file = Path(app.__file__).resolve()
    if root not in app_file.parents:
        raise AcceptanceError(f"app import path escapes the candidate root: {app_file}")
    prompt_root = (root / "backend" / "app" / "llm" / "prompts").resolve()
    lockfile = root / "frontend" / "package-lock.json"

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "dependency_preflight",
        "generated_at": _utc_now(),
        "python_version": sys.version.split()[0],
        "python_executable_sha256": _sha256_bytes(sys.executable.encode("utf-8")),
        "pip_freeze_sha256": _sha256_bytes("\n".join(packages).encode("utf-8")),
        "pip_package_count": len(packages),
        "candidate_app_file": str(app_file),
        "prompt_root": str(prompt_root),
        "frontend_package_lock_sha256": (
            _sha256_file(lockfile) if lockfile.is_file() else ""
        ),
    }


def fingerprint_signature(preflight: dict[str, Any]) -> str:
    return _sha256_bytes(_canonical_json({
        key: preflight.get(key)
        for key in (
            "python_version", "pip_freeze_sha256", "candidate_app_file",
            "prompt_root", "frontend_package_lock_sha256",
        )
    }).encode("utf-8"))


def cmd_fingerprint(args: argparse.Namespace) -> int:
    payload = build_fingerprint(Path(args.candidate_root))
    payload["fingerprint_sha256"] = fingerprint_signature(payload)
    _atomic_write_json(Path(args.output), payload)
    print(f"dependency preflight written: {args.output}")
    return 0


# ── test ────────────────────────────────────────────────────────────────


def cmd_test(args: argparse.Namespace) -> int:
    root = Path(args.candidate_root).resolve()
    preflight = json.loads(Path(args.dependency_preflight).read_text(encoding="utf-8"))
    identity = candidate_identity(root)

    os.chdir(root)
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "backend"))

    started = time.monotonic()
    started_at = _utc_now()
    suite = unittest.TestLoader().loadTestsFromNames(list(FROZEN_TEST_MODULES))
    # Test chatter is deliberately not captured into the structured result.
    runner = unittest.TextTestRunner(verbosity=2, stream=sys.stderr)
    result = runner.run(suite)
    duration_ms = int((time.monotonic() - started) * 1000)
    exit_code = 0 if result.wasSuccessful() else 1

    payload = {
        "schema_version": SCHEMA_VERSION,
        "kind": "backend_test_result",
        "argv": [sys.executable, "-m", "unittest", "-v", *FROZEN_TEST_MODULES],
        "modules": list(FROZEN_TEST_MODULES),
        "started_at": started_at,
        "ended_at": _utc_now(),
        "duration_ms": duration_ms,
        "exit_code": exit_code,
        "testsRun": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "unexpected_successes": len(result.unexpectedSuccesses),
        "candidate_identity": identity,
        "dependency_preflight_sha256": _sha256_file(Path(args.dependency_preflight)),
        "dependency_fingerprint_sha256": preflight.get("fingerprint_sha256", ""),
    }
    _atomic_write_json(Path(args.output), payload)
    print(
        f"backend test result written: {args.output} "
        f"(exit={exit_code} run={result.testsRun} "
        f"failures={len(result.failures)} errors={len(result.errors)} "
        f"skipped={len(result.skipped)})"
    )
    return exit_code


# ── serve ───────────────────────────────────────────────────────────────


def parse_env_file(path: Path) -> dict[str, str]:
    """First-value-wins parser mirroring `app.core.config._load_env_file`.

    The file is parsed into memory only; it is never sourced as shell code and
    never copied into the candidate worktree.
    """
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        name = key.strip()
        if not name or name in values:
            continue
        values[name] = value.strip().strip('"').strip("'")
    return values


REQUIRED_EFFECTIVE_CONFIG = {
    "FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2": "true",
    "LLM_MOCK_MODE": "false",
    "MODEL_REGISTRY_ENABLED": "true",
    "LLM_MODEL_NAME": "deepseek-v4-flash",
    "EMBEDDING_MODEL_NAME": "bge-m3",
}


def _assert_effective_config(root: Path, env: dict[str, str]) -> dict[str, Any]:
    preserved = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update(env)
        sys.path.insert(0, str(root / "backend"))
        from app.core.config import get_settings  # noqa: PLC0415
        from app.core.forbidden_models import (  # noqa: PLC0415
            assert_api_base_allowed,
            assert_model_allowed,
        )
        from app.llm.model_router import resolve_task_model  # noqa: PLC0415
        from app.services.document_dual_layer_rag_service import (  # noqa: PLC0415
            ANSWERABILITY_V2_MODEL,
            ANSWERABILITY_V2_TASK,
        )

        get_settings.cache_clear()
        settings = get_settings()

        effective = {
            "FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2": str(
                bool(settings.feature_default_agent_kb_grounding_v2)
            ).lower(),
            "LLM_MOCK_MODE": str(bool(settings.llm_mock_mode)).lower(),
            "MODEL_REGISTRY_ENABLED": str(settings.model_registry_enabled),
            "LLM_MODEL_NAME": str(settings.llm_model_name),
            "EMBEDDING_MODEL_NAME": str(settings.embedding_model_name),
        }
        for key, expected in REQUIRED_EFFECTIVE_CONFIG.items():
            if effective[key] != expected:
                raise AcceptanceError(
                    f"effective config mismatch: {key}={effective[key]!r} "
                    f"expected {expected!r}"
                )

        answerability_model = str(resolve_task_model(ANSWERABILITY_V2_TASK) or "")
        if answerability_model != ANSWERABILITY_V2_MODEL:
            raise AcceptanceError(
                f"{ANSWERABILITY_V2_TASK} routes to {answerability_model!r}, "
                f"expected {ANSWERABILITY_V2_MODEL!r}"
            )
        if not str(settings.llm_api_key or "").strip():
            raise AcceptanceError("LLM API credential is not configured")

        assert_model_allowed(
            settings.llm_model_name, answerability_model, where="acceptance serve"
        )
        assert_api_base_allowed(settings.llm_api_base, where="acceptance serve")

        pg_target = re.sub(r"//[^@]*@", "//", str(settings.pg_dsn or ""))
        if "127.0.0.1:5432/pharmacy_review" not in pg_target:
            raise AcceptanceError(f"unexpected PG target: {pg_target}")
        if "127.0.0.1:6333" not in str(settings.qdrant_url or ""):
            raise AcceptanceError(f"unexpected Qdrant target: {settings.qdrant_url}")

        return {
            **effective,
            "answerability_v2_model": answerability_model,
            "llm_api_credential_configured": True,
            "pg_target": pg_target,
            "pg_schema": str(getattr(settings, "pg_schema", "public")),
            "qdrant_url": str(settings.qdrant_url),
        }
    finally:
        os.environ.clear()
        os.environ.update(preserved)


def cmd_serve(args: argparse.Namespace) -> int:
    root = Path(os.environ.get("YXDP2_DOC_CHAT_CANDIDATE_ROOT", ".")).resolve()
    if args.lifespan != "off":
        raise AcceptanceError("--lifespan off is mandatory for the candidate backend")

    env_files = [Path(value).resolve() for value in args.env_file]
    parsed: dict[str, str] = {}
    for env_file in env_files:
        for key, value in parse_env_file(env_file).items():
            parsed.setdefault(key, value)

    child_env = {
        key: os.environ[key] for key in OS_ENV_ALLOWLIST if key in os.environ
    }
    child_env.update(parsed)
    # Caller-supplied application variables cannot override the frozen files.
    child_env["AUTH_DEBUG_MODE"] = "true"
    child_env["PYTHONPATH"] = str(root / "backend")
    child_env["PYTHONPYCACHEPREFIX"] = os.environ.get(
        "YXDP2_DOC_CHAT_TMP_DIR", "/tmp/pycache"
    )
    child_env["TMPDIR"] = os.environ.get("TMPDIR", "/tmp")

    effective = _assert_effective_config(root, dict(child_env))
    preflight = build_fingerprint(root)
    preflight["fingerprint_sha256"] = fingerprint_signature(preflight)
    preflight.update({
        "kind": "runtime_preflight",
        "effective_config": effective,
        "env_file_sha256": {
            str(path): (_sha256_file(path) if path.is_file() else "")
            for path in env_files
        },
        "candidate_identity": candidate_identity(root),
        "argv": ["python", "-m", "uvicorn", "app.main:app",
                 "--host", args.host, "--port", str(args.port), "--lifespan", "off"],
        "dependency_preflight_sha256": _sha256_file(Path(args.dependency_preflight)),
    })
    _atomic_write_json(Path(args.preflight_json), preflight)

    supplied = json.loads(Path(args.dependency_preflight).read_text(encoding="utf-8"))
    if supplied.get("fingerprint_sha256") != preflight["fingerprint_sha256"]:
        raise AcceptanceError("serve dependency fingerprint differs from the preflight")

    os.chdir(root)
    # exec keeps the PID stable so the supervisor can terminate exactly this one.
    os.execve(  # noqa: S606 - fixed argv, no shell
        sys.executable,
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", args.host, "--port", str(args.port), "--lifespan", "off"],
        child_env,
    )
    return 0  # unreachable


# ── run ─────────────────────────────────────────────────────────────────


class ApiClient:
    def __init__(self, base_url: str, user_id: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._user_id = user_id

    def _request(self, method: str, path: str, body: Any = None, *, stream: bool = False):
        data = _canonical_json(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(  # noqa: S310 - fixed loopback base URL
            f"{self.base_url}{path}", data=data, method=method
        )
        request.add_header("Content-Type", "application/json")
        # The header value is never written to any receipt.
        request.add_header("X-User-Id", self._user_id)
        try:
            with urllib.request.urlopen(request, timeout=180) as response:  # noqa: S310
                payload = response.read().decode("utf-8")
                return response.status, payload
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", errors="replace")

    def get_json(self, path: str) -> tuple[int, Any]:
        status, payload = self._request("GET", path)
        try:
            return status, json.loads(payload)
        except json.JSONDecodeError:
            return status, None

    def post_json(self, path: str, body: Any) -> tuple[int, Any]:
        status, payload = self._request("POST", path, body)
        try:
            return status, json.loads(payload)
        except json.JSONDecodeError:
            return status, None

    def post_stream(self, path: str, body: Any) -> tuple[int, str]:
        return self._request("POST", path, body, stream=True)


def _unwrap(payload: Any) -> Any:
    if isinstance(payload, dict) and "data" in payload and "success" in payload:
        if not payload.get("success"):
            raise AcceptanceError(f"API error: {payload.get('error')}")
        return payload["data"]
    return payload


def parse_document_answer_from_stream(stream: str) -> dict[str, Any] | None:
    """Extract the `document-grounded-answer` data part from the data stream."""
    for line in stream.splitlines():
        if not line.startswith("2:"):
            continue
        try:
            parts = json.loads(line[2:])
        except json.JSONDecodeError:
            continue
        for part in parts if isinstance(parts, list) else []:
            if isinstance(part, dict) and part.get("type") == "document-grounded-answer":
                return part
    return None


def assert_frozen_context(actual: Any, expected: dict[str, Any], label: str) -> None:
    if not isinstance(actual, dict):
        raise AcceptanceError(f"{label}: no document context returned")
    for key, value in expected.items():
        if actual.get(key) != value:
            raise AcceptanceError(
                f"{label}: frozen key {key} is {actual.get(key)!r}, expected {value!r}"
            )
    extra = set(actual) - set(expected) - CONTEXT_EXTRA_KEY_ALLOWLIST
    if extra:
        raise AcceptanceError(f"{label}: unknown extra context keys {sorted(extra)}")


def check_public_answer(answer: dict[str, Any], case_id: str) -> None:
    unknown = set(answer) - PUBLIC_ANSWER_FIELDS - {"message_id", "type"}
    if unknown:
        raise AcceptanceError(f"{case_id}: answer carries non-public fields {sorted(unknown)}")
    for field in FORBIDDEN_ANSWER_FIELDS:
        if field in answer:
            raise AcceptanceError(f"{case_id}: answer leaks {field}")
    size = len(_canonical_json(
        {key: value for key, value in answer.items() if key != "message_id"}
    ).encode("utf-8"))
    if size > ANSWER_MAX_BYTES:
        raise AcceptanceError(f"{case_id}: answer is {size} bytes, over 128 KiB")


# A disjunctive anchor form would let one member of a multi-item requirement
# satisfy the whole list; it is rejected rather than merely unused.
FORBIDDEN_CASE_KEYS = ("answer_any_anchors", "answer_some_anchors")


def validate_fixture_schema(fixture: dict[str, Any]) -> None:
    """Reject a fixture that could accept an incomplete answer."""
    allowed = set(fixture.get("case_keys") or ())
    if not allowed:
        raise AcceptanceError("fixture does not declare case_keys")
    seen_ids: set[str] = set()
    for case in fixture.get("cases") or []:
        case_id = str(case.get("id") or "")
        if not case_id or case_id in seen_ids:
            raise AcceptanceError(f"fixture case id invalid or duplicated: {case_id!r}")
        seen_ids.add(case_id)
        weak = [key for key in FORBIDDEN_CASE_KEYS if key in case]
        if weak:
            raise AcceptanceError(
                f"{case_id}: disjunctive anchor key {weak} would accept an "
                "incomplete answer; use answer_all_anchors"
            )
        unknown = set(case) - allowed
        if unknown:
            raise AcceptanceError(f"{case_id}: unknown fixture keys {sorted(unknown)}")
        for key in ("answer_anchors", "answer_all_anchors", "forbidden_anchors"):
            value = case.get(key)
            if value is not None and (
                not isinstance(value, list)
                or any(not isinstance(item, str) or not item for item in value)
            ):
                raise AcceptanceError(f"{case_id}: {key} must be a list of phrases")
        if not case.get("requires_citation") and (
            case.get("answer_anchors") or case.get("answer_all_anchors")
        ):
            raise AcceptanceError(
                f"{case_id}: an unsupported case must not require answer anchors"
            )


def check_case(answer: dict[str, Any], case: dict[str, Any], fixture: dict[str, Any]) -> None:
    case_id = case["id"]
    if answer.get("contract_version") != fixture["contract_version"]:
        raise AcceptanceError(f"{case_id}: contract_version is {answer.get('contract_version')!r}")
    if answer.get("decision_status") != "ok":
        raise AcceptanceError(
            f"{case_id}: decision_status={answer.get('decision_status')!r} "
            f"kind={(answer.get('audit') or {}).get('validation_error_kind')!r}"
        )
    if answer.get("answerability") != case["expected_answerability"]:
        raise AcceptanceError(
            f"{case_id}: answerability={answer.get('answerability')!r}, "
            f"expected {case['expected_answerability']!r}"
        )
    if answer.get("answer_status") not in case["expected_answer_status"]:
        raise AcceptanceError(
            f"{case_id}: answer_status={answer.get('answer_status')!r}, "
            f"expected one of {case['expected_answer_status']}"
        )
    if answer.get("absence_proven") is not False:
        raise AcceptanceError(f"{case_id}: absence_proven must stay False")

    audit = answer.get("audit") or {}
    if audit.get("validation_status") != "valid":
        raise AcceptanceError(f"{case_id}: validation_status={audit.get('validation_status')!r}")

    meta = answer.get("retrieval_meta") or {}
    calls = meta.get("answerability_call_count")
    if not isinstance(calls, int) or not 0 <= calls <= fixture["max_answerability_call_count"]:
        raise AcceptanceError(f"{case_id}: answerability_call_count={calls!r}")
    if calls > 0:
        if audit.get("llm_mode") != "remote":
            raise AcceptanceError(f"{case_id}: llm_mode={audit.get('llm_mode')!r}")
        if audit.get("model_name") != fixture["required_model_name"]:
            raise AcceptanceError(f"{case_id}: model_name={audit.get('model_name')!r}")
        if not str(audit.get("prompt_hash") or "").strip():
            raise AcceptanceError(f"{case_id}: empty prompt hash")
    if meta.get("retrieval_deadline_exceeded"):
        raise AcceptanceError(f"{case_id}: retrieval deadline exceeded")
    elapsed = (answer.get("timings_ms") or {}).get("hybrid_retrieval_total")
    if isinstance(elapsed, int) and elapsed >= fixture["retrieval_deadline_ms"]:
        raise AcceptanceError(f"{case_id}: hybrid_retrieval_total={elapsed}ms")

    sources = _answer_sources(answer)
    if case["requires_citation"]:
        if not sources:
            raise AcceptanceError(f"{case_id}: supported case has no citation")
        text = str(answer.get("answer_text") or "")
        if not text.strip():
            raise AcceptanceError(f"{case_id}: supported case has empty answer_text")
        if not str(answer.get("answer_markdown") or "").strip():
            raise AcceptanceError(f"{case_id}: supported case has empty answer_markdown")
        haystack = text + " " + " ".join(
            str(source.get("matched_excerpt") or source.get("quote_text") or "")
            for source in sources
        )
        # Both anchor lists are conjunctive. `answer_all_anchors` carries the
        # complete enumeration a list question requires, so a partial answer
        # (one adverse reaction out of five, one imaging pattern out of three)
        # cannot pass by naming a single member.
        for key in ("answer_anchors", "answer_all_anchors"):
            missing = [
                anchor for anchor in case.get(key) or [] if anchor not in haystack
            ]
            if missing:
                raise AcceptanceError(
                    f"{case_id}: incomplete answer, {key} missing {missing}"
                )
    else:
        if sources:
            raise AcceptanceError(f"{case_id}: unsupported case acquired a citation")
    for anchor in case.get("forbidden_anchors") or []:
        if anchor in str(answer.get("answer_text") or ""):
            raise AcceptanceError(f"{case_id}: fabricated anchor {anchor!r}")

    expected_units = case.get("expected_resolved_unit_count")
    if expected_units is not None:
        actual_units = resolved_claim_count(answer)
        if actual_units != expected_units:
            raise AcceptanceError(
                f"{case_id}: {actual_units} resolved question units, "
                f"expected {expected_units}"
            )
    for source in sources:
        if not str(source.get("document_id") or "").strip():
            raise AcceptanceError(f"{case_id}: source without an owning document")
        excerpt = str(source.get("matched_excerpt") or "")
        quote = str(source.get("quote_text") or "")
        if excerpt and quote and excerpt not in quote:
            raise AcceptanceError(f"{case_id}: matched_excerpt is not inside quote_text")


_NUMBERED_CLAIM_RE = re.compile(r"^\d+\. ")


def resolved_claim_count(answer: dict[str, Any]) -> int:
    """Derive the resolved question-unit count from the public answer text.

    The projector renders one claim as plain text and several as a stable
    numbered list, so the count is observable without exposing claim structure.
    """
    if answer.get("answer_status") not in {
        "answered", "possible_distillation_gap", "partial"
    }:
        return 0
    text = str(answer.get("answer_text") or "").strip()
    if not text:
        return 0
    lines = [line for line in text.split("\n") if line.strip()]
    if len(lines) > 1 and all(_NUMBERED_CLAIM_RE.match(line) for line in lines):
        return len(lines)
    return 1


def _answer_sources(answer: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for citation in answer.get("knowledge_citations") or []:
        for ref in (citation or {}).get("source_refs") or []:
            if isinstance(ref, dict):
                sources.append(ref)
    for match in answer.get("raw_block_matches") or []:
        if isinstance(match, dict):
            sources.append(match)
    return sources


def _verify_backend_test_result(args: argparse.Namespace, identity: dict[str, Any]) -> dict[str, Any]:
    path = Path(args.backend_test_result)
    if not path.is_file():
        raise AcceptanceError("backend test result is missing")
    payload = json.loads(path.read_text(encoding="utf-8"))
    for key in ("exit_code", "failures", "errors", "skipped"):
        if int(payload.get(key) or 0) != 0:
            raise AcceptanceError(f"backend test result {key}={payload.get(key)}")
    if payload.get("modules") != list(FROZEN_TEST_MODULES):
        raise AcceptanceError("backend test result module list is not the frozen list")
    if payload.get("argv", [])[1:4] != ["-m", "unittest", "-v"]:
        raise AcceptanceError("backend test result argv is not the frozen invocation")
    if payload.get("candidate_identity") != identity:
        raise AcceptanceError("backend test result candidate identity differs from the pre-run tree")

    dependency = json.loads(Path(args.dependency_preflight).read_text(encoding="utf-8"))
    runtime = json.loads(Path(args.runtime_preflight).read_text(encoding="utf-8"))
    signature = dependency.get("fingerprint_sha256")
    if not signature:
        raise AcceptanceError("dependency preflight has no fingerprint")
    if payload.get("dependency_fingerprint_sha256") != signature:
        raise AcceptanceError("backend test result dependency fingerprint mismatch")
    if runtime.get("fingerprint_sha256") != signature:
        raise AcceptanceError("runtime preflight dependency fingerprint mismatch")
    if payload.get("dependency_preflight_sha256") != _sha256_file(Path(args.dependency_preflight)):
        raise AcceptanceError("dependency preflight file changed after the test run")
    return {
        "backend_test_result": payload,
        "backend_test_result_sha256": _sha256_file(path),
        "dependency_fingerprint_sha256": signature,
        "runtime_preflight_effective_config": runtime.get("effective_config"),
        "env_file_sha256": runtime.get("env_file_sha256"),
    }


def _send_case(
    client: ApiClient, session_id: str, case: dict[str, Any]
) -> tuple[dict[str, Any], int]:
    started = time.monotonic()
    status, stream = client.post_stream(
        f"/api/v1/chat/sessions/{session_id}/messages",
        {"content": case["question"]},
    )
    if status != 200:
        raise AcceptanceError(f"{case['id']}: send message HTTP {status}")
    part = parse_document_answer_from_stream(stream)
    if part is None:
        raise AcceptanceError(f"{case['id']}: no document-grounded-answer in the stream")
    part = dict(part)
    part.pop("type", None)
    return part, int((time.monotonic() - started) * 1000)


def _reloaded_answers(
    client: ApiClient, session_id: str
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    status, payload = client.get_json(f"/api/v1/chat/sessions/{session_id}")
    if status != 200:
        raise AcceptanceError(f"session reload HTTP {status}")
    session = _unwrap(payload)
    answers: dict[str, dict[str, Any]] = {}
    for message in session.get("messages") or []:
        answer = message.get("documentGroundedAnswer")
        if isinstance(answer, dict):
            answers[str(message.get("id"))] = answer
    return answers, session


def cmd_run(args: argparse.Namespace) -> int:
    root = Path(args.candidate_root).resolve()
    receipt_dir = Path(args.receipt_dir).resolve()
    if str(receipt_dir) != RECEIPT_DIR_REQUIRED:
        raise AcceptanceError(f"receipt directory must be {RECEIPT_DIR_REQUIRED}")
    if root in receipt_dir.parents or receipt_dir == root:
        raise AcceptanceError("receipts must never be written inside the candidate worktree")

    user_id = os.environ.get(args.user_id_env or "", "").strip()
    if not user_id:
        raise AcceptanceError(f"{args.user_id_env} is not set")

    fixture = json.loads((root / args.fixture).read_text(encoding="utf-8"))
    # A weakened fixture must abort before any session is created.
    validate_fixture_schema(fixture)
    cases = {case["id"]: case for case in fixture["cases"]}
    temp_dir = Path(args.temp_dir).resolve()
    ledger_path = temp_dir / "created-sessions.json"
    created_sessions: list[dict[str, str]] = []

    pre_identity = candidate_identity(root)
    verified = _verify_backend_test_result(args, pre_identity)
    client = ApiClient(args.base_url, user_id)

    receipt: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "acceptance_receipt",
        "plan": fixture["plan"],
        "started_at": _utc_now(),
        "base_url": args.base_url,
        "candidate_identity_before": pre_identity,
        **verified,
        "created_session_ids": created_sessions,
        "cases": [],
        "repeats": [],
        "document_set_smoke": {},
    }

    def record_session(kind: str, session_id: str) -> None:
        created_sessions.append({"kind": kind, "session_id": session_id})
        _atomic_write_json(ledger_path, {"created_sessions": created_sessions})

    try:
        status, payload = client.post_json(
            "/api/v1/document-distillation/documents/"
            f"{fixture['primary_document']['document_id']}/chat-session",
            {"document_id": fixture["primary_document"]["document_id"]},
        )
        if status != 200:
            raise AcceptanceError(f"single session create HTTP {status}: {payload}")
        session = _unwrap(payload)
        session_id = str(session["session_id"])
        record_session("single", session_id)

        _, reloaded_session = _reloaded_answers(client, session_id)
        context = reloaded_session.get("document_context_json")
        if isinstance(context, str):
            context = json.loads(context)
        assert_frozen_context(context, fixture["primary_document"], "single session")

        live_by_case: dict[str, dict[str, Any]] = {}
        for case in fixture["cases"]:
            answer, elapsed_ms = _send_case(client, session_id, case)
            check_public_answer(answer, case["id"])
            check_case(answer, case, fixture)
            live_by_case[case["id"]] = answer
            receipt["cases"].append({
                "id": case["id"],
                "question": case["question"],
                "expected_disposition": case["expected_disposition"],
                "answer_status": answer.get("answer_status"),
                "answerability": answer.get("answerability"),
                "decision_status": answer.get("decision_status"),
                "validation_error_kind": (answer.get("audit") or {}).get("validation_error_kind"),
                "answerability_call_count": (answer.get("retrieval_meta") or {}).get(
                    "answerability_call_count"
                ),
                "checked_candidate_ids": answer.get("checked_candidate_ids"),
                "source_keys": [
                    source.get("source_key") for source in _answer_sources(answer)
                ],
                "source_pages": [
                    source.get("page_no") for source in _answer_sources(answer)
                ],
                "timings_ms": answer.get("timings_ms"),
                "resolved_question_units": resolved_claim_count(answer),
                "elapsed_ms": elapsed_ms,
            })

        reloaded, _session = _reloaded_answers(client, session_id)
        for case_id, live in live_by_case.items():
            message_id = str(live.get("message_id") or "")
            persisted = reloaded.get(message_id)
            if persisted is None:
                raise AcceptanceError(f"{case_id}: answer did not survive reload")
            live_public = {k: v for k, v in live.items() if k != "message_id"}
            if persisted != live_public:
                raise AcceptanceError(f"{case_id}: reloaded answer differs from the live envelope")
            for source in _answer_sources(persisted):
                key = str(source.get("source_key") or "")
                if not key:
                    raise AcceptanceError(f"{case_id}: source without a key")
                status, detail = client.get_json(
                    f"/api/v1/chat/sessions/{session_id}/messages/{message_id}"
                    f"/document-sources/{key}"
                )
                if status != 200:
                    raise AcceptanceError(f"{case_id}: source detail HTTP {status}")
                detail = _unwrap(detail)
                excerpt = str(source.get("matched_excerpt") or "")
                if excerpt and excerpt not in str(detail.get("source_text") or ""):
                    raise AcceptanceError(
                        f"{case_id}: detail text does not contain the persisted excerpt"
                    )

        for case_id in [value.strip() for value in args.repeat_ids.split(",") if value.strip()]:
            for attempt in range(1, int(args.repeat_count) + 1):
                status, payload = client.post_json(
                    "/api/v1/document-distillation/documents/"
                    f"{fixture['primary_document']['document_id']}/chat-session",
                    {"document_id": fixture["primary_document"]["document_id"]},
                )
                if status != 200:
                    raise AcceptanceError(f"repeat session create HTTP {status}")
                repeat_session_id = str(_unwrap(payload)["session_id"])
                record_session(f"repeat:{case_id}:{attempt}", repeat_session_id)
                answer, elapsed_ms = _send_case(client, repeat_session_id, cases[case_id])
                check_public_answer(answer, f"{case_id}#{attempt}")
                check_case(answer, cases[case_id], fixture)
                receipt["repeats"].append({
                    "id": case_id,
                    "attempt": attempt,
                    "answer_status": answer.get("answer_status"),
                    "answerability": answer.get("answerability"),
                    "answerability_call_count": (answer.get("retrieval_meta") or {}).get(
                        "answerability_call_count"
                    ),
                    "resolved_question_units": resolved_claim_count(answer),
                    "elapsed_ms": elapsed_ms,
                })

        # Two-document source-expansion smoke.
        set_spec = fixture["document_set"]
        status, payload = client.post_json(
            "/api/v1/document-distillation/document-set/chat-session",
            {"document_ids": set_spec["document_order"]},
        )
        if status != 200:
            raise AcceptanceError(f"set session create HTTP {status}: {payload}")
        set_session_id = str(_unwrap(payload)["session_id"])
        record_session("document_set", set_session_id)

        _, set_session = _reloaded_answers(client, set_session_id)
        set_context = set_session.get("document_context_json")
        if isinstance(set_context, str):
            set_context = json.loads(set_context)
        if set(set_context or {}) != set(set_spec["top_level_keys"]):
            raise AcceptanceError(f"set context top-level keys {sorted(set_context or {})}")
        if set_context.get("context_type") != set_spec["context_type"]:
            raise AcceptanceError("set context_type mismatch")
        if set_context.get("document_count") != set_spec["document_count"]:
            raise AcceptanceError("set document_count mismatch")
        if set_context.get("retrieval_mode") != set_spec["retrieval_mode"]:
            raise AcceptanceError("set retrieval_mode mismatch")
        entries = set_context.get("documents") or []
        if [entry.get("document_id") for entry in entries] != set_spec["document_order"]:
            raise AcceptanceError("set document order mismatch")
        for entry, expected in zip(
            entries, (fixture["primary_document"], fixture["second_document"])
        ):
            assert_frozen_context(entry, expected, "document set entry")

        smoke_case = cases[set_spec["smoke_case_id"]]
        smoke, _smoke_elapsed_ms = _send_case(client, set_session_id, smoke_case)
        check_public_answer(smoke, f"set:{smoke_case['id']}")
        smoke_sources = _answer_sources(smoke)
        owners = {str(source.get("document_id") or "") for source in smoke_sources}
        if owners != {set_spec["required_owner_document_id"]}:
            raise AcceptanceError(f"set smoke resolved owners {sorted(owners)}")
        smoke_message_id = str(smoke.get("message_id") or "")
        set_reloaded, _ = _reloaded_answers(client, set_session_id)
        if set_reloaded.get(smoke_message_id) != {
            k: v for k, v in smoke.items() if k != "message_id"
        }:
            raise AcceptanceError("set smoke answer changed after reload")
        for source in smoke_sources:
            status, _detail = client.get_json(
                f"/api/v1/chat/sessions/{set_session_id}/messages/{smoke_message_id}"
                f"/document-sources/{source.get('source_key')}"
            )
            if status != 200:
                raise AcceptanceError(f"set smoke source detail HTTP {status}")
        receipt["document_set_smoke"] = {
            "case_id": smoke_case["id"],
            "answer_status": smoke.get("answer_status"),
            "owner_document_ids": sorted(owners),
            "source_keys": [source.get("source_key") for source in smoke_sources],
        }

        post_identity = candidate_identity(root)
        if post_identity != pre_identity:
            raise AcceptanceError("candidate tree changed during the API gate")
        receipt["candidate_identity_after"] = post_identity
        receipt["ended_at"] = _utc_now()
        receipt["verdict"] = "PASS"
    except Exception as exc:  # noqa: BLE001 - every failure yields a diagnostic
        receipt["ended_at"] = _utc_now()
        receipt["verdict"] = "FAIL"
        receipt["failure"] = str(exc)
        try:
            receipt["candidate_identity_after"] = candidate_identity(root)
        except AcceptanceError as identity_exc:
            receipt["candidate_identity_after"] = {"error": str(identity_exc)}
        _write_receipt(receipt_dir, args.receipt_stem, receipt, failed=True)
        print(f"acceptance FAILED: {exc}", file=sys.stderr)
        return 1

    _write_receipt(receipt_dir, args.receipt_stem, receipt, failed=False)
    print("acceptance PASSED")
    return 0


def _write_receipt(
    receipt_dir: Path,
    stem: str,
    receipt: dict[str, Any],
    *,
    failed: bool,
) -> None:
    suffix = datetime.now(timezone.utc).strftime("%H%M%SZ")
    base = receipt_dir / f"{stem}T{suffix}"
    json_path = base.with_suffix(".failed.json" if failed else ".json")
    if json_path.exists():
        raise AcceptanceError(f"refusing to overwrite {json_path}")
    _atomic_write_json(json_path, receipt)
    print(f"receipt written: {json_path}")
    if failed:
        return
    md_path = base.with_suffix(".md")
    if md_path.exists():
        raise AcceptanceError(f"refusing to overwrite {md_path}")
    lines = [
        f"# Document Grounded Chat V2 acceptance — {receipt['started_at']}",
        "",
        f"- verdict: **{receipt['verdict']}**",
        f"- baseline: `{receipt['candidate_identity_before']['baseline_commit']}`",
        f"- candidate tree identity: `{receipt['candidate_identity_before']['tree_identity']}`",
        f"- backend test result sha256: `{receipt['backend_test_result_sha256']}`",
        "",
        "| case | expected | answerability | answer_status | calls |",
        "|---|---|---|---|---|",
    ]
    for case in receipt["cases"]:
        lines.append(
            f"| {case['id']} | {case['expected_disposition']} | {case['answerability']} "
            f"| {case['answer_status']} | {case['answerability_call_count']} |"
        )
    lines.extend(["", "## Repeated subset", "", "| case | attempt | answerability |", "|---|---|---|"])
    for repeat in receipt["repeats"]:
        lines.append(f"| {repeat['id']} | {repeat['attempt']} | {repeat['answerability']} |")
    lines.extend([
        "",
        "## Created acceptance sessions (retained until explicit authorization)",
        "",
    ])
    for entry in receipt["created_session_ids"]:
        lines.append(f"- `{entry['session_id']}` ({entry['kind']})")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"receipt written: {md_path}")


# ── cli ─────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    fingerprint = sub.add_parser("fingerprint")
    fingerprint.add_argument("--candidate-root", required=True)
    fingerprint.add_argument("--output", required=True)
    fingerprint.set_defaults(handler=cmd_fingerprint)

    test = sub.add_parser("test")
    test.add_argument("--candidate-root", required=True)
    test.add_argument("--dependency-preflight", required=True)
    test.add_argument("--output", required=True)
    test.set_defaults(handler=cmd_test)

    serve = sub.add_parser("serve")
    serve.add_argument("--env-file", action="append", default=[])
    serve.add_argument("--dependency-preflight", required=True)
    serve.add_argument("--preflight-json", required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=18080)
    serve.add_argument("--lifespan", default="off")
    serve.set_defaults(handler=cmd_serve)

    run = sub.add_parser("run")
    run.add_argument("--base-url", required=True)
    run.add_argument("--user-id-env", required=True)
    run.add_argument("--candidate-root", required=True)
    run.add_argument("--dependency-preflight", required=True)
    run.add_argument("--backend-test-result", required=True)
    run.add_argument("--runtime-preflight", required=True)
    run.add_argument("--env-file", action="append", default=[])
    run.add_argument("--fixture", required=True)
    run.add_argument("--repeat-ids", default="")
    run.add_argument("--repeat-count", type=int, default=3)
    run.add_argument("--temp-dir", required=True)
    run.add_argument("--receipt-dir", required=True)
    run.add_argument("--receipt-stem", required=True)
    run.set_defaults(handler=cmd_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except AcceptanceError as exc:
        print(f"acceptance gate failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
