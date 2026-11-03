#!/usr/bin/env python3
"""Execute a local app with project-owned HOME/cache paths (stdlib only)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import tempfile


def original_path(value: str, host_home: Path, root: Path) -> Path:
    if value == "~" or value.startswith("~/"):
        path = host_home / value[2:] if value != "~" else host_home
    else:
        path = Path(value).expanduser()
    return (path if path.is_absolute() else root / path).resolve(strict=False)


def preserve_jwt_secret(host_home: Path, app_home: Path) -> None:
    target = app_home / ".medai_jwt_secret"
    if target.exists():
        if target.is_symlink() or not target.read_text().strip():
            raise RuntimeError("isolated JWT secret must be a nonempty regular file")
        target.chmod(0o600)
        return
    try:
        secret = (host_home / ".medai_jwt_secret").read_bytes()
    except FileNotFoundError:
        return  # The backend generates its first key in the isolated HOME.
    if not secret.strip():
        return
    fd, temporary = tempfile.mkstemp(dir=app_home, prefix=".jwt_secret_")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(secret)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            # Same-directory hard link publishes a complete 0600 file without
            # replacing a key another app launcher may have already installed.
            os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or not target.read_text().strip():
                raise RuntimeError("isolated JWT secret is invalid")
    finally:
        os.unlink(temporary)


def app_environment(root: Path, host_home: Path, environment: dict[str, str]) -> dict[str, str]:
    result = environment.copy()
    app_home = root / "storage" / "dev-local" / "app-home"
    app_home.mkdir(parents=True, exist_ok=True, mode=0o700)
    app_home.chmod(0o700)

    # Resolve durable data and explicit model paths before replacing HOME. Do
    # not import app config here: it can generate secrets or connect to infra.
    storage = result.get("STORAGE_ROOT", "").strip() or str(host_home / ".yxdp2" / "storage")
    result["STORAGE_ROOT"] = str(original_path(storage, host_home, root))
    for key in ("RERANKER_MODEL_NAME", "EMBEDDING_MODEL_NAME"):
        value = result.get(key, "").strip()
        if value and (value.startswith(("/", ".", "~")) or (root / value).is_dir()):
            result[key] = str(original_path(value, host_home, root))
    if not result.get("JWT_SECRET", "").strip():
        preserve_jwt_secret(host_home, app_home)

    cache = app_home / ".cache"
    hub = cache / "huggingface" / "hub"
    paths = {
        "HOME": app_home,
        "XDG_CACHE_HOME": cache,
        "XDG_CONFIG_HOME": app_home / ".config",
        "XDG_DATA_HOME": app_home / ".local" / "share",
        "XDG_STATE_HOME": app_home / ".local" / "state",
        "HF_HOME": cache / "huggingface",
        "HF_HUB_CACHE": hub,
        "HUGGINGFACE_HUB_CACHE": hub,
        "HF_ASSETS_CACHE": cache / "huggingface" / "assets",
        "HF_XET_CACHE": cache / "huggingface" / "xet",
        "TRANSFORMERS_CACHE": hub,
        "PYTORCH_TRANSFORMERS_CACHE": hub,
        "PYTORCH_PRETRAINED_BERT_CACHE": hub,
        "TORCH_HOME": cache / "torch",
        "SENTENCE_TRANSFORMERS_HOME": cache / "sentence-transformers",
        "PYTHONPYCACHEPREFIX": cache / "python",
        "PIP_CACHE_DIR": cache / "pip",
        "npm_config_cache": app_home / ".npm",
        "NPM_CONFIG_CACHE": app_home / ".npm",
        "npm_config_userconfig": app_home / ".npmrc",
        "NPM_CONFIG_USERCONFIG": app_home / ".npmrc",
        "npm_config_globalconfig": app_home / ".config" / "npm" / "npmrc",
        "NPM_CONFIG_GLOBALCONFIG": app_home / ".config" / "npm" / "npmrc",
    }
    result.update({key: str(path) for key, path in paths.items()})
    # Child shells must not reload host startup files through inherited hooks.
    for key in ("BASH_ENV", "ENV", "ZDOTDIR"):
        result.pop(key, None)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--host-home", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or not args.host_home:
        parser.error("a command and the original host HOME are required")
    try:
        environment = app_environment(
            args.root.resolve(), Path(args.host_home).resolve(), dict(os.environ),
        )
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f"[yxdp2-dev] cannot prepare isolated app HOME: {exc}\n")
    os.execvpe(command[0], command, environment)


if __name__ == "__main__":
    main()
