"""深度检索基线：逐题经本机 API 以 enhanced 模式提问，记录耗时与每次模型调用。

账号只从环境变量 STUDIO_USER / STUDIO_PASS 读取，不打印、不落盘。
用法：STUDIO_USER=... STUDIO_PASS=... python run_baseline.py [题号...]
"""
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parent
API = "http://127.0.0.1:8014/api/v1"
PG = os.environ["PG_DSN"]
OUT = ROOT / os.environ.get("OUTDIR", "baseline")
OUT.mkdir(exist_ok=True)


def login(client):
    r = client.post(f"{API}/auth/login", json={"username": os.environ["STUDIO_USER"], "password": os.environ["STUDIO_PASS"]})
    r.raise_for_status()
    body = r.json()
    token = (body.get("data") or body)["token"]
    client.headers["Authorization"] = "Bearer " + token


def ask(client, question):
    s = client.post(f"{API}/chat/sessions", json={"session_type": "chat", "title": "深度检索基线"})
    s.raise_for_status()
    sid = ((s.json().get("data") or s.json()).get("session_id"))
    submitted = ROOT / 'Q11-submitted.json'
    if submitted.exists(): raise RuntimeError('Q11 already submitted')
    submitted.write_text(json.dumps({'id': 'Q11', 'session_id': sid}))
    started = time.time()
    events = 0
    with client.stream("POST", f"{API}/chat/sessions/{sid}/messages",
                       json={"content": question, "source_qa_mode": "enhanced", "client_message_id": str(uuid.uuid4())}, timeout=600) as resp:
        resp.raise_for_status()
        for _ in resp.iter_lines():
            events += 1
    stream_seconds = time.time() - started
    # 流结束后等轮次终态（最多 5 分钟）
    with psycopg.connect(PG) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        for _ in range(300):
            row = conn.execute("SELECT state, runtime_run_id, error_code, created_at, terminal_at FROM chat_agent_turns "
                               "WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1", (sid,)).fetchone()
            if row and row[0] == "terminal":
                break
            time.sleep(1)
    return sid, stream_seconds, events


if __name__ == "__main__":
    raise SystemExit("Run live.py via run-with-local-env.sh; it supplies isolated services and exact-run evidence collection.")
