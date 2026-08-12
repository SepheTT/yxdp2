"""GitHub skill import service (PR6 + external-skill-import).

Handles: source config parsing, GitHub API calls, frontmatter parsing,
bundle detection, compatibility scanning, and the full import pipeline.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import re
import shutil
import socket
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Optional
from urllib.parse import quote, urljoin, urlparse

import httpx
import yaml

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.schemas.github_import import (
    GitHubImportResult,
    GitHubPreviewResponse,
    GitHubSkillEntry,
    GitHubSourceConfig,
)
from app.services.compatibility_scanner import (
    MAX_BUNDLE_TOTAL_BYTES,
    MAX_SINGLE_FILE_BYTES,
    CompatibilityReport,
    scan_bundle,
    validate_runtime_override,
)
from app.services.skill_package_service import (
    create_skill_package,
    detect_general_workflow_v2_package,
    update_skill_package_materialization,
)

logger = logging.getLogger(__name__)


def _persist_skill_md_file_entry(conn, *, content: str, uploaded_by: str) -> dict[str, str]:
    """Store imported SKILL.md under managed storage and return file identity + path."""
    from app.core.storage import (
        STORAGE_BACKEND_LOCAL,
        STORAGE_STATUS_AVAILABLE,
        build_file_storage_key,
        get_storage,
    )

    original_name = "SKILL.md"
    payload = content.encode("utf-8")
    content_sha = hashlib.sha256(payload).hexdigest()
    storage = get_storage()
    existing = fetch_one(
        conn,
        """
        SELECT file_id, storage_key, stored_path, lifecycle_status
        FROM files
        WHERE file_sha256 = %s
          AND visibility_scope = 'system'
          AND owner_user_id = 'system'
          AND source_channel = 'skill_md'
          AND lifecycle_status IN ('active', 'archived')
        ORDER BY created_at DESC, file_id DESC
        LIMIT 1
        """,
        (content_sha,),
    ) or {}
    now = utc_now_iso()
    existing_file_id = str(existing.get("file_id") or "").strip()
    existing_status = str(existing.get("lifecycle_status") or "active").strip().lower()

    def _reactivate_existing_if_needed() -> None:
        if not existing_file_id or existing_status == "active":
            return
        reactivated_key = existing_key or build_file_storage_key("skill-imports", existing_file_id, original_name)
        saved_key = storage.save(reactivated_key, payload)
        reactivated_path = storage.local_path(saved_key)
        execute(
            conn,
            """
            UPDATE files
            SET lifecycle_status = 'active',
                storage_backend = %s,
                storage_key = %s,
                stored_path = %s,
                file_sha256 = %s,
                file_size_bytes = %s,
                storage_status = %s,
                storage_last_checked_at = %s
            WHERE file_id = %s
            """,
            (
                STORAGE_BACKEND_LOCAL,
                saved_key,
                str(reactivated_path),
                content_sha,
                len(payload),
                STORAGE_STATUS_AVAILABLE,
                now,
                existing_file_id,
            ),
        )

    existing_key = str(existing.get("storage_key") or "").strip()
    if existing_key:
        try:
            existing_path = storage.local_path(existing_key)
            if existing_path.is_file():
                _reactivate_existing_if_needed()
                refreshed_path = storage.local_path(existing_key) if existing_status == "active" else storage.local_path(existing_key or build_file_storage_key("skill-imports", existing_file_id, original_name))
                return {
                    "file_id": existing_file_id,
                    "stored_path": str(refreshed_path),
                }
        except Exception:
            pass
    existing_path_raw = str(existing.get("stored_path") or "").strip()
    if existing_path_raw:
        existing_path = Path(existing_path_raw)
        if existing_path.is_file():
            _reactivate_existing_if_needed()
            if existing_status != "active":
                reactivated_key = existing_key or build_file_storage_key("skill-imports", existing_file_id, original_name)
                existing_path = storage.local_path(reactivated_key)
            return {
                "file_id": existing_file_id,
                "stored_path": str(existing_path),
            }

    file_id = str(uuid.uuid4())
    storage_key = build_file_storage_key("skill-imports", file_id, original_name)
    saved_key = storage.save(storage_key, payload)
    final_path = storage.local_path(saved_key)

    execute(
        conn,
        """
        INSERT INTO files(
            file_id, original_name, stored_path, file_sha256, file_size_bytes,
            uploaded_by, created_at,
            storage_backend, storage_key, storage_status,
            visibility_scope, owner_user_id,
            source_channel, lifecycle_status
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            file_id,
            original_name,
            str(final_path),
            content_sha,
            len(payload),
            uploaded_by or "system",
            now,
            STORAGE_BACKEND_LOCAL,
            saved_key,
            STORAGE_STATUS_AVAILABLE,
            "system",
            "system",
            "skill_md",
            "active",
        ),
    )
    return {
        "file_id": file_id,
        "stored_path": str(final_path),
    }


def _persist_skill_md_file(conn, *, content: str, uploaded_by: str) -> str:
    """Store imported SKILL.md under managed storage and register a files row."""
    return _persist_skill_md_file_entry(conn, content=content, uploaded_by=uploaded_by)["stored_path"]


def _build_scan_kwargs(meta: dict) -> dict:
    """Build extra keyword arguments for scan_bundle from frontmatter.

    Prepares required_packages, extra_allowed_imports, and
    active_python/npm_packages from the sandbox active manifest.
    """
    from app.services.sandbox_package_metadata import parse_required_packages
    from app.services.sandbox_build_service import (
        get_active_import_names,
        get_active_packages_normalized,
    )
    req_pkgs = parse_required_packages(meta)
    active_py, active_npm = get_active_packages_normalized()
    extra_imports = get_active_import_names()
    kwargs: dict = {}
    if req_pkgs.get("python") or req_pkgs.get("npm"):
        kwargs["required_packages"] = req_pkgs
    kwargs["extra_allowed_imports"] = extra_imports
    kwargs["active_python_packages"] = active_py
    kwargs["active_npm_packages"] = active_npm
    return kwargs


def _build_package_manifest(
    *,
    skill_name: str,
    skill_path: str,
    resolved_ref: str,
    is_bundle: bool,
    has_scripts: bool,
    pack_format: str,
) -> dict[str, Any]:
    return {
        "entry": "SKILL.md",
        "skill_name": skill_name,
        "skill_path": skill_path,
        "source": "github_import",
        "source_ref": resolved_ref,
        "is_bundle": is_bundle,
        "has_scripts": has_scripts,
        "pack_format": pack_format,
    }


