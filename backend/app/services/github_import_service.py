"""GitHub skill import service (PR6).

Handles: source config parsing, GitHub API calls, frontmatter parsing,
and the full import pipeline (download → parse → create_skill → create_listing).
"""
from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any, Optional

import httpx
import yaml

from app.core.config import get_settings
from app.schemas.github_import import (
    GitHubImportResult,
    GitHubPreviewResponse,
    GitHubSkillEntry,
    GitHubSourceConfig,
)
from app.services.market_service import create_listing
from app.services.skill_service import create_skill_from_markdown

logger = logging.getLogger(__name__)

_GITHUB_API = "https://api.github.com"
_MAX_FILE_SIZE = 50 * 1024  # 50 KB
_ALLOWED_EXECUTION_PROFILES = {"medical_strict", "general_flexible"}


# ─── Source config ──────────────────────────────────────────────────


def _parse_sources() -> dict[str, GitHubSourceConfig]:
    """Parse SKILL_MARKET_GITHUB_SOURCES JSON into id-keyed dict."""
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


def get_sources() -> list[dict[str, Any]]:
    """Return configured sources (never expose token)."""
    sources = _parse_sources()
    return [
        {
            "source_id": cfg.source_id,
            "owner": cfg.owner,
            "repo": cfg.repo,
            "branch": cfg.branch,
            "path": cfg.path,
            "label": cfg.label or f"{cfg.owner}/{cfg.repo}",
        }
        for cfg in sources.values()
    ]


def _get_source(source_id: str) -> GitHubSourceConfig:
    sources = _parse_sources()
    if source_id not in sources:
        raise ValueError(f"github source not found: {source_id}")
    return sources[source_id]


# ─── Path validation ────────────────────────────────────────────────


def _validate_skill_path(skill_path: str) -> str:
    """Validate and normalize skill_path. Reject traversal / absolute / empty."""
    raw = skill_path.strip()
    if raw.startswith("/"):
        raise ValueError("skill_path must be relative")
    path = raw.strip("/")
    if not path:
        raise ValueError("skill_path is empty")
    if ".." in path:
        raise ValueError("skill_path must not contain '..'")
    return path


# ─── GitHub API helpers ─────────────────────────────────────────────


def _github_headers() -> dict[str, str]:
    headers: dict[str, str] = {"Accept": "application/vnd.github.v3+json"}
    token = get_settings().github_token
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _github_get(url: str, *, timeout: float = 15.0) -> Any:
    """GET from GitHub API. Raises ValueError on error."""
    if not url.startswith(_GITHUB_API + "/"):
        raise ValueError("unsupported github api host")
    resp = httpx.get(url, headers=_github_headers(), timeout=timeout)
    if resp.status_code == 404:
        raise ValueError(f"github resource not found (404): {url}")
    if resp.status_code == 403:
        raise ValueError(f"GitHub 403 (rate limit or auth): {url}")
    if resp.status_code >= 400:
        raise ValueError(f"GitHub API error {resp.status_code}: {url}")
    return resp.json()


