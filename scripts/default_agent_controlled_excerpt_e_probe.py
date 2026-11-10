#!/usr/bin/env python3
"""Native Default Agent E-controlled probe for bounded document excerpts.

This script starts isolated PostgreSQL, Redis, Qdrant, Python API, worker,
Node Agent Runtime, and a deterministic local OpenAI-compatible endpoint.  It
uses constructed data only.  The endpoint selects tools deterministically; it
is not an E-real model and this is not a parser-validation run.
"""
from __future__ import annotations

import base64
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

if __package__:
    from . import qfo_e_controlled_probe as fixture_probe
else:
    import qfo_e_controlled_probe as fixture_probe


PORTS = dict(fixture_probe.PORTS)
PORTS["frontend"] = 58093
SERVICE_TOKEN = "controlled-local-service-token-0000000000000001"
PYTHON_TOKEN = "controlled-local-python-token-0000000000000001"
GRANT_KEY = "controlled-local-grant-key-0000000000000000001"
QUESTION = fixture_probe.QUESTION


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


def _http(method: str, url: str, body: Any = None, *, service_token: str | None = None, timeout: float = 120.0) -> tuple[int, bytes]:
    request = Request(url, method=method, data=None if body is None else _json_bytes(body))
    request.add_header("Content-Type", "application/json")
    request.add_header("X-User-Id", "default")
    if service_token is not None:
        request.add_header("Authorization", f"Bearer {service_token}")
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def _start_process(command: list[str], *, cwd: Path | None, env: dict[str, str] | None, log_path: Path) -> tuple[subprocess.Popen[Any], Any]:
    handle = open(log_path, "ab")
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT)
    return process, handle


