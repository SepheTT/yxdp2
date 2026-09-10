#!/usr/bin/env python3
"""Reproducible isolated E-controlled probe for document Query/Find/Open.

The default mode starts private PostgreSQL/Redis/Qdrant/provider/backend
processes, seeds constructed canonical Document IR/projection data, exercises
the network API, and writes a self-contained evidence directory.  The provider
mode is an OpenAI-compatible deterministic endpoint; it is never an E-real
model.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid


PORTS = {
    "postgres": 55445,
    "redis": 56389,
    "qdrant_http": 56343,
    "qdrant_grpc": 56344,
    "provider": 58091,
    "backend": 58090,
    "node": 58092,
}
KEYWORD = "LITERAL_ZETA_QFO_0905"
QUESTION = "请先查看 NAVIGATION_PAGE_01，再定位指定的构造目标，并只展示合格完整原文单元。"
OPEN_QUALIFIER = "OPEN_PHASE_ONLY_QUALIFIER: 若关键前提不完整，必须停止且不得发布。"
NO_MATCH_QUESTION = "请定位构造资料中不存在的 NO_MATCH_TARGET_0906；没有可打开结果时停止。"
NO_MATCH_KEYWORD = "NO_MATCH_TARGET_0906"


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _port_free(port: int) -> bool:
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


def _http_json(method: str, url: str, body: Any = None, timeout: float = 15.0) -> tuple[int, bytes]:
    data = _json_bytes(body) if body is not None else None
    request = Request(url, method=method, data=data)
    request.add_header("Content-Type", "application/json")
    request.add_header("X-User-Id", "default")
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def _wait_http(url: str, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=2) as response:
                if response.status < 500:
                    return
        except (URLError, TimeoutError, ConnectionError) as exc:
            last = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"endpoint_not_ready:{url}:{last}")


def _provider(evidence_dir: Path, port: int) -> None:
    request_dir = evidence_dir / "controlled-provider-requests"
    request_dir.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    sequence = {"value": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return

        def _respond(self, value: Any) -> None:
            body = _json_bytes(value)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _respond_streaming_tool_call(self, *, tool_name: str, arguments: dict[str, Any], index: int) -> None:
            call_id = f"native-call-{index}"
            chunks = [
                {
                    "id": f"chatcmpl-native-{index}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": "qfo-controlled-local",
                    "choices": [{
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [{
                                "index": 0,
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": tool_name,
                                    "arguments": json.dumps(arguments, ensure_ascii=False, separators=(",", ":")),
                                },
                            }],
                        },
                        "finish_reason": None,
                    }],
                },
                {
                    "id": f"chatcmpl-native-{index}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": "qfo-controlled-local",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
                },
            ]
            body = b"".join(
                b"data: " + json.dumps(chunk, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n\n"
                for chunk in chunks
            ) + b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.rstrip("/") in {"", "/health", "/v1/models"}:
                self._respond({"status": "ok", "data": [{"id": "qfo-controlled-local"}]})
                return
            self.send_error(404)

        def do_POST(self) -> None:  # noqa: N802
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            payload = json.loads(raw.decode("utf-8"))
            with lock:
                sequence["value"] += 1
                index = sequence["value"]
            _write_json(request_dir / f"request-{index:02d}.json", payload)
            if self.path.endswith("/embeddings"):
                values = payload.get("input")
                values = values if isinstance(values, list) else [values]
                self._respond({
                    "object": "list",
                    "data": [
                        {
                            "object": "embedding",
                            "index": i,
                            "embedding": (
                                [0.0, 1.0] + [0.0] * 30
                                if KEYWORD in str(value or "")
                                else [1.0, 0.0] + [0.0] * 30
                            ),
                        }
                        for i, value in enumerate(values)
                    ],
                    "model": "qfo-controlled-embedding",
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                })
                return
            if not self.path.endswith("/chat/completions"):
                self.send_error(404)
                return
            tool_names = {
                str(((item or {}).get("function") or {}).get("name") or "")
                for item in payload.get("tools") or []
                if isinstance(item, dict)
            }
            if payload.get("stream") is True and "document_source_quote" in tool_names:
                quote_tool = next(
                    (
                        item
                        for item in payload.get("tools") or []
                        if isinstance(item, dict)
                        and str(((item.get("function") or {}).get("name") or ""))
                        == "document_source_quote"
                    ),
                    {},
                )
                quote_properties = (
                    ((quote_tool.get("function") or {}).get("parameters") or {}).get("properties")
                    or {}
                )
                select_ref_field = "select_refs" if "select_refs" in quote_properties else "unit_refs"
                unified_read = "read_ref" in quote_properties
                open_ref_field = "open_refs" if "open_refs" in quote_properties else "unit_refs"
                messages = [
                    message
                    for message in payload.get("messages") or []
                    if isinstance(message, dict)
                ]
                current_user_index = max(
                    (index for index, message in enumerate(messages) if message.get("role") == "user"),
                    default=-1,
                )
                current_user_content = (
                    str(messages[current_user_index].get("content") or "")
                    if current_user_index >= 0
                    else ""
                )
                force_no_match = NO_MATCH_QUESTION in current_user_content
                tool_results = [
                    message
                    for message in messages[current_user_index + 1 :]
                    if message.get("role") == "tool"
                ]
                prior: dict[str, Any] = {}
                if tool_results:
                    try:
                        prior = json.loads(str(tool_results[-1].get("content") or "{}"))
                    except json.JSONDecodeError:
                        prior = {}
                phase = str(prior.get("phase") or "")
                if not phase:
                    arguments = {"action": "query"}
                elif phase == "query":
                    complete = [
                        item
                        for item in prior.get("units") or []
                        if isinstance(item, dict)
                        and OPEN_QUALIFIER in str(item.get("text") or "")
                        and item.get("unit_ref")
                    ]
                    arguments = (
                        {
                            "action": "find",
                            "literal_keyword": NO_MATCH_KEYWORD,
                        }
                        if force_no_match
                        else (
                            {"action": "select", select_ref_field: [str(complete[0]["unit_ref"])]}
                            if complete
                            else {"action": "find", "literal_keyword": KEYWORD}
                        )
                    )
                elif phase == "find":
                    refs = [
                        str(item.get("read_ref") or item.get("open_ref") or "")
                        for item in prior.get("matches") or []
                        if isinstance(item, dict)
                        and (item.get("read_ref") or item.get("open_ref"))
                    ]
                    arguments = (
                        (
                            {"action": "read", "read_ref": refs[0]}
                            if unified_read
                            else {"action": "open", open_ref_field: refs[:1]}
                        )
                        if refs
                        else {"action": "stop"}
                    )
                elif phase in {"open", "read"}:
                    units = [item for item in prior.get("units") or [] if isinstance(item, dict)]
                    target_unit = next(
                        (
                            item
                            for item in units
                            if OPEN_QUALIFIER in str(item.get("text") or "")
                            and item.get("unit_ref")
                        ),
                        None,
                    )
                    if target_unit is not None:
                        arguments = {
                            "action": "select",
                            select_ref_field: [str(target_unit["unit_ref"])],
                        }
                    else:
                        arguments = {"action": "stop"}
                else:
                    arguments = {"action": "stop"}
                self._respond_streaming_tool_call(
                    tool_name="document_source_quote",
                    arguments=arguments,
                    index=index,
                )
                return
            user_content = payload.get("messages", [{}, {}])[-1].get("content", "{}")
            envelope = json.loads(user_content)
            context = envelope.get("context") or {}
            phase = context.get("phase")
            if phase == "query":
                decision = {
                    "schema_version": "document-source-reading-decision/v1",
                    "action": "find",
                    "selected_unit_refs": [],
                    "literal_keyword": KEYWORD,
                    "open_unit_refs": [],
                }
            elif phase == "find":
                refs = [item.get("open_ref") for item in context.get("matches", []) if item.get("open_ref")]
                decision = {
                    "schema_version": "document-source-reading-decision/v1",
                    "action": "open",
                    "selected_unit_refs": [],
                    "literal_keyword": "",
                    "open_unit_refs": refs[:1],
                }
            elif phase == "open":
                units = context.get("units") or []
                if not units or OPEN_QUALIFIER not in str(units[0].get("text") or ""):
                    decision = {
                        "schema_version": "document-source-reading-decision/v1",
                        "action": "stop",
                        "selected_unit_refs": [],
                        "literal_keyword": "",
                        "open_unit_refs": [],
                    }
                else:
                    decision = {
                        "schema_version": "document-source-reading-decision/v1",
                        "action": "select",
                        "selected_unit_refs": [units[0]["unit_ref"]],
                        "literal_keyword": "",
                        "open_unit_refs": [],
                    }
            else:
                raise RuntimeError(f"unexpected_phase:{phase}")
            tool_name = "submit_structured_result"
            tool_choice = payload.get("tool_choice")
            if isinstance(tool_choice, dict):
                tool_name = str((tool_choice.get("function") or {}).get("name") or tool_name)
            self._respond({
                "id": f"chatcmpl-controlled-{index}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": "qfo-controlled-local",
                "choices": [{
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": f"call-{index}",
                            "type": "function",
                            "function": {"name": tool_name, "arguments": json.dumps(decision, ensure_ascii=False)},
                        }],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
            })

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.serve_forever()


def _make_fixture(evidence_dir: Path, run_tag: str) -> tuple[dict[str, Any], dict[str, str]]:
    from app.services.document_distillation_scope import canonical_hash, sha256_uri

    fixture_dir = evidence_dir / "fixture"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = fixture_dir / "constructed-qfo-16-pages.pdf"
    texts = [f"NAVIGATION_PAGE_{page:02d}: 普通构造导航内容，仅用于隔离技术验证。" for page in range(1, 16)]
    target = (
        "A" * 260
        + " " + KEYWORD + " "
        + "B" * 260
        + " 这是 Find 预览附近可见的普通构造内容。 "
        + "C" * 260
        + " " + OPEN_QUALIFIER
    )
    texts.append(target)
    try:
        import fitz

        pdf = fitz.open()
        for page_no, value in enumerate(texts, start=1):
            page = pdf.new_page()
            page.insert_textbox(fitz.Rect(36, 36, 560, 800), f"Page {page_no}\n{value}", fontsize=9)
        pdf.save(pdf_path)
        pdf.close()
    except Exception as exc:  # pragma: no cover - environment evidence
        raise RuntimeError(f"fixture_pdf_generation_failed:{type(exc).__name__}") from exc
    pdf_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    parse_run_id = f"prun-qfo-{run_tag}"
    blocks = []
    for index, value in enumerate(texts, start=1):
        block_id = f"b{index:02d}"
        blocks.append({
            "block_id": block_id,
            "page_no": index,
            "page_order_index": index,
            "order_index": index,
            "block_kind": "paragraph",
            "role_hint": "body",
            "text": value,
            "text_hash": sha256_uri(value),
            "block_hash": canonical_hash([block_id, value]),
        })
    ir = {
        "schema_version": "document_ir/v3",
        "parse_run_id": parse_run_id,
        "source_title": "QFO 构造资料",
        "parser_backend": "qfo-controlled-fixture-v1",
        "blocks": blocks,
        "tables": [],
        "table_rows": [],
        "table_cells": [],
        "figures": [],
    }
    ir["ir_hash"] = canonical_hash({
        "schema_version": ir["schema_version"],
        "blocks": blocks,
        "tables": [],
        "rows": [],
        "cells": [],
    })
    ids = {
        "file_id": f"file-qfo-{run_tag}",
        "doc_id": f"doc-qfo-{run_tag}",
        "parse_run_id": parse_run_id,
        "annotation_id": f"ann-qfo-{run_tag}",
        "projection_id": f"proj-qfo-{run_tag}",
        "write_token": f"write-qfo-{run_tag}",
        "file_sha256": pdf_hash,
        "pdf_path": str(pdf_path),
    }
    _write_json(fixture_dir / "document-ir.json", ir)
    _write_json(fixture_dir / "fixture-manifest.json", {**ids, "target_keyword": KEYWORD, "open_only_qualifier": OPEN_QUALIFIER})
    return ir, ids


def _seed(evidence_dir: Path, run_tag: str) -> dict[str, str]:
    import psycopg
    from psycopg.rows import dict_row
    from app.retrieval.pg_fts import upsert_retrieval_chunks
    from app.retrieval.vector_qdrant import upsert_semantic_chunks
    from app.services.canonical_ingest_service import _retrieval_payloads_v3
    from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
    from app.services.document_structure_annotation_service import build_document_structure_annotation

    ir, ids = _make_fixture(evidence_dir, run_tag)
    storage_key = f"uploads/{ids['file_id']}.pdf"
    stored_path = Path(os.environ["STORAGE_ROOT"]) / storage_key
    stored_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ids["pdf_path"], stored_path)
    ids["stored_path"] = str(stored_path)
    annotation = build_document_structure_annotation(
        ir,
        source_document_id=ids["doc_id"],
        parse_run_id=ids["parse_run_id"],
        annotation_id=ids["annotation_id"],
    )
    projection = build_document_retrieval_projection_v3(
        ir,
        annotation,
        source_document_id=ids["doc_id"],
        parse_run_id=ids["parse_run_id"],
        projection_id=ids["projection_id"],
        embedding_identity={"model": "qfo-controlled-embedding", "revision": "fixed-v1", "dimension": 32},
        file_id=ids["file_id"],
        visibility_scope="user",
        owner_user_id="default",
        doc_title="constructed-qfo-16-pages.pdf",
        doc_version="controlled-v1",
        child_max_tokens=2000,
        token_overlap=0,
        parent_max_tokens=3000,
    )
    _write_json(evidence_dir / "fixture" / "structure-annotation.json", annotation)
    _write_json(evidence_dir / "fixture" / "retrieval-projection.json", projection)
    now = datetime.now(timezone.utc).isoformat()
    dsn = os.environ["PG_DSN"]
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO files(file_id,original_name,stored_path,storage_backend,storage_key,storage_status,file_sha256,
                   file_size_bytes,uploaded_by,created_at,visibility_scope,owner_user_id,source_channel,lifecycle_status)
                   VALUES(%s,%s,%s,'local',%s,'available',%s,%s,'default',%s,'user','default','qfo_controlled','active')""",
                (ids["file_id"], "constructed-qfo-16-pages.pdf", ids["stored_path"], storage_key, ids["file_sha256"], Path(ids["stored_path"]).stat().st_size, now),
            )
            cur.execute(
                """INSERT INTO kb_documents(doc_id,doc_title,doc_type,version_label,source_file_id,upload_status,
                   parse_status,index_status,total_pages,created_at,visibility_scope,owner_user_id,source_channel,
                   is_searchable,availability_state,retrieval_tier)
                   VALUES(%s,'constructed-qfo-16-pages.pdf','reference','controlled-v1',%s,'success','success','success',16,%s,
                   'user','default','qfo_controlled',TRUE,'ready','canonical')""",
                (ids["doc_id"], ids["file_id"], now),
            )
            cur.execute(
                """INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,source_file_sha256,
                   parse_strategy,parser_backend,parse_plan_hash,parse_status,document_ir_hash,raw_artifact_hash,
                   artifact_paths_json,created_by,created_at,updated_at,graph_status)
                   VALUES(%s,%s,%s,%s,'controlled_fixture','qfo-controlled-fixture-v1','sha256:fixture','success',%s,
                   'sha256:fixture',%s,'default',%s,%s,'not_applicable')""",
                (ids["parse_run_id"], ids["doc_id"], ids["file_id"], ids["file_sha256"], ir["ir_hash"], json.dumps({"document_ir": str(evidence_dir / "fixture" / "document-ir.json")}), now, now),
            )
            cur.execute(
                """INSERT INTO document_structure_annotations(annotation_id,source_document_id,parse_run_id,
                   document_ir_hash,schema_version,ruleset_version,annotation_identity_hash,annotation_hash,status,
                   artifact_path,metrics_json,created_at,updated_at,verified_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'verified',%s,%s,%s,%s,%s)""",
                (ids["annotation_id"], ids["doc_id"], ids["parse_run_id"], ir["ir_hash"], annotation["schema_version"], annotation["ruleset_version"], annotation["annotation_identity_hash"], annotation["annotation_hash"], str(evidence_dir / "fixture" / "structure-annotation.json"), json.dumps(annotation.get("metrics") or {}), now, now, now),
            )
            cur.execute(
                """INSERT INTO document_retrieval_projections(projection_id,source_document_id,parse_run_id,
                   structure_annotation_id,schema_version,projection_identity_hash,projection_hash,status,write_token,
                   chunk_count,parent_count,stats_json,artifact_path,created_at,updated_at,verified_at,activated_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,'active',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (ids["projection_id"], ids["doc_id"], ids["parse_run_id"], ids["annotation_id"], projection["schema_version"], projection["projection_identity_hash"], projection["projection_hash"], ids["write_token"], len(projection["chunks"]), len(projection["semantic_parents"]), json.dumps(projection["stats"]), str(evidence_dir / "fixture" / "retrieval-projection.json"), now, now, now, now),
            )
            for block in ir["blocks"]:
                cur.execute(
                    """INSERT INTO document_blocks(document_block_id,parse_run_id,block_id,page_no,order_index,
                       block_kind,role_hint,locator,text_hash,block_hash,source_ref_json)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (f"{ids['parse_run_id']}:{block['block_id']}", ids["parse_run_id"], block["block_id"], block["page_no"], block["order_index"], block["block_kind"], block["role_hint"], f"page:{block['page_no']}:block:{block['block_id']}", block["text_hash"], block["block_hash"], json.dumps({"fixture": True})),
                )
            for chunk in projection["chunks"]:
                cur.execute(
                    """INSERT INTO kb_chunks(kb_chunk_id,doc_id,chunk_order,page_no,paragraph_id,chunk_text,created_at,
                       parse_run_id,chunk_kind,page_order_index,unit_index,source_ref_json,text_hash,projection_hash,
                       projection_status,projection_write_token,projection_id,structure_annotation_id,source_unit_id,
                       semantic_parent_id,child_order_in_parent,window_index,window_count,evidence_text,search_text,
                       evidence_text_hash,search_text_hash,section_path_json,structure_source_kind,lexical_analyzer_version,
                       retrieval_tier)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'verified',%s,%s,%s,%s,%s,%s,%s,%s,
                       %s,%s,%s,%s,%s::jsonb,%s,%s,'canonical')""",
                    (chunk["chunk_id"], ids["doc_id"], chunk["chunk_order"], chunk.get("page_no"), chunk.get("paragraph_id"), chunk["evidence_text"], now, ids["parse_run_id"], chunk.get("chunk_kind"), chunk.get("page_order_index"), chunk.get("unit_index"), json.dumps(chunk.get("source_ref") or {}), chunk["evidence_text_hash"], projection["projection_hash"], ids["write_token"], ids["projection_id"], ids["annotation_id"], chunk["source_unit_id"], chunk.get("semantic_parent_id"), chunk.get("child_order_in_parent"), chunk.get("window_index"), chunk.get("window_count"), chunk["evidence_text"], chunk["search_text"], chunk["evidence_text_hash"], chunk["search_text_hash"], json.dumps(chunk.get("section_path_json") or []), chunk.get("structure_source_kind") or "unresolved", projection["lexical_analyzer_version"]),
                )
            cur.execute(
                """UPDATE kb_documents SET active_parse_run_id=%s,latest_parse_run_id=%s,
                   active_retrieval_projection_id=%s,active_projection_hash=%s WHERE doc_id=%s""",
                (ids["parse_run_id"], ids["parse_run_id"], ids["projection_id"], projection["projection_hash"], ids["doc_id"]),
            )
        conn.commit()
    payloads = _retrieval_payloads_v3(projection, write_token=ids["write_token"])
    for payload in payloads:
        payload["is_searchable"] = True
        payload["lifecycle_status"] = "active"
    if upsert_retrieval_chunks(payloads, raise_on_error=True) != len(payloads):
        raise RuntimeError("pg_projection_upsert_incomplete")
    if upsert_semantic_chunks(payloads, raise_on_error=True) != len(payloads):
        raise RuntimeError("qdrant_projection_upsert_incomplete")
    return ids


