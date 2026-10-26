"""Reproduce cross-thread close of a streamed TLS response stealing other threads' file reads."""
import collections, json, ssl, socket, sys, threading, time
from contextlib import closing
import httpx
from app.llm.content_stream import content_lines
from app.services.terminology_vocabulary import load_seed
# 用法: python stream_close_fd_race_repro.py <含 cert.pem/key.pem 的目录> [流式请求数]
D = sys.argv[1]; N = int(sys.argv[2]) if len(sys.argv) > 2 else 300

def serve(listener, ctx):
    while True:
        raw, _ = listener.accept()
        threading.Thread(target=handle, args=(raw, ctx), daemon=True).start()

def handle(raw, ctx):
    try:
        s = ctx.wrap_socket(raw, server_side=True)
        buf = b''
        while b'\r\n\r\n' not in buf:
            buf += s.recv(4096)
        s.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n')
        for body in (b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n', b'data: [DONE]\n\n'):
            s.sendall(b'%x\r\n%s\r\n' % (len(body), body))
        time.sleep(0.05)   # providers often send the terminating chunk a moment later
        s.sendall(b'0\r\n\r\n'); time.sleep(0.2); s.close()
    except Exception:
        pass

ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH); ctx.load_cert_chain(D + '/cert.pem', D + '/key.pem')
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(64)
port = listener.getsockname()[1]
threading.Thread(target=serve, args=(listener, ctx), daemon=True).start()

stop = threading.Event(); seeds = collections.Counter()
def hammer():
    while not stop.is_set():
        try: load_seed(); seeds['ok'] += 1
        except Exception as e: seeds[type(e).__name__ + ':' + str(e)[:40]] += 1

def stream_once(client):
    with client.stream('POST', f'https://127.0.0.1:{port}/v1/chat/completions', json={'stream': True}) as resp:
        with closing(content_lines(resp, idle_seconds=20, started=time.monotonic(), metrics={})) as lines:
            for line in lines:
                if line.strip() == 'data: [DONE]':
                    break   # same as _parse_stream_tool_response

def streamer():
    with httpx.Client(verify=False, timeout=httpx.Timeout(30, connect=5)) as client:
        for _ in range(N // 6):
            try: stream_once(client)
            except Exception: pass

hs = [threading.Thread(target=hammer) for _ in range(8)]; [h.start() for h in hs]
ss = [threading.Thread(target=streamer) for _ in range(6)]; [t.start() for t in ss]; [t.join() for t in ss]
stop.set(); [h.join() for h in hs]
bad = sum(v for k, v in seeds.items() if k != 'ok')
print('streams', N, 'seed reads', sum(seeds.values()), 'corrupted', bad, dict((k, v) for k, v in seeds.items() if k != 'ok'))