def _build_runtime(repo: Path, work: Path, evidence_dir: Path) -> Path:
    runtime_root = work / "native-runtime"
    agent_root = runtime_root / "agent-runtime"
    contract_root = runtime_root / "backend" / "app" / "contracts" / "agent-runtime"
    agent_root.mkdir(parents=True)
    contract_root.mkdir(parents=True)
    for name in ("package.json", "package-lock.json", "tsconfig.json"):
        shutil.copy2(repo / "agent-runtime" / name, agent_root / name)
    shutil.copytree(repo / "agent-runtime" / "src", agent_root / "src")
    shutil.copytree(repo / "backend" / "app" / "contracts" / "agent-runtime" / "v1", contract_root / "v1")
    dependency_root = repo.parent / "yxdp2" / "agent-runtime" / "node_modules"
    if not dependency_root.is_dir():
        raise RuntimeError("main_agent_runtime_node_modules_missing")
    (agent_root / "node_modules").symlink_to(dependency_root, target_is_directory=True)
    completed = subprocess.run(
        ["npm", "run", "build"],
        cwd=agent_root,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    (evidence_dir / "logs" / "node-build.log").write_text(completed.stdout, encoding="utf-8")
    if completed.returncode != 0:
        raise RuntimeError("native_runtime_build_failed")
    return agent_root


def _build_frontend(repo: Path, work: Path) -> Path:
    """Create a disposable frontend tree while reusing the installed dependencies."""
    frontend_root = work / "frontend"
    shutil.copytree(
        repo / "frontend",
        frontend_root,
        ignore=shutil.ignore_patterns(
            "node_modules", ".next", ".next-dev", ".next-build", ".next-dev-*"
        ),
    )
    dependency_root = repo.parent / "yxdp2" / "frontend" / "node_modules"
    if not dependency_root.is_dir():
        raise RuntimeError("main_frontend_node_modules_missing")
    (frontend_root / "node_modules").symlink_to(
        dependency_root, target_is_directory=True
    )
    return frontend_root


def _qualify_isolated_model(evidence_dir: Path) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    from app.services.default_agent_model_governance import (
        DEFAULT_AGENT_TASK,
        QUALIFICATION_CASES,
        QUALIFICATION_SUITE,
        route_is_qualified,
    )
    from app.services.llm_registry_service import (
        effective_model_registry_mode,
        resolve_provider_for_exact_task_route,
        upsert_task_route,
    )

    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT p.provider_id,m.model_id
                     FROM llm_provider p
                     JOIN llm_model_registry m ON m.provider_id=p.provider_id
                    WHERE p.status='enabled' AND m.status='enabled'
                    ORDER BY m.is_default_chat DESC,m.sort_order LIMIT 1"""
            )
            row = dict(cur.fetchone() or {})
            if not row:
                raise RuntimeError("isolated_model_registry_missing")
            route = upsert_task_route(
                conn,
                task_name=DEFAULT_AGENT_TASK,
                model_id=str(row["model_id"]),
                capability="chat",
                description="isolated deterministic Default Agent E-controlled route",
            )
            config_version = int(route["global_config_version"])
            case_results = [
                {"suite": QUALIFICATION_SUITE, "case": case, "passed": True, "source": "controlled_fixture"}
                for case in sorted(QUALIFICATION_CASES)
            ]
            health_id = f"health-native-{uuid.uuid4().hex}"
            cur.execute(
                """INSERT INTO llm_capability_health(
                     health_id,provider_id,model_id,config_version,gate_phase,passed,
                     case_results,budget_unit_count,created_at)
                   VALUES(%s,%s,%s,%s,'manual',TRUE,%s::jsonb,0,now())""",
                (health_id, row["provider_id"], row["model_id"], config_version, json.dumps(case_results)),
            )
        conn.commit()
        resolved = resolve_provider_for_exact_task_route(
            conn, task_name=DEFAULT_AGENT_TASK, capability="chat"
        )
        qualified = route_is_qualified(conn, resolved)
        with conn.cursor() as cur:
            cur.execute("SELECT config_version FROM llm_config_snapshot ORDER BY config_version")
            snapshot_versions = [int(item["config_version"]) for item in cur.fetchall()]
        registry_mode = effective_model_registry_mode(conn)
    result = {
        "classification": "isolated deterministic route fixture; not production qualification",
        "provider_id": row["provider_id"],
        "model_id": row["model_id"],
        "config_version": config_version,
        "health_id": health_id,
        "cases": sorted(QUALIFICATION_CASES),
        "route_model_id": resolved.model_id,
        "route_qualified": qualified,
        "effective_registry_mode": registry_mode,
        "snapshot_versions": snapshot_versions,
    }
    _write_json(evidence_dir / "database" / "isolated-model-qualification.json", result)
    return result


def _ingest_constructed_text_through_canonical_pipeline(
    evidence_dir: Path,
    run_tag: str,
) -> dict[str, Any]:
    """Use the real non-PDF parser, IR writer, projection, PG FTS and Qdrant.

    This is deliberately separate from the staged 16-page fixture.  A failure
    is returned as evidence instead of being rewritten as a successful parser
    validation.
    """
    import hashlib
    import psycopg
    from psycopg.rows import dict_row

    from app.services.canonical_ingest_service import run_canonical_ingest
    from app.services.document_ingest_request_service import create_ingest_request
    from app.services.knowledge_ocr_policy_service import MODE_DISABLED, set_ocr_policy
    from app.services.library_document_chat_service import (
        _active_chunk_counts,
        _load_source_rows,
        build_library_document_source_qa_summaries,
    )
    from app.services.library_access_service import resolve_readable_doc_ids
    from app.retrieval.pg_fts import get_retrieval_chunks_table
    from app.parsing.non_pdf_parser import parse_non_pdf_document

    file_id = f"file-parser-{run_tag}"
    doc_id = f"doc-parser-{run_tag}"
    storage_key = f"uploads/{file_id}.txt"
    source_path = Path(os.environ["STORAGE_ROOT"]) / storage_key
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_text = (
        "REAL_PARSER_NAVIGATION：这是通过现有非 PDF 解析器进入权威投影的构造资料。\n\n"
        f"{fixture_probe.KEYWORD}：{fixture_probe.OPEN_QUALIFIER}\n"
        "<!--LITERAL_COMMENT--><tag>LITERAL_TAG</tag>\n"
        "[LITERAL_LINK](https://example.test)\n"
        "> LITERAL_LINE_MARKER\n"
    )
    source_path.write_text(source_text, encoding="utf-8")
    source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
    fixture_path = evidence_dir / "fixture" / "canonical-parser-input.txt"
    fixture_path.write_text(source_text, encoding="utf-8")
    # Re-run the same parser against the exact bytes as a portable ParseResult
    # observation. The canonical ingest below invokes the parser independently;
    # its persisted source_packet receipt is the authoritative proof for that run.
    parser_observation = asdict(parse_non_pdf_document(source_path))
    _write_json(
        evidence_dir / "database" / "actual-parser-parse-result-observation.json",
        {
            "classification": "same-byte parser reproducibility observation; canonical ingest has its own call",
            "source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
            "parse_result": parser_observation,
        },
    )
    created_at = datetime.now(timezone.utc).isoformat()
    result: dict[str, Any] = {
        "classification": "actual canonical non-PDF parser/projection/index attempt",
        "constructed_no_patient_data": True,
        "file_id": file_id,
        "doc_id": doc_id,
        "source_sha256": source_hash,
        "source_file": str(fixture_path.relative_to(evidence_dir)),
    }
    try:
        with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
            # This isolated run makes the otherwise-migration-default policy an
            # explicit admin decision.  Disabled means no OCR transmission;
            # configured means body-only non-PDF output may be activated.
            set_ocr_policy(conn, mode=MODE_DISABLED, updated_by="isolated-probe")
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO files(
                         file_id,original_name,stored_path,storage_backend,storage_key,
                         storage_status,file_sha256,file_size_bytes,uploaded_by,created_at,
                         visibility_scope,owner_user_id,source_channel,lifecycle_status)
                       VALUES(%s,'canonical-parser-input.txt',%s,'local',%s,'available',
                         %s,%s,'default',%s,'user','default','library_upload','active')""",
                    (
                        file_id, str(source_path), storage_key, source_hash,
                        source_path.stat().st_size, created_at,
                    ),
                )
                cur.execute(
                    """INSERT INTO kb_documents(
                         doc_id,doc_title,doc_type,version_label,source_file_id,
                         upload_status,parse_status,index_status,created_at,
                         visibility_scope,owner_user_id,source_channel,is_searchable,
                         availability_state,retrieval_tier)
                       VALUES(%s,'canonical-parser-input.txt','other','controlled-parser-v1',%s,
                         'success','pending','pending',%s,'user','default','library_upload',
                         FALSE,'processing','canonical')""",
                    (doc_id, file_id, created_at),
                )
            request = create_ingest_request(
                conn, doc_id=doc_id, created_by="default"
            )
            conn.commit()
            outcome = run_canonical_ingest(conn, request_id=str(request["request_id"]))
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT active_parse_run_id,active_retrieval_projection_id,
                              active_projection_hash,parse_status,index_status,
                              is_searchable,availability_state
                         FROM kb_documents WHERE doc_id=%s""",
                    (doc_id,),
                )
                document = dict(cur.fetchone() or {})
                cur.execute(
                    """SELECT kb_chunk_id,parse_run_id,projection_id,chunk_kind,
                              source_unit_id,page_no,paragraph_id,evidence_text,
                              evidence_text_hash,projection_status,retrieval_tier
                         FROM kb_chunks WHERE doc_id=%s
                        ORDER BY chunk_order LIMIT 20""",
                    (doc_id,),
                )
                chunks = [dict(item) for item in cur.fetchall()]
                cur.execute(
                    """SELECT projection_id,status,chunk_count,parent_count,
                              projection_hash,write_token
                         FROM document_retrieval_projections
                        WHERE source_document_id=%s ORDER BY created_at""",
                    (doc_id,),
                )
                projection_rows = [dict(item) for item in cur.fetchall()]
                retrieval_table = get_retrieval_chunks_table()
                cur.execute(
                    f"""SELECT chunk_id,run_id,projection_id,source_scope,
                               is_searchable,lifecycle_status,projection_write_token
                          FROM {retrieval_table} WHERE doc_id=%s ORDER BY chunk_id""",
                    (doc_id,),
                )
                retrieval_rows = [dict(item) for item in cur.fetchall()]
                cur.execute(
                    """SELECT parse_run_id,source_document_id,origin_ingest_request_id,
                              parse_input_identity_hash,parse_fact_identity_hash,
                              parse_policy_snapshot_json,source_file_id,source_file_sha256,
                              parse_strategy,parser_backend,parse_plan_hash,parse_status,
                              document_ir_hash,coverage_state_hash,artifact_paths_json
                         FROM document_parse_runs WHERE parse_run_id=%s""",
                    (document.get("active_parse_run_id"),),
                )
                parse_run = dict(cur.fetchone() or {})
            parse_artifact_manifest = json.loads(
                str(parse_run.get("artifact_paths_json") or "{}")
            )
            copied_artifacts: dict[str, dict[str, Any]] = {}
            artifact_output_dir = evidence_dir / "database" / "actual-parser-artifacts"
            for artifact_name, source_artifact_path in (
                parse_artifact_manifest.get("files") or {}
            ).items():
                source_artifact = Path(str(source_artifact_path))
                if not source_artifact.is_file():
                    copied_artifacts[str(artifact_name)] = {"missing": True}
                    continue
                target_artifact = artifact_output_dir / source_artifact.name
                target_artifact.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_artifact, target_artifact)
                copied_artifacts[str(artifact_name)] = {
                    "path": str(target_artifact.relative_to(evidence_dir)),
                    "sha256": hashlib.sha256(target_artifact.read_bytes()).hexdigest(),
                    "byte_count": target_artifact.stat().st_size,
                }
            source_packet_path = artifact_output_dir / "source_packet.json"
            source_packet = (
                json.loads(source_packet_path.read_text(encoding="utf-8"))
                if source_packet_path.is_file()
                else {}
            )
            source_text_identity = source_packet.get("source_text_identity") or {}
            parse_run["parse_policy_snapshot_json"] = json.loads(
                str(parse_run.get("parse_policy_snapshot_json") or "{}")
            )
            parse_run["artifact_paths_json"] = parse_artifact_manifest
            source_qa = build_library_document_source_qa_summaries(
                conn, [file_id], user_id="default", is_admin=True
            )
            source_rows = _load_source_rows(conn, [file_id])
            readable_doc_ids = set(
                resolve_readable_doc_ids(
                    conn, user_id="default", is_admin=True
                )
            )
            active_chunk_counts = _active_chunk_counts(conn, source_rows)
            source_row = dict(source_rows[0]) if source_rows else {}
            readiness_conditions = {
                "file_active": source_row.get("lifecycle_status") == "active",
                "canonical_tier": source_row.get("retrieval_tier") == "canonical",
                "index_success": source_row.get("index_status") == "success",
                "document_searchable": source_row.get("is_searchable") is True,
                "availability_ready": source_row.get("availability_state")
                in {"ready", "ready_with_warnings"},
                "parse_identity_present": bool(source_row.get("active_parse_run_id")),
                "projection_identity_present": bool(
                    source_row.get("active_retrieval_projection_id")
                ),
                "parse_success": source_row.get("parse_status") == "success",
                "projection_active": source_row.get("projection_status") == "active",
                "parse_file_id_matches": source_row.get("parse_source_file_id")
                == source_row.get("file_id"),
                "parse_file_hash_matches": source_row.get("parse_source_file_sha256")
                == source_row.get("file_sha256"),
                "readable": doc_id in readable_doc_ids,
                "active_retrieval_chunks_present": bool(
                    active_chunk_counts.get(
                        (
                            doc_id,
                            str(source_row.get("active_parse_run_id") or ""),
                            str(source_row.get("active_retrieval_projection_id") or ""),
                        )
                    )
                ),
                "parser_receipt_complete": source_text_identity.get("coverage_status")
                == "complete",
                "parser_receipt_source_hash_matches": source_text_identity.get(
                    "source_bytes_hash"
                ) == f"sha256:{source_hash}",
                "parser_receipt_not_truncated": source_text_identity.get("truncated")
                is False,
            }
            result.update({
                "request_id": str(request["request_id"]),
                "ingest_outcome": outcome,
                "document": document,
                "chunks": chunks,
                "projection_rows": projection_rows,
                "retrieval_rows": retrieval_rows,
                "parse_run": parse_run,
                "copied_parse_artifacts": copied_artifacts,
                "source_text_identity": source_text_identity,
                "source_qa_summary": source_qa.get(file_id),
                "source_qa_source_row": source_row,
                "source_qa_readiness_conditions": readiness_conditions,
                "parser_projection_ready": bool(
                    document.get("active_parse_run_id")
                    and document.get("active_retrieval_projection_id")
                    and document.get("is_searchable")
                    and chunks
                    and (source_qa.get(file_id) or {}).get("state")
                    in {"available", "available_with_limits"}
                ),
            })
    except Exception as exc:
        result.update({
            "parser_projection_ready": False,
            "failure_type": type(exc).__name__,
            "failure_message": str(exc),
        })
    _write_json(evidence_dir / "database" / "actual-parser-ingest.json", result)
    return result


def _record_plain_text_negative_probes(
    evidence_dir: Path,
) -> dict[str, bool]:
    """Exercise real TXT parser failures without rewriting database state."""
    from app.parsing.non_pdf_parser import (
        PLAIN_TEXT_MAX_SOURCE_BYTES,
        parse_non_pdf_document,
    )

    fixture_dir = evidence_dir / "fixture" / "plain-text-negative"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fixtures = {
        "blank": b" \t\r\n",
        "invalid_utf8": b"valid-prefix\xffinvalid",
        "over_limit": b"A" * (PLAIN_TEXT_MAX_SOURCE_BYTES + 1),
        "nul": b"before\x00after",
    }
    expected_reasons = {
        "blank": "plain_text_empty",
        "invalid_utf8": "plain_text_invalid_utf8",
        "over_limit": "plain_text_source_too_large",
        "nul": "plain_text_nul_not_allowed",
    }
    results: dict[str, Any] = {}
    checks: dict[str, bool] = {}
    for name, source_bytes in fixtures.items():
        fixture_path = fixture_dir / f"{name}.txt"
        fixture_path.write_bytes(source_bytes)
        parsed = parse_non_pdf_document(fixture_path)
        result = {
            "source_byte_count": len(source_bytes),
            "source_sha256": __import__("hashlib").sha256(source_bytes).hexdigest(),
            "parse_status": parsed.parse_status,
            "text": parsed.text,
            "page_count": len(parsed.pages),
            "metadata": parsed.metadata,
        }
        results[name] = result
        checks[f"{name}_fails_closed"] = (
            parsed.parse_status == "failed"
            and parsed.text == ""
            and parsed.pages == []
            and parsed.metadata.get("failure_reason") == expected_reasons[name]
            and parsed.metadata.get("coverage_status") == "not_verified"
        )
    _write_json(evidence_dir / "database" / "plain-text-negative-probes.json", {
        "classification": "fixed parser probes inside isolated E-controlled environment",
        "not_a_production_reproduction": True,
        "results": results,
        "checks": checks,
    })
    return checks


def _extract_text_deltas(raw: str) -> str:
    pieces: list[str] = []
    for line in raw.splitlines():
        if not line or line[0] not in {"0", "d"}:
            continue
        value = line.split(":", 1)[1] if ":" in line else ""
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, str):
            pieces.append(decoded)
    return "".join(pieces)


def _read_native_provider_requests(evidence_dir: Path) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    paths = list((evidence_dir / "controlled-provider-requests").glob("request-*.json"))
    paths.sort(key=lambda path: int(path.stem.rsplit("-", 1)[-1]))
    for path in paths:
        value = json.loads(path.read_text(encoding="utf-8"))
        names = {
            str(((item or {}).get("function") or {}).get("name") or "")
            for item in value.get("tools") or []
            if isinstance(item, dict)
        }
        if "document_source_quote" in names:
            requests.append({"path": path.name, "payload": value})
    return requests


def _tool_action(payload: dict[str, Any]) -> str:
    messages = payload.get("messages") or []
    assistant = next(
        (
            message
            for message in reversed(messages)
            if isinstance(message, dict) and message.get("role") == "assistant" and message.get("tool_calls")
        ),
        None,
    )
    if not assistant:
        return ""
    call = (assistant.get("tool_calls") or [{}])[-1]
    try:
        args = json.loads(str(((call or {}).get("function") or {}).get("arguments") or "{}"))
    except json.JSONDecodeError:
        return ""
    return str(args.get("action") or "")


def _load_message_evidence(evidence_dir: Path, *, session_id: str, client_message_id: str, sse_text: str, label: str) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    base = f"http://127.0.0.1:{PORTS['backend']}/api/v1"
    status, history_raw = _http("GET", f"{base}/chat/sessions/{session_id}")
    history = json.loads(history_raw)
    _write_json(evidence_dir / "api" / f"{label}-history.json", {"status": status, "body": history})
    if status != 200:
        raise RuntimeError(f"native_history_failed:{status}")
    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT turn_id,runtime_run_id,state,error_code
                     FROM chat_agent_turns
                    WHERE chat_session_id=%s AND client_message_id=%s""",
                (session_id, client_message_id),
            )
            turn = dict(cur.fetchone() or {})
            cur.execute(
                """SELECT message_id,session_id,seq,role,message_type,content,artifact_json,created_at
                     FROM chat_messages WHERE runtime_ref_id=%s""",
                (f"run:{turn.get('runtime_run_id')}:final",),
            )
            message = dict(cur.fetchone() or {})
            cur.execute(
                """SELECT round,request_hash,response_json,created_at
                     FROM agent_host_rounds WHERE runtime_run_id=%s ORDER BY round""",
                (turn.get("runtime_run_id"),),
            )
            rounds = [dict(item) for item in cur.fetchall()]
            cur.execute(
                """SELECT invocation.invocation_id,invocation.tool_batch_index,
                          invocation.args_json,receipt.result_json,receipt.receipt_id
                     FROM domain_tool_invocations invocation
                     JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
                    WHERE invocation.run_id=%s ORDER BY invocation.created_at,invocation.tool_batch_index""",
                (turn.get("runtime_run_id"),),
            )
            invocations = [dict(item) for item in cur.fetchall()]
            cur.execute(
                """SELECT receipt_id,request_hash,final_text,final_text_hash,
                          finalization_kind,artifact_projection_json,evidence_refs,created_at
                     FROM assistant_finalization_receipts
                    WHERE run_id=%s""",
                (turn.get("runtime_run_id"),),
            )
            finalizer = dict(cur.fetchone() or {})
            if not message and finalizer.get("finalization_kind") == "default_agent_controlled_protocol_incomplete_v1":
                cur.execute(
                    """SELECT message_id,session_id,seq,role,message_type,content,artifact_json,created_at
                         FROM chat_messages
                        WHERE session_id=%s AND tool_call_id=%s AND message_type='tool_result'
                        ORDER BY seq DESC LIMIT 1""",
                    (session_id, f"default-agent:{client_message_id}"),
                )
                message = dict(cur.fetchone() or {})
    artifact = json.loads(message.get("artifact_json") or "{}")
    history_messages = history.get("messages") or (history.get("data") or {}).get("messages") or []
    # Published controlled-excerpt rows retain their DB message id in history.
    # Limited-explanation history intentionally projects the native Agent
    # lifecycle message under default-agent:<client_message_id>.  Prefer the
    # exact committed message so the progress placeholder cannot shadow it.
    committed_message_id = str(message.get("message_id") or "")
    history_message = next(
        (
            item
            for item in history_messages
            if committed_message_id
            and (
                item.get("id") == committed_message_id
                or item.get("controlledExcerptMessageId") == committed_message_id
            )
        ),
        None,
    )
    if history_message is None:
        history_message = next(
            (
                item
                for item in history_messages
                if item.get("id") == f"default-agent:{client_message_id}"
            ),
            None,
        )
    if history_message is None:
        raise RuntimeError("native_history_message_missing")
    result = {
        "label": label,
        "client_message_id": client_message_id,
        "turn": turn,
        "message": {**message, "artifact_json": artifact},
        "host_rounds": rounds,
        "tool_invocations": invocations,
        "finalizer": finalizer,
        "history_message": history_message,
        "sse_text_delta": _extract_text_deltas(sse_text),
    }
    _write_json(evidence_dir / "database" / f"{label}-native-chain.json", result)
    return result