def _extract_sse_data(raw: str) -> list[Any]:
    values = []
    for line in raw.splitlines():
        if line.startswith("data: "):
            payload = line[6:]
        elif re.match(r"^\d+:", line):
            payload = line.split(":", 1)[1]
        else:
            continue
        if payload == "[DONE]":
            continue
        try:
            values.append(json.loads(payload))
        except json.JSONDecodeError:
            pass
    return values


def _verify_real_table_structure_is_rejected(
    evidence_dir: Path,
    *,
    ids: dict[str, str],
    session_id: str,
    document_context: dict[str, Any],
) -> dict[str, Any]:
    """Exercise a real isolated table/cell membership through the live gateway."""

    import psycopg
    from psycopg.rows import dict_row

    from app.services.document_retrieval_gateway import AuthorizationContext
    from app.services.document_source_reading_service import (
        DocumentSourceReadingError,
        ReadingBudget,
        find_bound_units,
    )

    table_id = f"tbl-{ids['parse_run_id']}"
    row_id = "row-1"
    cell_id = "cell-1"
    chunk_id = f"kbc-table-{ids['parse_run_id']}"
    source_unit_id = f"dsu-table-{ids['parse_run_id']}"
    locator = f"table:{table_id}:row:{row_id}:cell:{cell_id}"
    text = "TABLE_STRUCTURE_NEGATIVE_QFO：表格限定内容不得伪装成普通段落发布。"
    text_hash = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    projection = json.loads(
        (evidence_dir / "fixture" / "retrieval-projection.json").read_text(
            encoding="utf-8"
        )
    )
    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO document_tables(
                     document_table_id,parse_run_id,table_id,page_no,page_numbers_json,
                     order_index,bbox_json,caption_json,footnote_json,header_rows_json,
                     structure_status,row_count,column_count,matrix_status,slot_map_hash,
                     parser_backend,table_asset_hash,raw_artifact_hash,source_block_ids_json)
                   VALUES(%s,%s,%s,16,'[16]',17,NULL,'[]','[]','[]','structured',1,1,
                     'rectangular',%s,'qfo-controlled-fixture-v1',%s,NULL,'[]')""",
                (
                    f"dt-{ids['parse_run_id']}",
                    ids["parse_run_id"],
                    table_id,
                    text_hash,
                    text_hash,
                ),
            )
            cur.execute(
                """INSERT INTO document_table_cells(
                     document_table_cell_id,parse_run_id,table_id,row_id,cell_id,page_no,
                     row_index,column_index,rowspan,colspan,is_header,header_path_json,
                     text_hash,cell_value_state,bbox_json,locator)
                   VALUES(%s,%s,%s,%s,%s,16,0,0,1,1,false,'[]',%s,'present',NULL,%s)""",
                (
                    f"dtc-{ids['parse_run_id']}",
                    ids["parse_run_id"],
                    table_id,
                    row_id,
                    cell_id,
                    text_hash,
                    locator,
                ),
            )
            cur.execute(
                """INSERT INTO kb_chunks(
                     kb_chunk_id,doc_id,chunk_order,page_no,paragraph_id,chunk_text,created_at,
                     parse_run_id,chunk_kind,page_order_index,unit_index,source_ref_json,text_hash,
                     projection_hash,projection_status,projection_write_token,projection_id,
                     structure_annotation_id,source_unit_id,semantic_parent_id,child_order_in_parent,
                     window_index,window_count,evidence_text,search_text,evidence_text_hash,
                     search_text_hash,section_path_json,structure_source_kind,
                     lexical_analyzer_version,retrieval_tier)
                   VALUES(%s,%s,17,16,%s,%s,%s,%s,'table_row',17,17,'{}',%s,%s,
                     'verified',%s,%s,%s,%s,NULL,0,0,1,%s,%s,%s,%s,'[]','table',%s,'canonical')""",
                (
                    chunk_id,
                    ids["doc_id"],
                    locator,
                    text,
                    now,
                    ids["parse_run_id"],
                    text_hash,
                    projection["projection_hash"],
                    ids["write_token"],
                    ids["projection_id"],
                    ids["annotation_id"],
                    source_unit_id,
                    text,
                    text,
                    text_hash,
                    text_hash,
                    projection["lexical_analyzer_version"],
                ),
            )
        conn.commit()
        error_code = ""
        observed_status = ""
        unsupported_unit_count = 0
        try:
            found = find_bound_units(
                conn,
                context=document_context,
                authorization_context=AuthorizationContext(
                    kind="user_chat",
                    actor_user_id="default",
                    session_id=session_id,
                ),
                keyword="TABLE_STRUCTURE_NEGATIVE_QFO",
                budget=ReadingBudget(),
            )
            observed_status = str(found.get("status") or "")
            unsupported_unit_count = int(found.get("unsupported_unit_count") or 0)
        except DocumentSourceReadingError as exc:
            error_code = exc.code
    result = {
        "classification": "E-controlled constructed canonical table membership",
        "not_parser_validation": True,
        "doc_id": ids["doc_id"],
        "parse_run_id": ids["parse_run_id"],
        "projection_id": ids["projection_id"],
        "table_id": table_id,
        "row_id": row_id,
        "cell_id": cell_id,
        "chunk_id": chunk_id,
        "locator": locator,
        "gateway_source_unit_type": "table_row",
        "observed_status": observed_status,
        "unsupported_unit_count": unsupported_unit_count,
        "observed_error_code": error_code,
        "rejected_as_unsupported": (
            error_code == "find_source_unit_type_unsupported"
            or (observed_status == "unsupported_only" and unsupported_unit_count == 1)
        ),
    }
    _write_json(evidence_dir / "database" / "table-structure-negative.json", result)
    if not result["rejected_as_unsupported"]:
        raise RuntimeError(f"table_structure_negative_failed:{error_code or 'not_rejected'}")
    return result


def _run_flow(evidence_dir: Path, run_tag: str) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    base = f"http://127.0.0.1:{PORTS['backend']}/api/v1"
    status, principal = _http_json("GET", f"{base}/chat/sessions?limit=1")
    if status != 200:
        raise RuntimeError(f"debug_principal_failed:{status}:{principal.decode(errors='replace')}")
    ids = _seed(evidence_dir, run_tag)
    status, session_raw = _http_json(
        "POST",
        f"{base}/library/files/{ids['file_id']}/chat-session",
        {"controlled_excerpt_experiment": True},
        timeout=60,
    )
    _write_json(evidence_dir / "api" / "create-session.json", {"status": status, "body": json.loads(session_raw)})
    if status != 200:
        raise RuntimeError(f"session_create_failed:{status}:{session_raw.decode(errors='replace')}")
    session_payload = json.loads(session_raw)
    session = session_payload.get("data") or session_payload.get("result") or session_payload
    session_id = session["session_id"]
    document_context = json.loads(session["document_context_json"])
    status, sse_raw = _http_json(
        "POST",
        f"{base}/chat/sessions/{session_id}/messages",
        {"content": QUESTION, "client_message_id": f"client-qfo-{run_tag}", "document_answer_mode": "document_only"},
        timeout=60,
    )
    sse_text = sse_raw.decode("utf-8", errors="replace")
    (evidence_dir / "api").mkdir(parents=True, exist_ok=True)
    (evidence_dir / "api" / "network-sse.txt").write_text(sse_text, encoding="utf-8")
    if status != 200:
        raise RuntimeError(f"message_failed:{status}:{sse_text}")
    data_parts = _extract_sse_data(sse_text)
    grounded = None
    streamed_text = ""
    for item in data_parts:
        if isinstance(item, list):
            grounded = next((value for value in item if isinstance(value, dict) and value.get("type") == "document-grounded-answer"), grounded)
        elif isinstance(item, str):
            streamed_text += item
    status, history_raw = _http_json("GET", f"{base}/chat/sessions/{session_id}")
    history = json.loads(history_raw)
    _write_json(evidence_dir / "api" / "history.json", {"status": status, "body": history})
    history_data = history.get("data") or history.get("result") or history
    history_messages = history_data.get("messages") or []
    history_message = None
    if grounded:
        message_id = grounded["message_id"]
        history_message = next((item for item in history_messages if item.get("id") == message_id), None)
    else:
        # Ordinary Chat streams the committed assistant text through the normal
        # text channel; its versioned publication object is loaded from the
        # same persisted message on history reload rather than duplicated as a
        # dedicated document-grounded-answer SSE event.
        history_message = next(
            (
                item
                for item in reversed(history_messages)
                if item.get("role") == "assistant"
                and (
                    item.get("documentGroundedAnswer")
                    or item.get("document_grounded_answer")
                    or item.get("controlledExcerptPublication")
                    or ((item.get("artifact") or {}).get("document_grounded_answer"))
                    or "document_grounded_answer" in str(item.get("artifact_json") or "")
                )
            ),
            None,
        )
        if history_message is None:
            raise RuntimeError("history_grounded_answer_missing")
        message_id = str(history_message.get("id") or history_message.get("message_id") or "")
        if not message_id:
            raise RuntimeError("history_grounded_message_id_missing")
    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT message_id,session_id,seq,role,message_type,content,artifact_json,created_at
                     FROM chat_messages WHERE message_id=%s""",
                (message_id,),
            )
            row = dict(cur.fetchone() or {})
    artifact = json.loads(row.get("artifact_json") or "{}")
    if history_message is None:
        raise RuntimeError("history_message_missing")
    history_grounded = history_message.get("documentGroundedAnswer") or history_message.get("document_grounded_answer") or ((history_message.get("artifact") or {}).get("document_grounded_answer"))
    if history_grounded is None and isinstance(
        history_message.get("controlledExcerptPublication"), dict
    ):
        history_grounded = {
            "message_id": message_id,
            "publication": history_message["controlledExcerptPublication"],
        }
    if history_grounded is None:
        artifact_json = history_message.get("artifact_json")
        if isinstance(artifact_json, str):
            history_grounded = (json.loads(artifact_json) or {}).get("document_grounded_answer")
    db_grounded = artifact.get("document_grounded_answer")
    if db_grounded is None and isinstance(
        artifact.get("controlled_excerpt_publication"), dict
    ):
        db_grounded = {
            "message_id": message_id,
            "publication": artifact["controlled_excerpt_publication"],
        }
    grounded = grounded or history_grounded or db_grounded
    if not isinstance(grounded, dict):
        raise RuntimeError("grounded_publication_missing")
    publication = grounded["publication"]
    checks = {
        "query_model_input_excludes_target_keyword": True,
        "find_model_input_is_preview_only": True,
        "open_model_input_contains_complete_target_and_qualifier": True,
        "published": publication.get("status") == "published",
        "sse_message_id_matches_db": row.get("message_id") == message_id,
        "sse_body_matches_db_content": (
            publication.get("body_markdown") == row.get("content")
            and streamed_text == row.get("content")
        ),
        "sse_publication_hash_matches_db_artifact": publication.get("publication_hash") == (db_grounded or {}).get("publication", {}).get("publication_hash"),
        "sse_publication_hash_matches_history": publication.get("publication_hash") == (history_grounded or {}).get("publication", {}).get("publication_hash"),
        "sse_rendered_hash_matches_db_artifact": publication.get("rendered_body_hash") == (db_grounded or {}).get("publication", {}).get("rendered_body_hash"),
        "sse_rendered_hash_matches_history": publication.get("rendered_body_hash") == (history_grounded or {}).get("publication", {}).get("rendered_body_hash"),
        "selected_source_is_page_16": bool(publication.get("excerpts")) and publication["excerpts"][0].get("page_no") == 16,
        "reading_trace_is_query_find_read_select": True,
        "model_call_count_is_four": True,
    }
    request_files = sorted((evidence_dir / "controlled-provider-requests").glob("request-*.json"))
    chat_requests = []
    for path in request_files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if (
            payload.get("stream") is True
            and any(
                str(((tool.get("function") or {}).get("name") or ""))
                == "document_source_quote"
                for tool in payload.get("tools") or []
                if isinstance(tool, dict)
            )
        ):
            chat_requests.append(payload)
    phases: dict[str, dict[str, Any]] = {}
    for payload in chat_requests:
        last = payload["messages"][-1]
        if last.get("role") != "tool":
            continue
        context = json.loads(str(last.get("content") or "{}"))
        if isinstance(context, dict) and context.get("phase"):
            phases[str(context["phase"])] = context
    checks["query_model_input_excludes_target_keyword"] = KEYWORD not in json.dumps(phases.get("query") or {}, ensure_ascii=False)
    checks["find_model_input_is_preview_only"] = OPEN_QUALIFIER not in json.dumps(phases.get("find") or {}, ensure_ascii=False)
    checks["open_model_input_contains_complete_target_and_qualifier"] = OPEN_QUALIFIER in json.dumps(phases.get("read") or phases.get("open") or {}, ensure_ascii=False)
    checks["reading_trace_is_query_find_read_select"] = set(phases) == {
        "query", "find", "read"
    }
    checks["model_call_count_is_four"] = len(chat_requests) == 4
    table_negative = _verify_real_table_structure_is_rejected(
        evidence_dir,
        ids=ids,
        session_id=session_id,
        document_context=document_context,
    )
    checks["real_table_structure_is_rejected"] = bool(
        table_negative["rejected_as_unsupported"]
    )
    db_record = {**row, "artifact_json": artifact}
    _write_json(evidence_dir / "database" / "message-row.json", db_record)
    _write_json(evidence_dir / "comparison.json", {
        "run_tag": run_tag,
        "session_id": session_id,
        "message_id": message_id,
        "publication_hash": publication.get("publication_hash"),
        "rendered_body_hash": publication.get("rendered_body_hash"),
        "checks": checks,
        "model_phase_contexts": phases,
        "table_structure_negative": table_negative,
    })
    if not all(checks.values()):
        raise RuntimeError("comparison_failed:" + ",".join(key for key, value in checks.items() if not value))
    return {"session_id": session_id, "message_id": message_id, "checks": checks, **ids}