def _resolve_branch_sha(owner: str, repo: str, branch: str) -> str:
    """Resolve branch name to commit SHA."""
    url = f"{_GITHUB_API}/repos/{owner}/{repo}/git/ref/heads/{branch}"
    data = _github_get(url)
    return data["object"]["sha"]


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
    entries: list[dict[str, Any]] = []
    for item in tree:
        if item.get("type") != "blob":
            continue
        path: str = item.get("path", "")
        if not path.endswith("/SKILL.md") and not path.endswith("/skill.md"):
            continue
        if prefix and not path.startswith(prefix + "/"):
            continue
        # skill_path = directory containing SKILL.md, relative to source path
        skill_dir = path.rsplit("/", 1)[0]
        if prefix:
            skill_path = skill_dir[len(prefix) + 1:]
        else:
            skill_path = skill_dir
        if not skill_path:
            continue
        name = skill_path.rsplit("/", 1)[-1]
        entries.append(
            GitHubSkillEntry(skill_path=skill_path, name=name).model_dump()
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
    """Validate required frontmatter fields.

    Only name + description are required (standard SKILL.md format).
    execution_profile is validated only when explicitly declared.
    """
    if not meta.get("name"):
        raise ValueError("frontmatter missing required field: name")
    if not meta.get("description"):
        raise ValueError("frontmatter missing required field: description")

    # Determine effective profile using same logic as skillmd_parser._infer_profile:
    # 1. Explicit execution_profile / pharma-profile
    # 2. Any pharma-* field or review_type → implicit medical_strict
    # 3. Otherwise → general_flexible (no further validation needed)
    explicit_ep = meta.get("execution_profile") or meta.get("pharma-profile")
    if explicit_ep is not None:
        ep = str(explicit_ep).strip()
        if ep not in _ALLOWED_EXECUTION_PROFILES:
            raise ValueError("frontmatter invalid execution_profile: must be medical_strict or general_flexible")
    else:
        # Implicit inference: pharma-* fields or review_type → medical_strict
        has_pharma = any(str(k).startswith("pharma-") for k in meta)
        has_review_type = bool(meta.get("review_type"))
        ep = "medical_strict" if (has_pharma or has_review_type) else None

    # When effective profile is medical_strict, review_type is mandatory
    if ep == "medical_strict":
        rt = meta.get("review_type") or meta.get("pharma-review-type") or ""
        if not rt:
            raise ValueError("frontmatter missing required field: review_type (required for medical_strict)")


# ─── Preview ────────────────────────────────────────────────────────


def preview_skill(source_id: str, skill_path: str) -> dict[str, Any]:
    """Preview a SKILL.md: frontmatter + body excerpt + resolved_ref."""
    skill_path = _validate_skill_path(skill_path)
    cfg = _get_source(source_id)
    resolved_ref = _resolve_branch_sha(cfg.owner, cfg.repo, cfg.branch)

    prefix = cfg.path.strip("/")
    full_path = f"{prefix}/{skill_path}/SKILL.md" if prefix else f"{skill_path}/SKILL.md"
    content = _download_skill_md(cfg.owner, cfg.repo, resolved_ref, full_path)
    meta, body = _parse_frontmatter(content)

    return GitHubPreviewResponse(
        skill_path=skill_path,
        resolved_ref=resolved_ref,
        frontmatter=meta,
        body_preview=body[:500],
        raw_size=len(content),
    ).model_dump()


# ─── Import ─────────────────────────────────────────────────────────


def import_skill_from_github(
    conn,
    *,
    source_id: str,
    skill_path: str,
    pin_ref: Optional[str] = None,
) -> dict[str, Any]:
    """Full import pipeline: download → parse → create skill → create listing."""
    skill_path = _validate_skill_path(skill_path)
    cfg = _get_source(source_id)

    # Resolve ref
    resolved_ref = pin_ref or _resolve_branch_sha(cfg.owner, cfg.repo, cfg.branch)

    # Download
    prefix = cfg.path.strip("/")
    full_path = f"{prefix}/{skill_path}/SKILL.md" if prefix else f"{skill_path}/SKILL.md"
    content = _download_skill_md(cfg.owner, cfg.repo, resolved_ref, full_path)

    # Parse frontmatter
    meta, body = _parse_frontmatter(content)
    _validate_frontmatter(meta)

    # Minimal overrides — profile inference handled by skillmd_parser in create_skill_from_markdown
    overrides: dict[str, Any] = {
        "skill_name": str(meta["name"]).strip()[:120],
    }

    # Create skill + version via markdown pipeline (frontmatter detection + profile routing)
    skill_result = create_skill_from_markdown(
        conn,
        file_name=f"{skill_path.replace('/', '_')}_SKILL.md",
        markdown_text=content,
        overrides=overrides,
    )

    # Create listing with source traceability
    source_repo = f"{cfg.owner}/{cfg.repo}"
    import json as _json
    extra_meta: dict[str, str] = {}
    if meta.get("author"):
        extra_meta["author"] = str(meta["author"])
    if meta.get("license"):
        extra_meta["license"] = str(meta["license"])

    listing_result = create_listing(conn, {
        "skill_id": skill_result["skill_id"],
        "version_id": skill_result["version_id"],
        "source_type": "github",
        "trust_level": "untrusted",
        "source_repo": source_repo,
        "source_path": skill_path,
        "source_ref": resolved_ref,
        "display_name": str(meta.get("name", skill_path)),
        "display_description": str(meta.get("description", "")),
        "tags": meta.get("tags", []) if isinstance(meta.get("tags"), list) else [],
        "extra_meta_json": _json.dumps(extra_meta, ensure_ascii=False) if extra_meta else None,
    })

    return GitHubImportResult(
        skill_id=skill_result["skill_id"],
        version_id=skill_result["version_id"],
        listing_id=listing_result["listing_id"],
        source_repo=source_repo,
        source_path=skill_path,
        source_ref=resolved_ref,
    ).model_dump()
