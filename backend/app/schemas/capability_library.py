from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


CapabilityPresentation = Literal["all", "agent", "skill"]
CapabilityRelation = Literal["all", "created", "installed", "system", "shared"]
CapabilityKind = Literal["all", "skill", "workflow"]
CapabilityLifecycleFilter = Literal["active", "draft", "published", "archived"]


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
    has_published_version: bool = False
    has_unpublished_changes: bool = False
    editable_version_id: str | None = None
    runnable_version_id: str | None = None
    runnable_version_label: str | None = None
    runnable_version_number: int | None = None
    can_edit: bool
    can_share: bool
    can_archive: bool
    can_delete: bool
    can_uninstall: bool


class CapabilityAuthoring(BaseModel):
    editor_kind: Literal[
        "form",
        "workflow_v2",
        "package_report",
        "none",
    ]
    editor_url: str | None = None
    recovery_action: Literal["published", "new"] | None = None
    blocked_reason: str | None = None


class CapabilityLibraryItem(BaseModel):
    skill_id: str
    ability_kind: Literal["skill", "workflow"] = "skill"
    processing_targets: list[Literal["病历", "表格", "文档", "文字"]] = Field(default_factory=list)
    presentation: Literal["agent", "skill"]
    updated_at: str | None = None
    display: CapabilityDisplay
    relations: CapabilityRelations
    install: CapabilityInstall
    availability: CapabilityAvailability
    lifecycle: CapabilityLifecycle
    authoring: CapabilityAuthoring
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


class CapabilityKindFacets(BaseModel):
    all: int
    skill: int
    workflow: int


class CapabilityLifecycleFacets(BaseModel):
    active: int
    draft: int
    published: int
    archived: int


class CapabilityLibraryResponse(BaseModel):
    items: list[CapabilityLibraryItem]
    facets: CapabilityLibraryFacets
    kind_facets: CapabilityKindFacets
    lifecycle_facets: CapabilityLifecycleFacets
    page: int
    page_size: int
    total: int
