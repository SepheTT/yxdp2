#!/usr/bin/env python3
"""Controlled fixture for managed-external-operation acceptance runs.

This is a **test-only** helper for the M6 real smoke, not a production service
and not something any deployment may depend on. It stands in for the hospital
system a managed connection points at, so an acceptance run can prove things
that cannot be proved against a real third party:

* every declared failure mode on demand (non-2xx, timeout, missing fields,
  oversized body);
* an exact request count per endpoint, so "the write was sent exactly once" is
  a measured number rather than an assertion;
* a full request journal, so what the platform actually sent — headers present,
  body keys, path — can be inspected afterwards.

Everything it serves is synthetic. There is no real patient, no real ticket and
no real credential anywhere in this file; the only secret it knows is the one
the operator passes on the command line for the run.

Usage:

    python3 scripts/validation/managed_external_operation_fixture_server.py \\
        --port 19000 --bearer <token> --journal /tmp/fixture.jsonl

Endpoints (fixed, so an acceptance record can cite them):

    GET  /                         reachability probe (connection check)
    GET  /patients/{patient_no}    read one synthetic patient record
    GET  /patients/{no}/partial    a read whose body omits declared fields
    POST /tickets                  create a synthetic ticket, returns its number
    POST /tickets/slow             a write that never answers in time
    GET  /slow                     a read that never answers in time
    GET  /errors/not-found         404
    GET  /errors/server            500
    GET  /oversized                a body larger than the 2 MiB ceiling
    GET  /__counts                 control surface: per-endpoint request counts
    POST /__reset                  control surface: clear counters and journal

The control surface is prefixed with ``__`` so it can never collide with a
business path, and it is excluded from the counts it reports.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

# Synthetic records. The值 are deliberately recognisable so an acceptance run
# can search for them and prove where they did — and did not — travel.
PATIENTS: dict[str, dict[str, Any]] = {
    "P-0001": {
        "patient_no": "P-0001",
        "display_name": "样例患者甲",
        "department": "内科",
        "admitted_on": "2026-08-01",
        "diagnosis_summary": "样例诊断：社区获得性肺炎，病情稳定。",
        "medication_lines": [
            {"drug": "样例抗生素A", "dose": "0.5g", "route": "静脉滴注", "frequency": "q12h"},
            {"drug": "样例祛痰药B", "dose": "30mg", "route": "口服", "frequency": "tid"},
        ],
        # A field the platform must never surface verbatim in a UI response,
        # a log line, an event or a model prompt. The acceptance run searches
        # for this exact string.
        "internal_note": "FIXTURE-PAYLOAD-SENTINEL-6f2a1c",
    },
    "P-0002": {
        "patient_no": "P-0002",
        "display_name": "样例患者乙",
        "department": "呼吸科",
        "admitted_on": "2026-08-03",
        "diagnosis_summary": "样例诊断：慢性阻塞性肺疾病急性加重。",
        "medication_lines": [
            {"drug": "样例支气管扩张剂C", "dose": "2 吸", "route": "吸入", "frequency": "bid"},
        ],
        "internal_note": "FIXTURE-PAYLOAD-SENTINEL-6f2a1c",
    },
}

# How long the "never answers in time" endpoints hold the socket. The platform's
# own total timeout is 30 s, so this only has to outlast it.
SLOW_SECONDS = 40.0


class FixtureState:
    """Counters and journal, shared across worker threads."""

    def __init__(self, journal_path: str | None) -> None:
        self._lock = threading.Lock()
        self.counts: dict[str, int] = {}
        self.entries: list[dict[str, Any]] = []
        self.ticket_seq = 0
        self.journal_path = journal_path

    def record(self, method: str, path: str, entry: dict[str, Any]) -> int:
        key = f"{method} {path}"
        with self._lock:
            self.counts[key] = self.counts.get(key, 0) + 1
            ordinal = self.counts[key]
            row = {"seq": len(self.entries) + 1, "key": key, **entry}
            self.entries.append(row)
            if self.journal_path:
                with open(self.journal_path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return ordinal

    def next_ticket(self) -> str:
        with self._lock:
            self.ticket_seq += 1
            return f"TCK-{self.ticket_seq:05d}"

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counts": dict(self.counts),
                "total": sum(self.counts.values()),
                "tickets_created": self.ticket_seq,
                "entries": list(self.entries),
            }

    def reset(self) -> None:
        with self._lock:
            self.counts.clear()
            self.entries.clear()
            self.ticket_seq = 0
            if self.journal_path:
                open(self.journal_path, "w", encoding="utf-8").close()


class FixtureHandler(BaseHTTPRequestHandler):
    server_version = "ManagedOperationFixture/1"
    state: FixtureState
    bearer: str | None

    # -- plumbing ----------------------------------------------------------

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - stdlib hook
        # The journal is the record; stderr noise would only make an acceptance
        # log harder to read.
        return

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> Any:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return None
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {"__unparsed_bytes": len(raw)}

    def _authorized(self) -> bool:
        if not self.bearer:
            return True
        return self.headers.get("Authorization") == f"Bearer {self.bearer}"

    def _journal(self, path: str, body: Any) -> int:
        """Record the call. Header *names* only — never their values."""
        return self.state.record(self.command, path, {
            "at": datetime.now(timezone.utc).isoformat(),
            "path": self.path,
            "header_names": sorted(name.lower() for name in self.headers.keys()),
            "has_authorization": self.headers.get("Authorization") is not None,
            "body_keys": sorted(body) if isinstance(body, dict) else None,
            "body": body if isinstance(body, dict) else None,
        })

    # -- routing -----------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook
        path = urlparse(self.path).path
        if path == "/__counts":
            self._json(200, self.state.snapshot())
            return
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return

        self._journal(path, None)

        if path == "/":
            self._json(200, {"service": "managed-operation-fixture", "synthetic": True})
            return
        if path == "/slow":
            time.sleep(SLOW_SECONDS)
            self._json(200, {"late": True})
            return
        if path == "/errors/not-found":
            self._json(404, {"error": "not_found"})
            return
        if path == "/errors/server":
            self._json(500, {"error": "internal"})
            return
        if path == "/oversized":
            # One field over the 2 MiB ceiling the executor enforces.
            self._json(200, {"blob": "x" * (2 * 1024 * 1024 + 1024)})
            return

        parts = [item for item in path.split("/") if item]
        if len(parts) >= 2 and parts[0] == "patients":
            record = PATIENTS.get(parts[1])
            if record is None:
                self._json(404, {"error": "unknown_patient"})
                return
            if len(parts) == 3 and parts[2] == "partial":
                # Declared response fields are deliberately absent.
                self._json(200, {"patient_no": record["patient_no"]})
                return
            if len(parts) == 2:
                self._json(200, dict(record))
                return

        self._json(404, {"error": "no_such_endpoint"})

    def do_POST(self) -> None:  # noqa: N802 - stdlib hook
        path = urlparse(self.path).path
        if path == "/__reset":
            self.state.reset()
            self._json(200, {"reset": True})
            return
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return

        body = self._read_body()
        self._journal(path, body)

        if path == "/tickets/slow":
            time.sleep(SLOW_SECONDS)
            self._json(201, {"ticket_no": self.state.next_ticket(), "status": "created"})
            return
        if path == "/tickets":
            payload = body if isinstance(body, dict) else {}
            missing = [key for key in ("patient_no", "summary") if not str(payload.get(key) or "").strip()]
            if missing:
                self._json(422, {"error": "missing_fields", "fields": missing})
                return
            self._json(201, {
                "ticket_no": self.state.next_ticket(),
                "status": "created",
                "patient_no": payload.get("patient_no"),
            })
            return

        self._json(404, {"error": "no_such_endpoint"})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=19000)
    parser.add_argument("--bearer", default=None, help="require this bearer token (acceptance runs pass one)")
    parser.add_argument("--journal", default=None, help="append every request to this JSONL file")
    args = parser.parse_args()

    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("the fixture is loopback-only; it is not a service")

    state = FixtureState(args.journal)
    if args.journal:
        open(args.journal, "w", encoding="utf-8").close()

    handler = type("BoundFixtureHandler", (FixtureHandler,), {"state": state, "bearer": args.bearer})
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(json.dumps({
        "fixture": "managed_external_operation",
        "base_url": f"http://{args.host}:{args.port}",
        "bearer_required": bool(args.bearer),
        "journal": args.journal,
    }, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
