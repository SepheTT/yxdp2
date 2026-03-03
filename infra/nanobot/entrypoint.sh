#!/usr/bin/env sh
set -eu

CONFIG_DIR="${NANOBOT_COMPAT_CONFIG_DIR:-/app/config}"
NANOBOT_HOME="${NANOBOT_HOME:-/root/.nanobot}"
WORKSPACE_DIR="${NANOBOT_WORKSPACE_DIR:-${NANOBOT_HOME}/workspace}"
CONFIG_JSON_PATH="${NANOBOT_CONFIG_JSON_PATH:-${NANOBOT_HOME}/config.json}"
GATEWAY_PORT="${NANOBOT_GATEWAY_PORT:-18790}"

mkdir -p "${NANOBOT_HOME}" "${WORKSPACE_DIR}"

python3 - <<'PY'
import json
import os
import re
import sys
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("NANOBOT_COMPAT_CONFIG_DIR", "/app/config"))
NANOBOT_HOME = Path(os.environ.get("NANOBOT_HOME", "/root/.nanobot"))
WORKSPACE_DIR = Path(os.environ.get("NANOBOT_WORKSPACE_DIR", str(NANOBOT_HOME / "workspace"))).expanduser()
CONFIG_JSON_PATH = Path(os.environ.get("NANOBOT_CONFIG_JSON_PATH", str(NANOBOT_HOME / "config.json"))).expanduser()
GATEWAY_PORT = int(os.environ.get("NANOBOT_GATEWAY_PORT", "18790"))

ENV_FILE = CONFIG_DIR / ".env"
MCP_SERVERS_FILE = CONFIG_DIR / "mcp-servers.yaml"
AGENT_MD_FILE = CONFIG_DIR / "agents" / "main.md"


def read_env_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or \
           (value.startswith("'") and value.endswith("'")):
            value = value[1:-1]
        else:
            # Strip inline comments (space + #) for unquoted values
            idx = value.find(" #")
            if idx >= 0:
                value = value[:idx].rstrip()
        data[key.strip()] = value
    return data


