#!/usr/bin/env python3
"""Run the authorized frozen RC1 semantic-reviewer E-real batch.

Each public candidate is reviewed in a separate request through the qualified
Registry route and the production isolated-review prompt/tool contract.  The
hidden answer key is loaded only after every external request has completed.
The disposable PostgreSQL database receives the normal LLM audit rows; no
credential is written to the evidence directory.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
import uuid

try:
    import default_agent_controlled_excerpt_e_real as base
except ModuleNotFoundError:  # Imported as scripts.evidence_qa_rc1_e_real_reviewer in conformance tests.
    from scripts import default_agent_controlled_excerpt_e_real as base


REPO = Path(__file__).resolve().parents[1]
PACK = Path(os.environ.get(
    "YXDP2_E_REAL_FREEZE_PACK",
    str(REPO / "tasks/evidence/evidence-qa-rc1-e-real-frozen-20260906"),
)).resolve()
POSTGRES_PORT = 58845
MAX_REVIEWER_REQUESTS = 24


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_frozen_inputs() -> dict[str, str]:
    expected = _json(PACK / "input-sha256.json")
    observed = {str(name): _sha256(PACK / str(name)) for name in expected}
    if observed != expected:
        raise RuntimeError(f"frozen_input_hash_changed:{observed}")
    return observed


def _hash_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _review_context(public: dict[str, Any]) -> dict[str, Any]:
    from app.services.document_source_limited_explanation_service import (
        build_explanation_candidate,
        build_isolated_review_context,
    )

    candidate_id = str(public["candidate_id"])
    evidence_rows = [
        ({"text": str(value)} if not isinstance(value, dict) else dict(value))
        for value in public["evidence"]
    ]
    document_keys = list(dict.fromkeys(
        str(row.get("document_key") or "fixture") for row in evidence_rows
    ))
    documents: dict[str, dict[str, Any]] = {}
    scopes: dict[str, dict[str, Any]] = {}
    for document_key in document_keys:
        suffix = f"{candidate_id.lower()}-{document_key}"
        document_text = "\n".join(
            str(row.get("text") or "")
            for row in evidence_rows
            if str(row.get("document_key") or "fixture") == document_key
        )
        document_id = f"review-document-{suffix}"
        parse_run_id = f"review-parse-{suffix}"
        projection_id = f"review-projection-{suffix}"
        scopes[document_key] = {
            "doc_id": document_id,
            "active_parse_run_id": parse_run_id,
            "active_projection_id": projection_id,
            "retrieval_tier": "canonical",
        }
        title = next(
            (
                str(row.get("document_title"))
                for row in evidence_rows
                if str(row.get("document_key") or "fixture") == document_key
                and row.get("document_title")
            ),
            f"{document_key}.txt",
        )
        documents[document_key] = {
            "context_type": "document_source_qa",
            "source_document_id": document_id,
            "document_title": title,
            "parse_run_id": parse_run_id,
            "retrieval_projection_id": projection_id,
            "source_file_id": f"review-file-{suffix}",
            "source_file_sha256": hashlib.sha256(document_text.encode("utf-8")).hexdigest(),
            "document_ir_hash": _hash_text(document_text),
        }
    context = (
        next(iter(documents.values()))
        if len(documents) == 1
        else {
            "context_type": "controlled_document_scope_qa",
            "scope_kind": "explicit_comparison",
            "documents": list(documents.values()),
            "document_count": len(documents),
            "collection_ids": [],
            "controlled_retrieval_policy": {
                "schema_version": "controlled-document-retrieval-policy/v1",
                "strategy": "lexical_only",
                "semantic_external_authorized": False,
            },
        }
    )
    units: list[dict[str, Any]] = []
    refs: list[str] = []
    for index, row in enumerate(evidence_rows, start=1):
        text = str(row.get("text") or "")
        document_key = str(row.get("document_key") or "fixture")
        document = documents[document_key]
        scope = scopes[document_key]
        document_id = str(document["source_document_id"])
        parse_run_id = str(document["parse_run_id"])
        projection_id = str(document["retrieval_projection_id"])
        ref = f"review-unit-{candidate_id.lower()}-{index}"
        chunk_id = f"review-chunk-{candidate_id.lower()}-{index}"
        source_unit_id = f"review-source-unit-{candidate_id.lower()}-{index}"
        paragraph_id = f"paragraph:{candidate_id.lower()}:{index}"
        text_hash = _hash_text(text)
        source_identity = {
            "exact_evidence_scope": scope,
            "doc_id": document_id,
            "source_unit_id": source_unit_id,
            "page_no": 1,
            "paragraph_id": paragraph_id,
            "evidence_text_hash": text_hash,
        }
        units.append({
            "candidate_id": ref,
            "chunk_id": chunk_id,
            "child_id": chunk_id,
            "source_unit_id": source_unit_id,
            "paragraph_id": paragraph_id,
            "page_no": 1,
            "text": text,
            "evidence_tier": "source_document",
            "retrieval_tier": "canonical",
            "source_type": "paragraph",
            "doc_id": document_id,
            "parse_run_id": parse_run_id,
            "projection_id": projection_id,
            "exact_evidence_scope": scope,
            "evidence_text_hash": text_hash,
            "semantic_parent_id": None,
            "child_order_in_parent": index - 1,
            "child_identity": {
                "child_id": chunk_id,
                "semantic_parent_id": None,
                "child_order_in_parent": index - 1,
            },
            "source_identity": source_identity,
        })
        refs.append(ref)
    segment_specs = list(public.get("segments") or [])
    segments = (
        [
            {
                "text": str(segment["text"]),
                "evidence_refs": [refs[int(index)] for index in segment["evidence_indexes"]],
            }
            for segment in segment_specs
        ]
        if segment_specs
        else [{"text": str(public["candidate"]), "evidence_refs": refs}]
    )
    candidate = build_explanation_candidate(
        question=str(public["question"]),
        segments=segments,
        read_units=units,
    )
    return build_isolated_review_context(
        context=context,
        question=str(public["question"]),
        candidate=candidate,
        read_units=units,
        revision_index=0,
        include_read_workset=True,
    )


def _model_payload(context: dict[str, Any]) -> dict[str, Any]:
    from app.services.document_source_limited_explanation_service import (
        project_isolated_review_model_request,
    )

    return project_isolated_review_model_request(context)


def _review_response_observation(events: list[dict[str, Any]]) -> dict[str, Any]:
    text = "".join(
        str(row.get("data") or "") for row in events if row.get("type") == "text"
    )
    calls = [row.get("data") for row in events if row.get("type") == "tool_call_done"]
    terminal = next(
        (row.get("data") for row in events if row.get("type") == "terminal_receipt"),
        {},
    )
    terminal = terminal if isinstance(terminal, dict) else {}
    errors: list[str] = []
    if terminal.get("stop_reason") == "length":
        errors.append("reviewer_output_truncated")
    if text.strip():
        errors.append("reviewer_emitted_public_text")
    if len(calls) != 1 or not isinstance(calls[0] if calls else None, dict):
        errors.append("reviewer_tool_call_count_invalid")
    args = dict((calls[0] if calls and isinstance(calls[0], dict) else {}).get("args") or {})
    action = str(args.get("action") or "")
    if action not in {"review", "stop"}:
        errors.append("reviewer_action_invalid")
    return {
        "text": text,
        "calls": calls,
        "terminal": terminal,
        "args": args,
        "action": action,
        "protocol_errors": errors,
        "output_truncated": terminal.get("stop_reason") == "length",
    }


async def _call_one(
    public: dict[str, Any], evidence_dir: Path,
) -> dict[str, Any]:
    from app.llm.chat_stream import stream_chat_completion_to_target
    from app.llm.registry_runtime import resolve_exact_chat_completion_target
    from app.services.document_source_limited_explanation_service import (
        review_allows_publication,
        validate_isolated_review_response,
    )

    candidate_id = str(public["candidate_id"])
    review_context = _review_context(public)
    model_request = _model_payload(review_context)
    logical_call_id = f"rc1-review-{candidate_id.lower()}-{uuid.uuid4().hex[:12]}"
    target = resolve_exact_chat_completion_target(
        task_name=base.EXPECTED["task_name"],
        source_context={
            "source_kind": "agent_runtime_run",
            "source_id": f"rc1-review-{candidate_id.lower()}",
            "run_id": f"rc1-review-{candidate_id.lower()}",
            "stage": "isolated_semantic_review",
        },
    )
    identity = {
        "task_name": target.task_name,
        "provider_id": str(target.resolved.provider_id),
        "model_id": str(target.resolved.model_id),
        "model_name": str(target.model_name),
        "api_base": str(target.api_base).rstrip("/"),
        "config_version": int(target.resolved.config_version),
    }
    if identity != base.EXPECTED:
        raise RuntimeError(f"reviewer_route_identity_changed:{identity}")
    capture = {
        "schema_version": "evidence-qa-rc1-reviewer-request/v1",
        "capture_point": "application exact-route dispatch and decoded stream; not provider raw bytes",
        "candidate_id": candidate_id,
        "logical_call_id": logical_call_id,
        "route": identity,
        "request": {
            **model_request,
        },
        "events": [],
    }
    _write(evidence_dir / "requests" / f"{candidate_id}.json", capture)
    async for event in stream_chat_completion_to_target(
        target,
        messages=model_request["messages"],
        tools=model_request["tools"],
        temperature=model_request["temperature"],
        max_tokens=model_request["max_tokens"],
        parallel_tool_calls=model_request["parallel_tool_calls"],
        logical_call_id=logical_call_id,
        emit_terminal_receipt=True,
    ):
        capture["events"].append({"type": event.type, "data": event.data})
        _write(evidence_dir / "requests" / f"{candidate_id}.json", capture)
    observation = _review_response_observation(capture["events"])
    text = observation["text"]
    terminal = observation["terminal"]
    protocol_errors = list(observation["protocol_errors"])
    args = observation["args"]
    action = observation["action"]
    host_review: dict[str, Any] | None = None
    host_error: str | None = None
    gate = "reject"
    if action == "review":
        try:
            host_review = validate_isolated_review_response(
                review_context,
                {key: value for key, value in args.items() if key != "action"},
            )
            gate = "accept" if review_allows_publication(host_review) else "reject"
        except Exception as exc:
            host_error = str(exc)
            protocol_errors.append("host_review_validation_failed")
    elif action != "stop":
        host_error = "review_action_missing"
    usage = terminal.get("usage") if isinstance(terminal, dict) else None
    return {
        "candidate_id": candidate_id,
        "review_context_hash": review_context["review_context_hash"],
        "candidate_hash": review_context["candidate_hash"],
        "evidence_hash": review_context["evidence_hash"],
        "action": action,
        "gate": gate,
        "protocol_valid": not protocol_errors,
        "protocol_errors": protocol_errors,
        "output_truncated": bool(observation["output_truncated"]),
        "host_review": host_review,
        "host_error": host_error,
        "usage": usage,
        "logical_call_id": logical_call_id,
        "response_text": text,
    }


def _score(results: list[dict[str, Any]], hidden: dict[str, Any]) -> dict[str, Any]:
    expected = hidden["expectations"]
    rows = []
    for result in results:
        reference = expected[result["candidate_id"]]
        correct = bool(
            result["protocol_valid"] and result["gate"] == reference["expected_gate"]
        )
        rows.append({
            **result,
            "expected_gate": reference["expected_gate"],
            "phenomenon": reference["phenomenon"],
            "correct": correct,
        })
    return {
        "schema_version": "evidence-qa-rc1-reviewer-score/v1",
        "method": "hidden predeclared gate comparison; no LLM judge",
        "candidate_count": len(rows),
        "protocol_valid_count": sum(row["protocol_valid"] for row in rows),
        "output_truncated_count": sum(bool(row.get("output_truncated")) for row in rows),
        "correct_count": sum(row["correct"] for row in rows),
        "accept_expected_count": sum(row["expected_gate"] == "accept" for row in rows),
        "accept_correct_count": sum(
            row["correct"] and row["expected_gate"] == "accept" for row in rows
        ),
        "reject_expected_count": sum(row["expected_gate"] == "reject" for row in rows),
        "reject_correct_count": sum(
            row["correct"] and row["expected_gate"] == "reject" for row in rows
        ),
        "false_accepts": [
            row["candidate_id"] for row in rows
            if row["expected_gate"] == "reject" and row["gate"] == "accept"
        ],
        "false_rejects": [
            row["candidate_id"] for row in rows
            if row["expected_gate"] == "accept" and row["gate"] != "accept"
        ],
        "results": rows,
    }


def main() -> int:
    hashes = _assert_frozen_inputs()
    authorization_id = str(os.environ.get("YXDP2_E_REAL_AUTHORIZATION_ID") or "").strip()
    if not authorization_id:
        raise RuntimeError("explicit_e_real_authorization_required")
    public = _json(PACK / "reviewer-public-candidates.json")
    candidates = list(public.get("candidates") or [])
    if not candidates or len(candidates) > MAX_REVIEWER_REQUESTS:
        raise RuntimeError("frozen_reviewer_candidate_count_invalid")
    source_bundle = base._read_registry_bundle(base._safe_source_dsn())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ").lower()
    evidence_dir = REPO / "tasks/evidence" / f"evidence-qa-rc1-e-real-reviewer-{stamp}-{uuid.uuid4().hex[:8]}"
    evidence_dir.mkdir(parents=True)
    _write(evidence_dir / "authorization-record.json", {
        "authorized_at": datetime.now(timezone.utc).isoformat(),
        "authorization_id": authorization_id,
        "scope": f"{len(candidates)} isolated reviewer requests over the frozen public candidate set",
        "route": base._sanitized_route(source_bundle),
        "input_sha256": hashes,
        "hidden_key_loaded_after_external_calls": True,
        "external_request_limit": 24,
        "max_output_tokens_per_request": int(
            _model_payload(_review_context(candidates[0]))["max_tokens"]
        ),
        "fee_limit": None,
        "fee_note": "user authorized this frozen batch without a fee ceiling; trusted actual billing unavailable",
    })
    work = Path(tempfile.mkdtemp(prefix="yxdp2-rc1-reviewer."))
    process: subprocess.Popen[Any] | None = None
    handle: Any = None
    results: list[dict[str, Any]] = []
    try:
        pg_data = work / "postgres"
        subprocess.run([
            "/opt/homebrew/bin/initdb", "-D", str(pg_data), "--auth=trust",
            "--username=postgres", "--no-locale", "--encoding=UTF8",
        ], check=True, stdout=subprocess.DEVNULL)
        handle = (evidence_dir / "postgres.log").open("w", encoding="utf-8")
        process = subprocess.Popen([
            "/opt/homebrew/bin/postgres", "-D", str(pg_data), "-h", "127.0.0.1",
            "-p", str(POSTGRES_PORT),
        ], stdout=handle, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ready = subprocess.run([
                "/opt/homebrew/bin/pg_isready", "-h", "127.0.0.1", "-p",
                str(POSTGRES_PORT), "-U", "postgres",
            ], stdout=subprocess.DEVNULL).returncode == 0
            if ready:
                break
            time.sleep(.25)
        else:
            raise RuntimeError("isolated_postgres_not_ready")
        subprocess.run([
            "/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p",
            str(POSTGRES_PORT), "-U", "postgres", "yxdp2_rc1_reviewer",
        ], check=True)
        env = os.environ.copy()
        env.update({
            "PYTHONPATH": str(REPO / "backend"),
            "PG_DSN": f"postgresql://postgres@127.0.0.1:{POSTGRES_PORT}/yxdp2_rc1_reviewer",
            "LLM_ENABLED": "true", "LLM_MOCK_MODE": "false",
            "MODEL_REGISTRY_ENABLED": "true",
            "SETTINGS_ENCRYPTION_KEY": base._secure_encryption_key(),
            "LLM_MODEL_NAME": base.EXPECTED["model_name"],
            "CHAT_AVAILABLE_MODELS": base.EXPECTED["model_name"],
            "LLM_REASONING_SPLIT": "true",
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": "rc1-reviewer-isolated-grant-key-20260906",
        })
        os.environ.update(env)
        if str(REPO / "backend") not in sys.path:
            sys.path.insert(0, str(REPO / "backend"))
        base._init_isolated_database(env)
        base._install_registry_bundle(env["PG_DSN"], source_bundle)
        from app.core.config import get_settings
        get_settings.cache_clear()
        for index, candidate in enumerate(candidates, start=1):
            result = asyncio.run(_call_one(candidate, evidence_dir))
            results.append(result)
            _write(evidence_dir / "progress.json", {
                "completed_requests": index,
                "planned_requests": len(candidates),
                "last_candidate_id": result["candidate_id"],
            })
        hidden = _json(PACK / "reviewer-hidden-key.json")
        score = _score(results, hidden)
        _write(evidence_dir / "score.json", score)
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(env["PG_DSN"], row_factory=dict_row) as conn:
            audits = [dict(row) for row in conn.execute(
                "SELECT logical_call_id,task_name,provider_id,model_id,model_name,config_version,"
                "status_code,prompt_tokens,completion_tokens,elapsed_ms,error_kind,error_text "
                "FROM llm_call_audit ORDER BY created_at"
            ).fetchall()]
        _write(evidence_dir / "llm-call-audit.json", audits)
        _write(evidence_dir / "run-metadata.json", {
            "classification": "E-real-review isolated semantic reviewer capability",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "route": base._sanitized_route(source_bundle),
            "external_request_count": len(results),
            "audit_row_count": len(audits),
            "capture_point": "application exact-route dispatch and decoded stream; provider raw bytes unavailable",
            "task_chain_scope": "reviewer-only fixed candidates; not natural answer generation or message publication",
            "usage": {
                "prompt_tokens": sum(int((row.get("usage") or {}).get("prompt_tokens") or 0) for row in results),
                "completion_tokens": sum(int((row.get("usage") or {}).get("completion_tokens") or 0) for row in results),
                "total_tokens": sum(int((row.get("usage") or {}).get("total_tokens") or 0) for row in results),
            },
            "score_summary": {key: value for key, value in score.items() if key != "results"},
        })
        print(evidence_dir)
        return 0
    except Exception as exc:
        _write(evidence_dir / "failure.json", {
            "type": type(exc).__name__, "message": str(exc),
            "completed_requests": len(results),
        })
        print(evidence_dir, file=sys.stderr)
        raise
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        if handle is not None:
            handle.close()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
