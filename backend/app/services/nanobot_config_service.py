"""Nanobot config file management — read/write config volume."""
from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_SENSITIVE_PATTERN = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL)", re.IGNORECASE)
_SAFE_KEYS = {"FEATURE_KEY", "NANOBOT_LOG_LEVEL"}


def _config_dir() -> Path:
    d = get_settings().nanobot_config_dir
    if not d:
        raise ValueError("CONFIG_DIR_NOT_SET")
    p = Path(d)
    if not p.is_dir():
        raise ValueError("CONFIG_DIR_NOT_FOUND")
    return p


def get_config_snapshot() -> dict:
    """Read config snapshot: agents/main.md + mcp-servers.yaml + .env key-value pairs."""
    d = _config_dir()
    result = {}
    # agents/main.md
    agent_path = d / "agents" / "main.md"
    result["agent_md"] = agent_path.read_text(encoding="utf-8") if agent_path.exists() else ""
    # mcp-servers.yaml (read-only display)
    mcp_path = d / "mcp-servers.yaml"
    result["mcp_servers_yaml"] = mcp_path.read_text(encoding="utf-8") if mcp_path.exists() else ""
    # .env (parse key=value, mask secrets)
    env_path = d / ".env"
    result["env_vars"] = _parse_env_file(env_path) if env_path.exists() else {}
    return result


def update_env_var(key: str, value: str) -> None:
    """Update a single variable in .env (atomic write)."""
    if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError("INVALID_ENV_KEY")
    if "\n" in value or "\r" in value:
        raise ValueError("INVALID_ENV_VALUE")
    d = _config_dir()
    env_path = d / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    found = False
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k == key:
                new_lines.append(f"{key}={value}")
                found = True
                continue
        new_lines.append(line)
    if not found:
        new_lines.append(f"{key}={value}")
    _atomic_write(env_path, "\n".join(new_lines) + "\n")


def update_agent_md(content: str) -> None:
    """Update agents/main.md (atomic write)."""
    d = _config_dir()
    _atomic_write(d / "agents" / "main.md", content)


def _atomic_write(path: Path, content: str) -> None:
    """Atomic write: write to temp file → rename (same filesystem)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        shutil.move(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _parse_env_file(path: Path) -> dict:
    """Parse .env, return key-value pairs (sensitive values masked)."""
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        v = v.strip().strip("'\"")
        masked = bool(_SENSITIVE_PATTERN.search(k)) and k not in _SAFE_KEYS
        result[k] = "***" if masked else v
    return result