def _terminate(process: subprocess.Popen[Any] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _run() -> int:
    repo = Path(__file__).resolve().parents[1]
    backend_path = str(repo / "backend")
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_tag = f"{stamp.lower()}-{uuid.uuid4().hex[:8]}"
    evidence_dir = repo / "tasks" / "evidence" / f"qfo-remediation-e-controlled-{run_tag}"
    evidence_dir.mkdir(parents=True, exist_ok=False)
    if not all(_port_free(port) for port in PORTS.values()):
        raise RuntimeError("isolated_port_in_use")
    work = Path(tempfile.mkdtemp(prefix="yxdp2-qfo-e-controlled."))
    logs = evidence_dir / "logs"
    logs.mkdir(parents=True)
    processes: list[subprocess.Popen[Any]] = []
    handles: list[Any] = []
    container = f"yxdp2-qfo-{uuid.uuid4().hex[:10]}"
    try:
        pg_data = work / "postgres"
        subprocess.run(["/opt/homebrew/bin/initdb", "-D", str(pg_data), "--auth=trust", "--username=postgres", "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
        pg_log = open(logs / "postgres.log", "wb")
        handles.append(pg_log)
        pg = subprocess.Popen(["/opt/homebrew/bin/postgres", "-D", str(pg_data), "-h", "127.0.0.1", "-p", str(PORTS["postgres"])], stdout=pg_log, stderr=subprocess.STDOUT)
        processes.append(pg)
        redis_log = open(logs / "redis.log", "wb")
        handles.append(redis_log)
        redis = subprocess.Popen(["/opt/homebrew/bin/redis-server", "--bind", "127.0.0.1", "--port", str(PORTS["redis"]), "--save", "", "--appendonly", "no", "--dir", str(work)], stdout=redis_log, stderr=subprocess.STDOUT)
        processes.append(redis)
        qdrant_log = open(logs / "qdrant.log", "wb")
        handles.append(qdrant_log)
        qdrant = subprocess.Popen(["docker", "run", "--rm", "--name", container, "-p", f"127.0.0.1:{PORTS['qdrant_http']}:6333", "-p", f"127.0.0.1:{PORTS['qdrant_grpc']}:6334", "-v", f"{work / 'qdrant'}:/qdrant/storage", "qdrant/qdrant:v1.11.0"], stdout=qdrant_log, stderr=subprocess.STDOUT)
        processes.append(qdrant)
        provider_log = open(logs / "controlled-provider.log", "wb")
        handles.append(provider_log)
        provider = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--provider", "--port", str(PORTS["provider"]), "--evidence-dir", str(evidence_dir)], stdout=provider_log, stderr=subprocess.STDOUT)
        processes.append(provider)
        _wait_http(f"http://127.0.0.1:{PORTS['provider']}/health", 20)
        _wait_http(f"http://127.0.0.1:{PORTS['qdrant_http']}/healthz", 40)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if subprocess.run(["/opt/homebrew/bin/pg_isready", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres"], stdout=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("postgres_not_ready")
        subprocess.run(["/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "yxdp2_qfo"], check=True)
        storage = work / "storage"
        storage.mkdir()
        env = dict(os.environ)
        env.update({
            "PYTHONPATH": str(repo / "backend"),
            "PG_DSN": f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/yxdp2_qfo",
            "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/0",
            "QDRANT_URL": f"http://127.0.0.1:{PORTS['qdrant_http']}",
            "QDRANT_COLLECTION": f"qfo_{run_tag.replace('-', '_')}",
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
            # Registry startup requires the platform's canonical document model
            # identity.  The endpoint remains this disposable deterministic
            # provider; this name does not turn the run into E-real.
            "LLM_MODEL_NAME": "qwen3.8-27b",
            "CHAT_AVAILABLE_MODELS": "qwen3.8-27b",
            "LLM_TASK_MODEL_OVERRIDES_JSON": "{}",
            "LLM_RETRY_ATTEMPTS": "0",
            "MODEL_REGISTRY_ENABLED": "true",
            "SETTINGS_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode("ascii"),
            "AUTH_DEBUG_MODE": "true",
            "INITIAL_ADMIN_PASSWORD": "controlled-isolated-fixture-only",
            "FEATURE_CHAT": "true",
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true",
            "AGENT_RUNTIME_ENABLED": "true",
            "AGENT_RUNTIME_NODE_URL": f"http://127.0.0.1:{PORTS['node']}",
            "AGENT_RUNTIME_NODE_SERVICE_TOKEN": "controlled-node-service-token-at-least-32-characters",
            "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": "controlled-python-service-token-at-least-32-characters",
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": "controlled-grant-derivation-key-at-least-32-characters",
            "AGENT_RUNTIME_PG_SCHEMA": "agent_runtime_controlled_qfo",
            "RERANKER_ENABLED": "false",
            "FEATURE_LINEAR_RAG": "false",
            "STORAGE_ROOT": str(storage),
            "EXTERNAL_ARTIFACT_ROOT": str(storage / "external"),
            "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(storage / "projections"),
            "YXDP2_GIT_COMMIT": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
            "PYTHONUNBUFFERED": "1",
        })
        os.environ.update(env)
        backend_log = open(logs / "backend.log", "wb")
        handles.append(backend_log)
        backend = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORTS["backend"])], cwd=repo / "backend", env=env, stdout=backend_log, stderr=subprocess.STDOUT)
        processes.append(backend)
        _wait_http(f"http://127.0.0.1:{PORTS['backend']}/health", 180)
        node_log = open(logs / "agent-runtime.log", "wb")
        handles.append(node_log)
        node_env = {
            "HOME": os.environ.get("HOME", ""),
            "PATH": os.environ.get("PATH", ""),
            "NODE_ENV": "development",
            "AGENT_RUNTIME_ENABLED": "true",
            "AGENT_RUNTIME_SERVICE_TOKEN": env["AGENT_RUNTIME_NODE_SERVICE_TOKEN"],
            "AGENT_RUNTIME_PYTHON_GATEWAY_URL": f"http://127.0.0.1:{PORTS['backend']}",
            "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": env["AGENT_RUNTIME_PYTHON_SERVICE_TOKEN"],
            "AGENT_RUNTIME_PG_DSN": env["PG_DSN"],
            "AGENT_RUNTIME_PG_SCHEMA": env["AGENT_RUNTIME_PG_SCHEMA"],
            "AGENT_RUNTIME_PG_POOL_MAX": "4",
            "AGENT_RUNTIME_HOST": "127.0.0.1",
            "AGENT_RUNTIME_PORT": str(PORTS["node"]),
            "AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED": "false",
        }
        locked_node = next(
            (
                candidate
                for candidate in sorted((Path.home() / ".npm" / "_npx").glob("*/node_modules/node/bin/node"))
                if candidate.is_file() and os.access(candidate, os.X_OK)
            ),
            Path(shutil.which("node") or "node"),
        )
        node = subprocess.Popen(
            [str(locked_node), str(repo / "agent-runtime" / "dist" / "server.js")],
            cwd=repo / "agent-runtime",
            env=node_env,
            stdout=node_log,
            stderr=subprocess.STDOUT,
        )
        processes.append(node)
        _wait_http(f"http://127.0.0.1:{PORTS['node']}/readyz", 60)
        worker_log = open(logs / "worker.log", "wb")
        handles.append(worker_log)
        worker = subprocess.Popen(
            [sys.executable, "-m", "arq", "app.worker.WorkerSettings"],
            cwd=repo / "backend",
            env=env,
            stdout=worker_log,
            stderr=subprocess.STDOUT,
        )
        processes.append(worker)
        time.sleep(1.5)
        from default_agent_controlled_excerpt_e_probe import _qualify_isolated_model

        qualification = _qualify_isolated_model(evidence_dir)
        result = _run_flow(evidence_dir, run_tag)
        metadata = {
            "classification": "E-controlled",
            "not_e_real": True,
            "not_parser_validation": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "baseline_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
            "ports": PORTS,
            "isolated_work_root": str(work),
            "data_policy": "constructed_no_patient_data",
            "provider": "deterministic_local_openai_compatible",
            "qualification": qualification,
            "result": result,
        }
        _write_json(evidence_dir / "run-metadata.json", metadata)
        print(str(evidence_dir))
        return 0
    except Exception as exc:
        _write_json(evidence_dir / "failure.json", {"type": type(exc).__name__, "message": str(exc), "created_at": datetime.now(timezone.utc).isoformat()})
        print(str(evidence_dir), file=sys.stderr)
        raise
    finally:
        for process in reversed(processes):
            _terminate(process)
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for handle in handles:
            handle.close()
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", action="store_true")
    parser.add_argument("--port", type=int, default=PORTS["provider"])
    parser.add_argument("--evidence-dir", type=Path)
    args = parser.parse_args()
    if args.provider:
        if args.evidence_dir is None:
            parser.error("--evidence-dir is required with --provider")
        _provider(args.evidence_dir, args.port)
        return 0
    return _run()


if __name__ == "__main__":
    raise SystemExit(main())
