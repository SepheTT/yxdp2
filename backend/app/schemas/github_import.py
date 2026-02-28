"""Pydantic models for GitHub skill import (PR6)."""
from __future__ import annotations

from typing import Optional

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


class GitHubPreviewResponse(BaseModel):
    """Preview of a SKILL.md before import."""
    skill_path: str
    resolved_ref: str
    frontmatter: dict = Field(default_factory=dict)
    body_preview: str = ""
    raw_size: int = 0


class GitHubImportRequest(BaseModel):
    """Request body for POST /market/import-from-github."""
    source_id: str
    skill_path: str
    pin_ref: Optional[str] = None


class GitHubImportResult(BaseModel):
    """Result of a successful import."""
    skill_id: str
    version_id: str
    listing_id: str
    source_repo: str
    source_path: str
    source_ref: str
