from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from app.parsing.anydoc_contract import ANYDOC_VERSION
from app.parsing.native_document_packet import build_native_document_packet


def _peak_rss_bytes() -> int | None:
    try:
        import resource

        value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        # macOS reports bytes; Linux and the target slim image report KiB.
        return value if sys.platform == "darwin" else value * 1024
    except (ImportError, OSError, ValueError):
        return None


def _apply_resource_limit() -> None:
    raw = str(os.getenv("ANYDOC_WORKER_MAX_RSS_BYTES", "") or "").strip()
    if not raw:
        return
    try:
        import resource

        limit = int(raw)
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, OSError, ValueError):
        # The parent still owns the input-size and wall-time gates. Unsupported
        # RLIMIT_AS is recorded by release validation rather than weakening the
        # worker protocol or leaking document content into diagnostics.
        return


def _failure(code: str) -> int:
    sys.stdout.write(json.dumps({"ok": False, "error_code": code}, separators=(",", ":")))
    return 2


def main(argv: list[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    if len(args) != 1:
        return _failure("anydoc_worker_invalid_request")
    _apply_resource_limit()
    path = Path(args[0])
    try:
        source_bytes = path.read_bytes()
    except OSError:
        return _failure("anydoc_source_unavailable")
    try:
        import anydoc

        source_format = anydoc.format_from_bytes(source_bytes) or anydoc.format_from_path(path)
        if not source_format or source_format == "pdf":
            return _failure("anydoc_unsupported_format")
        document = anydoc.to_document(source_bytes, source_format)
        packet = build_native_document_packet(
            document,
            parser_version=ANYDOC_VERSION,
            source_bytes=source_bytes,
            source_format=str(source_format),
        )
    except MemoryError:
        return _failure("anydoc_resource_limit")
    except Exception as exc:  # the native package owns the concrete exception classes
        name = type(exc).__name__
        code_by_name = {
            "EncryptedError": "anydoc_encrypted",
            "UnsupportedError": "anydoc_unsupported_format",
            "MalformedError": "anydoc_malformed",
            "ResourceLimitError": "anydoc_resource_limit",
            "MissingPartError": "anydoc_missing_part",
        }
        return _failure(code_by_name.get(name, "anydoc_parse_failed"))
    sys.stdout.write(
        json.dumps(
            {
                "ok": True,
                "packet": packet.model_dump(mode="json"),
                "peak_rss_bytes": _peak_rss_bytes(),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