def _build_file_manifest(tree_entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for entry in tree_entries:
        path = str(entry.get("path") or "").strip()
        if not path:
            continue
        role = "reference"
        if path == "SKILL.md":
            role = "entrypoint"
        elif path.startswith("scripts/"):
            role = "script"
        elif path.startswith("assets/"):
            role = "asset"
        items.append(
            {
                "path": path,
                "type": entry.get("type"),
                "size": entry.get("size"),
                "role": role,
            }
        )
    return items


class RuntimeUpgradeRequired(ValueError):
    """Raised when a refresh requires a runtime mode upgrade."""

    def __init__(self, message: str, suggested_runtime_mode: str):
        super().__init__(message)
        self.suggested_runtime_mode = suggested_runtime_mode


_GITHUB_API = "https://api.github.com"
_MAX_FILE_SIZE = 50 * 1024  # 50 KB for SKILL.md
_MAX_GITHUB_JSON_BYTES = 72 * 1024 * 1024
_MAX_REMOTE_FILES = 256
_MAX_REDIRECTS = 5
_ALLOWED_EXECUTION_PROFILES = {"medical_strict", "general_flexible"}

# Bundle directories that make a skill a "bundle"
_BUNDLE_DIRS = frozenset({"scripts", "references", "assets"})
_SCANNABLE_SCRIPT_EXTS = {".py", ".mjs", ".js", ".cjs"}


@dataclass(frozen=True)
class RemoteSkillSource:
    """A normalized GitHub source identity, independent from database state."""

    owner: str
    repo: str
    requested_ref: str
    skill_path: str
    source_prefix: str = ""
    source_id: str = ""
    requested_ref_is_pinned: bool = False


@dataclass(frozen=True)
class RemotePackageBundle:
    """Network/parse result used by both admin import and personal staging.

    This object deliberately contains no Skill, Version, Package or Listing id:
    producing it is a side-effect-free database operation boundary.
    """

    canonical_source_ref: str
    resolved_ref: str
    source_repo: str
    source_path: str
    source_branch: str
    skill_path: str
    content: str
    frontmatter: dict[str, Any]
    body: str
    tree_entries: list[dict[str, Any]]
    file_map: dict[str, bytes]
    bundle_info: dict[str, Any]
    compatibility_report: CompatibilityReport
    pack_format: str

# ─── Agent policy defaults (server-locked) ──────────────────────────

IMPORT_POLICY_DEFAULTS = {
    "sandbox_image": "skill-runtime:latest",
    "allowed_paths": ["/input", "/work", "/output", "/skill"],
    "allow_code_execution": True,  # placeholder, computed per-skill
}

IMPORT_POLICY_OVERRIDABLE = {
    # Caps raised so heavy deep_agent skills (e.g. magazine-web-ppt generating
    # multi-page HTML) can declare what they actually need without DB hacks.
    # max_steps: 50 → 300; timeout_seconds: 600 → 3600 (1-hour ceiling).
    "max_steps": (int, 300, 1, 300),
    "timeout_seconds": (int, 300, 60, 3600),
}


def _build_agent_policy(
    *,
    has_scripts: bool,
    runtime_mode: str,
    frontmatter_policy: Optional[dict] = None,
    base_policy: Optional[dict] = None,
) -> dict:
    """Build agent policy with server-locked defaults + whitelisted overrides."""
    policy = dict(IMPORT_POLICY_DEFAULTS)

    # allow_code_execution: locked based on runtime_mode and has_scripts
    if runtime_mode == "deep_agent":
        policy["allow_code_execution"] = True
    else:
        policy["allow_code_execution"] = has_scripts

    # Start with defaults for overridable fields
    for key, (typ, default, mn, mx) in IMPORT_POLICY_OVERRIDABLE.items():
        policy[key] = default

    # Inherit from base_policy (refresh scenario)
    if base_policy:
        for key, (typ, default, mn, mx) in IMPORT_POLICY_OVERRIDABLE.items():
            if key in base_policy and isinstance(base_policy[key], typ):
                policy[key] = max(mn, min(mx, base_policy[key]))

    # Merge from frontmatter (only whitelisted fields, clamped)
    if frontmatter_policy and isinstance(frontmatter_policy, dict):
        for key, (typ, default, mn, mx) in IMPORT_POLICY_OVERRIDABLE.items():
            if key in frontmatter_policy:
                val = frontmatter_policy[key]
                if isinstance(val, typ):
                    policy[key] = max(mn, min(mx, val))

    return policy


# ─── Source config ──────────────────────────────────────────────────

BUILTIN_SOURCES = [
    GitHubSourceConfig(
        source_id="clawhub",
        owner="FreedomIntelligence",
        repo="OpenClaw-Medical-Skills",
        branch="main",
        path="skills",
        label="ClawHub.ai",
    )
]

_BUILTIN_SOURCE_IDS = frozenset(s.source_id for s in BUILTIN_SOURCES)


def _parse_env_sources() -> dict[str, GitHubSourceConfig]:
    """Parse SKILL_MARKET_GITHUB_SOURCES JSON into id-keyed dict (env only)."""
    raw = get_settings().skill_market_github_sources.strip()
    if not raw:
        return {}
    try:
        items = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("SKILL_MARKET_GITHUB_SOURCES is not valid JSON")
        return {}
    if not isinstance(items, list):
        items = [items]
    result: dict[str, GitHubSourceConfig] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            cfg = GitHubSourceConfig(**item)
            result[cfg.source_id] = cfg
        except Exception:
            logger.warning("skipping invalid github source config: %s", item)
    return result


def _parse_sources() -> dict[str, GitHubSourceConfig]:
    """Merge built-in sources with env-configured sources.

    User sources with the same source_id override built-in ones.
    """
    # Start with built-in sources
    result: dict[str, GitHubSourceConfig] = {s.source_id: s for s in BUILTIN_SOURCES}
    # Env sources override built-ins
    env_sources = _parse_env_sources()
    result.update(env_sources)
    return result


def get_sources() -> list[dict[str, Any]]:
    """Return configured sources (never expose token)."""
    env_sources = _parse_env_sources()
    sources = _parse_sources()
    return [
        {
            "source_id": cfg.source_id,
            "owner": cfg.owner,
            "repo": cfg.repo,
            "branch": cfg.branch,
            "path": cfg.path,
            "label": cfg.label or f"{cfg.owner}/{cfg.repo}",
            "builtin": cfg.source_id in _BUILTIN_SOURCE_IDS
                       and cfg.source_id not in env_sources,
        }
        for cfg in sources.values()
    ]


def _get_source(source_id: str) -> GitHubSourceConfig:
    sources = _parse_sources()
    if source_id in sources:
        return sources[source_id]
    # Support owner/repo format for ad-hoc URL imports (not pre-registered)
    parts = source_id.split("/", 1)
    if len(parts) == 2 and all(parts):
        owner, repo = parts
        logger.info("Creating ad-hoc GitHub source for %s/%s", owner, repo)
        return GitHubSourceConfig(
            source_id=source_id,
            owner=owner,
            repo=repo,
            branch="main",
            path="",
            label=f"{owner}/{repo}",
        )
    raise ValueError(f"github source not found: {source_id}")


def _load_listing_extra_meta(listing: dict[str, Any]) -> dict[str, Any]:
    """Parse listing extra_meta_json into a dict."""
    raw = loads_json(listing.get("extra_meta_json"), {})
    return raw if isinstance(raw, dict) else {}


def _merge_source_meta(extra_meta: dict[str, Any], cfg: GitHubSourceConfig, skill_path: str) -> dict[str, Any]:
    """Persist enough source identity to refresh the same source definition later."""
    merged = dict(extra_meta)
    merged.update(
        {
            "github_source_id": cfg.source_id,
            "github_source_branch": cfg.branch,
            "github_source_prefix": cfg.path.strip("/"),
            "github_skill_path": skill_path,
        }
    )
    return merged


def _resolve_listing_source_cfg(
    listing: dict[str, Any],
    *,
    sources: Optional[dict[str, GitHubSourceConfig]] = None,
) -> tuple[Optional[GitHubSourceConfig], str, str]:
    """Resolve the source config for a listing and return (cfg, branch, prefix).

    The branch/prefix snapshot stored on the listing takes precedence so refreshes
    keep following the source definition the listing was imported from.
    """
    source_repo = str(listing.get("source_repo") or "")
    source_path = str(listing.get("source_path") or "")
    extra_meta = _load_listing_extra_meta(listing)
    sources = sources or _parse_sources()

    source_id = str(extra_meta.get("github_source_id") or "").strip()
    stored_branch = str(extra_meta.get("github_source_branch") or "").strip()
    stored_prefix = str(extra_meta.get("github_source_prefix") or "").strip("/")

    cfg = sources.get(source_id) if source_id else None
    if cfg:
        cfg_repo = f"{cfg.owner}/{cfg.repo}"
        if cfg_repo != source_repo:
            raise ValueError(
                f"listing source metadata is inconsistent: expected {source_repo}, got {cfg_repo}"
            )

    branch = stored_branch or (cfg.branch if cfg else "")
    prefix = stored_prefix or (cfg.path.strip("/") if cfg else "")

    if branch:
        return cfg, branch, prefix

    candidates = [
        candidate
        for candidate in sources.values()
        if f"{candidate.owner}/{candidate.repo}" == source_repo
    ]
    if not candidates:
        raise ValueError(f"github source config not found for repo: {source_repo}")
    if len(candidates) == 1:
        only = candidates[0]
        return only, only.branch, prefix or only.path.strip("/")

    prefix_matches = [
        candidate for candidate in candidates
        if candidate.path.strip("/") == prefix
        or (candidate.path.strip("/") and source_path.startswith(candidate.path.strip("/") + "/"))
    ]
    if len(prefix_matches) == 1:
        only = prefix_matches[0]
        return only, only.branch, prefix or only.path.strip("/")

    raise ValueError(
        "listing source configuration is ambiguous; re-import or backfill github_source_id"
    )


def _resolve_listing_skill_path(listing: dict[str, Any], prefix: str) -> str:
    """Recover the relative skill_path for refreshes from old and new listing rows."""
    extra_meta = _load_listing_extra_meta(listing)
    stored_skill_path = str(extra_meta.get("github_skill_path") or "").strip().strip("/")
    if stored_skill_path:
        return stored_skill_path

    source_path = str(listing.get("source_path") or "").strip().strip("/")
    normalized_prefix = prefix.strip("/")
    if normalized_prefix and source_path.startswith(normalized_prefix + "/"):
        return source_path[len(normalized_prefix) + 1 :]
    return source_path


# ─── Path validation ────────────────────────────────────────────────


def _validate_skill_path(skill_path: str) -> str:
    """Validate and normalize skill_path. Reject traversal / absolute / empty.

    Special case: "." means repo root (SKILL.md at top level).
    """
    raw = skill_path.strip()
    if raw == ".":
        return "."  # repo root — handled by path builders below
    if raw.startswith("/"):
        raise ValueError("skill_path must be relative")
    path = raw.strip("/")
    if not path:
        raise ValueError("skill_path is empty")
    if ".." in path:
        raise ValueError("skill_path must not contain '..'")
    return path


def _build_skill_md_path(prefix: str, skill_path: str) -> str:
    """Build the full GitHub path to SKILL.md, handling repo-root case."""
    if skill_path == ".":
        return f"{prefix}/SKILL.md" if prefix else "SKILL.md"
    return f"{prefix}/{skill_path}/SKILL.md" if prefix else f"{skill_path}/SKILL.md"


def _build_qualified_path(prefix: str, skill_path: str) -> str:
    """Build the qualified source_path for listing storage."""
    if skill_path == ".":
        return prefix if prefix else "."
    return f"{prefix}/{skill_path}" if prefix else skill_path


# ─── GitHub API helpers ─────────────────────────────────────────────


def _github_headers() -> dict[str, str]:
    headers: dict[str, str] = {"Accept": "application/vnd.github.v3+json"}
    token = get_settings().github_token
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _assert_public_github_api_url(url: str) -> str:
    """Validate every outbound hop before a member-reachable fetch."""
    if len(str(url or "")) > 4096:
        raise ValueError("remote URL is too long")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.github.com":
        raise ValueError("unsupported github api host")
    if parsed.username or parsed.password:
        raise ValueError("remote URL credentials are not allowed")
    if parsed.port not in (None, 443):
        raise ValueError("unsupported github api port")
    try:
        addresses = socket.getaddrinfo(
            parsed.hostname,
            443,
            socket.AF_UNSPEC,
            socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ValueError("github api DNS resolution failed") from exc
    if not addresses:
        raise ValueError("github api DNS resolution returned no addresses")
    for _family, _socktype, _proto, _canonname, sockaddr in addresses:
        address = ipaddress.ip_address(sockaddr[0])
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_unspecified
            or address.is_reserved
            or address.is_multicast
        ):
            raise ValueError("github api resolved to a non-public address")
    return url


def _read_json_response(resp: httpx.Response, *, url: str) -> Any:
    total = 0
    chunks: list[bytes] = []
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > _MAX_GITHUB_JSON_BYTES:
            raise ValueError("GitHub API response exceeds size limit")
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"GitHub API returned invalid JSON: {url}") from exc