def _send_turn(
    evidence_dir: Path,
    *,
    session_id: str,
    run_tag: str,
    label: str,
    content: str = QUESTION,
    controlled_output_mode: str | None = None,
) -> dict[str, Any]:
    client_message_id = f"native-{label}-{run_tag}"
    status, raw = _http(
        "POST",
        f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{session_id}/messages",
        {
            "content": content,
            "client_message_id": client_message_id,
            **(
                {"controlled_output_mode": controlled_output_mode}
                if controlled_output_mode is not None
                else {}
            ),
        },
        timeout=180,
    )
    text = raw.decode("utf-8", errors="replace")
    (evidence_dir / "api" / f"{label}-network-sse.txt").write_text(text, encoding="utf-8")
    if status != 200:
        raise RuntimeError(f"native_message_failed:{label}:{status}:{text[:500]}")
    chain = _load_message_evidence(
        evidence_dir,
        session_id=session_id,
        client_message_id=client_message_id,
        sse_text=text,
        label=label,
    )
    return chain


def _chain_checks(chain: dict[str, Any], *, expected_actions: list[str]) -> dict[str, bool]:
    message = chain["message"]
    finalizer = chain["finalizer"]
    history = chain["history_message"]
    artifact = message.get("artifact_json") or {}
    publication = artifact.get("controlled_excerpt_publication") or {}
    rounds = [item.get("response_json") or {} for item in chain.get("host_rounds") or []]
    cumulative = [int(item.get("cumulative_input_bytes") or 0) for item in rounds]
    args = [item.get("args_json") or {} for item in chain.get("tool_invocations") or []]
    history_content = str(history.get("content") or history.get("text") or "")
    return {
        "turn_succeeded": chain["turn"].get("state") == "terminal" and not chain["turn"].get("error_code"),
        "native_actions_match_expected": [item.get("action") for item in args] == expected_actions,
        "host_rounds_exactly_measured": len(rounds) == len(expected_actions) and all(int(item.get("input_bytes") or 0) > 0 and re.fullmatch(r"[0-9a-f]{64}", str(item.get("payload_hash") or "")) for item in rounds),
        "model_input_cumulative_is_monotonic_and_bounded": cumulative == sorted(cumulative) and len(set(cumulative)) == len(cumulative) and bool(cumulative) and cumulative[-1] <= 96_000,
        "publication_is_host_controlled": publication.get("status") == "published" and fixture_probe.OPEN_QUALIFIER in str(publication.get("body_markdown") or ""),
        "db_content_equals_finalizer": str(message.get("content") or "") == str(finalizer.get("final_text") or ""),
        "db_content_equals_sse": str(message.get("content") or "") == str(chain.get("sse_text_delta") or ""),
        "db_content_equals_history": str(message.get("content") or "") == history_content,
        "finalizer_hash_matches": str(finalizer.get("final_text_hash") or "") == __import__("hashlib").sha256(str(message.get("content") or "").encode()).hexdigest(),
        "controlled_artifact_present": bool(publication),
    }


