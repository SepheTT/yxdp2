from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


CapabilityPresentation = Literal["all", "agent", "skill"]
CapabilityRelation = Literal["all", "created", "installed", "system", "shared"]


class CapabilityDisplay(BaseModel):
    name: str
    description: str | None = None
    category: str | None = None
    tags: list[str] = Field(default_factory=list)


class CapabilityRelations(BaseModel):
    created_by_me: bool
    installed: bool
    system: bool
    shared: bool


class CapabilityInstall(BaseModel):
    install_id: str | None = None
    installed_at: str | None = None


class CapabilityAvailability(BaseModel):
    can_browse: bool
    can_launch: bool
    reason: str | None = None
    can_auto_select: bool = False
    auto_select_reason: str | None = None


class CapabilityLifecycle(BaseModel):
    status: str
    can_edit: bool
    can_share: bool
    can_archive: bool
    can_delete: bool
    can_uninstall: bool


class CapabilityLibraryItem(BaseModel):
    skill_id: str
    presentation: Literal["agent", "skill"]
    display: CapabilityDisplay
    relations: CapabilityRelations
    install: CapabilityInstall
    availability: CapabilityAvailability
    lifecycle: CapabilityLifecycle
    launch_contract: dict[str, Any]
    resolved_version_id: str | None = None
    execution_route: Literal["child_run", "entry_shell"]
    entry_shell_policy: str | None = None
    preferred_entry_shell: str | None = None
    output_object_types: list[str] = Field(default_factory=list)
    agent_detail_available: bool


class CapabilityLibraryFacets(BaseModel):
    all: int
    agent: int
    skill: int
    created: int
    installed: int
    system: int
    shared: int


class CapabilityLibraryResponse(BaseModel):
    items: list[CapabilityLibraryItem]
    facets: CapabilityLibraryFacets
    page: int
    page_size: int
    total: int
