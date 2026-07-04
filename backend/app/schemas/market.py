from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class CreateListingRequest(BaseModel):
    skill_id: str
    version_id: Optional[str] = None
    source_type: str = "local"
    trust_level: Literal["untrusted", "community", "official"] = "untrusted"
    display_name: Optional[str] = None
    display_description: Optional[str] = None
    tags: list[str] = Field(default_factory=list)


class UpdateListingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Optional[Literal["draft", "archived"]] = None
    display_name: Optional[str] = None
    display_description: Optional[str] = None
    tags: Optional[list[str]] = None
    trust_level: Optional[Literal["untrusted", "community", "official"]] = None


class InstallSkillRequest(BaseModel):
    pin_version: bool = False
    version_id: Optional[str] = None


class SwitchVersionRequest(BaseModel):
    version_id: str


class RefreshListingRequest(BaseModel):
    runtime_mode: Optional[str] = None


class PublishListingRequest(BaseModel):
    version_id: Optional[str] = None
