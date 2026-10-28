"""Offline trial: a model turns a batch's merged detail table into a Word report.

Mimics the future built-in "生成报告" step: the model only sees column info +
the author's report requirement, and works by running Python in the sandbox
image (network off), reading /data/明细总表.xlsx and writing /output/report.docx.
"""
import json, os, subprocess, sys, time, uuid
from pathlib import Path

sys.path.insert(0, '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend')
from app.core.database import get_conn  # noqa: E402
from app.services.llm_registry_service import resolve_provider_for_task  # noqa: E402
from openai import OpenAI  # noqa: E402

HERE = Path(__file__).parent
WORK = Path.home() / '.yxdp2/tmp/report-trial'
RUN = WORK / sys.argv[1]
RUN.mkdir(exist_ok=True)
(RUN / 'output').mkdir(exist_ok=True)
(RUN / 'code').mkdir(exist_ok=True)
REQUIREMENT = (HERE / (sys.argv[2] if len(sys.argv) > 2 else 'requirement.txt')).read_text()
SYSTEM = (HERE / 'system.txt').read_text()

with get_conn() as conn:
    p = resolve_provider_for_task(conn, task_name='skill_reasoning')
assert 'minimax' not in p.model_name.lower() and 'm2.7' not in p.model_name.lower()
client = OpenAI(base_url=p.api_base, api_key=p.api_key, timeout=600)
print('model', p.model_name, flush=True)

TOOLS = [{"type": "function", "function": {
    "name": "run_python",
    "description": "在沙箱里运行一段 Python（无网络）。/data 只读，含 明细总表.xlsx；/output 可写，最终报告写到 /output/report.docx。可用 pandas、openpyxl、python-docx。返回 stdout/stderr（截断到 20000 字）。每次运行是新进程，变量不保留。",
    "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}}}]


def run_python(code: str) -> str:
    name = f'{uuid.uuid4().hex[:8]}.py'
    (RUN / 'code' / name).write_text(code)
    cmd = ['docker', 'run', '--rm', '--network', 'none', '-v', f'{WORK}/data:/data:ro',
           '-v', f'{RUN}/output:/output', '-v', f'{RUN}/code:/code:ro', '--entrypoint', 'python',
           'skill-runtime:latest', f'/code/{name}']
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        out = (r.stdout + ('\n[stderr]\n' + r.stderr if r.stderr.strip() else ''))
    except subprocess.TimeoutExpired:
        out = '[超时 180 秒]'
    return out[:20000] or '(无输出)'


messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": REQUIREMENT}]
log = []
t0 = time.time()
for turn in range(30):
    resp = client.chat.completions.create(model=p.model_name, messages=messages, tools=TOOLS, temperature=0.2, max_tokens=16000)
    msg = resp.choices[0].message
    usage = resp.usage.model_dump() if resp.usage else {}
    messages.append(msg.model_dump(exclude_none=True))
    log.append({'turn': turn, 'content': msg.content, 'tool_calls': [tc.function.arguments for tc in (msg.tool_calls or [])], 'usage': usage})
    print(f'turn {turn} tools={len(msg.tool_calls or [])} usage={usage.get("prompt_tokens")}/{usage.get("completion_tokens")} t={time.time()-t0:.0f}s', flush=True)
    if not msg.tool_calls:
        break
    for tc in msg.tool_calls:
        try:
            code = json.loads(tc.function.arguments)['code']
        except Exception as e:  # malformed arguments go back to the model
            result = f'参数解析失败：{e}'
        else:
            result = run_python(code)
        log[-1].setdefault('results', []).append(result[:3000])
        messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
(RUN / 'log.json').write_text(json.dumps(log, ensure_ascii=False, indent=1))
print('done', time.time() - t0, 'report exists:', (RUN / 'output' / 'report.docx').exists())
