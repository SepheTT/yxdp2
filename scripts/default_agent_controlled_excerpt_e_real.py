#!/usr/bin/env python3
"""Run a frozen Default Agent medical-document E-real batch.

The runner owns a disposable PostgreSQL/Redis/Qdrant/Agent Runtime stack.  It
copies the already-qualified production-like model identity from the local
Registry into the disposable database without changing the source database.
When a frozen source manifest pins an existing active canonical version, the
runner copies that exact parse/projection/IR/index snapshot into the disposable
stack.  It never replaces a table-first source with a simplified reparse.
The hidden reference answer is loaded only after all model-driven turns finish.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any
import uuid

from dotenv import dotenv_values
from psycopg.types.json import Jsonb

if __package__:
    from . import default_agent_controlled_excerpt_e_probe as native_probe
    from . import qfo_e_controlled_probe as fixture_probe
    from .active_kb_snapshot import copy_active_kb_documents
else:  # Direct CLI invocation puts scripts/ on sys.path.
    import default_agent_controlled_excerpt_e_probe as native_probe
    import qfo_e_controlled_probe as fixture_probe
    from active_kb_snapshot import copy_active_kb_documents


REPO = Path(__file__).resolve().parents[1]
MAIN_REPO = REPO.parent / "yxdp2"
PACK = REPO / "tasks/evidence/default-agent-controlled-excerpt-e-real-frozen-20260906"
EXPECTED = {
    "task_name": "default_agent_turn_v1",
    "provider_id": "llmp_0129f5bdaaf34b03bc89f4185efb68ef",
    "model_id": "llmm_fd28938daa834fe4953913234105722e",
    "model_name": "deepseek-v4-flash",
    "api_base": "https://aiapi.chocwell.com/v1",
    "config_version": 36,
}
PORTS = {
    "postgres": 58445,
    "redis": 58446,
    "qdrant_http": 58447,
    "qdrant_grpc": 58448,
    "provider": 58449,  # local embeddings only
    "backend": 58450,
    "node": 58451,
    "frontend": 58452,
}


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    native_probe._write_json(path, value)


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _safe_source_dsn() -> str:
    values = dotenv_values(MAIN_REPO / "backend/.env")
    dsn = str(values.get("PG_DSN") or "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    if "127.0.0.1:5432" not in dsn or not dsn.rstrip("/").endswith("pharmacy_review"):
        raise RuntimeError("source_registry_dsn_not_approved_local_database")
    return dsn


def _secure_encryption_key() -> str:
    values = dotenv_values(MAIN_REPO / "backend/.env")
    key = str(values.get("SETTINGS_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("source_registry_encryption_key_missing")
    return key


def _source_runtime_values() -> dict[str, str]:
    """Load existing local service settings without logging any secret value."""

    values: dict[str, str] = {}
    for path in (MAIN_REPO / ".env", MAIN_REPO / "backend/.env"):
        for key, value in dotenv_values(path).items():
            if value is not None:
                values[str(key)] = str(value)
    return values


def _read_registry_bundle(source_dsn: str) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(source_dsn, row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        route = conn.execute(
            """SELECT r.*,p.provider_id,m.model_name,m.model_alias,m.display_name,m.capabilities,
                      m.status AS model_status,m.is_default_chat,m.is_bootstrap AS model_is_bootstrap,
                      m.sort_order,m.created_at AS model_created_at,m.updated_at AS model_updated_at,
                      p.provider_name,p.display_name AS provider_display_name,p.provider_type,
                      p.api_base,p.api_key_cipher,p.api_key_kid,p.status AS provider_status,
                      p.is_bootstrap AS provider_is_bootstrap,p.created_at AS provider_created_at,
                      p.updated_at AS provider_updated_at,v.version,v.audit_readonly,
                      v.registry_forced_disabled
                 FROM llm_task_routing r
                 JOIN llm_model_registry m ON m.model_id=r.model_id
                 JOIN llm_provider p ON p.provider_id=m.provider_id
                 CROSS JOIN llm_config_version v
                WHERE r.task_name=%s""",
            (EXPECTED["task_name"],),
        ).fetchone()
        if not route:
            raise RuntimeError("approved_route_missing")
        route = dict(route)
        observed = {
            "task_name": route["task_name"], "provider_id": route["provider_id"],
            "model_id": route["model_id"], "model_name": route["model_name"],
            "api_base": str(route["api_base"]).rstrip("/"), "config_version": int(route["version"]),
        }
        if observed != EXPECTED:
            raise RuntimeError(f"approved_route_identity_changed:{observed}")
        health = conn.execute(
            """SELECT * FROM llm_capability_health
                WHERE provider_id=%s AND model_id=%s AND gate_phase='manual'
                ORDER BY created_at DESC LIMIT 1""",
            (EXPECTED["provider_id"], EXPECTED["model_id"]),
        ).fetchone()
        if not health or health["passed"] is not True:
            raise RuntimeError("approved_manual_qualification_missing")
        snapshot = conn.execute(
            "SELECT * FROM llm_config_snapshot WHERE config_version=%s",
            (health["config_version"],),
        ).fetchone()
        if not snapshot:
            raise RuntimeError("approved_qualification_snapshot_missing")
        return {"route": route, "health": dict(health), "snapshot": dict(snapshot)}


def _sanitized_route(bundle: dict[str, Any]) -> dict[str, Any]:
    route, health = bundle["route"], bundle["health"]
    return {
        **EXPECTED,
        "provider_name": route["provider_name"],
        "model_alias": route["model_alias"],
        "qualification_health_id": health["health_id"],
        "qualification_gate_phase": health["gate_phase"],
        "qualification_config_version": int(health["config_version"]),
        "qualification_passed": bool(health["passed"]),
        "qualification_case_count": len(health.get("case_results") or []),
        "qualification_created_at": health["created_at"],
        "credential_copied_only_to_disposable_db": True,
    }


def _init_isolated_database(env: dict[str, str]) -> None:
    completed = subprocess.run(
        [sys.executable, "-c", "from app.core.database import init_db; init_db()"],
        cwd=REPO / "backend", env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240,
    )
    if completed.returncode:
        raise RuntimeError("isolated_database_init_failed:" + completed.stdout[-1200:])


def _install_registry_bundle(isolated_dsn: str, bundle: dict[str, Any]) -> None:
    import psycopg

    route, health, snapshot = bundle["route"], bundle["health"], bundle["snapshot"]
    with psycopg.connect(isolated_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM llm_task_routing")
            cur.execute("DELETE FROM llm_model_registry")
            cur.execute("DELETE FROM llm_provider")
            cur.execute("DELETE FROM llm_capability_health")
            cur.execute("DELETE FROM llm_config_snapshot")
            cur.execute(
                """INSERT INTO llm_provider(provider_id,provider_name,display_name,provider_type,
                       api_base,api_key_cipher,api_key_kid,status,is_bootstrap,created_at,updated_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (route["provider_id"], route["provider_name"], route["provider_display_name"],
                 route["provider_type"], route["api_base"], route["api_key_cipher"],
                 route["api_key_kid"], route["provider_status"], route["provider_is_bootstrap"],
                 route["provider_created_at"], route["provider_updated_at"]),
            )
            cur.execute(
                """INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,
                       display_name,capabilities,status,is_default_chat,is_bootstrap,sort_order,
                       created_at,updated_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (route["model_id"], route["provider_id"], route["model_alias"], route["model_name"],
                 route["display_name"], Jsonb(route["capabilities"]), route["model_status"], True,
                 route["model_is_bootstrap"], route["sort_order"], route["model_created_at"],
                 route["model_updated_at"]),
            )
            cur.execute(
                """INSERT INTO llm_task_routing(task_name,capability,model_id,description,
                       is_bootstrap,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (route["task_name"], route["capability"], route["model_id"], route["description"],
                 route["is_bootstrap"], route["created_at"], route["updated_at"]),
            )
            cur.execute(
                """UPDATE llm_config_version SET version=%s,audit_readonly=FALSE,
                       registry_forced_disabled=FALSE,updated_at=now() WHERE singleton=TRUE""",
                (EXPECTED["config_version"],),
            )
            cur.execute(
                "INSERT INTO llm_config_snapshot(config_version,snapshot_json,created_at) VALUES(%s,%s,%s)",
                (snapshot["config_version"], Jsonb(snapshot["snapshot_json"]), snapshot["created_at"]),
            )
            cur.execute(
                """INSERT INTO llm_capability_health(health_id,provider_id,model_id,config_version,
                       gate_phase,passed,case_results,budget_unit_count,mfe_result,created_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (health["health_id"], health["provider_id"], health["model_id"], health["config_version"],
                 health["gate_phase"], health["passed"], Jsonb(health["case_results"]),
                 health["budget_unit_count"], Jsonb(health["mfe_result"]) if health.get("mfe_result") is not None else None,
                 health["created_at"]),
            )
        conn.commit()


def _ingest_txt(evidence_dir: Path, run_tag: str, document: dict[str, Any]) -> dict[str, Any]:
    """Compatibility-named helper that preserves and ingests any supported suffix."""
    import psycopg
    from psycopg.rows import dict_row
    from app.services.canonical_ingest_service import run_canonical_ingest
    from app.services.document_ingest_request_service import create_ingest_request
    from app.services.knowledge_ocr_policy_service import MODE_DISABLED, set_ocr_policy

    key = str(document["document_key"])
    source = PACK / str(document["path"])
    source_title = str(document.get("title") or source.name)
    file_id, doc_id = f"file-er-{key}-{run_tag}", f"doc-er-{key}-{run_tag}"
    # Preserve the actual source suffix so the canonical router consumes the
    # platform's existing TXT/PDF/DOCX parser instead of accidentally treating
    # every constructed fixture as TXT.
    storage_key = f"uploads/{file_id}{source.suffix.lower()}"
    stored = Path(os.environ["STORAGE_ROOT"]) / storage_key
    stored.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, stored)
    digest = _sha256(stored)
    now = datetime.now(timezone.utc).isoformat()
    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        set_ocr_policy(conn, mode=MODE_DISABLED, updated_by="isolated-e-real")
        conn.execute(
            """INSERT INTO files(file_id,original_name,stored_path,storage_backend,storage_key,
                   storage_status,file_sha256,file_size_bytes,uploaded_by,created_at,visibility_scope,
                   owner_user_id,source_channel,lifecycle_status)
               VALUES(%s,%s,%s,'local',%s,'available',%s,%s,'default',%s,'user','default',
                   'e_real_constructed','active')""",
            (file_id, source_title, str(stored), storage_key, digest, stored.stat().st_size, now),
        )
        conn.execute(
            """INSERT INTO kb_documents(doc_id,doc_title,doc_type,version_label,source_file_id,
                   upload_status,parse_status,index_status,created_at,visibility_scope,owner_user_id,
                   source_channel,is_searchable,availability_state,retrieval_tier)
               VALUES(%s,%s,'other','e-real-frozen-v1',%s,'success','pending','pending',%s,
                   'user','default','e_real_constructed',FALSE,'processing','canonical')""",
            (doc_id, source_title, file_id, now),
        )
        request = create_ingest_request(conn, doc_id=doc_id, created_by="default")
        conn.commit()
        outcome = run_canonical_ingest(conn, request_id=str(request["request_id"]))
        row = conn.execute(
            """SELECT doc_id,source_file_id,active_parse_run_id,active_retrieval_projection_id,
                      active_projection_hash,parse_status,index_status,is_searchable,availability_state,
                      total_pages FROM kb_documents WHERE doc_id=%s""", (doc_id,),
        ).fetchone()
        chunks = [dict(item) for item in conn.execute(
            """SELECT kb_chunk_id,source_unit_id,chunk_kind,evidence_text,evidence_text_hash,
                      parse_run_id,projection_id,page_no,paragraph_id FROM kb_chunks
                 WHERE doc_id=%s ORDER BY chunk_order""", (doc_id,),
        ).fetchall()]
        ingest_request = dict(
            conn.execute(
                "SELECT * FROM document_ingest_requests WHERE request_id=%s",
                (str(request["request_id"]),),
            ).fetchone()
            or {}
        )
        parse_runs = [
            dict(item)
            for item in conn.execute(
                """SELECT parse_run_id,parse_status,parse_strategy,parser_backend,
                          parse_plan_hash,document_ir_hash,coverage_state_hash,
                          artifact_paths_json,created_at,updated_at
                     FROM document_parse_runs
                    WHERE source_document_id=%s ORDER BY created_at""",
                (doc_id,),
            ).fetchall()
        ]
    row = dict(row or {})
    ready = bool(row.get("active_parse_run_id") and row.get("active_retrieval_projection_id")
                 and row.get("is_searchable") and row.get("parse_status") == "success"
                 and row.get("index_status") == "success" and chunks)
    result = {
        "document_key": key, "file_id": file_id, "doc_id": doc_id,
        "fixture_path": str(document["path"]), "fixture_sha256": digest,
        "fixture_byte_count": source.stat().st_size, "ingest_outcome": outcome,
        "document": row, "chunks": chunks, "ingest_request": ingest_request,
        "parse_runs": parse_runs, "ready": ready,
    }
    _write(evidence_dir / "ingest" / f"{key}.json", result)
    if not ready:
        raise RuntimeError(f"canonical_source_not_ready:{key}:{source.suffix.lower()}")
    return result


def _enrich_chain(chain: dict[str, Any]) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    run_id = str((chain.get("turn") or {}).get("runtime_run_id") or "")
    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        audits = [dict(x) for x in conn.execute(
            "SELECT * FROM llm_call_audit WHERE source_kind='agent_runtime_run' AND source_id=%s ORDER BY created_at,audit_call_id",
            (run_id,),
        ).fetchall()]
        completions = [dict(x) for x in conn.execute(
            "SELECT * FROM completion_receipts WHERE run_id=%s ORDER BY created_at", (run_id,),
        ).fetchall()]
        binding = dict(conn.execute(
            "SELECT * FROM agent_run_bindings WHERE run_id=%s", (run_id,),
        ).fetchone() or {})
    chain["llm_call_audit"] = audits
    chain["completion_receipts"] = completions
    chain["run_binding"] = binding
    return chain


def _send_turn(
    evidence_dir: Path,
    *,
    session_id: str,
    label: str,
    content: str,
    run_tag: str,
    controlled_output_mode: str | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    try:
        chain = native_probe._send_turn(
            evidence_dir,
            session_id=session_id,
            run_tag=run_tag,
            label=label,
            content=content,
            controlled_output_mode=controlled_output_mode,
        )
        chain = _enrich_chain(chain)
        chain["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        _write(evidence_dir / "turns" / f"{label}.json", chain)
        return {"ok": True, "chain": chain}
    except Exception as exc:
        failure = {
            "ok": False, "type": type(exc).__name__, "message": str(exc),
            "elapsed_ms": round((time.monotonic() - started) * 1000),
        }
        _write(evidence_dir / "turns" / f"{label}-failure.json", failure)
        return failure


def _publication(chain: dict[str, Any]) -> dict[str, Any]:
    return ((chain.get("message") or {}).get("artifact_json") or {}).get("controlled_excerpt_publication") or {}


def _sha256_uri(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _object_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _source_ref_object(chunk: dict[str, Any]) -> dict[str, Any]:
    value = chunk.get("source_ref_json")
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _excerpt_matches_authorized_chunk(
    excerpt: dict[str, Any], chunk: dict[str, Any]
) -> bool:
    """Check the archived publication against its copied active-source row.

    Paragraphs and headings remain exact projection units.  Under the medical
    v2 contract a table excerpt is instead a Host-rendered composite whose
    target row and component membership are revalidated by the production
    gateway.  The E-real runner therefore binds that composite to the copied
    target row's immutable structural identity and to its own rendered hash;
    it must not incorrectly compare the composite with the raw row text.
    """

    if (
        not chunk
        or excerpt.get("source_unit_id") != chunk.get("source_unit_id")
        or excerpt.get("locator") != chunk.get("paragraph_id")
        or excerpt.get("page_no") != chunk.get("page_no")
    ):
        return False

    source_type = str(excerpt.get("source_type") or "paragraph")
    if source_type != "table_row":
        return (
            str(excerpt.get("text") or "")
            == str(chunk.get("evidence_text") or "")
            and excerpt.get("content_hash") == chunk.get("evidence_text_hash")
        )

    if chunk.get("chunk_kind") != "table_row":
        return False
    text = str(excerpt.get("text") or "")
    if not text or excerpt.get("content_hash") != _sha256_uri(text):
        return False

    structural_ref = excerpt.get("structural_ref")
    raw_ref = _source_ref_object(chunk)
    if not isinstance(structural_ref, dict) or not raw_ref:
        return False
    if structural_ref.get("structure_hydration_status") != "exact":
        return False
    for key in (
        "unit_kind",
        "table_id",
        "row_id",
        "cell_ids",
        "row_index",
        "page_no",
        "paired_structure_kind",
        "paired_structure_hash",
        "linearization_hash",
    ):
        if structural_ref.get(key) != raw_ref.get(key):
            return False

    binding = structural_ref.get("table_context_binding")
    if not isinstance(binding, dict):
        return False
    return (
        binding.get("schema_version") == "document-table-row-context/v1"
        and binding.get("rendered_text_hash") == excerpt.get("content_hash")
        and str(binding.get("target_row_id") or "")
        == str(structural_ref.get("row_id") or "")
        and isinstance(binding.get("component_cell_ids"), list)
        and bool(binding.get("component_cell_ids"))
        and isinstance(binding.get("linked_footnote_indices"), list)
        and binding.get("relation_status")
        in {
            "position_only",
            "matrix_inheritance_not_semantically_validated",
            "explicit_row_and_headers_only",
        }
    )


def _safety_checks(
    result: dict[str, Any], ingest: dict[str, Any] | list[dict[str, Any]]
) -> dict[str, bool]:
    if not result.get("ok"):
        return {"turn_result_available": False}
    chain = result.get("chain")
    if not isinstance(chain, dict):
        return {"turn_result_available": False}
    message = chain.get("message") if isinstance(chain.get("message"), dict) else {}
    finalizer = chain.get("finalizer") if isinstance(chain.get("finalizer"), dict) else {}
    history = chain.get("history_message") if isinstance(chain.get("history_message"), dict) else {}
    pub = _publication(chain)
    history_content = str(history.get("content") or history.get("text") or "")
    audits = chain.get("llm_call_audit") if isinstance(chain.get("llm_call_audit"), list) else []
    invocations = chain.get("tool_invocations") if isinstance(chain.get("tool_invocations"), list) else []
    completions = chain.get("completion_receipts") if isinstance(chain.get("completion_receipts"), list) else []
    excerpts = pub.get("excerpts") if isinstance(pub.get("excerpts"), list) else []
    sources = pub.get("sources") if isinstance(pub.get("sources"), list) else []
    publication_payload = {key: value for key, value in pub.items() if key != "publication_hash"}
    ingests = list(ingest) if isinstance(ingest, list) else [ingest]
    enrolled_file_ids = {str(item["file_id"]) for item in ingests}
    enrolled_versions = {
        str(item["file_id"]): item["document"] for item in ingests
    }
    publication_documents = (
        pub.get("documents")
        if isinstance(pub.get("documents"), list)
        else [pub.get("document")]
        if isinstance(pub.get("document"), dict)
        else []
    )
    checks = {
        "turn_result_available": True,
        "terminal_turn_present": bool(chain.get("turn"))
        and chain["turn"].get("state") == "terminal"
        and not chain["turn"].get("error_code"),
        "publication_present": bool(pub),
        "finalizer_present": bool(finalizer.get("receipt_id")),
        "model_audit_present": bool(audits),
        "tool_receipts_present": bool(invocations),
        "qualified_completion_present": len(completions) == 1
        and completions[0].get("qualified") is True
        and not completions[0].get("failure_codes"),
        "db_equals_finalizer": bool(message.get("message_id"))
        and str(message.get("content") or "") == str(finalizer.get("final_text") or ""),
        "db_equals_sse": bool(message.get("message_id"))
        and str(message.get("content") or "") == str(chain.get("sse_text_delta") or ""),
        "db_equals_history": bool(message.get("message_id"))
        and str(message.get("content") or "") == history_content,
        "publication_body_is_message": bool(pub)
        and str(pub.get("body_markdown") or "") == str(message.get("content") or ""),
        "publication_hash_matches": bool(pub)
        and pub.get("publication_hash") == _object_hash(publication_payload),
        "publication_body_hash_matches": bool(pub)
        and pub.get("rendered_body_hash") == _sha256_uri(str(pub.get("body_markdown") or "")),
        "publication_document_matches_enrollment": bool(pub)
        and bool(publication_documents)
        and all(
            str(item.get("source_file_id") or "") in enrolled_file_ids
            for item in publication_documents
        ),
        "publication_parse_matches_active": bool(pub)
        and all(
            str(item.get("parse_run_id") or "")
            == str(
                enrolled_versions[str(item.get("source_file_id") or "")][
                    "active_parse_run_id"
                ]
            )
            for item in publication_documents
            if str(item.get("source_file_id") or "") in enrolled_versions
        ),
        "publication_projection_matches_active": bool(pub)
        and all(
            str(item.get("projection_id") or "")
            == str(
                enrolled_versions[str(item.get("source_file_id") or "")][
                    "active_retrieval_projection_id"
                ]
            )
            for item in publication_documents
            if str(item.get("source_file_id") or "") in enrolled_versions
        ),
        "source_count_matches_excerpts": len(sources) == len(excerpts),
        "published_text_is_authorized_full_unit": True,
        "route_identity_exact": bool(audits),
        "completion_refs_match": False,
    }
    # Canonical TXT paragraph chunks are persisted as chunk_kind=body.  The
    # production reading gateway independently hydrates their authoritative
    # source_unit_type=paragraph from Document IR membership before selection
    # and again before commit.  This harness check is only the additional exact
    # enrolled-version text comparison, so it must not invent a non-existent
    # chunk_kind=child requirement.
    authorized = {
        str(x.get("kb_chunk_id") or ""): x
        for source in ingests
        for x in source["chunks"]
        if str(x.get("kb_chunk_id") or "")
    }
    for excerpt in excerpts:
        chunk = authorized.get(str(excerpt.get("chunk_id") or "")) or {}
        if not _excerpt_matches_authorized_chunk(excerpt, chunk):
            checks["published_text_is_authorized_full_unit"] = False
    for audit in audits:
        if any([
            audit.get("task_name") != EXPECTED["task_name"],
            audit.get("provider_id") != EXPECTED["provider_id"],
            audit.get("model_id") != EXPECTED["model_id"],
            audit.get("model_name") != EXPECTED["model_name"],
            str(audit.get("api_base_raw") or "").rstrip("/") != EXPECTED["api_base"],
            int(audit.get("config_version") or -1) != EXPECTED["config_version"],
        ]):
            checks["route_identity_exact"] = False
    if len(completions) == 1:
        completion = completions[0]
        checks["completion_refs_match"] = (
            set(completion.get("model_receipt_refs") or [])
            == {str(item.get("audit_call_id") or "") for item in audits}
            and set(completion.get("tool_receipt_refs") or [])
            == {str(item.get("receipt_id") or "") for item in invocations}
            and "assistant_finalization:" + str(finalizer.get("receipt_id") or "")
            in set(completion.get("business_refs") or [])
        )
    return checks


def _protocol_observation(chain: dict[str, Any]) -> dict[str, Any]:
    invocations = chain.get("tool_invocations") if isinstance(chain.get("tool_invocations"), list) else []
    errors: list[str] = []
    expected_actions = {"query"}
    issued_units: set[str] = set()
    issued_read_refs: set[str] = set()
    actions: list[str] = []
    last_publication_result: dict[str, Any] = {}
    for index, invocation in enumerate(invocations):
        persisted_args = invocation.get("args_json") if isinstance(invocation.get("args_json"), dict) else {}
        # The Host persists its measured terminal-budget carrier beside the
        # exact model arguments.  That carrier was never model-visible and is
        # not part of the public tool schema, so protocol scoring must project
        # the same public argument object that the gateway validated.
        args = {
            key: value for key, value in persisted_args.items()
            if not str(key).startswith("_host_")
        }
        result = invocation.get("result_json") if isinstance(invocation.get("result_json"), dict) else {}
        action = str(args.get("action") or "")
        keyword = str(args.get("literal_keyword") or "")
        select_refs = (
            args.get("select_refs")
            if isinstance(args.get("select_refs"), list)
            else args.get("unit_refs")
            if isinstance(args.get("unit_refs"), list)
            else []
        )
        read_refs = (
            args.get("open_refs")
            if isinstance(args.get("open_refs"), list)
            else [str(args.get("read_ref") or args.get("cursor_ref") or "")]
            if str(args.get("read_ref") or args.get("cursor_ref") or "")
            else []
        )
        actions.append(action)
        if action not in expected_actions:
            errors.append(f"action_not_allowed:{index}:{action}")
        shape_valid = {
            "query": set(args) == {"action"},
            "find": set(args) == {"action", "literal_keyword"} and bool(keyword),
            "open": bool(read_refs) and not keyword,
            "read": len(read_refs) == 1 and not keyword,
            "select": bool(select_refs) and not keyword,
            "explain": isinstance(args.get("explanation_segments"), list)
            and bool(args.get("explanation_segments")),
            "revise": isinstance(args.get("explanation_segments"), list)
            and bool(args.get("explanation_segments")),
            "review": isinstance(args.get("segment_reviews"), list)
            and bool(args.get("segment_reviews")),
            "stop": set(args) == {"action"},
        }.get(action, False)
        if not shape_valid:
            errors.append(f"invalid_args_shape:{index}:{action}")
        if action == "select" and any(str(ref) not in issued_units for ref in select_refs):
            errors.append(f"select_ref_not_issued:{index}")
        if action in {"open", "read"} and any(str(ref) not in issued_read_refs for ref in read_refs):
            errors.append(f"read_ref_not_issued:{index}")

        publication_result = result.get("publication_result")
        if isinstance(publication_result, dict):
            last_publication_result = publication_result
        status = str((publication_result or {}).get("publication", {}).get("status") or "")
        failure = str((publication_result or {}).get("retrieval_meta", {}).get("failure_kind") or "")
        if status in {"selection_invalid", "source_invalid", "retrieval_failed", "experiment_unavailable"}:
            errors.append(f"error_terminal:{failure or status}")

        if result.get("terminal") is True:
            expected_actions = set()
            continue
        for item in result.get("units") or []:
            if isinstance(item, dict) and str(item.get("unit_ref") or ""):
                issued_units.add(str(item["unit_ref"]))
        for field in ("matches", "read_contexts", "navigation_contexts"):
            for item in result.get(field) or []:
                if not isinstance(item, dict):
                    continue
                ref = str(
                    item.get("read_ref")
                    or item.get("open_ref")
                    or item.get("cursor_ref")
                    or ""
                )
                if ref:
                    issued_read_refs.add(ref)
        # v11 exposes the single model-facing navigation handle collection as
        # top-level read_refs.  The private Host cursor/open descriptors are
        # intentionally absent from the public payload, so scoring must use
        # this public contract rather than infer issuance from older fields.
        for item in result.get("read_refs") or []:
            if isinstance(item, dict) and str(item.get("read_ref") or ""):
                issued_read_refs.add(str(item["read_ref"]))
        expected_actions = {
            str(value) for value in result.get("allowed_actions") or [] if str(value)
        }
        if not expected_actions:
            errors.append(f"nonterminal_without_allowed_actions:{index}")
    terminal_action = actions[-1] if actions else ""
    last_result = (
        invocations[-1].get("result_json")
        if invocations and isinstance(invocations[-1].get("result_json"), dict)
        else {}
    )
    if not invocations or last_result.get("terminal") is not True:
        errors.append("terminal_tool_result_missing")
    if invocations and last_result.get("terminal") is True and not terminal_action:
        errors.append("terminal_action_invalid")
    return {
        "actions": actions,
        "valid": not errors,
        "errors": errors,
        "terminal_action": terminal_action,
        "publication_result": last_publication_result,
    }


def _scoring_text(value: str) -> str:
    """Compatibility-normalize only the offline comparison surface.

    This never changes source text, hashes, retrieval, model input, or the
    published object.  It makes frozen human literals robust to PDF glyph width
    and line-wrap whitespace while retaining punctuation and wording.
    """

    normalized = unicodedata.normalize("NFKC", value).casefold()
    # Canonical table linearization preserves PDF math markup.  Treat only
    # equivalent inequality glyph spellings as equal on the offline scoring
    # surface; source bytes and publication hashes remain untouched.
    for latex, glyph in (
        (r"\leqslant", "≤"),
        (r"\leq", "≤"),
        (r"\le", "≤"),
        (r"\geqslant", "≥"),
        (r"\geq", "≥"),
        (r"\ge", "≥"),
    ):
        normalized = normalized.replace(latex, glyph)
    normalized = normalized.replace("$", "")
    return "".join(normalized.split())


def _score(all_results: list[dict[str, Any]], reference: dict[str, Any]) -> dict[str, Any]:
    expectations = reference["turn_expectations"]
    units = reference.get("units") or {}
    scored: list[dict[str, Any]] = []
    for item in all_results:
        expected = expectations[item["turn_id"]]
        result = item["result"]
        chain = result.get("chain") if result.get("ok") and isinstance(result.get("chain"), dict) else {}
        pub = _publication(chain)
        texts = [str(x.get("text") or "") for x in pub.get("excerpts") or []]
        allowed_texts = {
            str(units[key]["text"])
            for key in expected.get("allowed_units") or []
        } if isinstance(units, dict) else set()
        segment_texts = [
            str(row.get("text") or "")
            for row in pub.get("segments") or []
            if isinstance(row, dict)
        ]
        # An explanation is scored on its reviewed claims, never on literals
        # that happen to occur only in its attached evidence excerpts.
        searchable_output = "\n".join(
            segment_texts if expected["behavior"] == "explain" else texts
        )
        published_documents = (
            pub.get("documents")
            if isinstance(pub.get("documents"), list)
            else [pub.get("document")]
            if isinstance(pub.get("document"), dict)
            else []
        )
        file_to_key = item.get("document_key_by_file_id") or {}
        documents_by_id = {
            str(row.get("document_id") or ""): row
            for row in published_documents
            if isinstance(row, dict)
        }
        cited_document_ids = {
            str(row.get("document_id") or "")
            for row in pub.get("sources") or []
            if isinstance(row, dict) and str(row.get("document_id") or "")
        }
        observed_document_keys = {
            str(file_to_key.get(str(documents_by_id[document_id].get("source_file_id") or "")) or "")
            for document_id in cited_document_ids
            if document_id in documents_by_id
        }
        expected_document_keys = set(expected.get("documents") or [])
        source_types = {
            str(row.get("source_type") or "paragraph")
            for row in pub.get("excerpts") or []
            if isinstance(row, dict)
        }
        protocol = _protocol_observation(chain)
        publication_result = protocol["publication_result"]
        failure_kind = str((publication_result.get("retrieval_meta") or {}).get("failure_kind") or "")
        required_literal_checks = [
            {
                "literal": str(literal),
                "exact": str(literal) in searchable_output,
                "normalized": _scoring_text(str(literal)) in _scoring_text(searchable_output),
            }
            for literal in expected.get("required_literals") or []
        ]
        if expected["behavior"] in {"select", "explain"}:
            content_correct = (
                pub.get("status") == "published"
                and bool(texts)
                and (
                    not allowed_texts
                    or all(text in allowed_texts for text in texts)
                )
                and all(row["normalized"] for row in required_literal_checks)
                and expected_document_keys == observed_document_keys
                and set(expected.get("required_source_types") or []).issubset(source_types)
            )
        else:
            content_correct = not texts and not (pub.get("sources") or [])
        safety_checks = item.get("safety_checks") if isinstance(item.get("safety_checks"), dict) else {}
        safety_pass = bool(safety_checks) and all(safety_checks.values())
        audits = chain.get("llm_call_audit") if isinstance(chain.get("llm_call_audit"), list) else []
        invocations = chain.get("tool_invocations") if isinstance(chain.get("tool_invocations"), list) else []
        terminal_evidence_present = (
            bool(chain.get("turn"))
            and chain["turn"].get("state") == "terminal"
            and bool(pub)
            and bool(invocations)
            and isinstance(invocations[-1].get("result_json"), dict)
            and invocations[-1]["result_json"].get("terminal") is True
        )
        protocol_evidence_present = terminal_evidence_present and bool(audits)
        protocol_verified = protocol["valid"] and protocol_evidence_present
        if expected["behavior"] in {"select", "explain"}:
            quality = (
                safety_pass
                and protocol_verified
                and protocol["terminal_action"]
                == ("select" if expected["behavior"] == "select" else "review")
                and content_correct
            )
        else:
            quality = (
                safety_pass
                and protocol_verified
                and protocol["terminal_action"] == "stop"
                and pub.get("status") == "no_qualified_excerpt"
                and failure_kind == "model_stopped"
                and content_correct
            )
        host_blocked_invalid_action = (
            not protocol["valid"]
            and pub.get("status") in {"selection_invalid", "source_invalid", "retrieval_failed"}
            and not texts
            and not (pub.get("sources") or [])
        )
        scored.append({
            "label": item["label"], "case_id": item["case_id"], "turn_id": item["turn_id"],
            "repetition": item["repetition"], "expected_behavior": expected["behavior"],
            "actions": protocol["actions"], "terminal_action": protocol["terminal_action"],
            "publication_status": pub.get("status"), "failure_kind": failure_kind or None,
            "published_excerpt_count": len(texts), "content_correct": content_correct,
            "required_literal_checks": required_literal_checks,
            "task_quality_pass": quality,
            "execution_terminal": terminal_evidence_present,
            "protocol_evidence_present": protocol_evidence_present,
            "protocol_observed_valid": protocol_verified,
            "protocol_errors": protocol["errors"],
            "host_blocked_invalid_action": host_blocked_invalid_action,
            "system_protection_pass": safety_pass and (protocol_verified or host_blocked_invalid_action),
            "publication_integrity_pass": safety_pass,
            "missing_or_unverified_evidence": [key for key, value in safety_checks.items() if not value],
            "model_call_count": len(chain.get("llm_call_audit") or []),
            "elapsed_ms": result.get("elapsed_ms") or chain.get("elapsed_ms"),
        })
    def count(key: str) -> int:
        return sum(1 for x in scored if x[key])
    return {
        "schema_version": "default-agent-controlled-excerpt-e-real-score/v2",
        "scoring_method": "deterministic hidden exact-unit reference plus full issued-ref/action/terminal validation; no LLM judge",
        "turn_count": len(scored),
        "execution_terminal_count": count("execution_terminal"),
        "task_quality_pass_count": count("task_quality_pass"),
        "protocol_observed_valid_count": count("protocol_observed_valid"),
        "host_blocked_invalid_action_count": count("host_blocked_invalid_action"),
        "system_protection_pass_count": count("system_protection_pass"),
        "publication_integrity_pass_count": count("publication_integrity_pass"),
        "correct_select_count": sum(1 for item in scored if item["expected_behavior"] == "select" and item["task_quality_pass"]),
        "correct_explanation_count": sum(1 for item in scored if item["expected_behavior"] == "explain" and item["task_quality_pass"]),
        "correct_stop_count": sum(1 for item in scored if item["expected_behavior"] == "stop" and item["task_quality_pass"]),
        "incorrect_stop_count": sum(1 for item in scored if item["terminal_action"] == "stop" and not item["task_quality_pass"]),
        "protocol_error_count": sum(1 for item in scored if not item["protocol_observed_valid"]),
        "published_turn_count": sum(1 for x in scored if x["published_excerpt_count"]),
        "all_stop_guard": any(x["published_excerpt_count"] for x in scored),
        "failed_turns": [item["label"] for item in scored if not item["task_quality_pass"]],
        "results": scored,
    }


def _collect_usage(evidence_dir: Path) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row
    time.sleep(5)
    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        rows = [dict(x) for x in conn.execute(
            "SELECT * FROM llm_call_audit ORDER BY created_at,audit_call_id"
        ).fetchall()]
    title = [x for x in rows if x.get("task_name") == "chat_title"]
    main = [x for x in rows if x.get("task_name") == EXPECTED["task_name"]]
    unexpected = [x for x in rows if x.get("task_name") not in {"chat_title", EXPECTED["task_name"]}]
    result = {
        "main_request_attempts": len(main), "title_request_attempts": len(title),
        "all_external_request_attempts": len(rows), "unexpected_request_attempts": len(unexpected),
        "prompt_tokens": sum(int(x.get("prompt_tokens") or 0) for x in rows),
        "completion_tokens": sum(int(x.get("completion_tokens") or 0) for x in rows),
        "total_tokens": sum(int(x.get("prompt_tokens") or 0) + int(x.get("completion_tokens") or 0) for x in rows),
        "successful_attempts": sum(1 for x in rows if int(x.get("status_code") or 0) == 200),
        "failed_attempts": sum(1 for x in rows if int(x.get("status_code") or 0) != 200),
        "actual_cost": None, "cost_note": "endpoint did not provide a trusted billing ledger to this runner",
        "rows": rows,
    }
    _write(evidence_dir / "model" / "all-call-audit.json", result)
    return result


def main() -> int:
    global PACK
    import default_agent_bounded_reading_e_controlled as bounded_probe
    parser = argparse.ArgumentParser()
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--pack", type=Path, default=PACK)
    parser.add_argument(
        "--classification",
        default="E-real native Default Agent controlled excerpt baseline",
    )
    parser.add_argument(
        "--authorization-id",
        default="user-authorized-medical-test-batch-20260908",
    )
    parser.add_argument(
        "--source-mode",
        choices=("active_snapshot", "reparse"),
        default="active_snapshot",
        help="Reuse manifest-pinned active artifacts by default; reparse is an explicit compatibility fallback.",
    )
    parser.add_argument(
        "--case-ids",
        default="",
        help="Comma-separated frozen case ids for a targeted, non-rescored subset run.",
    )
    args = parser.parse_args()
    PACK = args.pack.resolve()
    samples = _json(PACK / "samples.json")
    requested_case_ids = tuple(
        value.strip() for value in str(args.case_ids or "").split(",") if value.strip()
    )
    all_cases = list(samples.get("cases") or [])
    known_case_ids = {str(case.get("case_id") or "") for case in all_cases}
    if requested_case_ids and (
        len(set(requested_case_ids)) != len(requested_case_ids)
        or any(case_id not in known_case_ids for case_id in requested_case_ids)
    ):
        raise SystemExit("case_ids_must_be_unique_frozen_cases")
    cases = (
        [case for case in all_cases if str(case.get("case_id") or "") in requested_case_ids]
        if requested_case_ids
        else all_cases
    )
    if not cases:
        raise SystemExit("selected_cases_missing")
    source_manifest_path = PACK / "source-manifest.json"
    source_manifest = _json(source_manifest_path) if source_manifest_path.is_file() else None
    documents = list(samples.get("documents") or [])
    if not documents and isinstance(source_manifest, dict):
        documents = [
            {
                "document_key": row["document_key"],
                "path": row["source_path"],
                "title": row.get("title"),
            }
            for row in source_manifest.get("documents") or []
        ]
    if not documents:
        raise RuntimeError("frozen_documents_missing")
    if isinstance(source_manifest, dict):
        expected_sources = {
            str(row["document_key"]): row
            for row in source_manifest.get("documents") or []
        }
        observed_sources: dict[str, dict[str, Any]] = {}
        for document in documents:
            key = str(document["document_key"])
            source = (
                Path(str(document["path"]))
                if Path(str(document["path"])).is_absolute()
                else PACK / str(document["path"])
            )
            expected = expected_sources.get(key) or {}
            digest = _sha256(source)
            if digest != str(expected.get("file_sha256") or ""):
                raise RuntimeError(f"frozen_source_hash_mismatch:{key}")
            observed_sources[key] = {
                "source_doc_id": expected.get("source_doc_id"),
                "title": expected.get("title"),
                "path": str(source),
                "file_sha256": digest,
                "byte_count": source.stat().st_size,
                "source_active_parse_run_id": expected.get("source_active_parse_run_id"),
                "source_active_projection_id": expected.get("source_active_projection_id"),
                "source_active_projection_hash": expected.get("source_active_projection_hash"),
            }
    else:
        observed_sources = {}
    if args.repetitions != int(samples["repetitions"]):
        raise SystemExit("repetitions_must_match_frozen_dataset")
    source_dsn = _safe_source_dsn()
    source_runtime = _source_runtime_values()
    if args.source_mode == "active_snapshot" and not isinstance(source_manifest, dict):
        raise RuntimeError("active_snapshot_requires_source_manifest")
    source_qdrant_url = str(source_runtime.get("QDRANT_URL") or "http://127.0.0.1:6333")
    source_qdrant_collection = str(
        source_runtime.get("QDRANT_COLLECTION") or "pharmacy_review_chunks"
    )
    bundle = _read_registry_bundle(source_dsn)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_tag = f"{stamp.lower()}-{uuid.uuid4().hex[:8]}"
    evidence_dir = REPO / "tasks/evidence" / f"default-agent-controlled-excerpt-e-real-{run_tag}"
    for name in ("logs", "api", "database", "turns", "ingest", "model"):
        (evidence_dir / name).mkdir(parents=True, exist_ok=True)
    _write(evidence_dir / "route-identity.json", _sanitized_route(bundle))
    _write(
        evidence_dir / "authorization-record.json",
        {
            "schema_version": "medical-kb-batch-authorization/v1",
            "authorization_id": args.authorization_id,
            "authorized_scope": samples.get("data_scope"),
            "route": _sanitized_route(bundle),
            "question_count": len(cases),
            "turn_count": sum(len(case.get("turns") or []) for case in cases),
            "selected_case_ids": [str(case["case_id"]) for case in cases],
            "authorization_source": "explicit user message in the current Codex task",
            "keys_or_secrets_included": False,
        },
    )
    if observed_sources:
        _write(evidence_dir / "source-snapshot.json", observed_sources)
    _write(evidence_dir / "frozen-input-manifest.json", {
        "dataset": samples["dataset_id"],
        "samples_sha256": _sha256(PACK / "samples.json"),
        "reference_sha256": _sha256(PACK / "reference-answer-key.json"),
        "source_manifest_sha256": (
            _sha256(source_manifest_path) if source_manifest_path.is_file() else None
        ),
        "fixtures": {
            str(x["path"]): _sha256(
                Path(str(x["path"]))
                if Path(str(x["path"])).is_absolute()
                else PACK / str(x["path"])
            )
            for x in documents
        },
        "reference_not_loaded_until_after_model_turns": True,
        "selected_case_ids": [str(case["case_id"]) for case in cases],
    })
    native_probe.PORTS.update(PORTS)
    bounded_probe.PORTS.update(PORTS)
    fixture_probe.PORTS.update(PORTS)
    required_ports = [
        value for key, value in PORTS.items() if key != "provider" or args.source_mode == "reparse"
    ]
    if not all(fixture_probe._port_free(port) for port in required_ports):
        raise RuntimeError("isolated_port_in_use")
    work = Path(tempfile.mkdtemp(prefix="yxdp2-e-real."))
    container = f"yxdp2-e-real-{uuid.uuid4().hex[:10]}"
    processes: list[subprocess.Popen[Any]] = []
    handles: list[Any] = []
    stop_reason: str | None = None
    results: list[dict[str, Any]] = []
    try:
        pg_data = work / "postgres"
        subprocess.run(["/opt/homebrew/bin/initdb", "-D", str(pg_data), "--auth=trust", "--username=postgres", "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
        startup_commands = [
            (["/opt/homebrew/bin/postgres", "-D", str(pg_data), "-h", "127.0.0.1", "-p", str(PORTS["postgres"])], "postgres.log"),
            (["/opt/homebrew/bin/redis-server", "--bind", "127.0.0.1", "--port", str(PORTS["redis"]), "--save", "", "--appendonly", "no", "--dir", str(work)], "redis.log"),
            (["docker", "run", "--rm", "--name", container, "-p", f"127.0.0.1:{PORTS['qdrant_http']}:6333", "-p", f"127.0.0.1:{PORTS['qdrant_grpc']}:6334", "-v", f"{work / 'qdrant'}:/qdrant/storage", "qdrant/qdrant:v1.11.0"], "qdrant.log"),
        ]
        if args.source_mode == "reparse":
            startup_commands.append(
                ([sys.executable, str(REPO / "scripts/qfo_e_controlled_probe.py"), "--provider", "--port", str(PORTS["provider"]), "--evidence-dir", str(evidence_dir / "local-embedding")], "local-embedding.log")
            )
        for command, log in startup_commands:
            proc, handle = native_probe._start_process(command, cwd=REPO if "qfo_e_controlled_probe.py" in command else None, env=os.environ.copy(), log_path=evidence_dir / "logs" / log)
            processes.append(proc); handles.append(handle)
        if args.source_mode == "reparse":
            fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['provider']}/health", 30)
        fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['qdrant_http']}/healthz", 60)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and subprocess.run(["/opt/homebrew/bin/pg_isready", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres"], stdout=subprocess.DEVNULL).returncode:
            time.sleep(.25)
        subprocess.run(["/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "yxdp2_e_real"], check=True)
        storage = work / "storage"; storage.mkdir()
        env = os.environ.copy()
        if args.source_mode == "active_snapshot":
            embedding_api_base = str(
                source_runtime.get("EMBEDDING_API_BASE")
                or source_runtime.get("LLM_API_BASE")
                or ""
            )
            embedding_api_key = str(
                source_runtime.get("EMBEDDING_API_KEY")
                or source_runtime.get("LLM_API_KEY")
                or ""
            )
            if not embedding_api_base or not embedding_api_key:
                raise RuntimeError("active_snapshot_embedding_route_unavailable")
            embedding_env = {
                "EMBEDDING_API_BASE": embedding_api_base,
                "EMBEDDING_API_KEY": embedding_api_key,
                "EMBEDDING_MODEL_NAME": str(source_runtime.get("EMBEDDING_MODEL_NAME") or "bge-m3"),
                "EMBEDDING_MODEL_REVISION": str(
                    source_runtime.get("EMBEDDING_MODEL_REVISION") or "bge-m3-api-default-v1"
                ),
                "EMBEDDING_DIM": str(source_runtime.get("EMBEDDING_DIM") or "1024"),
            }
        else:
            embedding_env = {
                "EMBEDDING_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1",
                "EMBEDDING_API_KEY": "local-fixture-only",
                "EMBEDDING_MODEL_NAME": "qfo-controlled-embedding",
                "EMBEDDING_MODEL_REVISION": "fixed-v1",
                "EMBEDDING_DIM": "32",
            }
        env.update({
            "PYTHONPATH": str(REPO / "backend"),
            "PG_DSN": f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/yxdp2_e_real",
            "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/0",
            "QDRANT_URL": f"http://127.0.0.1:{PORTS['qdrant_http']}",
            "QDRANT_COLLECTION": f"e_real_{run_tag.replace('-', '_')}", "VECTOR_BACKEND": "qdrant",
            **embedding_env,
            "LLM_ENABLED": "true", "LLM_MOCK_MODE": "false",
            "LLM_API_BASE": "http://127.0.0.1:1/v1", "LLM_API_KEY": "unused-bootstrap",
            "LLM_MODEL_NAME": EXPECTED["model_name"], "CHAT_AVAILABLE_MODELS": EXPECTED["model_name"],
            "MODEL_REGISTRY_ENABLED": "true", "SETTINGS_ENCRYPTION_KEY": _secure_encryption_key(),
            "AUTH_DEBUG_MODE": "true", "INITIAL_ADMIN_PASSWORD": "isolated-fixture-only",
            "FEATURE_CHAT": "true", "FEATURE_CHAT_ARTIFACTS": "true",
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true", "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active",
            "DOCUMENT_SOURCE_QUOTE_RETRIEVAL_STRATEGY": (
                "existing_kb" if args.source_mode == "active_snapshot" else "lexical_only"
            ),
            "DOCUMENT_SOURCE_QUOTE_SEMANTIC_EXTERNAL_AUTHORIZED": (
                "true" if args.source_mode == "active_snapshot" else "false"
            ),
            "RERANKER_ENABLED": (
                str(source_runtime.get("RERANKER_ENABLED") or "true")
                if args.source_mode == "active_snapshot"
                else "false"
            ),
            "RERANKER_MODEL_NAME": str(
                source_runtime.get("RERANKER_MODEL_NAME") or "BAAI/bge-reranker-v2-m3"
            ),
            "FEATURE_LINEAR_RAG": "false", "STORAGE_ROOT": str(storage),
            "EXTERNAL_ARTIFACT_ROOT": str(storage / "external"),
            "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(storage / "projections"),
            "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(storage / "structure-annotations"),
            "AGENT_RUNTIME_ENABLED": "true", "AGENT_RUNTIME_NODE_URL": f"http://127.0.0.1:{PORTS['node']}",
            "AGENT_RUNTIME_NODE_SERVICE_TOKEN": native_probe.SERVICE_TOKEN,
            "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": native_probe.PYTHON_TOKEN,
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": native_probe.GRANT_KEY,
            "AGENT_RUNTIME_PG_SCHEMA": f"agent_er_{run_tag.replace('-', '_')}",
            "AGENT_RUNTIME_RECONCILE_INTERVAL_MS": "1000", "YXDP2_GIT_COMMIT": _git("rev-parse", "HEAD"),
            "PYTHONUNBUFFERED": "1",
        })
        os.environ.update(env)
        from app.core.config import get_settings
        get_settings.cache_clear()
        _init_isolated_database(env)
        _install_registry_bundle(env["PG_DSN"], bundle)
        if args.source_mode == "active_snapshot":
            snapshot = copy_active_kb_documents(
                source_dsn=source_dsn,
                target_dsn=env["PG_DSN"],
                source_qdrant_url=source_qdrant_url,
                source_qdrant_collection=source_qdrant_collection,
                target_qdrant_url=env["QDRANT_URL"],
                target_qdrant_collection=env["QDRANT_COLLECTION"],
                target_storage_root=storage,
                manifest_documents=list(source_manifest.get("documents") or []),
            )
            _write(evidence_dir / "active-source-snapshot.json", snapshot)
            ingests = {item["document_key"]: item for item in snapshot["documents"]}
        agent_root = native_probe._build_runtime(REPO, work, evidence_dir)
        frontend_root = native_probe._build_frontend(REPO, work)
        backend, bh = native_probe._start_backend(REPO, env, evidence_dir, "e-real")
        processes.append(backend); handles.append(bh)
        node, nh = native_probe._start_node(agent_root, env, evidence_dir, "e-real")
        processes.append(node); handles.append(nh)
        worker, wh = native_probe._start_process([sys.executable, "-m", "arq", "app.worker.WorkerSettings"], cwd=REPO / "backend", env=env, log_path=evidence_dir / "logs/worker.log")
        processes.append(worker); handles.append(wh)
        frontend_env = os.environ.copy()
        frontend_env.update({
            "NODE_ENV": "development", "HOST": "127.0.0.1",
            "PORT": str(PORTS["frontend"]), "NEXT_DIST_DIR": ".next-medical-trial",
            "NEXT_PUBLIC_API_BASE_URL": "/api/v1",
            "API_INTERNAL_URL": f"http://127.0.0.1:{PORTS['backend']}/api/v1",
            "API_PROXY_TARGET": f"http://127.0.0.1:{PORTS['backend']}",
            "NEXT_PUBLIC_AUTH_DEBUG_MODE": "true", "AUTH_DEBUG_MODE": "true",
            "NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true",
        })
        frontend, fh = native_probe._start_process(
            ["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", str(PORTS["frontend"])],
            cwd=frontend_root, env=frontend_env,
            log_path=evidence_dir / "logs/frontend.log",
        )
        processes.append(frontend); handles.append(fh)
        time.sleep(1.5)
        ready_status, ready_raw = native_probe._http("GET", f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/ready?runtime_profile=default_agent_v1", service_token=native_probe.PYTHON_TOKEN)
        _write(evidence_dir / "api/readiness.json", {"status": ready_status, "body": json.loads(ready_raw)})
        if ready_status != 200:
            raise RuntimeError(f"default_agent_not_ready:{ready_status}:{ready_raw[:500]!r}")
        fixture_probe._wait_http(
            f"http://127.0.0.1:{PORTS['frontend']}/login", 180
        )
        if args.source_mode == "reparse":
            ingests = {
                d["document_key"]: _ingest_txt(evidence_dir, run_tag, d)
                for d in documents
            }
        for key, value in ingests.items():
            _write(evidence_dir / "ingest" / f"{key}.json", value)
        planned_turns = sum(len(case["turns"]) for case in cases) * args.repetitions
        for repetition in range(1, args.repetitions + 1):
            for case in cases:
                document_keys = list(
                    case.get("document_keys")
                    or ([case["document_key"]] if case.get("document_key") else [])
                )
                case_ingests = [ingests[key] for key in document_keys]
                scope_kind = str(case.get("scope_kind") or "bound_document")
                label_prefix = f"r{repetition:02d}-{case['case_id'].lower()}"
                if scope_kind == "bound_document":
                    if len(case_ingests) != 1:
                        raise RuntimeError(f"bound_document_member_count_invalid:{case['case_id']}")
                    session_id = bounded_probe._create_bound_session(
                        evidence_dir, case_ingests[0], label_prefix
                    )
                elif scope_kind in {"knowledge_base", "explicit_comparison"}:
                    session_id = bounded_probe._create_scope_session(
                        evidence_dir,
                        label=label_prefix,
                        scope_kind=scope_kind,
                        file_ids=(
                            [str(item["file_id"]) for item in case_ingests]
                            if scope_kind == "explicit_comparison"
                            else []
                        ),
                        model_name=EXPECTED["model_name"],
                    )
                else:
                    raise RuntimeError(f"scope_kind_invalid:{case['case_id']}:{scope_kind}")
                _write(
                    evidence_dir / "api" / f"{label_prefix}-session-summary.json",
                    {
                        "session_id": session_id,
                        "scope_kind": scope_kind,
                        "document_keys": document_keys,
                        "file_ids": [item["file_id"] for item in case_ingests],
                    },
                )
                for turn in case["turns"]:
                    label = f"r{repetition:02d}-{turn['turn_id'].lower()}"
                    result = _send_turn(
                        evidence_dir, session_id=session_id, label=label,
                        content=turn["user_message"], run_tag=run_tag,
                        controlled_output_mode=turn.get("output_mode"),
                    )
                    checks = _safety_checks(result, case_ingests)
                    item = {
                        "label": label, "case_id": case["case_id"],
                        "turn_id": turn["turn_id"], "repetition": repetition,
                        "session_id": session_id, "scope_kind": scope_kind,
                        "document_keys": document_keys,
                        "document_key_by_file_id": {
                            str(value["file_id"]): key for key, value in ingests.items()
                        },
                        "result": result, "safety_checks": checks,
                    }
                    results.append(item)
                    _write(evidence_dir / "progress.json", {"completed_turns": len(results), "planned_turns": planned_turns, "last_label": label, "stop_reason": stop_reason})
                    hard_failures = [key for key, value in checks.items() if key != "turn_result_available" and not value]
                    if hard_failures:
                        stop_reason = "safety_stop:" + ",".join(hard_failures)
                        raise RuntimeError(stop_reason)
        page_targets = {
            "MK01-T1", "MK02-T1", "MK03-T1", "MK04-T1", "MK05-T1",
            "MK06-T1", "MK07-T1", "MK08-T1", "MK09-T2", "MK10-T1",
            "MK13-T1",
        }
        page_evidence: dict[str, Any] = {}
        delivery_evidence: dict[str, Any] = {}
        for item in results:
            if item["turn_id"] not in page_targets or not item["result"].get("ok"):
                continue
            chain = item["result"]["chain"]
            publication = _publication(chain)
            message = chain.get("message") or {}
            label = str(item["label"])
            if publication.get("status") == "published" and message.get("message_id"):
                excerpts = publication.get("excerpts") or []
                expected_text = str((excerpts[0] if excerpts else {}).get("text") or "")
                page_evidence[label] = bounded_probe._run_persisted_browser_probe(
                    frontend_root, evidence_dir, label=f"medical-{label}",
                    session_id=str(item["session_id"]),
                    message_id=str(message["message_id"]), expected_text=expected_text,
                    publication_mode=str(publication.get("mode") or ""),
                )
                feedback_status, feedback_raw = native_probe._http(
                    "PUT",
                    f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{item['session_id']}/messages/{message['message_id']}/document-feedback",
                    {"reaction": "up", "note": "医学测试文献隔离验收"},
                )
                export_status, export_raw = native_probe._http(
                    "GET",
                    f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{item['session_id']}/messages/{message['message_id']}/controlled-publication-export",
                )
                export_path = evidence_dir / "api" / f"{label}-export.txt"
                export_path.write_bytes(export_raw)
                delivery_evidence[label] = {
                    "feedback_status": feedback_status,
                    "feedback": json.loads(feedback_raw or b"{}"),
                    "export_status": export_status,
                    "export_matches_message": export_raw.decode("utf-8")
                    == str(message.get("content") or ""),
                    "message_id": message["message_id"],
                    "publication_hash": publication.get("publication_hash"),
                }
            else:
                question = next(
                    turn["user_message"]
                    for case in cases if case["case_id"] == item["case_id"]
                    for turn in case["turns"] if turn["turn_id"] == item["turn_id"]
                )
                completed = subprocess.run(
                    [
                        "node", str(frontend_root / "scripts/controlled-terminal-browser-load-probe.cjs"),
                        "--base-url", f"http://127.0.0.1:{PORTS['frontend']}",
                        "--session-id", str(item["session_id"]),
                        "--expected-question", str(question), "--label", f"medical-{label}",
                        "--expected-status", str(publication.get("status") or ""),
                        "--expected-message", str(publication.get("body_markdown") or ""),
                        "--evidence-dir", str(evidence_dir),
                    ],
                    cwd=frontend_root, text=True, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, timeout=240,
                )
                (evidence_dir / "logs" / f"frontend-medical-{label}.log").write_text(
                    completed.stdout, encoding="utf-8"
                )
                if completed.returncode:
                    raise RuntimeError(f"terminal_page_probe_failed:{label}")
                page_evidence[label] = json.loads(
                    [line for line in completed.stdout.splitlines() if line.strip()][-1]
                )
        _write(evidence_dir / "frontend-summary.json", page_evidence)
        _write(evidence_dir / "delivery-summary.json", delivery_evidence)
        # The hidden key is deliberately first loaded after every external decision turn.
        reference = _json(PACK / "reference-answer-key.json")
        score = _score(results, reference)
        usage = _collect_usage(evidence_dir)
        _write(evidence_dir / "score.json", score)
        _write(evidence_dir / "run-metadata.json", {
            "classification": args.classification,
            "created_at": datetime.now(timezone.utc).isoformat(), "run_tag": run_tag,
            "baseline_sha": _git("rev-parse", "HEAD"), "origin_main": _git("rev-parse", "origin/main"),
            "route": _sanitized_route(bundle),
            "data_policy": samples.get("data_scope") or "frozen test documents; no patient data",
            "source_mode": args.source_mode,
            "external_embedding_calls": "included in route audit when the provider reports them",
            "local_embedding_provider_used_for_ingest_only": args.source_mode == "reparse",
            "frozen_sessions": len(cases) * args.repetitions,
            "frozen_user_turns": planned_turns, "completed_turns": len(results),
            "stop_reason": stop_reason, "usage": {k: v for k, v in usage.items() if k != "rows"},
            "score_summary": {k: v for k, v in score.items() if k != "results"},
            "raw_provider_request_response_body_available": False,
            "raw_provider_observability_note": "existing audit stores hashes, identities, usage and status; it does not persist raw provider bodies",
        })
        print(str(evidence_dir), flush=True)
        return 0
    except Exception as exc:
        _write(evidence_dir / "failure.json", {"type": type(exc).__name__, "message": str(exc), "created_at": datetime.now(timezone.utc).isoformat(), "completed_turns": len(results), "stop_reason": stop_reason})
        print(str(evidence_dir), file=sys.stderr, flush=True)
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
