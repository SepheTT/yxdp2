from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from pydantic import ValidationError

from app.core.config import get_settings
from app.parsing.anydoc_contract import ANYDOC_SUPPORTED_SUFFIXES, ANYDOC_VERSION
from app.parsing.native_document_packet import NativeDocumentPacket, sha256_uri
from app.parsing.types import ParseResult


def _failed_result(code: str, *, duration_ms: int = 0) -> ParseResult:
    return ParseResult(
        text="",
        pages=[],
        total_pages=0,
        ocr_pages=0,
        parse_status="failed",
        parse_sources=[code],
        metadata={
            "parser_backend": f"anydoc/{ANYDOC_VERSION}",
            "error_code": code,
            "duration_ms": duration_ms,
        },
    )


def parse_with_anydoc(path: Path) -> ParseResult:
    settings = get_settings()
    started = time.monotonic()
    if path.suffix.lower() not in ANYDOC_SUPPORTED_SUFFIXES:
        return _failed_result("anydoc_unsupported_format")
    try:
        stat = path.stat()
    except OSError:
        return _failed_result("anydoc_source_unavailable")
    if stat.st_size > settings.anydoc_max_input_bytes:
        return _failed_result("anydoc_input_too_large")

    env = dict(os.environ)
    env["ANYDOC_WORKER_MAX_RSS_BYTES"] = str(settings.anydoc_max_rss_bytes)
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "app.parsing.anydoc_worker", str(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=settings.anydoc_timeout_seconds,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return _failed_result(
            "anydoc_timeout",
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except OSError:
        return _failed_result(
            "anydoc_worker_unavailable",
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    duration_ms = int((time.monotonic() - started) * 1000)
    try:
        envelope = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError):
        return _failed_result("anydoc_worker_invalid_response", duration_ms=duration_ms)
    if not isinstance(envelope, dict) or not envelope.get("ok"):
        code = str(envelope.get("error_code") or "anydoc_parse_failed") if isinstance(envelope, dict) else "anydoc_parse_failed"
        return _failed_result(code, duration_ms=duration_ms)
    try:
        packet = NativeDocumentPacket.model_validate(envelope.get("packet"))
    except ValidationError:
        return _failed_result("anydoc_packet_invalid", duration_ms=duration_ms)
    try:
        current_hash = sha256_uri(path.read_bytes())
    except OSError:
        return _failed_result("anydoc_source_unavailable", duration_ms=duration_ms)
    if packet.source_file_sha256 != current_hash:
        return _failed_result("anydoc_source_version_drift", duration_ms=duration_ms)
    if not packet.serialized_text.strip():
        return _failed_result("anydoc_empty_document", duration_ms=duration_ms)

    packet_payload = packet.model_dump(mode="json")
    return ParseResult(
        text=packet.serialized_text,
        pages=[
            {
                "page_no": 1,
                "text": packet.serialized_text,
                "source": "anydoc",
                "page_semantics": "logical_partition",
            }
        ],
        total_pages=1,
        ocr_pages=0,
        parse_status="success",
        parse_sources=["anydoc"],
        metadata={
            "parser_backend": packet.parser_backend,
            "source_format": packet.source_format,
            "page_semantics": packet.page_semantics,
            "native_document_packet": packet_payload,
            "duration_ms": duration_ms,
            "peak_rss_bytes": envelope.get("peak_rss_bytes"),
            "block_count": len(packet.units),
            "table_count": len(packet.tables),
            "cell_count": sum(len(table.cells) for table in packet.tables),
            "asset_count": len(packet.assets),
            "warning_count": len(packet.warnings),
        },
    )