def _github_get(url: str, *, timeout: float = 15.0, retries: int = 3) -> Any:
    """GET GitHub JSON with bounded streaming and per-hop redirect checks."""
    import time as _time
    _assert_public_github_api_url(url)
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            current_url = url
            for redirect_count in range(_MAX_REDIRECTS + 1):
                _assert_public_github_api_url(current_url)
                with httpx.stream(
                    "GET",
                    current_url,
                    headers=_github_headers(),
                    timeout=timeout,
                    follow_redirects=False,
                ) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308}:
                        if redirect_count >= _MAX_REDIRECTS:
                            raise ValueError("GitHub API redirect limit exceeded")
                        location = str(resp.headers.get("location") or "").strip()
                        if not location:
                            raise ValueError("GitHub API redirect missing Location")
                        next_url = urljoin(current_url, location)
                        _assert_public_github_api_url(next_url)
                        current_url = next_url
                        continue
                    if resp.status_code == 404:
                        raise ValueError(f"github resource not found (404): {current_url}")
                    if resp.status_code == 403:
                        raise ValueError(f"GitHub 403 (rate limit or auth): {current_url}")
                    if resp.status_code >= 400:
                        raise ValueError(f"GitHub API error {resp.status_code}: {current_url}")
                    return _read_json_response(resp, url=current_url)
        except ValueError:
            raise  # Don't retry 4xx errors
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                logger.warning("GitHub GET retry %d/%d for %s: %s", attempt + 1, retries, url, e)
                _time.sleep(1.5 * (attempt + 1))
    raise ValueError(f"GitHub API request failed after {retries} retries: {last_err}")


def _resolve_branch_sha(owner: str, repo: str, branch: str) -> str:
    """Resolve branch name to commit SHA."""
    url = f"{_GITHUB_API}/repos/{owner}/{repo}/git/ref/heads/{branch}"
    data = _github_get(url)
    return data["object"]["sha"]


