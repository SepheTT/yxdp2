from __future__ import annotations

import re
import shutil
from dataclasses import asdict
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

from app.core.config import get_settings
from app.core.database import execute
from app.services.github_import_service import (
    RemotePackageBundle,
    RemoteSkillSource,
    _build_file_manifest,
    fetch_remote_skill_package,
)
from app.services.local_skill_package_service import persist_skill_package_files
from app.services.skill_package_service import (
    create_skill_package,
    find_personal_package_by_canonical_source,
    get_skill_package,
    update_skill_package_materialization,
)


_SUPPORTED_HOSTS = {"github.com", "raw.githubusercontent.com", "clawhub.ai"}
_MAX_SOURCE_URL_LENGTH = 4096
_GITHUB_PART = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def _clean_path_parts(path: str) -> list[str]:
    decoded = unquote(path or "")
    parts = [part for part in decoded.split("/") if part]
    if any(part in {".", ".."} or "\\" in part for part in parts):
        raise ValueError("remote source path is invalid")
    return parts


def _github_identity(owner: str, repo: str) -> tuple[str, str]:
    normalized_repo = repo.removesuffix(".git")
    if not _GITHUB_PART.fullmatch(owner) or not _GITHUB_PART.fullmatch(normalized_repo):
        raise ValueError("remote GitHub repository identity is invalid")
    return owner, normalized_repo


def parse_supported_remote_source(source_url: str) -> RemoteSkillSource:
    """Map supported public URLs to a GitHub API source without fetching the URL."""
    raw = str(source_url or "").strip()
    if not raw:
        raise ValueError("url is required")
    if len(raw) > _MAX_SOURCE_URL_LENGTH:
        raise ValueError("remote URL is too long")
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ValueError("only HTTPS remote URLs are supported")
    if parsed.username or parsed.password:
        raise ValueError("remote URL credentials are not allowed")
    host = str(parsed.hostname or "").lower()
    if host not in _SUPPORTED_HOSTS:
        raise ValueError("remote source host is not supported")
    if parsed.port not in (None, 443):
        raise ValueError("remote source port is not supported")
    if parsed.fragment or parsed.query:
        raise ValueError("remote source query and fragment are not supported")
    parts = _clean_path_parts(parsed.path)

    if host == "clawhub.ai":
        if len(parts) != 2:
            raise ValueError("unsupported ClawHub URL")
        author, skill = parts
        return RemoteSkillSource(
            owner="FreedomIntelligence",
            repo="OpenClaw-Medical-Skills",
            requested_ref="main",
            skill_path=f"skills/{author}/{skill}",
            source_id="clawhub",
        )

    if host == "raw.githubusercontent.com":
        if len(parts) < 5 or parts[-1].lower() != "skill.md":
            raise ValueError("raw GitHub URL must point to SKILL.md")
        owner, repo = _github_identity(parts[0], parts[1])
        ref = parts[2]
        skill_parts = parts[3:-1]
        return RemoteSkillSource(
            owner=owner,
            repo=repo,
            requested_ref=ref,
            skill_path="/".join(skill_parts) if skill_parts else ".",
            source_id=f"{owner}/{repo}",
        )

    if len(parts) < 2:
        raise ValueError("unsupported GitHub URL")
    owner, repo = _github_identity(parts[0], parts[1])
    if len(parts) == 2:
        return RemoteSkillSource(
            owner=owner,
            repo=repo,
            requested_ref="__default__",
            skill_path=".",
            source_id=f"{owner}/{repo}",
        )
    route = parts[2]
    if route not in {"tree", "blob"} or len(parts) < 5:
        raise ValueError("GitHub URL must point to a repository, directory, or SKILL.md")
    ref = parts[3]
    target_parts = parts[4:]
    if route == "blob":
        if target_parts[-1].lower() != "skill.md":
            raise ValueError("GitHub blob URL must point to SKILL.md")
        target_parts = target_parts[:-1]
    if not target_parts and route == "tree":
        skill_path = "."
    else:
        skill_path = "/".join(target_parts) if target_parts else "."
    return RemoteSkillSource(
        owner=owner,
        repo=repo,
        requested_ref=ref,
        skill_path=skill_path,
        source_id=f"{owner}/{repo}",
    )


def _stage_manifest(bundle: RemotePackageBundle) -> dict[str, Any]:
    report = bundle.compatibility_report
    return {
        "entry": "SKILL.md",
        "source": "remote_personal",
        "canonical_source_ref": bundle.canonical_source_ref,
        "resolved_ref": bundle.resolved_ref,
        "skill_name": str(bundle.frontmatter.get("name") or "Untitled Skill")[:120],
        "description": str(bundle.frontmatter.get("description") or "")[:500],
        "pack_format": bundle.pack_format,
        "is_bundle": bool(bundle.bundle_info.get("is_bundle")),
        "suggested_runtime_mode": report.suggested_runtime_mode,
        "suggested_execution_protocol": report.suggested_execution_protocol,
    }


def stage_remote_skill_package(
    conn: Any,
    *,
    owner_user_id: str,
    source_url: str,
) -> dict[str, Any]:
    """Fetch outside the transaction, then idempotently stage one owner package."""
    source = parse_supported_remote_source(source_url)
    bundle = fetch_remote_skill_package(source)

    lock_key = f"remote_personal:{owner_user_id}:{bundle.canonical_source_ref}"
    execute(conn, "SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))
    existing = find_personal_package_by_canonical_source(
        conn,
        owner_user_id=owner_user_id,
        source_type="remote_personal",
        canonical_source_ref=bundle.canonical_source_ref,
    )
    if existing:
        return {
            "package_id": existing["package_id"],
            "pack_format": existing.get("pack_format"),
            "compatibility_status": existing.get("compatibility_status"),
            "ability_kind": "workflow" if existing.get("pack_format") == "general_workflow_v2" else "skill",
            "already_staged": True,
            "package": existing,
        }

    package_id = create_skill_package(
        conn,
        owner_user_id=owner_user_id,
        source_type="remote_personal",
        source_ref=bundle.canonical_source_ref,
        source_repo=bundle.source_repo,
        source_path=bundle.source_path,
        source_branch=bundle.source_branch,
        source_commit_sha=bundle.resolved_ref,
        pack_format=bundle.pack_format,
        bundle_root_path="__pending__",
        manifest=_stage_manifest(bundle),
        file_manifest=_build_file_manifest(bundle.tree_entries),
        compatibility_status=bundle.compatibility_report.status,
        compatibility_report=asdict(bundle.compatibility_report),
        import_status="staged",
    )
    package_dir = get_settings().uploads_dir / "skill_packages" / package_id
    try:
        bundle_root = persist_skill_package_files(package_id, bundle.file_map)
        update_skill_package_materialization(
            conn,
            package_id,
            bundle_root_path=str(bundle_root),
            import_status="staged",
        )
    except Exception:
        shutil.rmtree(package_dir, ignore_errors=True)
        raise

    item = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=False,
        include_system=False,
        expose_bundle_root_path=False,
    )
    if not item:
        raise ValueError("remote package stage receipt is unavailable")
    return {
        "package_id": package_id,
        "pack_format": bundle.pack_format,
        "compatibility_status": bundle.compatibility_report.status,
        "suggested_runtime_mode": bundle.compatibility_report.suggested_runtime_mode,
        "suggested_execution_protocol": bundle.compatibility_report.suggested_execution_protocol,
        "ability_kind": "workflow" if bundle.pack_format == "general_workflow_v2" else "skill",
        "already_staged": False,
        "package": item,
    }


__all__ = ["parse_supported_remote_source", "stage_remote_skill_package"]
