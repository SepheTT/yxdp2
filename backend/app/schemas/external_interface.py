from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


EXTERNAL_INTERFACE_SCHEMA_VERSION = "external-interface/v1"


class ExternalInterfaceFileCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: int = Field(default=0, ge=0)
    max: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _max_must_cover_min(self) -> "ExternalInterfaceFileCount":
        if self.max < self.min:
            raise ValueError("file_count.max must be greater than or equal to file_count.min")
        return self


class ExternalInterfaceFilePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed_content_types: list[str] = Field(default_factory=list)
    max_file_size_bytes: int = Field(default=50 * 1024 * 1024, gt=0)

    @field_validator("allowed_content_types", mode="before")
    @classmethod
    def _normalize_content_types(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("allowed_content_types must be a list")
        seen: set[str] = set()
        normalized: list[str] = []
        for item in value:
            content_type = str(item or "").strip().lower()
            if not content_type:
                continue
            if content_type in seen:
                continue
            seen.add(content_type)
            normalized.append(content_type)
        return normalized


class ExternalInterfaceV1(BaseModel):
    """Version-level external API boundary metadata.

    This schema intentionally describes only the external boundary. Runtime
    skill execution must receive concrete inputs and must not read this model.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["external-interface/v1"] = EXTERNAL_INTERFACE_SCHEMA_VERSION
    accepts_text: bool
    accepts_files: bool
    files_required: bool = False
    file_count: ExternalInterfaceFileCount = Field(default_factory=ExternalInterfaceFileCount)
    file_policy: ExternalInterfaceFilePolicy = Field(default_factory=ExternalInterfaceFilePolicy)
    domain_shape: Literal["general_task", "case_review"]
    runtime_file_purpose: Optional[str] = None
    result_shape: str
    result_artifact_path: Optional[str] = None
    result_schema_version: Optional[str] = None
    caller_supplied_fields: list[str] = Field(default_factory=list)
    admin_fixed_fields: list[str] = Field(default_factory=list)

    @field_validator("result_shape", mode="before")
    @classmethod
    def _normalize_result_shape(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        normalized = str(value or "").strip().lower()
        return normalized or None

    @field_validator("runtime_file_purpose", "result_artifact_path", "result_schema_version", mode="before")
    @classmethod
    def _normalize_optional_string(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        normalized = str(value or "").strip()
        return normalized or None

    @field_validator("caller_supplied_fields", "admin_fixed_fields", mode="before")
    @classmethod
    def _normalize_string_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("field lists must be lists")
        seen: set[str] = set()
        normalized: list[str] = []
        for item in value:
            field = str(item or "").strip()
            if not field or field in seen:
                continue
            seen.add(field)
            normalized.append(field)
        return normalized

    @model_validator(mode="after")
    def _validate_file_axes(self) -> "ExternalInterfaceV1":
        if not self.result_shape:
            raise ValueError("result_shape is required")
        if not self.accepts_text and not self.accepts_files:
            raise ValueError("external interface must accept text, files, or both")
        if self.result_artifact_path:
            normalized_path = str(PurePosixPath(self.result_artifact_path))
            path_parts = PurePosixPath(normalized_path).parts
            if (
                self.result_artifact_path.startswith("/")
                or "\\" in self.result_artifact_path
                or normalized_path in {"", "."}
                or ".." in path_parts
                or not normalized_path.endswith(".json")
            ):
                raise ValueError("result_artifact_path must be a relative .json path without '..'")
            self.result_artifact_path = normalized_path
        if self.result_shape == "artifact_json":
            if self.domain_shape != "general_task":
                raise ValueError("artifact_json result_shape is only supported for general_task interfaces")
            if not self.result_artifact_path:
                raise ValueError("result_artifact_path is required when result_shape is artifact_json")
            if not self.result_schema_version:
                raise ValueError("result_schema_version is required when result_shape is artifact_json")
        if not self.accepts_files:
            if self.files_required:
                raise ValueError("files_required cannot be true when accepts_files is false")
            if self.file_count.min != 0 or self.file_count.max != 0:
                raise ValueError("file_count must be 0/0 when accepts_files is false")
            return self
        if self.file_count.max < 1:
            raise ValueError("file_count.max must be at least 1 when accepts_files is true")
        if self.files_required and self.file_count.min < 1:
            raise ValueError("file_count.min must be at least 1 when files are required")
        if not self.file_policy.allowed_content_types:
            raise ValueError("allowed_content_types is required when accepts_files is true")
        return self

    def public_contract(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)