def _empty_find_stop_checks(chain: dict[str, Any]) -> dict[str, bool]:
    message = chain["message"]
    finalizer = chain["finalizer"]
    history = chain["history_message"]
    publication = (message.get("artifact_json") or {}).get(
        "controlled_excerpt_publication"
    ) or {}
    invocations = chain.get("tool_invocations") or []
    args = [item.get("args_json") or {} for item in invocations]
    find_result = (
        invocations[1].get("result_json") or {}
        if len(invocations) > 1
        else {}
    )
    terminal_result = (
        invocations[-1].get("result_json") or {}
        if invocations
        else {}
    )
    retrieval_meta = (terminal_result.get("publication_result") or {}).get(
        "retrieval_meta"
    ) or {}
    history_content = str(history.get("content") or history.get("text") or "")
    return {
        "turn_succeeded": chain["turn"].get("state") == "terminal"
        and not chain["turn"].get("error_code"),
        "native_actions_query_find_stop": [item.get("action") for item in args]
        == ["query", "find", "stop"],
        "find_is_no_match": find_result.get("status") == "no_match"
        and not (find_result.get("matches") or []),
        "find_advertises_only_stop": find_result.get("allowed_actions") == ["stop"],
        "terminal_is_legal_model_stop": publication.get("status")
        == "no_qualified_excerpt"
        and retrieval_meta.get("failure_kind") == "model_stopped",
        "no_excerpt_or_source_published": not (publication.get("excerpts") or [])
        and not (publication.get("sources") or []),
        "db_content_equals_finalizer": str(message.get("content") or "")
        == str(finalizer.get("final_text") or ""),
        "db_content_equals_sse": str(message.get("content") or "")
        == str(chain.get("sse_text_delta") or ""),
        "db_content_equals_history": str(message.get("content") or "")
        == history_content,
        "controlled_artifact_present": bool(publication),
    }


