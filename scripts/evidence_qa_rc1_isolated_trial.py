#!/usr/bin/env python3
"""Start, inspect, stop, and purge the disabled-by-default RC1 trial stack.

This is intentionally separate from the canonical developer stack.  Demo mode
uses only a deterministic local provider.  Real mode is separately rooted,
requires an exact scoped authorization record, and copies an already-qualified
Registry route into the disposable database without changing the source DB.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import time
from typing import Any

import default_agent_bounded_reading_e_controlled as bounded
import default_agent_controlled_excerpt_e_probe as native
import default_agent_controlled_excerpt_e_real as real
import qfo_e_controlled_probe as fixture


REPO = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPO.parent / "yxdp2-rc1-v10-isolated-trial-runtime"
REAL_DEFAULT_ROOT = REPO.parent / "yxdp2-rc1-v10-real-isolated-trial-runtime"
SENTINEL = ".yxdp2-rc1-isolated-trial"
STATE = "state.json"
REAL_AUTHORIZATION_REQUEST = "real-authorization-request.json"
REAL_AUTHORIZATION_RECORD = "real-authorization-record.json"
DEMO_MODE = "demo"
REAL_MODE = "real"
PORTS = {
    "postgres": 59645,
    "redis": 59689,
    "qdrant_http": 59643,
    "qdrant_grpc": 59644,
    "provider": 59691,
    "backend": 59690,
    "node": 59692,
    "frontend": 59693,
}


def _write(path: Path, value: Any, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _assert_root(root: Path, *, must_exist: bool) -> Path:
    root = root.resolve()
    if root in {Path("/"), Path.home().resolve(), REPO.resolve(), REPO.parent.resolve()}:
        raise RuntimeError("unsafe_trial_root")
    sentinel = root / SENTINEL
    if must_exist and not sentinel.is_file():
        raise RuntimeError(f"trial_sentinel_missing:{sentinel}")
    return root


def _spawn(command: list[str], *, cwd: Path | None, env: dict[str, str] | None, log: Path) -> subprocess.Popen[Any]:
    log.parent.mkdir(parents=True, exist_ok=True)
    handle = open(log, "ab", buffering=0)
    return subprocess.Popen(command, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT, start_new_session=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _wait_postgres() -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["/opt/homebrew/bin/pg_isready", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres"],
            stdout=subprocess.DEVNULL,
        )
        if result.returncode == 0:
            return
        time.sleep(.25)
    raise RuntimeError("trial_postgres_not_ready")


def _runtime_env(root: Path, run_tag: str, *, mode: str) -> dict[str, str]:
    private = _read(root / "private-runtime.json")
    storage = root / "data" / "storage"
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": str(REPO / "backend"),
        "PG_DSN": f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/yxdp2_rc1_trial",
        "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/0",
        "QDRANT_URL": f"http://127.0.0.1:{PORTS['qdrant_http']}",
        "QDRANT_COLLECTION": "yxdp2_rc1_trial",
        "VECTOR_BACKEND": "qdrant",
        "EMBEDDING_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1",
        "EMBEDDING_API_KEY": "local-trial-only",
        "EMBEDDING_MODEL_NAME": "bounded-controlled-embedding",
        "EMBEDDING_MODEL_REVISION": "fixed-v1",
        "EMBEDDING_DIM": "32",
        "LLM_ENABLED": "true",
        "LLM_MOCK_MODE": "false",
        "LLM_API_BASE": (
            f"http://127.0.0.1:{PORTS['provider']}/v1"
            if mode == DEMO_MODE else "http://127.0.0.1:1/v1"
        ),
        "LLM_API_KEY": "local-trial-only" if mode == DEMO_MODE else "unused-bootstrap",
        "LLM_MODEL_NAME": (
            "bounded-controlled-local" if mode == DEMO_MODE else real.EXPECTED["model_name"]
        ),
        "CHAT_AVAILABLE_MODELS": (
            "bounded-controlled-local" if mode == DEMO_MODE else real.EXPECTED["model_name"]
        ),
        "MODEL_REGISTRY_ENABLED": "true",
        "SETTINGS_ENCRYPTION_KEY": (
            private["settings_encryption_key"]
            if mode == DEMO_MODE else real._secure_encryption_key()
        ),
        "AUTH_DEBUG_MODE": "true",
        "INITIAL_ADMIN_PASSWORD": "isolated-trial-only",
        "FEATURE_CHAT": "true",
        "FEATURE_CHAT_ARTIFACTS": "true",
        "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true",
        "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active",
        "DOCUMENT_SOURCE_QUOTE_RETRIEVAL_STRATEGY": "existing_kb",
        "DOCUMENT_SOURCE_QUOTE_SEMANTIC_EXTERNAL_AUTHORIZED": "false",
        "RERANKER_ENABLED": "false",
        "FEATURE_LINEAR_RAG": "false",
        "STORAGE_ROOT": str(storage),
        "EXTERNAL_ARTIFACT_ROOT": str(storage / "external"),
        "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(storage / "projections"),
        "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(storage / "structure-annotations"),
        "AGENT_RUNTIME_ENABLED": "true",
        "AGENT_RUNTIME_NODE_URL": f"http://127.0.0.1:{PORTS['node']}",
        "AGENT_RUNTIME_NODE_SERVICE_TOKEN": native.SERVICE_TOKEN,
        "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": native.PYTHON_TOKEN,
        "AGENT_RUNTIME_GRANT_DERIVATION_KEY": native.GRANT_KEY,
        "AGENT_RUNTIME_PG_SCHEMA": (
            "agent_rc1_isolated_trial"
            if mode == DEMO_MODE else "agent_rc1_real_isolated_trial"
        ),
        "AGENT_RUNTIME_RECONCILE_INTERVAL_MS": "1000",
        "AGENT_MODEL_EVALUATION_CAPTURE_DIR": str(root / "evidence/model/main"),
        "LLM_EVALUATION_CAPTURE_DIR": str(root / "evidence/model/auxiliary"),
        "YXDP2_GIT_COMMIT": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
        "PYTHONUNBUFFERED": "1",
    })
    return env


def _fixture_manifest(root: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted((root / "pack" / "fixtures").glob("*.txt"))
    }


def _prepare_fixtures(root: Path) -> tuple[Path, Path]:
    fixture_path = root / "pack" / "fixtures" / "trial-a.txt"
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fixture_path.write_text(
        "试用资料说明。\n\n蓝色档案袋在二层北侧柜台领取。\n\n"
        f"{bounded.MULTI_A}\n\n值班室只登记天气变化，不办理物品领取。\n",
        encoding="utf-8",
    )
    fixture_b_path = root / "pack" / "fixtures" / "trial-b.txt"
    fixture_b_path.write_text(
        f"第二份试用资料。\n\n{bounded.MULTI_B}\n\n相近但无关：登记完成不等于已经领取。\n",
        encoding="utf-8",
    )
    return fixture_path, fixture_b_path


def prepare_real(root: Path) -> dict[str, Any]:
    """Freeze route/data facts without starting services or calling a model."""

    root = _assert_root(root, must_exist=False)
    if (root / STATE).is_file():
        existing = _read(root / STATE)
        if any(
            _alive(int(value.get("pid") or 0))
            for value in (existing.get("processes") or {}).values()
        ):
            raise RuntimeError("trial_already_running")
    root.mkdir(parents=True, exist_ok=True)
    (root / SENTINEL).write_text("yxdp2 rc1 isolated trial\n", encoding="utf-8")
    _prepare_fixtures(root)
    bundle = real._read_registry_bundle(real._safe_source_dsn())
    route = _json_safe(real._sanitized_route(bundle))
    payload = {
        "schema_version": "yxdp2-rc1-real-trial-authorization-request/v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "checkout": str(REPO),
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO, text=True
        ).strip(),
        "route": route,
        "generator_and_reviewer_same_route": True,
        "fixtures_sha256": _fixture_manifest(root),
        "data_scope": "two constructed non-medical TXT fixtures only; no patient or production data",
        "participant_scope": "one approved tester using six bound trial sessions",
        "planned_interaction": {
            "messages": 8,
            "coverage": "six modes, one follow-up/mode switch, one unsupported question",
        },
        "requested_window": "two hours from actual start",
        "technical_limits": {
            "per_turn_model_calls": 8,
            "per_turn_model_input_bytes": 96_000,
            "per_turn_source_bytes": 24_000,
            "main_logical_calls": 64,
            "reviewer_logical_calls": 4,
            "title_calls": 0,
            "transport_attempts_upper_bound": 196,
            "combined_token_upper_bound": 4_000_000,
            "note": "includes up to three transport attempts per main logical call and one per reviewer call",
        },
        "fee": {
            "trusted_rate_available": False,
            "actual_fee_hard_cap_available": False,
            "disposition": "requires explicit approval with fee unknown",
        },
        "external_model_requests_so_far": 0,
    }
    payload["authorization_request_hash"] = "sha256:" + hashlib.sha256(
        json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
        ).encode("utf-8")
    ).hexdigest()
    _write(root / REAL_AUTHORIZATION_REQUEST, payload)
    return payload


def _validated_real_authorization(root: Path, authorization_file: Path | None) -> dict[str, Any]:
    if authorization_file is None or not authorization_file.is_file():
        raise RuntimeError("real_trial_authorization_file_required")
    request = _read(root / REAL_AUTHORIZATION_REQUEST)
    authorization = _read(authorization_file)
    required = {
        "schema_version", "authorization_id", "authorization_request_hash",
        "authorized_at", "expires_at", "approved",
    }
    if set(authorization) != required or authorization.get("schema_version") != "yxdp2-rc1-real-trial-authorization/v1":
        raise RuntimeError("real_trial_authorization_invalid")
    if authorization.get("approved") is not True:
        raise RuntimeError("real_trial_not_approved")
    if authorization.get("authorization_request_hash") != request.get("authorization_request_hash"):
        raise RuntimeError("real_trial_authorization_scope_mismatch")
    expires_at = datetime.fromisoformat(str(authorization["expires_at"]).replace("Z", "+00:00"))
    if expires_at <= datetime.now(timezone.utc):
        raise RuntimeError("real_trial_authorization_expired")
    return authorization


def _stop_processes(state: dict[str, Any]) -> None:
    for name, value in reversed(list((state.get("processes") or {}).items())):
        pid = int(value.get("pid") or 0)
        if pid <= 1 or not _alive(pid):
            continue
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline and any(_alive(int(v.get("pid") or 0)) for v in (state.get("processes") or {}).values()):
        time.sleep(.2)
    for value in (state.get("processes") or {}).values():
        pid = int(value.get("pid") or 0)
        if pid > 1 and _alive(pid):
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    subprocess.run(["docker", "rm", "-f", str(state.get("qdrant_container") or "yxdp2-rc1-isolated-trial")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start(
    root: Path,
    *,
    mode: str = DEMO_MODE,
    authorization_file: Path | None = None,
) -> dict[str, Any]:
    if mode not in {DEMO_MODE, REAL_MODE}:
        raise RuntimeError("trial_mode_invalid")
    root = _assert_root(root, must_exist=False)
    route_bundle = None
    authorization = None
    if mode == REAL_MODE:
        if not (root / REAL_AUTHORIZATION_REQUEST).is_file():
            raise RuntimeError("prepare_real_required_before_start")
        authorization = _validated_real_authorization(root, authorization_file)
        route_bundle = real._read_registry_bundle(real._safe_source_dsn())
        if (
            _json_safe(real._sanitized_route(route_bundle))
            != _read(root / REAL_AUTHORIZATION_REQUEST)["route"]
        ):
            raise RuntimeError("real_trial_route_changed_after_authorization")
    if (root / SENTINEL).exists() and (root / STATE).is_file():
        existing = _read(root / STATE)
        if any(_alive(int(v.get("pid") or 0)) for v in (existing.get("processes") or {}).values()):
            raise RuntimeError("trial_already_running")
    if not all(fixture._port_free(port) for port in PORTS.values()):
        raise RuntimeError("trial_port_in_use")
    root.mkdir(parents=True, exist_ok=True)
    (root / SENTINEL).write_text("yxdp2 rc1 isolated trial\n", encoding="utf-8")
    if (root / "build").exists():
        shutil.rmtree(root / "build")
    for name in (
        "logs", "data", "evidence/logs", "evidence/api",
        "evidence/frontend", "evidence/turns", "evidence/model/main",
        "evidence/model/auxiliary", "build", "pack/fixtures",
    ):
        (root / name).mkdir(parents=True, exist_ok=True)
    if not (root / "private-runtime.json").exists():
        _write(root / "private-runtime.json", {"settings_encryption_key": base64.b64encode(secrets.token_bytes(32)).decode("ascii")}, mode=0o600)
    run_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ").lower()
    fixture_path, fixture_b_path = _prepare_fixtures(root)
    if mode == REAL_MODE and _fixture_manifest(root) != _read(
        root / REAL_AUTHORIZATION_REQUEST
    )["fixtures_sha256"]:
        raise RuntimeError("real_trial_fixture_changed_after_authorization")
    pg_data = root / "data" / "postgres"
    if not (pg_data / "PG_VERSION").exists():
        subprocess.run(["/opt/homebrew/bin/initdb", "-D", str(pg_data), "--auth=trust", "--username=postgres", "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
    processes: dict[str, dict[str, Any]] = {}
    container = (
        "yxdp2-rc1-isolated-trial"
        if mode == DEMO_MODE else "yxdp2-rc1-real-isolated-trial"
    )
    env = _runtime_env(root, run_tag, mode=mode)
    try:
        commands = {
            "postgres": (["/opt/homebrew/bin/postgres", "-D", str(pg_data), "-h", "127.0.0.1", "-p", str(PORTS["postgres"])], None, None),
            "redis": (["/opt/homebrew/bin/redis-server", "--bind", "127.0.0.1", "--port", str(PORTS["redis"]), "--appendonly", "yes", "--dir", str(root / "data")], None, None),
            "qdrant": (["docker", "run", "--rm", "--name", container, "-p", f"127.0.0.1:{PORTS['qdrant_http']}:6333", "-p", f"127.0.0.1:{PORTS['qdrant_grpc']}:6334", "-v", f"{root / 'data/qdrant'}:/qdrant/storage", "qdrant/qdrant:v1.11.0"], None, None),
            "provider": ([
                sys.executable,
                str(REPO / "scripts" / (
                    "default_agent_bounded_reading_e_controlled.py"
                    if mode == DEMO_MODE else "qfo_e_controlled_probe.py"
                )),
                "--provider", "--port", str(PORTS["provider"]),
                "--evidence-dir", str(root / "evidence/provider"),
            ], REPO, os.environ.copy()),
        }
        for name, (command, cwd, command_env) in commands.items():
            process = _spawn(command, cwd=cwd, env=command_env, log=root / "logs" / f"{name}.log")
            processes[name] = {"pid": process.pid, "command": command}
        fixture._wait_http(f"http://127.0.0.1:{PORTS['provider']}/health", 30)
        fixture._wait_http(f"http://127.0.0.1:{PORTS['qdrant_http']}/healthz", 60)
        _wait_postgres()
        exists = subprocess.run(["/opt/homebrew/bin/psql", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "-tAc", "SELECT 1 FROM pg_database WHERE datname='yxdp2_rc1_trial'"], capture_output=True, text=True, check=True).stdout.strip()
        if exists != "1":
            subprocess.run(["/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "yxdp2_rc1_trial"], check=True)
        os.environ.update(env)
        native.PORTS.update(PORTS); bounded.PORTS.update(PORTS); fixture.PORTS.update(PORTS); real.PORTS.update(PORTS)
        real.PACK = root / "pack"
        if mode == REAL_MODE:
            real._init_isolated_database(env)
            assert route_bundle is not None
            real._install_registry_bundle(env["PG_DSN"], route_bundle)
            _write(root / REAL_AUTHORIZATION_RECORD, authorization)
        agent_root = native._build_runtime(REPO, root / "build", root / "evidence")
        frontend_root = native._build_frontend(REPO, root / "build")
        backend = _spawn([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORTS["backend"])], cwd=REPO / "backend", env=env, log=root / "logs/backend.log")
        processes["backend"] = {"pid": backend.pid, "command": ["uvicorn", str(PORTS["backend"])]}
        fixture._wait_http(f"http://127.0.0.1:{PORTS['backend']}/health", 180)
        node_env = {"HOME": os.environ.get("HOME", "/tmp"), "PATH": os.environ.get("PATH", ""), "NODE_ENV": "test", "AGENT_RUNTIME_ENABLED": "true", "AGENT_RUNTIME_HOST": "127.0.0.1", "AGENT_RUNTIME_PORT": str(PORTS["node"]), "AGENT_RUNTIME_SERVICE_TOKEN": native.SERVICE_TOKEN, "AGENT_RUNTIME_PYTHON_GATEWAY_URL": f"http://127.0.0.1:{PORTS['backend']}", "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": native.PYTHON_TOKEN, "AGENT_RUNTIME_PG_DSN": env["PG_DSN"], "AGENT_RUNTIME_PG_SCHEMA": env["AGENT_RUNTIME_PG_SCHEMA"]}
        node = _spawn(["node", "dist/server.js"], cwd=agent_root, env=node_env, log=root / "logs/node.log")
        processes["node"] = {"pid": node.pid, "command": ["node", "dist/server.js"]}
        fixture._wait_http(f"http://127.0.0.1:{PORTS['node']}/healthz", 45)
        worker = _spawn([sys.executable, "-m", "arq", "app.worker.WorkerSettings"], cwd=REPO / "backend", env=env, log=root / "logs/worker.log")
        processes["worker"] = {"pid": worker.pid, "command": ["arq", "app.worker.WorkerSettings"]}
        qualification = (
            native._qualify_isolated_model(root / "evidence")
            if mode == DEMO_MODE
            else _json_safe(real._sanitized_route(route_bundle or {}))
        )
        ingest = real._ingest_txt(root / "evidence", run_tag, {"document_key": "trial-a", "path": "fixtures/trial-a.txt"})
        direct_session = bounded._create_bound_session(root / "evidence", ingest, "trial-direct")
        kb_one_session = bounded._create_scope_session(
            root / "evidence", label="trial-kb-one", scope_kind="knowledge_base",
            model_name=env["LLM_MODEL_NAME"],
        )
        ingest_b = real._ingest_txt(root / "evidence", run_tag, {"document_key": "trial-b", "path": "fixtures/trial-b.txt"})
        kb_many_session = bounded._create_scope_session(
            root / "evidence", label="trial-kb-many", scope_kind="knowledge_base",
            model_name=env["LLM_MODEL_NAME"],
        )
        comparison_session = bounded._create_scope_session(
            root / "evidence",
            label="trial-two-document",
            scope_kind="explicit_comparison",
            file_ids=[str(ingest["file_id"]), str(ingest_b["file_id"])],
            model_name=env["LLM_MODEL_NAME"],
        )
        trial_cases = [
            {
                "label": "direct_excerpt",
                "session_id": direct_session,
                "question": "请逐字引用“蓝色档案袋在二层北侧柜台领取”。",
                "output_mode": "excerpt",
                "expected_text": bounded.TARGET,
                "scope": "server-bound single document",
            },
            {
                "label": "direct_explanation",
                "session_id": direct_session,
                "question": "请做受限资料解释：蓝色档案袋应在哪里领取？",
                "output_mode": "explanation",
                "expected_text": bounded.TARGET,
                "scope": "server-bound single document",
            },
            {
                "label": "knowledge_base_excerpt",
                "session_id": kb_many_session,
                "question": "请逐字引用“蓝色档案袋在二层北侧柜台领取”。",
                "output_mode": "excerpt",
                "expected_text": bounded.TARGET,
                "scope": "knowledge_base with multiple frozen members",
            },
            {
                "label": "knowledge_base_explanation",
                "session_id": kb_many_session,
                "question": "请做受限资料解释：蓝色档案袋应在哪里领取？",
                "output_mode": "explanation",
                "expected_text": bounded.TARGET,
                "scope": "knowledge_base with multiple frozen members",
            },
            {
                "label": "explicit_comparison_excerpt",
                "session_id": comparison_session,
                "question": "请完整引用资料中办结这项事务所需的两个步骤。",
                "output_mode": "excerpt",
                "expected_text": bounded.MULTI_A,
                "scope": "explicit two-document comparison",
            },
            {
                "label": "explicit_comparison_explanation",
                "session_id": comparison_session,
                "question": "请做受限资料解释：办结这项事务所需的两个步骤是什么？",
                "output_mode": "explanation",
                "expected_text": bounded.MULTI_A,
                "scope": "explicit two-document comparison",
            },
        ]
        publications: dict[str, dict[str, Any]] = {}
        messages: dict[str, str] = {}
        trial_results: dict[str, dict[str, Any]] = {}
        for case in trial_cases if mode == DEMO_MODE else []:
            label = str(case["label"])
            session_id = str(case["session_id"])
            turn = real._send_turn(
                root / "evidence", session_id=session_id, label=f"trial-{label}",
                content=str(case["question"]), run_tag=run_tag,
                controlled_output_mode=str(case["output_mode"]),
            )
            chain = turn.get("chain") or {}
            publication = ((chain.get("message") or {}).get("artifact_json") or {}).get("controlled_excerpt_publication") or {}
            if not turn.get("ok") or publication.get("status") != "published":
                raise RuntimeError(f"trial_seed_publication_failed:{label}:{publication.get('status') or 'missing'}")
            publications[label] = publication
            messages[label] = str((chain.get("message") or {}).get("message_id") or "")
            trial_results[label] = {
                "label": label,
                "session_id": session_id,
                "question": case["question"],
                "output_mode": case["output_mode"],
                "scope": case["scope"],
                "result": turn,
            }
            _write(root / "evidence" / "turns" / f"{label}.json", trial_results[label])
        frontend_env = os.environ.copy(); frontend_env.update({"NODE_ENV": "development", "HOST": "127.0.0.1", "PORT": str(PORTS["frontend"]), "NEXT_DIST_DIR": ".next-rc1-trial", "NEXT_PUBLIC_API_BASE_URL": "/api/v1", "API_INTERNAL_URL": f"http://127.0.0.1:{PORTS['backend']}/api/v1", "API_PROXY_TARGET": f"http://127.0.0.1:{PORTS['backend']}", "NEXT_PUBLIC_AUTH_DEBUG_MODE": "true", "AUTH_DEBUG_MODE": "true", "NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true"})
        frontend = _spawn(["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", str(PORTS["frontend"])], cwd=frontend_root, env=frontend_env, log=root / "logs/frontend.log")
        processes["frontend"] = {"pid": frontend.pid, "command": ["npm", "run", "dev", "--", "--port", str(PORTS["frontend"])]}
        fixture._wait_http(f"http://127.0.0.1:{PORTS['frontend']}/login", 180)
        page_evidence: dict[str, Any] = {}
        delivery_evidence: dict[str, Any] = {}
        for case in trial_cases if mode == DEMO_MODE else []:
            label = str(case["label"])
            session_id = str(case["session_id"])
            message_id = messages[label]
            page_evidence[label] = bounded._run_persisted_browser_probe(
                frontend_root,
                root / "evidence",
                label=label,
                session_id=session_id,
                message_id=message_id,
                expected_text=str(case["expected_text"]),
            )
            feedback_status, feedback_raw = native._http(
                "PUT",
                f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{session_id}/messages/{message_id}/document-feedback",
                {"reaction": "up", "note": "隔离确定性工程演示"},
            )
            export_status, export_raw = native._http(
                "GET",
                f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{session_id}/messages/{message_id}/controlled-publication-export",
            )
            message_content = str(
                (((trial_results[label]["result"].get("chain") or {}).get("message") or {}).get("content") or "")
            )
            (root / "evidence" / "api" / f"{label}-export.txt").write_bytes(export_raw)
            _write(
                root / "evidence" / "api" / f"{label}-feedback.json",
                {"status": feedback_status, "body": json.loads(feedback_raw or b"{}")},
            )
            delivery_evidence[label] = {
                "feedback_status": feedback_status,
                "export_status": export_status,
                "export_matches_message": export_raw.decode("utf-8") == message_content,
                "page_message_id_matches": str(page_evidence[label].get("message_id") or "") == message_id,
            }
            if not all(
                (
                    feedback_status == 200,
                    export_status == 200,
                    delivery_evidence[label]["export_matches_message"],
                    delivery_evidence[label]["page_message_id_matches"],
                )
            ):
                raise RuntimeError(f"trial_delivery_evidence_failed:{label}")
        _write(root / "evidence" / "frontend" / "summary.json", page_evidence)
        _write(root / "evidence" / "api" / "delivery-summary.json", delivery_evidence)
        sessions = {case["label"]: case["session_id"] for case in trial_cases}
        state = {
            "schema_version": "yxdp2-rc1-isolated-trial/v4",
            "status": "running",
            "mode": (
                "deterministic_local_engineering_demo"
                if mode == DEMO_MODE else "authorized_real_model_interactive_trial"
            ),
            "started_at": datetime.now(timezone.utc).isoformat(),
            "checkout": str(REPO),
            "commit": env["YXDP2_GIT_COMMIT"],
            "external_model_requests_at_start": 0,
            "external_model_route": (
                None if mode == DEMO_MODE else qualification
            ),
            "authorization": (
                None if mode == DEMO_MODE else {
                    "authorization_id": authorization["authorization_id"],
                    "authorized_at": authorization["authorized_at"],
                    "expires_at": authorization["expires_at"],
                    "authorization_request_hash": authorization["authorization_request_hash"],
                }
            ),
            "ports": PORTS,
            "urls": {
                "backend_health": f"http://127.0.0.1:{PORTS['backend']}/health",
                **{
                    label: f"http://127.0.0.1:{PORTS['frontend']}/chat/{session_id}"
                    for label, session_id in sessions.items()
                },
            },
            "processes": processes,
            "qdrant_container": container,
            "fixture_sha256": {
                "trial-a.txt": __import__("hashlib").sha256(fixture_path.read_bytes()).hexdigest(),
                "trial-b.txt": __import__("hashlib").sha256(fixture_b_path.read_bytes()).hexdigest(),
            },
            "qualification": qualification,
            "source_scopes": {
                case["label"]: case["scope"] for case in trial_cases
            },
            "output_mode": {case["label"]: case["output_mode"] for case in trial_cases},
            "publication_status": {key: value["status"] for key, value in publications.items()},
            "publication_hash": {key: value["publication_hash"] for key, value in publications.items()},
            "session_id": sessions,
            "message_id": messages,
            "page_evidence": page_evidence,
            "feedback_and_export": delivery_evidence,
            "seed_turn_ok": True if mode == DEMO_MODE else None,
            "interactive_questions_enabled": mode == REAL_MODE,
            "retrieval": {
                "ingest_embedding": "local deterministic provider",
                "external_embedding_calls": 0,
                "strategy": "existing_kb",
                "external_semantic_authorized": False,
                "reranker_enabled": False,
            },
        }
        _write(root / STATE, state)
        return state
    except Exception:
        _stop_processes({"processes": processes, "qdrant_container": container})
        raise


def status(root: Path) -> dict[str, Any]:
    root = _assert_root(root, must_exist=True)
    state = _read(root / STATE)
    process_status = {name: _alive(int(value.get("pid") or 0)) for name, value in (state.get("processes") or {}).items()}
    health: dict[str, bool] = {}
    for name, url in (("backend", state["urls"]["backend_health"]), ("frontend", f"http://127.0.0.1:{PORTS['frontend']}/login"), ("node", f"http://127.0.0.1:{PORTS['node']}/healthz")):
        try:
            fixture._wait_http(url, 2); health[name] = True
        except Exception:
            health[name] = False
    usage: dict[str, Any] = {"available": False}
    try:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(
            f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/yxdp2_rc1_trial",
            row_factory=dict_row,
        ) as conn:
            row = conn.execute(
                """SELECT count(*)::bigint AS request_attempts,
                          coalesce(sum(prompt_tokens),0)::bigint AS prompt_tokens,
                          coalesce(sum(completion_tokens),0)::bigint AS completion_tokens
                     FROM llm_call_audit"""
            ).fetchone()
            assistant_messages = conn.execute(
                "SELECT count(*)::bigint AS count FROM chat_messages WHERE role='assistant'"
            ).fetchone()
            usage = {
                "available": True,
                "request_attempts": int((row or {}).get("request_attempts") or 0),
                "prompt_tokens": int((row or {}).get("prompt_tokens") or 0),
                "completion_tokens": int((row or {}).get("completion_tokens") or 0),
                "total_tokens": int((row or {}).get("prompt_tokens") or 0)
                + int((row or {}).get("completion_tokens") or 0),
                "assistant_messages": int((assistant_messages or {}).get("count") or 0),
            }
    except Exception as exc:
        usage = {"available": False, "error": type(exc).__name__}
    authorization_active = True
    if state.get("mode") == "authorized_real_model_interactive_trial":
        try:
            authorization_active = datetime.fromisoformat(
                str((state.get("authorization") or {})["expires_at"]).replace("Z", "+00:00")
            ) > datetime.now(timezone.utc)
        except (KeyError, TypeError, ValueError):
            authorization_active = False
    return {
        **state,
        "process_status": process_status,
        "health": health,
        "usage": usage,
        "authorization_active": authorization_active,
        "ready": (
            all(process_status.values())
            and all(health.values())
            and authorization_active
        ),
    }


def stop(root: Path) -> dict[str, Any]:
    root = _assert_root(root, must_exist=True)
    state = _read(root / STATE)
    _stop_processes(state)
    state["status"] = "stopped"
    state["stopped_at"] = datetime.now(timezone.utc).isoformat()
    state["data_retained"] = True
    _write(root / STATE, state)
    return state


def purge(root: Path) -> dict[str, Any]:
    root = _assert_root(root, must_exist=True)
    state = _read(root / STATE)
    if any(_alive(int(value.get("pid") or 0)) for value in (state.get("processes") or {}).values()):
        raise RuntimeError("trial_still_running_stop_first")
    shutil.rmtree(root)
    return {"purged": str(root)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=("prepare-real", "start", "status", "stop", "purge")
    )
    parser.add_argument("--mode", choices=(DEMO_MODE, REAL_MODE), default=DEMO_MODE)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--authorization-file", type=Path)
    args = parser.parse_args()
    root = args.root or (REAL_DEFAULT_ROOT if args.mode == REAL_MODE else DEFAULT_ROOT)
    if args.action == "prepare-real":
        if args.mode != REAL_MODE:
            raise RuntimeError("prepare_real_requires_real_mode")
        result = prepare_real(root)
    elif args.action == "start":
        result = start(
            root,
            mode=args.mode,
            authorization_file=args.authorization_file,
        )
    else:
        result = {"status": status, "stop": stop, "purge": purge}[args.action](root)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