def _resolve_ref_sha(owner: str, repo: str, ref: str) -> str:
    """Resolve a public branch or tag ref to the immutable commit it names."""
    encoded_ref = quote(ref, safe="")
    data = _github_get(f"{_GITHUB_API}/repos/{owner}/{repo}/commits/{encoded_ref}")
    sha = str(data.get("sha") or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise ValueError("GitHub ref did not resolve to a commit SHA")
    return sha


# ─── Bundle detection helpers ───────────────────────────────────────


def _get_skill_dir_tree(
    owner: str, repo: str, ref: str, prefix: str, skill_path: str
) -> list[dict]:
    """Get tree entries for a skill directory, relative to skill_path.

    Excludes files that belong to nested child skill directories
    (subdirectories containing their own SKILL.md).
    """
    full_prefix = _build_qualified_path(prefix, skill_path)
    # For repo root ("." with no prefix), full_prefix is "." — treat as empty
    is_root = full_prefix == "."
    url = f"{_GITHUB_API}/repos/{owner}/{repo}/git/trees/{ref}?recursive=1"
    data = _github_get(url)
    tree = data.get("tree", [])

    # First pass: find nested child skill roots (subdirs with their own SKILL.md)
    child_roots: list[str] = []
    for item in tree:
        path = item.get("path", "")
        if is_root:
            rel_path = path
        elif not path.startswith(full_prefix + "/"):
            continue
        else:
            rel_path = path[len(full_prefix) + 1:]
        # A nested SKILL.md at depth > 0 marks a child skill boundary
        if rel_path.endswith("/SKILL.md") or (rel_path == "SKILL.md"):
            if "/" in rel_path:  # only nested, not the root SKILL.md itself
                child_dir = rel_path.rsplit("/SKILL.md", 1)[0]
                child_roots.append(child_dir + "/")

    # Second pass: collect entries excluding child skill subtrees
    entries = []
    for item in tree:
        path = item.get("path", "")
        if is_root:
            rel_path = path
        elif not path.startswith(full_prefix + "/"):
            continue
        else:
            rel_path = path[len(full_prefix) + 1:]
        # Skip files inside child skill directories
        if any(rel_path.startswith(cr) for cr in child_roots):
            continue
        entries.append({
            "path": rel_path,
            "type": item.get("type", "blob"),
            "size": item.get("size", 0),
            "full_path": path,
            "sha": item.get("sha", ""),
        })
    return entries


_EXECUTABLE_EXTS = {".py", ".sh", ".js", ".mjs", ".cjs"}
_SKIP_ROOT_FILES = {"SKILL.md", "README.md", "LICENSE", ".gitignore"}


def _detect_bundle(tree_entries: list[dict]) -> dict[str, Any]:
    """Detect bundle characteristics from tree entries."""
    has_scripts = False
    has_references = False
    has_assets = False
    has_root_executables = False
    has_extra_dirs = False
    file_count = 0

    for entry in tree_entries:
        if entry.get("type") != "blob":
            continue
        file_count += 1
        path = entry.get("path", "")
        parts = path.split("/")
        top_dir = parts[0] if len(parts) > 1 else ""
        filename = parts[-1]
        if top_dir == "scripts":
            has_scripts = True
        elif top_dir == "references":
            has_references = True
        elif top_dir == "assets":
            has_assets = True
        elif top_dir and top_dir not in ("scripts", "references", "assets"):
            # Non-standard subdirectory with files (e.g. prompts/)
            has_extra_dirs = True
        elif not top_dir and filename not in _SKIP_ROOT_FILES and not filename.startswith("."):
            # Root-level file that's not SKILL.md/README/LICENSE
            ext = "." + filename.rsplit(".", 1)[-1] if "." in filename else ""
            if ext.lower() in _EXECUTABLE_EXTS:
                has_root_executables = True

    is_bundle = has_scripts or has_references or has_assets or has_root_executables or has_extra_dirs
    return {
        "is_bundle": is_bundle,
        "has_scripts": has_scripts,
        "has_references": has_references,
        "has_assets": has_assets,
        "has_root_executables": has_root_executables,
        "has_extra_dirs": has_extra_dirs,
        "file_count": file_count,
    }


# ─── List skills ────────────────────────────────────────────────────


def list_skills_in_source(source_id: str) -> list[dict[str, Any]]:
    """List all SKILL.md files under the source's path (supports nesting)."""
    cfg = _get_source(source_id)
    resolved_ref = _resolve_branch_sha(cfg.owner, cfg.repo, cfg.branch)

    # Use recursive tree API
    url = f"{_GITHUB_API}/repos/{cfg.owner}/{cfg.repo}/git/trees/{resolved_ref}?recursive=1"
    data = _github_get(url)
    tree = data.get("tree", [])

    prefix = cfg.path.strip("/")

    # Build a map of skill directories and their files
    skill_dirs: dict[str, list[dict]] = {}
    for item in tree:
        path: str = item.get("path", "")
        if not path.endswith("/SKILL.md"):
            # Track files for bundle detection
            if prefix and not path.startswith(prefix + "/"):
                continue
            continue

        if prefix and not path.startswith(prefix + "/"):
            continue
        skill_dir = path.rsplit("/", 1)[0]
        if prefix:
            skill_path = skill_dir[len(prefix) + 1:]
        else:
            skill_path = skill_dir
        if not skill_path:
            continue
        skill_dirs[skill_path] = []

    # Collect files for each skill directory
    for item in tree:
        if item.get("type") != "blob":
            continue
        path = item.get("path", "")
        for sp in skill_dirs:
            dir_path = f"{prefix}/{sp}" if prefix else sp
            if path.startswith(dir_path + "/"):
                rel = path[len(dir_path) + 1:]
                skill_dirs[sp].append({
                    "path": rel,
                    "type": "blob",
                    "size": item.get("size", 0),
                })

    entries: list[dict[str, Any]] = []
    for skill_path, files in skill_dirs.items():
        name = skill_path.rsplit("/", 1)[-1]
        bundle_info = _detect_bundle(files)
        entries.append(
            GitHubSkillEntry(
                skill_path=skill_path,
                name=name,
                **bundle_info,
            ).model_dump()
        )

    return entries


# ─── Download + Frontmatter ─────────────────────────────────────────


def _download_skill_md(owner: str, repo: str, ref: str, full_path: str) -> str:
    """Download a single file via Contents API at a pinned ref."""
    url = f"{_GITHUB_API}/repos/{owner}/{repo}/contents/{full_path}?ref={ref}"
    data = _github_get(url)
    size = data.get("size", 0)
    if size > _MAX_FILE_SIZE:
        raise ValueError(f"SKILL.md too large ({size} bytes, max {_MAX_FILE_SIZE})")
    content_b64 = data.get("content", "")
    return base64.b64decode(content_b64).decode("utf-8")


def _download_file_raw(
    owner: str, repo: str, ref: str, full_path: str, *, blob_sha: str = ""
) -> bytes:
    """Download a single file as raw bytes.

    For files > 1 MB the Contents API returns empty content, so we fall back
    to the Git Blob API when ``blob_sha`` is provided.
    """
    if blob_sha:
        # Blob API supports files up to 100 MB and always returns content
        url = f"{_GITHUB_API}/repos/{owner}/{repo}/git/blobs/{blob_sha}"
        data = _github_get(url)
        content_b64 = data.get("content", "")
        return base64.b64decode(content_b64)

    url = f"{_GITHUB_API}/repos/{owner}/{repo}/contents/{full_path}?ref={ref}"
    data = _github_get(url)
    content_b64 = data.get("content", "")
    return base64.b64decode(content_b64)


def _parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter from markdown. Returns (meta, body)."""
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)", raw, re.DOTALL)
    if not match:
        return {}, raw
    yaml_block = match.group(1)
    body = match.group(2)
    try:
        meta = yaml.safe_load(yaml_block)
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(meta, dict):
        return {}, raw
    return meta, body


def _validate_frontmatter(meta: dict[str, Any]) -> None:
    """Validate required frontmatter fields."""
    if not meta.get("name"):
        raise ValueError("frontmatter missing required field: name")
    if not meta.get("description"):
        raise ValueError("frontmatter missing required field: description")

    explicit_ep = meta.get("execution_profile") or meta.get("pharma-profile")
    if explicit_ep is not None:
        ep = str(explicit_ep).strip()
        if ep not in _ALLOWED_EXECUTION_PROFILES:
            raise ValueError("frontmatter invalid execution_profile: must be medical_strict or general_flexible")
    else:
        has_pharma = any(str(k).startswith("pharma-") for k in meta)
        has_review_type = bool(meta.get("review_type"))
        ep = "medical_strict" if (has_pharma or has_review_type) else None

    if ep == "medical_strict":
        rt = meta.get("review_type") or meta.get("pharma-review-type") or ""
        if not rt:
            raise ValueError("frontmatter missing required field: review_type (required for medical_strict)")


def _infer_execution_profile(meta: dict[str, Any]) -> str:
    """Infer execution_profile from frontmatter."""
    explicit_ep = meta.get("execution_profile") or meta.get("pharma-profile")
    if explicit_ep:
        return str(explicit_ep).strip()
    has_pharma = any(str(k).startswith("pharma-") for k in meta)
    has_review_type = bool(meta.get("review_type"))
    return "medical_strict" if (has_pharma or has_review_type) else "general_flexible"


# ─── Bundle download ────────────────────────────────────────────────


def _download_bundle_files(
    owner: str,
    repo: str,
    ref: str,
    tree_entries: list[dict],
    dest_dir: Path,
) -> list[dict]:
    """Download bundle files to dest_dir, preserving directory structure.

    Returns file manifest [{path, size}].
    """
    manifest = []
    total_size = 0
    dest_dir.mkdir(parents=True, exist_ok=True)

    for entry in tree_entries:
        if entry.get("type") != "blob":
            continue
        rel_path = entry.get("path", "")
        size = entry.get("size", 0)
        full_path = entry.get("full_path", "")

        # Path traversal protection
        pp = PurePosixPath(rel_path)
        if pp.is_absolute():
            raise ValueError(f"absolute path in bundle: {rel_path}")
        if ".." in pp.parts:
            raise ValueError(f"path traversal in bundle: {rel_path}")
        resolved = (dest_dir / rel_path).resolve()
        if not str(resolved).startswith(str(dest_dir.resolve())):
            raise ValueError(f"path escapes bundle dir: {rel_path}")

        # Size checks
        if size > MAX_SINGLE_FILE_BYTES:
            raise ValueError(f"file '{rel_path}' exceeds 10 MB limit ({size / 1024 / 1024:.1f} MB)")
        total_size += size
        if total_size > MAX_BUNDLE_TOTAL_BYTES:
            raise ValueError(f"bundle total exceeds 50 MB limit ({total_size / 1024 / 1024:.1f} MB)")

        # Download — use blob API for files > 1 MB (Contents API limit)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        blob_sha = entry.get("sha", "") if size > 1_000_000 else ""
        content = _download_file_raw(owner, repo, ref, full_path, blob_sha=blob_sha)
        resolved.write_bytes(content)
        manifest.append({"path": rel_path, "size": len(content)})

    return manifest


def _download_remote_file_map(
    owner: str,
    repo: str,
    ref: str,
    tree_entries: list[dict[str, Any]],
    *,
    skill_md: str,
) -> dict[str, bytes]:
    """Download one bounded package into memory without touching the database."""
    blob_entries = [entry for entry in tree_entries if entry.get("type") == "blob"]
    if len(blob_entries) > _MAX_REMOTE_FILES:
        raise ValueError(f"remote package is incompatible: exceeds {_MAX_REMOTE_FILES} file limit")
    if not any(str(entry.get("path") or "") == "SKILL.md" for entry in blob_entries):
        raise ValueError("remote package is missing SKILL.md")

    file_map: dict[str, bytes] = {"SKILL.md": skill_md.encode("utf-8")}
    total_size = len(file_map["SKILL.md"])
    for entry in blob_entries:
        rel_path = str(entry.get("path") or "")
        if rel_path == "SKILL.md":
            continue
        path = PurePosixPath(rel_path)
        if (
            not rel_path
            or path.is_absolute()
            or any(part in {"", ".", ".."} for part in path.parts)
        ):
            raise ValueError(f"invalid remote package path: {rel_path}")
        declared_size = int(entry.get("size") or 0)
        if declared_size < 0 or declared_size > MAX_SINGLE_FILE_BYTES:
            raise ValueError(f"remote package is incompatible: file '{rel_path}' exceeds per-file size limit")
        if total_size + declared_size > MAX_BUNDLE_TOTAL_BYTES:
            raise ValueError("remote package is incompatible: exceeds total size limit")
        full_path = str(entry.get("full_path") or "")
        if not full_path:
            raise ValueError(f"remote package tree is missing full path: {rel_path}")
        blob_sha = str(entry.get("sha") or "") if declared_size > 1_000_000 else ""
        payload = _download_file_raw(owner, repo, ref, full_path, blob_sha=blob_sha)
        if len(payload) > MAX_SINGLE_FILE_BYTES:
            raise ValueError(f"remote package is incompatible: file '{rel_path}' exceeds per-file size limit")
        total_size += len(payload)
        if total_size > MAX_BUNDLE_TOTAL_BYTES:
            raise ValueError("remote package is incompatible: exceeds total size limit")
        file_map[rel_path] = payload
    return file_map


def _remote_pack_format(file_map: dict[str, bytes], *, is_bundle: bool) -> str:
    manifest: dict[str, Any] = {}
    raw_manifest = file_map.get("skill.pkg.json")
    if raw_manifest:
        try:
            parsed = json.loads(raw_manifest.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("skill.pkg.json is not valid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("skill.pkg.json must be a JSON object")
        manifest = parsed
    explicit = str(manifest.get("pack_format") or "").strip()
    if explicit:
        return explicit
    if detect_general_workflow_v2_package(file_map):
        return "general_workflow_v2"
    return "agent_skill_bundle" if is_bundle else "skill_md"


def fetch_remote_skill_package(
    source: RemoteSkillSource,
    *,
    personal_import: bool = True,
) -> RemotePackageBundle:
    """Fetch and inspect one pinned GitHub package without database side effects."""
    owner = str(source.owner or "").strip()
    repo = str(source.repo or "").strip().removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", owner):
        raise ValueError("invalid GitHub owner")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo):
        raise ValueError("invalid GitHub repository")
    skill_path = _validate_skill_path(source.skill_path)
    prefix = str(source.source_prefix or "").strip().strip("/")
    if prefix and (prefix.startswith("/") or ".." in PurePosixPath(prefix).parts):
        raise ValueError("invalid GitHub source prefix")
    requested_ref = str(source.requested_ref or "").strip()
    if not requested_ref or len(requested_ref) > 200 or any(char in requested_ref for char in "?#\r\n"):
        raise ValueError("invalid GitHub ref")
    source_branch = requested_ref
    if requested_ref == "__default__":
        repo_meta = _github_get(f"{_GITHUB_API}/repos/{owner}/{repo}")
        source_branch = str(repo_meta.get("default_branch") or "").strip()
        if not source_branch:
            raise ValueError("GitHub repository default branch is unavailable")
    if source.requested_ref_is_pinned or re.fullmatch(r"[0-9a-fA-F]{40}", source_branch):
        resolved_ref = source_branch
    elif personal_import:
        # Personal packages are always materialized against an immutable commit.
        # GitHub's commits endpoint accepts both branch and tag names, unlike the
        # branch-only endpoint retained for the legacy admin import contract.
        resolved_ref = _resolve_ref_sha(owner, repo, source_branch)
    else:
        resolved_ref = _resolve_branch_sha(owner, repo, source_branch)
    full_path = _build_skill_md_path(prefix, skill_path)
    content = _download_skill_md(owner, repo, resolved_ref, full_path)
    meta, body = _parse_frontmatter(content)
    _validate_frontmatter(meta)
    if _infer_execution_profile(meta) == "medical_strict":
        raise ValueError("medical_strict skills cannot be imported from external sources")

    tree_entries = _get_skill_dir_tree(owner, repo, resolved_ref, prefix, skill_path)
    bundle_info = _detect_bundle(tree_entries)
    if personal_import:
        file_map = _download_remote_file_map(
            owner,
            repo,
            resolved_ref,
            tree_entries,
            skill_md=content,
        )
        script_contents = {
            path: payload.decode("utf-8", errors="replace")
            for path, payload in file_map.items()
            if path.startswith("scripts/") and PurePosixPath(path).suffix in _SCANNABLE_SCRIPT_EXTS
        }
        pack_format = _remote_pack_format(
            file_map,
            is_bundle=bool(bundle_info.get("is_bundle")),
        )
    else:
        # Preserve the established admin-market import contract. It scans only
        # executable sources here, then uses the legacy bundle downloader and
        # its existing size limits without the personal stage's 256-file cap or
        # a repository-controlled pack_format.
        file_map = {"SKILL.md": content.encode("utf-8")}
        script_contents: dict[str, str] = {}
        for entry in tree_entries:
            rel_path = str(entry.get("path") or "")
            if (
                entry.get("type") == "blob"
                and rel_path.startswith("scripts/")
                and PurePosixPath(rel_path).suffix in _SCANNABLE_SCRIPT_EXTS
            ):
                declared_size = int(entry.get("size") or 0)
                blob_sha = str(entry.get("sha") or "") if declared_size > 1_000_000 else ""
                raw = _download_file_raw(
                    owner,
                    repo,
                    resolved_ref,
                    str(entry.get("full_path") or ""),
                    blob_sha=blob_sha,
                )
                script_contents[rel_path] = raw.decode("utf-8", errors="replace")
        pack_format = "agent_skill_bundle" if bool(bundle_info.get("is_bundle")) else "skill_md"
    compatibility_report = scan_bundle(
        content,
        tree_entries,
        script_contents=script_contents,
        **_build_scan_kwargs(meta),
    )
    qualified_path = _build_qualified_path(prefix, skill_path)
    source_repo = f"{owner}/{repo}"
    canonical_source_ref = f"github:{source_repo}:{qualified_path}@{resolved_ref}"
    return RemotePackageBundle(
        canonical_source_ref=canonical_source_ref,
        resolved_ref=resolved_ref,
        source_repo=source_repo,
        source_path=qualified_path,
        source_branch=source_branch,
        skill_path=skill_path,
        content=content,
        frontmatter=meta,
        body=body,
        tree_entries=tree_entries,
        file_map=file_map,
        bundle_info=bundle_info,
        compatibility_report=compatibility_report,
        pack_format=pack_format,
    )


def _get_storage_root() -> Path:
    """Get bundle storage root directory."""
    settings = get_settings()
    root = Path(getattr(settings, "storage_root", "storage"))
    return root / "bundles"


# ─── Preview ────────────────────────────────────────────────────────


def preview_skill(source_id: str, skill_path: str) -> dict[str, Any]:
    """Preview a SKILL.md: frontmatter + body excerpt + compatibility preview."""
    skill_path = _validate_skill_path(skill_path)
    cfg = _get_source(source_id)
    resolved_ref = _resolve_branch_sha(cfg.owner, cfg.repo, cfg.branch)

    prefix = cfg.path.strip("/")
    full_path = _build_skill_md_path(prefix, skill_path)
    content = _download_skill_md(cfg.owner, cfg.repo, resolved_ref, full_path)
    meta, body = _parse_frontmatter(content)

    # Get directory tree for bundle detection
    tree_entries = _get_skill_dir_tree(cfg.owner, cfg.repo, resolved_ref, prefix, skill_path)
    bundle_info = _detect_bundle(tree_entries)

    # Tree-only compatibility scan (no script contents)
    compat_report = scan_bundle(content, tree_entries, script_contents={}, **_build_scan_kwargs(meta))

    bundle_summary = None
    if bundle_info["is_bundle"]:
        bundle_summary = {
            "file_count": bundle_info["file_count"],
            "has_scripts": bundle_info["has_scripts"],
            "has_references": bundle_info["has_references"],
            "has_assets": bundle_info["has_assets"],
        }

    return GitHubPreviewResponse(
        skill_path=skill_path,
        resolved_ref=resolved_ref,
        frontmatter=meta,
        body_preview=body[:500],
        raw_size=len(content),
        is_bundle=bundle_info["is_bundle"],
        compatibility_preview={
            "preliminary": True,
            **asdict(compat_report),
        },
        bundle_summary=bundle_summary,
        missing_dependencies=compat_report.missing_dependencies or None,
    ).model_dump()


# ─── Import (rewritten for bundle support) ──────────────────────────


def import_skill_from_github(
    conn,
    *,
    source_id: str,
    skill_path: str,
    pin_ref: Optional[str] = None,
    runtime_mode: Optional[str] = None,
    auto_publish: bool = True,
    user_id: str | None = None,
    department_id: str | None = None,
) -> dict[str, Any]:
    """Full import pipeline with bundle support.

    Three-phase flow:
    - Phase A: Network I/O + validation (no DB transaction)
    - Phase B: Short DB transaction (always draft state)
    - Phase C: Post-commit operations (finalize, preflight, auto_publish)
    """
    skill_path = _validate_skill_path(skill_path)
    cfg = _get_source(source_id)

    # ── Phase A: Pre-checks + Download ──────────────────────────────

    # A1: Check for existing listing (duplicate detection)
    source_repo = f"{cfg.owner}/{cfg.repo}"
    prefix = cfg.path.strip("/")
    qualified_path = _build_qualified_path(prefix, skill_path)
    existing = fetch_one(
        conn,
        """SELECT listing_id, source_path, extra_meta_json FROM skill_market_listings
           WHERE source_type = 'github' AND source_repo = %s AND source_path = %s""",
        (source_repo, qualified_path),
    )
    if existing:
        existing_meta = _load_listing_extra_meta(existing)
        existing_source_id = str(existing_meta.get("github_source_id") or "").strip()
        if existing_source_id and existing_source_id != cfg.source_id:
            raise ValueError(
                "github source already imported under a different source configuration"
            )
        if not existing_source_id:
            ambiguous_configs = [
                candidate
                for candidate in _parse_sources().values()
                if f"{candidate.owner}/{candidate.repo}" == source_repo
                and candidate.path.strip("/") == prefix
            ]
            if len(ambiguous_configs) > 1:
                raise ValueError(
                    "existing github listing is ambiguous across multiple source configs"
                )
        # Existing listing → delegate to refresh (preserve pin_ref and auto_publish)
        refresh_result = refresh_from_source(
            conn, existing["listing_id"],
            runtime_mode=runtime_mode,
            pin_ref=pin_ref,
        )
        auto_publish_failed = False
        auto_publish_failure_reason = None
        # Honor auto_publish on refresh if the caller requested it
        if auto_publish and not refresh_result.get("auto_publish_failed"):
            try:
                from app.services.skill_service import publish_listing
                publish_listing(conn, existing["listing_id"], version_id=refresh_result.get("version_id"))
                conn.commit()
            except Exception as exc:
                logger.warning("auto_publish on refresh failed: %s", exc)
                conn.rollback()
                auto_publish_failed = True
                auto_publish_failure_reason = str(exc)
        else:
            auto_publish_failed = refresh_result.get("auto_publish_failed", False)
            auto_publish_failure_reason = refresh_result.get("auto_publish_failure_reason")
        # Re-read listing to get skill_id
        listing_row = fetch_one(conn,
            "SELECT skill_id FROM skill_market_listings WHERE listing_id = %s",
            (existing["listing_id"],))
        return GitHubImportResult(
            skill_id=listing_row["skill_id"] if listing_row else "",
            version_id=refresh_result.get("version_id", ""),
            listing_id=existing["listing_id"],
            package_id=refresh_result.get("package_id"),
            source_repo=source_repo,
            source_path=qualified_path,
            source_ref=refresh_result.get("source_ref", ""),
            compatibility_status=refresh_result.get("compatibility_status", ""),
            suggested_runtime_mode=refresh_result.get("suggested_runtime_mode", "default"),
            suggested_execution_protocol=refresh_result.get("suggested_execution_protocol", "code_block_v1"),
            runtime_mode=refresh_result.get("runtime_mode", "default"),
            execution_protocol=refresh_result.get("execution_protocol", "code_block_v1"),
            pack_format=refresh_result.get("pack_format", "markdown_skill"),
            is_bundle=refresh_result.get("is_bundle", False),
            auto_publish_failed=auto_publish_failed,
            auto_publish_failure_reason=auto_publish_failure_reason,
            post_commit_error=refresh_result.get("post_commit_error"),
        ).model_dump()

    # A2: Pre-generate IDs
    skill_id = str(uuid.uuid4())
    version_id = str(uuid.uuid4())
    listing_id = str(uuid.uuid4())

    # A3-A7: shared, database-free remote fetch/parse boundary.  The personal
    # stage path calls this same function but never enters the listing/publish
    # orchestration below.
    remote_bundle = fetch_remote_skill_package(
        RemoteSkillSource(
            owner=cfg.owner,
            repo=cfg.repo,
            requested_ref=pin_ref or cfg.branch,
            skill_path=skill_path,
            source_prefix=prefix,
            source_id=cfg.source_id,
            requested_ref_is_pinned=bool(pin_ref),
        ),
        personal_import=False,
    )
    resolved_ref = remote_bundle.resolved_ref
    content = remote_bundle.content
    meta = dict(remote_bundle.frontmatter)
    body = remote_bundle.body
    tree_entries = remote_bundle.tree_entries
    bundle_info = remote_bundle.bundle_info
    is_bundle = bundle_info["is_bundle"]
    has_scripts = bundle_info["has_scripts"]
    compat_report = remote_bundle.compatibility_report
    if compat_report.status == "incompatible":
        raise ValueError(
            f"skill is incompatible: {'; '.join(compat_report.notes)}"
        )

    # A8: Runtime mode resolution
    effective_mode = validate_runtime_override(compat_report.suggested_runtime_mode, runtime_mode)

    # A9: Download bundle files to .tmp
    tmp_dir: Optional[Path] = None
    if is_bundle:
        storage_root = _get_storage_root()
        tmp_dir = storage_root / ".tmp" / version_id
        _download_bundle_files(
            cfg.owner,
            cfg.repo,
            resolved_ref,
            tree_entries,
            tmp_dir,
        )

    # Build agent policy
    frontmatter_policy = meta.get("agent_policy")
    agent_policy = _build_agent_policy(
        has_scripts=has_scripts,
        runtime_mode=effective_mode,
        frontmatter_policy=frontmatter_policy,
    )

    pack_format = "agent_skill_bundle" if is_bundle else "skill_md"
    skill_name = str(meta["name"]).strip()[:120]
    skill_code = _generate_skill_code(skill_name, skill_path)
    version_label = f"import-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"

    extra_meta: dict[str, Any] = {}
    if meta.get("author"):
        extra_meta["author"] = str(meta["author"])
    if meta.get("license"):
        extra_meta["license"] = str(meta["license"])
    extra_meta = _merge_source_meta(extra_meta, cfg, skill_path)

    # Pass department_id from caller into meta for INSERT
    if department_id:
        meta["department_id"] = department_id

    # ── Phase B: DB Write (short transaction, always draft) ─────────
    now = utc_now_iso()

    try:
        # B1: INSERT skill (with department_id from caller)
        _dept_id = meta.get("department_id")
        execute(
            conn,
            """INSERT INTO skills
               (skill_id, skill_name, skill_code, skill_category,
                applicable_review_type, status, execution_profile,
                updated_by, owner_user_id, visibility_scope, department_id,
                created_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, 'draft', 'general_flexible', %s, %s, %s, %s, %s, %s)""",
            (
                skill_id, skill_name, skill_code,
                str(meta.get("category", "general")),
                str(meta.get("review_type", "general")),
                user_id or "admin",
                user_id or "admin",
                "user",
                _dept_id,
                now, now,
            ),
        )

        # B2: Save SKILL.md for export round-trip under managed file storage.
        skill_md_file = _persist_skill_md_file_entry(conn, content=content, uploaded_by=user_id or "admin")
        skill_md_path = skill_md_file["stored_path"]
        skill_md_file_id = skill_md_file["file_id"]

        # B3: INSERT skill_version
        bundle_root = str(tmp_dir) if tmp_dir else None
        bundle_status = "staging" if is_bundle else None
        runtime_status = "pending" if effective_mode == "deep_agent" else None
        package_id = create_skill_package(
            conn,
            owner_user_id=user_id or "admin",
            source_type="github",
            source_ref=resolved_ref,
            source_repo=source_repo,
            source_path=qualified_path,
            source_branch=cfg.branch,
            source_commit_sha=resolved_ref,
            pack_format=pack_format,
            bundle_root_path=bundle_root,
            manifest=_build_package_manifest(
                skill_name=skill_name,
                skill_path=qualified_path,
                resolved_ref=resolved_ref,
                is_bundle=is_bundle,
                has_scripts=has_scripts,
                pack_format=pack_format,
            ),
            file_manifest=_build_file_manifest(tree_entries),
            compatibility_status=compat_report.status,
            compatibility_report=asdict(compat_report),
            import_status="materialized",
            materialized_skill_id=skill_id,
            materialized_version_id=version_id,
        )
        execution_protocol = (
            "tool_runtime_v1"
            if effective_mode == "deep_agent"
            and compat_report.suggested_execution_protocol == "tool_runtime_v1"
            else "code_block_v1"
        )

        # Compute pattern metadata
        from app.skills_runtime.skillmd_parser import normalize_skill_meta
        _md_section = meta.get("metadata", {}) if isinstance(meta.get("metadata"), dict) else {}
        _import_skill_meta = normalize_skill_meta(
            declared_raw=_md_section.get("patterns") or _md_section.get("pattern"),
            frontmatter=meta,
            body=body,
            source_type="frontmatter",
        )

        execute(
            conn,
            """INSERT INTO skill_versions
               (skill_version_id, skill_id, version_label, clinical_intent,
                logic_notes, contraindication_notes,
                input_schema_json, output_schema_json,
                rule_templates_json, risk_mapping_rules_json,
                compiled_dsl_json, validation_result, validation_messages_json,
                is_published, release_note,
                pack_format, skill_md_path, skill_md_file_id,
                runtime_mode, execution_protocol, agent_policy_json, runtime_status,
                package_id,
                bundle_root_path, source_ref,
                compatibility_status, compatibility_report_json,
                origin_listing_id, bundle_status,
                created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                version_id, skill_id, version_label,
                str(meta.get("description", "")),
                content,  # logic_notes = full SKILL.md content
                None,
                dumps_json({"source": "skill_md"}),
                dumps_json({"skill_meta": _import_skill_meta}),
                dumps_json([]),
                dumps_json([]),
                dumps_json({"rules": [], "compile_meta": {"general_skill": True}}),
                "pass",
                dumps_json([]),
                0,  # is_published = 0 (always draft in Phase B)
                None,
                pack_format,
                skill_md_path,
                skill_md_file_id,
                effective_mode,
                execution_protocol,
                dumps_json(agent_policy),
                runtime_status,
                package_id,
                bundle_root,
                resolved_ref,
                compat_report.status,
                dumps_json(asdict(compat_report)),
                listing_id,  # origin_listing_id
                bundle_status,
                now,
            ),
        )

        # B3: INSERT listing (always draft, version_id=NULL)
        tags_json = dumps_json(meta.get("tags", []) if isinstance(meta.get("tags"), list) else [])
        execute(
            conn,
            """INSERT INTO skill_market_listings
               (listing_id, skill_id, version_id, publisher_id, source_type,
                source_repo, source_path, source_ref,
                status, trust_level, display_name, display_description, tags,
                install_count, extra_meta_json,
                compatibility_status, compatibility_report_json,
                latest_imported_version_id,
                created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s,%s)""",
            (
                listing_id, skill_id,
                None,  # version_id = NULL (no published version yet)
                "system", "github",
                source_repo, qualified_path, None,  # listing source_ref = NULL
                "draft", "untrusted",
                str(meta.get("name", skill_path)),
                str(meta.get("description", "")),
                tags_json,
                dumps_json(extra_meta) if extra_meta else None,
                None,  # listing compatibility_status = NULL
                None,  # listing compatibility_report_json = NULL
                version_id,  # latest_imported_version_id
                now, now,
            ),
        )

        conn.commit()
    except Exception:
        conn.rollback()
        # Clean up tmp dir on DB failure
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    # ── Phase C: Post-commit operations ─────────────────────────────
    auto_publish_failed = False
    auto_publish_failure_reason = None

    # C1: Bundle finalize (two-phase rename)
    if is_bundle and tmp_dir:
        try:
            final_dir = _get_storage_root() / skill_id / version_id
            final_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp_dir), str(final_dir))

            # Update to ready
            execute(
                conn,
                """UPDATE skill_versions
                   SET bundle_root_path = %s, bundle_status = 'ready'
                   WHERE skill_version_id = %s""",
                (str(final_dir), version_id),
            )
            update_skill_package_materialization(
                conn,
                package_id,
                bundle_root_path=str(final_dir),
            )
            conn.commit()
        except Exception as exc:
            logger.error("bundle finalize failed for %s: %s", version_id, exc)
            try:
                execute(
                    conn,
                    """UPDATE skill_versions
                       SET bundle_status = 'import_failed'
                       WHERE skill_version_id = %s""",
                    (version_id,),
                )
                conn.commit()
            except Exception:
                conn.rollback()
            auto_publish_failed = True
            auto_publish_failure_reason = f"bundle finalize failed: {exc}"

    # C2: Deep agent preflight
    if effective_mode == "deep_agent":
        try:
            from app.services.skill_service import _run_deep_agent_preflight
            version_row = fetch_one(
                conn,
                "SELECT * FROM skill_versions WHERE skill_version_id = %s",
                (version_id,),
            )
            if version_row:
                status, error = _run_deep_agent_preflight(conn, version_id, version_row)
                conn.commit()
                if status != "ready":
                    auto_publish_failed = True
                    auto_publish_failure_reason = f"preflight failed: {error}"
        except Exception as exc:
            logger.error("preflight error for %s: %s", version_id, exc)
            auto_publish_failed = True
            auto_publish_failure_reason = f"preflight error: {exc}"

    # C3: Auto-publish promotion (only if everything succeeded)
    if auto_publish and not auto_publish_failed:
        try:
            from app.services.skill_service import publish_listing
            publish_listing(conn, listing_id, version_id=version_id)
            conn.commit()
        except Exception as exc:
            logger.error("auto_publish failed for %s: %s", listing_id, exc)
            conn.rollback()
            auto_publish_failed = True
            auto_publish_failure_reason = f"publish failed: {exc}"

    return GitHubImportResult(
        skill_id=skill_id,
        version_id=version_id,
        listing_id=listing_id,
        package_id=package_id,
        source_repo=source_repo,
        source_path=qualified_path,
        source_ref=resolved_ref,
        compatibility_status=compat_report.status,
        suggested_runtime_mode=compat_report.suggested_runtime_mode,
        suggested_execution_protocol=compat_report.suggested_execution_protocol,
        runtime_mode=effective_mode,
        execution_protocol=execution_protocol,
        pack_format=pack_format,
        is_bundle=is_bundle,
        auto_publish_failed=auto_publish_failed,
        auto_publish_failure_reason=auto_publish_failure_reason,
        post_commit_error=auto_publish_failure_reason if auto_publish_failure_reason else None,
        required_dependencies=compat_report.required_dependencies or None,
        missing_dependencies=compat_report.missing_dependencies or None,
    ).model_dump()