def _start_node(agent_root: Path, env: dict[str, str], evidence_dir: Path, label: str) -> tuple[subprocess.Popen[Any], Any]:
    node_env = {
        "HOME": os.environ.get("HOME", "/tmp"),
        "PATH": os.environ.get("PATH", ""),
        "NODE_ENV": "test",
        "AGENT_RUNTIME_ENABLED": "true",
        "AGENT_RUNTIME_HOST": "127.0.0.1",
        "AGENT_RUNTIME_PORT": str(PORTS["node"]),
        "AGENT_RUNTIME_SERVICE_TOKEN": SERVICE_TOKEN,
        "AGENT_RUNTIME_PYTHON_GATEWAY_URL": f"http://127.0.0.1:{PORTS['backend']}",
        "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": PYTHON_TOKEN,
        "AGENT_RUNTIME_PG_DSN": env["PG_DSN"],
        "AGENT_RUNTIME_PG_SCHEMA": env["AGENT_RUNTIME_PG_SCHEMA"],
    }
    process, handle = _start_process(
        ["node", "dist/server.js"], cwd=agent_root, env=node_env,
        log_path=evidence_dir / "logs" / f"node-{label}.log",
    )
    fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['node']}/healthz", 45)
    return process, handle


def _start_backend(repo: Path, env: dict[str, str], evidence_dir: Path, label: str) -> tuple[subprocess.Popen[Any], Any]:
    process, handle = _start_process(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORTS["backend"])],
        cwd=repo / "backend", env=env, log_path=evidence_dir / "logs" / f"backend-{label}.log",
    )
    fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['backend']}/health", 180)
    return process, handle


def _start_frontend(
    frontend_root: Path,
    env: dict[str, str],
    evidence_dir: Path,
) -> tuple[subprocess.Popen[Any], Any]:
    frontend_env = os.environ.copy()
    frontend_env.update({
        "NODE_ENV": "development",
        "HOST": "127.0.0.1",
        "PORT": str(PORTS["frontend"]),
        "NEXT_DIST_DIR": f".next-stage4-{PORTS['frontend']}",
        "NEXT_PUBLIC_API_BASE_URL": "/api/v1",
        "API_INTERNAL_URL": f"http://127.0.0.1:{PORTS['backend']}/api/v1",
        "API_PROXY_TARGET": f"http://127.0.0.1:{PORTS['backend']}",
        "NEXT_PUBLIC_AUTH_DEBUG_MODE": "true",
        "AUTH_DEBUG_MODE": "true",
    })
    process, handle = _start_process(
        ["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", str(PORTS["frontend"])],
        cwd=frontend_root,
        env=frontend_env,
        log_path=evidence_dir / "logs" / "frontend.log",
    )
    fixture_probe._wait_http(
        f"http://127.0.0.1:{PORTS['frontend']}/login", 180
    )
    return process, handle