def parse_mcp_servers(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    servers: dict[str, dict[str, str]] = {}
    current: str | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line.startswith(" ") and stripped.endswith(":"):
            current = stripped[:-1]
            servers.setdefault(current, {})
            continue
        if current and ":" in stripped:
            key, value = stripped.split(":", 1)
            servers[current][key.strip()] = value.strip().strip("\"'")
    out: dict[str, dict[str, str]] = {}
    for name, cfg in servers.items():
        url = cfg.get("url")
        if url:
            out[name] = {"url": url}
    return out


def pick(name: str, file_env: dict[str, str], default: str = "") -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    value = file_env.get(name, "").strip()
    if value:
        return value
    return default


def strip_frontmatter(md: str) -> str:
    if not md.startswith("---"):
        return md
    match = re.match(r"^---\n.*?\n---\n?", md, flags=re.DOTALL)
    if match:
        return md[match.end():]
    return md


file_env = read_env_file(ENV_FILE)
llm_api_key = pick("LLM_API_KEY", file_env) or pick("NANOBOT_PROVIDERS__CUSTOM__API_KEY", file_env)
llm_api_base = pick("LLM_API_BASE", file_env) or pick("NANOBOT_PROVIDERS__CUSTOM__API_BASE", file_env)
llm_model = pick("LLM_MODEL_NAME", file_env) or pick("NANOBOT_AGENTS__DEFAULTS__MODEL", file_env, "qwen3.5-27b")
provider = pick("NANOBOT_AGENTS__DEFAULTS__PROVIDER", file_env, "custom")
temperature_raw = pick("NANOBOT_AGENTS__DEFAULTS__TEMPERATURE", file_env, "0.1")
max_tokens_raw = pick("NANOBOT_AGENTS__DEFAULTS__MAX_TOKENS", file_env, "2048")
max_iter_raw = pick("NANOBOT_AGENTS__DEFAULTS__MAX_TOOL_ITERATIONS", file_env, "40")
memory_window_raw = pick("NANOBOT_AGENTS__DEFAULTS__MEMORY_WINDOW", file_env, "100")

placeholder_tokens = {"", "your-api-key", "change-me", "change-me-in-production", "<api-key>"}
if llm_api_key.lower() in placeholder_tokens:
    print(
        "ERROR: LLM_API_KEY is missing or placeholder. "
        "Please set infra/nanobot/config/.env with a real key.",
        file=sys.stderr,
    )
    sys.exit(1)

mcp_servers = parse_mcp_servers(MCP_SERVERS_FILE)
if not mcp_servers:
    mcp_servers = {"yxdp2": {"url": pick("NANOBOT_MCP_URL", file_env, "http://hmac-proxy:9000/")}}

channels_cfg: dict = {}

# Telegram
tg_token = pick("TELEGRAM_BOT_TOKEN", file_env)
if tg_token:
    tg_allow_raw = pick("TELEGRAM_ALLOW_FROM", file_env)
    tg_allow = [s.strip() for s in tg_allow_raw.split(",") if s.strip()] if tg_allow_raw else []
    tg_proxy = pick("TELEGRAM_PROXY", file_env) or None
    channels_cfg["telegram"] = {
        "enabled": True,
        "token": tg_token,
        "allow_from": tg_allow,
        "proxy": tg_proxy,
        "reply_to_message": pick("TELEGRAM_REPLY_TO_MESSAGE", file_env, "false").lower() == "true",
    }
    print(f"[nanobot-entrypoint] Telegram channel enabled", file=sys.stderr)

# Feishu
feishu_app_id = pick("FEISHU_APP_ID", file_env)
if feishu_app_id:
    channels_cfg["feishu"] = {
        "enabled": True,
        "app_id": feishu_app_id,
        "app_secret": pick("FEISHU_APP_SECRET", file_env),
        "verification_token": pick("FEISHU_VERIFICATION_TOKEN", file_env),
    }
    print(f"[nanobot-entrypoint] Feishu channel enabled", file=sys.stderr)

# DingTalk
dingtalk_key = pick("DINGTALK_APP_KEY", file_env)
if dingtalk_key:
    channels_cfg["dingtalk"] = {
        "enabled": True,
        "app_key": dingtalk_key,
        "app_secret": pick("DINGTALK_APP_SECRET", file_env),
    }
    print(f"[nanobot-entrypoint] DingTalk channel enabled", file=sys.stderr)

config = {
    "agents": {
        "defaults": {
            "workspace": str(WORKSPACE_DIR),
            "model": llm_model,
            "provider": provider,
            "temperature": float(temperature_raw),
            "max_tokens": int(max_tokens_raw),
            "max_tool_iterations": int(max_iter_raw),
            "memory_window": int(memory_window_raw),
        }
    },
    "providers": {"custom": {"api_key": llm_api_key, "api_base": llm_api_base or None}},
    "gateway": {"host": "0.0.0.0", "port": GATEWAY_PORT},
    "tools": {"mcp_servers": mcp_servers},
}
if channels_cfg:
    config["channels"] = channels_cfg

CONFIG_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
CONFIG_JSON_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"[nanobot-entrypoint] wrote {CONFIG_JSON_PATH}", file=sys.stderr)

if AGENT_MD_FILE.exists():
    content = AGENT_MD_FILE.read_text(encoding="utf-8")
    body = strip_frontmatter(content).strip()
    if body:
        workspace_agents = WORKSPACE_DIR / "AGENTS.md"
        workspace_agents.parent.mkdir(parents=True, exist_ok=True)
        workspace_agents.write_text(body + "\n", encoding="utf-8")
        print(f"[nanobot-entrypoint] synced {workspace_agents}", file=sys.stderr)
PY

exec nanobot gateway --port "${GATEWAY_PORT}"
