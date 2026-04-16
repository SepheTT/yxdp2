"""Pydantic models for GitHub skill import (PR6 + external-skill-import)."""
from __future__ import annotations

from typing import Any, Optional

from pydantic import AliasChoices, BaseModel, Field


class GitHubSourceConfig(BaseModel):
    """A configured GitHub source repository."""
    source_id: str = Field(validation_alias=AliasChoices("source_id", "id"))
    owner: str
    repo: str
    branch: str = "main"
    path: str = "skills"
    label: Optional[str] = None


class GitHubSkillEntry(BaseModel):
    """A discovered SKILL.md in a GitHub source."""
    skill_path: str
    name: str
    download_url: Optional[str] = None
    # Bundle detection fields
    is_bundle: bool = False
    has_scripts: bool = False
    has_references: bool = False
    has_assets: bool = False
    file_count: int = 1


class GitHubPreviewResponse(BaseModel):
    """Preview of a SKILL.md before import."""
    skill_path: str
    resolved_ref: str
    frontmatter: dict = Field(default_factory=dict)
    body_preview: str = ""
    raw_size: int = 0
    # Bundle + compatibility preview
    is_bundle: bool = False
    compatibility_preview: Optional[dict[str, Any]] = None
    bundle_summary: Optional[dict[str, Any]] = None
    # Sandbox dependency check
    missing_dependencies: Optional[list[str]] = None


class GitHubImportRequest(BaseModel):
    """Request body for POST /market/import-from-github."""
    source_id: str
    skill_path: str
    pin_ref: Optional[str] = None
    runtime_mode: Optional[str] = None
    auto_publish: bool = True


class GitHubImportResult(BaseModel):
    """Result of a successful import."""
    skill_id: str
    version_id: str
    listing_id: str
    package_id: Optional[str] = None
    source_repo: str
    source_path: str
    source_ref: str
    # Extended fields
    compatibility_status: Optional[str] = None
    suggested_runtime_mode: Optional[str] = None
    suggested_execution_protocol: Optional[str] = None
    runtime_mode: Optional[str] = None
    execution_protocol: Optional[str] = None
    pack_format: str = "skill_md"
    is_bundle: bool = False
    auto_publish_failed: bool = False
    auto_publish_failure_reason: Optional[str] = None
    post_commit_error: Optional[str] = None
    # Sandbox dependency check results
    required_dependencies: Optional[list[str]] = None
    missing_dependencies: Optional[list[str]] = None