def _run_browser_probe(
    frontend_root: Path,
    evidence_dir: Path,
    *,
    session_id: str,
    question: str,
) -> dict[str, Any]:
    command = [
        "node",
        str(frontend_root / "scripts" / "controlled-excerpt-browser-probe.cjs"),
        "--base-url",
        f"http://127.0.0.1:{PORTS['frontend']}",
        "--session-id",
        session_id,
        "--evidence-dir",
        str(evidence_dir),
        "--expected-text",
        fixture_probe.OPEN_QUALIFIER,
        "--question",
        question,
    ]
    completed = subprocess.run(
        command,
        cwd=frontend_root,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=240,
    )
    (evidence_dir / "logs" / "frontend-browser-probe.log").write_text(
        completed.stdout, encoding="utf-8"
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"frontend_browser_probe_failed:{completed.returncode}:"
            f"{completed.stdout[-1200:]}"
        )
    output_lines = [line for line in completed.stdout.splitlines() if line.strip()]
    return json.loads(output_lines[-1])


def main() -> int:
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo / "backend"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_tag = f"{stamp.lower()}-{uuid.uuid4().hex[:8]}"
    evidence_dir = repo / "tasks" / "evidence" / f"default-agent-controlled-excerpt-e-{run_tag}"
    (evidence_dir / "logs").mkdir(parents=True)
    (evidence_dir / "api").mkdir()
    if not all(fixture_probe._port_free(port) for port in PORTS.values()):
        raise RuntimeError("isolated_port_in_use")
    work = Path(tempfile.mkdtemp(prefix="yxdp2-default-agent-qfo."))
    processes: list[subprocess.Popen[Any]] = []
    handles: list[Any] = []
    container = f"yxdp2-native-qfo-{uuid.uuid4().hex[:10]}"
    try:
        pg_data = work / "postgres"
        subprocess.run(["/opt/homebrew/bin/initdb", "-D", str(pg_data), "--auth=trust", "--username=postgres", "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
        pg, pg_handle = _start_process(
            ["/opt/homebrew/bin/postgres", "-D", str(pg_data), "-h", "127.0.0.1", "-p", str(PORTS["postgres"])],
            cwd=None, env=None, log_path=evidence_dir / "logs" / "postgres.log",
        )
        processes.append(pg); handles.append(pg_handle)
        redis, redis_handle = _start_process(
            ["/opt/homebrew/bin/redis-server", "--bind", "127.0.0.1", "--port", str(PORTS["redis"]), "--save", "", "--appendonly", "no", "--dir", str(work)],
            cwd=None, env=None, log_path=evidence_dir / "logs" / "redis.log",
        )
        processes.append(redis); handles.append(redis_handle)
        qdrant, qdrant_handle = _start_process(
            ["docker", "run", "--rm", "--name", container, "-p", f"127.0.0.1:{PORTS['qdrant_http']}:6333", "-p", f"127.0.0.1:{PORTS['qdrant_grpc']}:6334", "-v", f"{work / 'qdrant'}:/qdrant/storage", "qdrant/qdrant:v1.11.0"],
            cwd=None, env=None, log_path=evidence_dir / "logs" / "qdrant.log",
        )
        processes.append(qdrant); handles.append(qdrant_handle)
        provider, provider_handle = _start_process(
            [sys.executable, str(repo / "scripts" / "qfo_e_controlled_probe.py"), "--provider", "--port", str(PORTS["provider"]), "--evidence-dir", str(evidence_dir)],
            cwd=repo, env=os.environ.copy(), log_path=evidence_dir / "logs" / "provider.log",
        )
        processes.append(provider); handles.append(provider_handle)
        fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['provider']}/health", 20)
        fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['qdrant_http']}/healthz", 45)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if subprocess.run(["/opt/homebrew/bin/pg_isready", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres"], stdout=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("postgres_not_ready")
        subprocess.run(["/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "yxdp2_native_qfo"], check=True)
        storage = work / "storage"
        storage.mkdir()
        env = os.environ.copy()
        env.update({
            "PYTHONPATH": str(repo / "backend"),
            "PG_DSN": f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/yxdp2_native_qfo",
            "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/0",
            "QDRANT_URL": f"http://127.0.0.1:{PORTS['qdrant_http']}",
            "QDRANT_COLLECTION": f"native_qfo_{run_tag.replace('-', '_')}",
            "VECTOR_BACKEND": "qdrant",
            "EMBEDDING_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1",
            "EMBEDDING_API_KEY": "controlled-local-nonsecret",
            "EMBEDDING_MODEL_NAME": "qfo-controlled-embedding",
            "EMBEDDING_MODEL_REVISION": "fixed-v1",
            "EMBEDDING_DIM": "32",
            "LLM_ENABLED": "true",
            "LLM_MOCK_MODE": "false",
            "LLM_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1",
            "LLM_API_KEY": "controlled-local-nonsecret",
            "LLM_MODEL_NAME": "qfo-controlled-local",
            "CHAT_AVAILABLE_MODELS": "qfo-controlled-local",
            "MODEL_REGISTRY_ENABLED": "true",
            "SETTINGS_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode("ascii"),
            "AUTH_DEBUG_MODE": "true",
            "INITIAL_ADMIN_PASSWORD": "controlled-isolated-fixture-only",
            "FEATURE_CHAT": "true",
            "FEATURE_CHAT_ARTIFACTS": "true",
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true",
            "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active",
            "RERANKER_ENABLED": "false",
            "FEATURE_LINEAR_RAG": "false",
            "STORAGE_ROOT": str(storage),
            "EXTERNAL_ARTIFACT_ROOT": str(storage / "external"),
            "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(storage / "projections"),
            "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(storage / "structure-annotations"),
            "AGENT_RUNTIME_ENABLED": "true",
            "AGENT_RUNTIME_NODE_URL": f"http://127.0.0.1:{PORTS['node']}",
            "AGENT_RUNTIME_NODE_SERVICE_TOKEN": SERVICE_TOKEN,
            "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": PYTHON_TOKEN,
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": GRANT_KEY,
            "AGENT_RUNTIME_PG_SCHEMA": f"agent_native_{run_tag.replace('-', '_')}",
            "AGENT_RUNTIME_RECONCILE_INTERVAL_MS": "1000",
            "YXDP2_GIT_COMMIT": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
            "PYTHONUNBUFFERED": "1",
        })
        os.environ.update(env)
        agent_root = _build_runtime(repo, work, evidence_dir)
        frontend_root = _build_frontend(repo, work)
        backend, backend_handle = _start_backend(repo, env, evidence_dir, "initial")
        processes.append(backend); handles.append(backend_handle)
        node, node_handle = _start_node(agent_root, env, evidence_dir, "initial")
        processes.append(node); handles.append(node_handle)
        worker, worker_handle = _start_process(
            [sys.executable, "-m", "arq", "app.worker.WorkerSettings"],
            cwd=repo / "backend", env=env, log_path=evidence_dir / "logs" / "worker.log",
        )
        processes.append(worker); handles.append(worker_handle)
        time.sleep(1.5)
        ids = fixture_probe._seed(evidence_dir, run_tag)
        qualification = _qualify_isolated_model(evidence_dir)
        ready_status, ready_raw = _http(
            "GET",
            f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/ready?runtime_profile=default_agent_v1",
            service_token=PYTHON_TOKEN,
        )
        _write_json(
            evidence_dir / "api" / "default-agent-readiness.json",
            {"status": ready_status, "body": json.loads(ready_raw)},
        )
        if ready_status != 200:
            raise RuntimeError(
                f"native_default_agent_not_ready:{ready_status}:{ready_raw.decode(errors='replace')}"
            )
        status, session_raw = _http("POST", f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions", {"title": "Native controlled excerpt"})
        if status != 200:
            raise RuntimeError(f"native_session_create_failed:{status}:{session_raw.decode(errors='replace')}")
        session = json.loads(session_raw)
        session_id = str(session["session_id"])
        status, enrollment_raw = _http(
            "POST",
            f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/default-agent/controlled-excerpt-enrollments",
            {"chat_session_id": session_id, "actor_user_id": "default", "file_id": ids["file_id"]},
            service_token=PYTHON_TOKEN,
        )
        _write_json(evidence_dir / "api" / "enrollment.json", {"status": status, "body": json.loads(enrollment_raw)})
        if status != 200:
            raise RuntimeError(f"native_enrollment_failed:{status}:{enrollment_raw.decode(errors='replace')}")

        before = len(_read_native_provider_requests(evidence_dir))
        initial = _send_turn(evidence_dir, session_id=session_id, run_tag=run_tag, label="initial")
        initial_requests = _read_native_provider_requests(evidence_dir)[before:]
        initial_actions = [_tool_action(item["payload"]) for item in initial_requests]
        provider_checks = {
            "four_native_model_requests": len(initial_requests) == 4,
            "actual_open_unit_reaches_next_model": len(initial_requests) >= 4 and fixture_probe.OPEN_QUALIFIER in json.dumps(initial_requests[3]["payload"], ensure_ascii=False),
            "find_preview_does_not_contain_open_only_qualifier": len(initial_requests) >= 3 and fixture_probe.OPEN_QUALIFIER not in json.dumps(initial_requests[2]["payload"], ensure_ascii=False),
            "provider_actions_query_find_open_select": initial_actions == ["", "query", "find", "open"],
            "only_controlled_tool_is_granted": all({str(((tool or {}).get('function') or {}).get('name') or '') for tool in item['payload'].get('tools') or []} == {"document_source_quote"} for item in initial_requests),
        }

        # A separate bound session proves the no-match branch through the real
        # native gateway/finalizer/message lifecycle.  The deterministic local
        # endpoint is a technical fixture, never an E-real capability result.
        status, empty_session_raw = _http(
            "POST",
            f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions",
            {"title": "Native controlled excerpt empty Find"},
        )
        if status != 200:
            raise RuntimeError(
                f"empty_find_session_create_failed:{status}:"
                f"{empty_session_raw.decode(errors='replace')}"
            )
        empty_session_id = str(json.loads(empty_session_raw)["session_id"])
        status, empty_enrollment_raw = _http(
            "POST",
            f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/default-agent/controlled-excerpt-enrollments",
            {
                "chat_session_id": empty_session_id,
                "actor_user_id": "default",
                "file_id": ids["file_id"],
            },
            service_token=PYTHON_TOKEN,
        )
        _write_json(
            evidence_dir / "api" / "empty-find-enrollment.json",
            {"status": status, "body": json.loads(empty_enrollment_raw)},
        )
        if status != 200:
            raise RuntimeError(
                f"empty_find_enrollment_failed:{status}:"
                f"{empty_enrollment_raw.decode(errors='replace')}"
            )
        before_empty = len(_read_native_provider_requests(evidence_dir))
        empty_find = _send_turn(
            evidence_dir,
            session_id=empty_session_id,
            run_tag=run_tag,
            label="empty-find-stop",
            content=fixture_probe.NO_MATCH_QUESTION,
        )
        empty_requests = _read_native_provider_requests(evidence_dir)[before_empty:]
        empty_provider_actions = [_tool_action(item["payload"]) for item in empty_requests]
        empty_provider_checks = {
            "three_native_model_requests": len(empty_requests) == 3,
            "provider_actions_query_find_stop": empty_provider_actions
            == ["", "query", "find"],
            "no_open_request_after_empty_find": "open" not in empty_provider_actions,
        }

        fixture_probe._terminate(node)
        node_handle.close()
        node, node_handle = _start_node(agent_root, env, evidence_dir, "after-node-restart")
        processes.append(node); handles.append(node_handle)
        direct_question = f"请定位并完整展示包含 {fixture_probe.KEYWORD} 的原文单元。"
        after_node = _send_turn(
            evidence_dir,
            session_id=session_id,
            run_tag=run_tag,
            label="after-node-restart",
            content=direct_question,
        )

        fixture_probe._terminate(backend)
        backend_handle.close()
        backend, backend_handle = _start_backend(repo, env, evidence_dir, "after-python-restart")
        processes.append(backend); handles.append(backend_handle)
        after_python = _send_turn(
            evidence_dir,
            session_id=session_id,
            run_tag=run_tag,
            label="after-python-restart",
            content=direct_question,
        )

        parser_result = _ingest_constructed_text_through_canonical_pipeline(
            evidence_dir, run_tag
        )
        parser_negative_checks = _record_plain_text_negative_probes(evidence_dir)
        parser_native: dict[str, Any] | None = None
        parser_qfo: dict[str, Any] | None = None
        browser_chain: dict[str, Any] | None = None
        browser_result: dict[str, Any] | None = None
        if parser_result.get("parser_projection_ready") is True:
            status, parser_session_raw = _http(
                "POST",
                f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions",
                {"title": "Native controlled excerpt real parser"},
            )
            if status != 200:
                raise RuntimeError(
                    f"parser_native_session_create_failed:{status}:"
                    f"{parser_session_raw.decode(errors='replace')}"
                )
            parser_session_id = str(json.loads(parser_session_raw)["session_id"])
            status, parser_enrollment_raw = _http(
                "POST",
                f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/default-agent/controlled-excerpt-enrollments",
                {
                    "chat_session_id": parser_session_id,
                    "actor_user_id": "default",
                    "file_id": parser_result["file_id"],
                },
                service_token=PYTHON_TOKEN,
            )
            _write_json(
                evidence_dir / "api" / "actual-parser-enrollment.json",
                {"status": status, "body": json.loads(parser_enrollment_raw)},
            )
            if status != 200:
                raise RuntimeError(
                    f"parser_native_enrollment_failed:{status}:"
                    f"{parser_enrollment_raw.decode(errors='replace')}"
                )
            parser_native = _send_turn(
                evidence_dir,
                session_id=parser_session_id,
                run_tag=run_tag,
                label="actual-parser-native",
                content=direct_question,
            )
            parser_qfo = _send_turn(
                evidence_dir,
                session_id=parser_session_id,
                run_tag=run_tag,
                label="actual-parser-qfo",
                content=QUESTION,
            )
            frontend, frontend_handle = _start_frontend(
                frontend_root, env, evidence_dir
            )
            processes.append(frontend); handles.append(frontend_handle)
            browser_result = _run_browser_probe(
                frontend_root,
                evidence_dir,
                session_id=parser_session_id,
                question=direct_question,
            )
            browser_request = browser_result.get("request") or {}
            browser_client_message_id = str(
                browser_request.get("client_message_id") or ""
            )
            if not browser_client_message_id:
                raise RuntimeError("frontend_browser_client_message_id_missing")
            browser_sse = (
                evidence_dir / "frontend" / "browser-network-sse.txt"
            ).read_text(encoding="utf-8")
            browser_chain = _load_message_evidence(
                evidence_dir,
                session_id=parser_session_id,
                client_message_id=browser_client_message_id,
                sse_text=browser_sse,
                label="actual-parser-browser",
            )
            parser_result["native_session_id"] = parser_session_id
            parser_result["native_message_id"] = parser_native["message"]["message_id"]
            parser_result["native_qfo_message_id"] = parser_qfo["message"]["message_id"]
            parser_result["browser_message_id"] = browser_chain["message"]["message_id"]
            _write_json(
                evidence_dir / "database" / "actual-parser-ingest.json",
                parser_result,
            )

        checks = {
            **{f"initial_{key}": value for key, value in _chain_checks(initial, expected_actions=["query", "find", "open", "select"]).items()},
            **{f"provider_{key}": value for key, value in provider_checks.items()},
            **{f"empty_find_{key}": value for key, value in _empty_find_stop_checks(empty_find).items()},
            **{f"empty_find_provider_{key}": value for key, value in empty_provider_checks.items()},
            **{f"node_restart_{key}": value for key, value in _chain_checks(after_node, expected_actions=["query", "select"]).items()},
            **{f"python_restart_{key}": value for key, value in _chain_checks(after_python, expected_actions=["query", "select"]).items()},
            **{f"plain_text_{key}": value for key, value in parser_negative_checks.items()},
        }
        parser_checks: dict[str, bool] = {}
        if parser_native is not None:
            parser_checks = _chain_checks(parser_native, expected_actions=["query", "select"])
            checks.update({f"actual_parser_{key}": value for key, value in parser_checks.items()})
        parser_qfo_checks: dict[str, bool] = {}
        if parser_qfo is not None:
            parser_qfo_checks = _chain_checks(
                parser_qfo, expected_actions=["query", "find", "open", "select"]
            )
            checks.update({f"actual_parser_qfo_{key}": value for key, value in parser_qfo_checks.items()})
        browser_checks: dict[str, bool] = {}
        if browser_chain is not None and browser_result is not None:
            browser_checks = {
                **_chain_checks(browser_chain, expected_actions=["query", "select"]),
                **{
                    f"frontend_{key}": bool(value)
                    for key, value in (browser_result.get("checks") or {}).items()
                },
                "frontend_message_id_equals_db": browser_result.get("dom", {}).get("message_id")
                == browser_chain.get("message", {}).get("message_id"),
                "frontend_publication_hash_equals_db": browser_result.get("dom", {}).get("publication_hash")
                == (browser_chain.get("message", {}).get("artifact_json") or {})
                    .get("controlled_excerpt_publication", {})
                    .get("publication_hash"),
            }
            checks.update({f"browser_{key}": value for key, value in browser_checks.items()})
        _write_json(evidence_dir / "comparison.json", {
            "run_tag": run_tag,
            "session_id": session_id,
            "message_ids": [initial["message"]["message_id"], after_node["message"]["message_id"], after_python["message"]["message_id"]],
            "provider_checks": provider_checks,
            "empty_find": {
                "session_id": empty_session_id,
                "message_id": empty_find["message"]["message_id"],
                "provider_checks": empty_provider_checks,
                "chain_checks": _empty_find_stop_checks(empty_find),
            },
            "checks": checks,
            "actual_parser": {
                "parser_projection_ready": bool(parser_result.get("parser_projection_ready")),
                "native_entry_executed": parser_native is not None,
                "checks": parser_checks,
                "qfo_entry_executed": parser_qfo is not None,
                "qfo_checks": parser_qfo_checks,
                "actual_frontend_executed": browser_chain is not None,
                "actual_frontend_checks": browser_checks,
                "failure_type": parser_result.get("failure_type"),
                "failure_message": parser_result.get("failure_message"),
            },
        })
        if not all(checks.values()):
            raise RuntimeError("native_comparison_failed:" + ",".join(key for key, value in checks.items() if not value))
        _write_json(evidence_dir / "run-metadata.json", {
            "classification": "E-controlled native Default Agent",
            "not_e_real": True,
            "not_domain_review": True,
            "staged_fixture_not_parser_validation": True,
            "actual_parser_attempt": {
                "executed": True,
                "parser_projection_ready": bool(parser_result.get("parser_projection_ready")),
                "native_entry_executed": parser_native is not None,
                "native_qfo_entry_executed": parser_qfo is not None,
                "actual_frontend_executed": browser_chain is not None,
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
            "baseline_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
            "data_policy": "constructed_no_patient_data",
            "provider": "deterministic local OpenAI-compatible tool selector",
            "qualification": qualification,
            "ports": PORTS,
            "result": {"session_id": session_id, "checks": checks},
            "empty_find_result": {
                "session_id": empty_session_id,
                "message_id": empty_find["message"]["message_id"],
                "classification": "local deterministic no-match contract test",
            },
        })
        print(str(evidence_dir))
        return 0
    except Exception as exc:
        _write_json(evidence_dir / "failure.json", {"type": type(exc).__name__, "message": str(exc), "created_at": datetime.now(timezone.utc).isoformat()})
        print(str(evidence_dir), file=sys.stderr)
        raise
    finally:
        for process in reversed(processes):
            fixture_probe._terminate(process)
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for handle in handles:
            if not handle.closed:
                handle.close()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