# ─── Refresh ────────────────────────────────────────────────────────


def refresh_from_source(
    conn,
    listing_id: str,
    *,
    runtime_mode: Optional[str] = None,
    pin_ref: Optional[str] = None,
) -> dict[str, Any]:
    """Refresh a listing from its GitHub source, creating a new version."""
    listing = fetch_one(
        conn,
        "SELECT * FROM skill_market_listings WHERE listing_id = %s",
        (listing_id,),
    )
    if not listing:
        raise ValueError(f"listing not found: {listing_id}")
    if listing.get("source_type") != "github":
        raise ValueError("can only refresh github-sourced listings")

    source_repo = listing["source_repo"]
    skill_id = listing["skill_id"]

    # Determine base version for inheritance
    base_version_id = listing.get("version_id") or listing.get("latest_imported_version_id")
    base_version = None
    if base_version_id:
        base_version = fetch_one(
            conn,
            "SELECT * FROM skill_versions WHERE skill_version_id = %s",
            (base_version_id,),
        )

    # Parse source_repo into owner/repo
    parts = source_repo.split("/")
    if len(parts) != 2:
        raise ValueError(f"invalid source_repo format: {source_repo}")
    owner, repo = parts

    sources = _parse_sources()
    cfg, branch, prefix = _resolve_listing_source_cfg(listing, sources=sources)
    skill_path = _resolve_listing_skill_path(listing, prefix)
    resolved_ref = pin_ref or _resolve_branch_sha(owner, repo, branch)

    # Download SKILL.md
    full_path = _build_skill_md_path(prefix, skill_path)
    content = _download_skill_md(owner, repo, resolved_ref, full_path)
    meta, body = _parse_frontmatter(content)
    _validate_frontmatter(meta)

    ep = _infer_execution_profile(meta)
    if ep == "medical_strict":
        raise ValueError("medical_strict skills cannot be imported from external sources")

    # Get tree and detect bundle
    tree_entries = _get_skill_dir_tree(owner, repo, resolved_ref, prefix, skill_path)
    bundle_info = _detect_bundle(tree_entries)
    is_bundle = bundle_info["is_bundle"]
    has_scripts = bundle_info["has_scripts"]

    # Download scripts for content-aware scan
    script_contents: dict[str, str] = {}
    if has_scripts:
        for entry in tree_entries:
            if entry.get("type") != "blob":
                continue
            rel = entry.get("path", "")
            if rel.startswith("scripts/") and PurePosixPath(rel).suffix in _SCANNABLE_SCRIPT_EXTS:
                sha = entry.get("sha", "") if entry.get("size", 0) > 1_000_000 else ""
                raw = _download_file_raw(owner, repo, resolved_ref, entry["full_path"], blob_sha=sha)
                script_contents[rel] = raw.decode("utf-8", errors="replace")

    # Compatibility scan
    compat_report = scan_bundle(content, tree_entries, script_contents=script_contents, **_build_scan_kwargs(meta))
    if compat_report.status == "incompatible":
        raise ValueError(f"skill is incompatible: {'; '.join(compat_report.notes)}")

    # Runtime mode inheritance
    base_mode = base_version.get("runtime_mode", "default") if base_version else "default"
    if runtime_mode is None:
        # Inherit from base version
        effective_mode = base_mode
        # Check for conflict: scan suggests upgrade but we're inheriting non-upgraded
        if compat_report.suggested_runtime_mode == "deep_agent" and effective_mode == "default":
            raise RuntimeUpgradeRequired(
                "Skill requires deep_agent runtime mode",
                suggested_runtime_mode=compat_report.suggested_runtime_mode,
            )
    else:
        effective_mode = validate_runtime_override(compat_report.suggested_runtime_mode, runtime_mode)

    # Build agent policy with inheritance
    base_policy_raw = base_version.get("agent_policy_json") if base_version else None
    base_policy = None
    if base_policy_raw:
        try:
            base_policy = json.loads(base_policy_raw) if isinstance(base_policy_raw, str) else base_policy_raw
        except (json.JSONDecodeError, TypeError):
            pass

    agent_policy = _build_agent_policy(
        has_scripts=has_scripts,
        runtime_mode=effective_mode,
        frontmatter_policy=meta.get("agent_policy"),
        base_policy=base_policy,
    )

    # Download bundle files
    version_id = str(uuid.uuid4())
    tmp_dir: Optional[Path] = None
    if is_bundle:
        storage_root = _get_storage_root()
        tmp_dir = storage_root / ".tmp" / version_id
        _download_bundle_files(owner, repo, resolved_ref, tree_entries, tmp_dir)

    pack_format = "agent_skill_bundle" if is_bundle else "skill_md"
    version_label = f"refresh-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    now = utc_now_iso()

    # DB write
    try:
        # Save SKILL.md for export round-trip under managed file storage.
        skill_md_file = _persist_skill_md_file_entry(
            conn,
            content=content,
            uploaded_by=str(listing.get("publisher_id") or "system"),
        )
        skill_md_path = skill_md_file["stored_path"]
        skill_md_file_id = skill_md_file["file_id"]

        bundle_root = str(tmp_dir) if tmp_dir else None
        bundle_status = "staging" if is_bundle else None
        runtime_status = "pending" if effective_mode == "deep_agent" else None
        package_id = create_skill_package(
            conn,
            owner_user_id=str(listing.get("publisher_id") or "system"),
            source_type="github",
            source_ref=resolved_ref,
            source_repo=owner + "/" + repo,
            source_path=str(listing.get("source_path") or skill_path),
            source_branch=branch,
            source_commit_sha=resolved_ref,
            pack_format=pack_format,
            bundle_root_path=bundle_root,
            manifest=_build_package_manifest(
                skill_name=str(listing.get("display_name") or skill_id),
                skill_path=str(listing.get("source_path") or skill_path),
                resolved_ref=resolved_ref,
                is_bundle=is_bundle,
                has_scripts=has_scripts,
                pack_format=pack_format,
            ),
            file_manifest=_build_file_manifest(tree_entries),
            compatibility_status=compat_report.status,
            compatibility_report=asdict(compat_report),
            import_status="materialized",
            materialized_skill_id=skill_id,
            materialized_version_id=version_id,
        )
        execution_protocol = (
            "tool_runtime_v1"
            if effective_mode == "deep_agent"
            and compat_report.suggested_execution_protocol == "tool_runtime_v1"
            else "code_block_v1"
        )

        # Compute pattern metadata (refresh)
        from app.skills_runtime.skillmd_parser import normalize_skill_meta
        _md_section_r = meta.get("metadata", {}) if isinstance(meta.get("metadata"), dict) else {}
        _refresh_skill_meta = normalize_skill_meta(
            declared_raw=_md_section_r.get("patterns") or _md_section_r.get("pattern"),
            frontmatter=meta,
            body=body,
            source_type="frontmatter",
        )

        execute(
            conn,
            """INSERT INTO skill_versions
               (skill_version_id, skill_id, version_label, clinical_intent,
                logic_notes, contraindication_notes,
                input_schema_json, output_schema_json,
                rule_templates_json, risk_mapping_rules_json,
                compiled_dsl_json, validation_result, validation_messages_json,
                is_published, release_note,
                pack_format, skill_md_path, skill_md_file_id,
                runtime_mode, execution_protocol, agent_policy_json, runtime_status,
                package_id,
                bundle_root_path, source_ref,
                compatibility_status, compatibility_report_json,
                origin_listing_id, bundle_status,
                created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                version_id, skill_id, version_label,
                str(meta.get("description", "")),
                content,
                None,
                dumps_json({"source": "skill_md"}),
                dumps_json({"skill_meta": _refresh_skill_meta}),
                dumps_json([]),
                dumps_json([]),
                dumps_json({"rules": [], "compile_meta": {"general_skill": True}}),
                "pass",
                dumps_json([]),
                0,  # is_published = 0
                None,
                pack_format,
                skill_md_path,
                skill_md_file_id,
                effective_mode,
                execution_protocol,
                dumps_json(agent_policy),
                runtime_status,
                package_id,
                bundle_root,
                resolved_ref,
                compat_report.status,
                dumps_json(asdict(compat_report)),
                listing_id,  # origin_listing_id
                bundle_status,
                now,
            ),
        )

        # Update listing.latest_imported_version_id only
        execute(
            conn,
            """UPDATE skill_market_listings
               SET latest_imported_version_id = %s,
                   extra_meta_json = %s,
                   updated_at = %s
               WHERE listing_id = %s""",
            (
                version_id,
                dumps_json(
                    _merge_source_meta(_load_listing_extra_meta(listing), cfg, skill_path)
                    if cfg
                    else _load_listing_extra_meta(listing)
                ),
                now,
                listing_id,
            ),
        )

        conn.commit()
    except Exception:
        conn.rollback()
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    # Post-commit: finalize + preflight
    post_commit_error = None
    if is_bundle and tmp_dir:
        try:
            final_dir = _get_storage_root() / skill_id / version_id
            final_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp_dir), str(final_dir))
            execute(
                conn,
                """UPDATE skill_versions
                   SET bundle_root_path = %s, bundle_status = 'ready'
                   WHERE skill_version_id = %s""",
                (str(final_dir), version_id),
            )
            update_skill_package_materialization(
                conn,
                package_id,
                bundle_root_path=str(final_dir),
            )
            conn.commit()
        except Exception as exc:
            logger.error("bundle finalize failed for refresh %s: %s", version_id, exc)
            post_commit_error = f"bundle_finalize_failed: {exc}"
            try:
                execute(conn, "UPDATE skill_versions SET bundle_status = 'import_failed' WHERE skill_version_id = %s", (version_id,))
                conn.commit()
            except Exception:
                conn.rollback()

    if effective_mode == "deep_agent" and not post_commit_error:
        try:
            from app.services.skill_service import _run_deep_agent_preflight
            version_row = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (version_id,))
            if version_row:
                status, error = _run_deep_agent_preflight(conn, version_id, version_row)
                conn.commit()
                if status != "ready":
                    post_commit_error = f"preflight_failed: {error}"
        except Exception as exc:
            logger.error("preflight error for refresh %s: %s", version_id, exc)
            post_commit_error = f"preflight_failed: {exc}"

    result = {
        "listing_id": listing_id,
        "version_id": version_id,
        "package_id": package_id,
        "source_ref": resolved_ref,
        "compatibility_status": compat_report.status,
        "suggested_runtime_mode": compat_report.suggested_runtime_mode,
        "suggested_execution_protocol": compat_report.suggested_execution_protocol,
        "runtime_mode": effective_mode,
        "execution_protocol": execution_protocol,
        "pack_format": pack_format,
        "is_bundle": is_bundle,
    }
    if post_commit_error:
        result["post_commit_error"] = post_commit_error
    if compat_report.missing_dependencies:
        result["missing_dependencies"] = compat_report.missing_dependencies
    return result


# ─── Helpers ────────────────────────────────────────────────────────


def _generate_skill_code(name: str, skill_path: str) -> str:
    """Generate a unique skill_code from name, with uuid suffix for uniqueness."""
    import re as _re
    base = _re.sub(r"[^a-zA-Z0-9]", "_", name.lower()).strip("_")[:60]
    if not base:
        base = _re.sub(r"[^a-zA-Z0-9]", "_", skill_path.lower()).strip("_")[:60]
    suffix = str(uuid.uuid4())[:8]
    return f"{base}_{suffix}"
