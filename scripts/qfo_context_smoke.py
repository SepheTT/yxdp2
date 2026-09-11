"""One normal Chat turn; preserve network SSE/history. No retry or DB mutation."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import time
import uuid

import httpx


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", default="http://127.0.0.1:8000")
    p.add_argument("--question", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--session-id")
    p.add_argument("--client-message-id", help="Replay an explicitly identified transport failure through normal Chat idempotency.")
    p.add_argument("--existing-admin-login", action="store_true",
                   help="Use existing backend initial-admin configuration via normal login; never save credentials/token.")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    def save(name, obj):
        with (args.out / name).open("x", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2, default=str)
    with httpx.Client(base_url=args.base_url, timeout=600, trust_env=False) as client:
        if args.existing_admin_login:
            from app.core.config import get_settings
            settings = get_settings()
            login = client.post("/api/v1/auth/login", json={
                "username": settings.initial_admin_username,
                "password": settings.initial_admin_password,
            })
            login.raise_for_status()
            client.headers["Authorization"] = "Bearer " + login.json()["data"]["token"]
            # Auth request/response and headers are deliberately NOT captured.
        session_id = args.session_id
        if session_id is None:
            response = client.post("/api/v1/chat/sessions", json={"title": "QFO 上下文修复验证", "session_type": "chat"})
            response.raise_for_status()
            save("session.json", response.json())
            session_id = response.json()["session_id"]
        body = {"content": args.question, "client_message_id": args.client_message_id or "qfo-context-" + uuid.uuid4().hex}
        save("request.json", {"session_id": session_id, "body": body, "started_at": datetime.now(timezone.utc).isoformat()})
        print("START", session_id, flush=True)
        start = time.monotonic()
        error = None
        try:
            with (args.out / "network-sse.txt").open("xb") as f:
                with client.stream("POST", f"/api/v1/chat/sessions/{session_id}/messages", json=body) as response:
                    response.raise_for_status()
                    for chunk in response.iter_raw():
                        f.write(chunk)
                        f.flush()
        except Exception as exc:
            error = str(exc)
        elapsed_ms = round((time.monotonic() - start) * 1000)
        history = client.get(f"/api/v1/chat/sessions/{session_id}")
        history.raise_for_status()
        save("history.json", history.json())
        summary = {"session_id": session_id, "elapsed_ms": elapsed_ms, "transport_error": error}
        save("result.json", summary)
        print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
