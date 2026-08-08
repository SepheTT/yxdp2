"""Request/response schemas for the managed external connection admin API.

Two rules shape every model here:

- ``extra="forbid"`` everywhere, so an unknown field is a 422 rather than a
  silently ignored capability request.
- ``secret`` is write-only. It appears on requests and never on responses; the
  only thing a reader ever learns is ``secret_configured``.

Deep field validation (method/effect pairing, path placeholders, JSON source
paths, immutability) stays in ``managed_external_connection_service`` so both
the API and the runtimes enforce exactly one contract.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

AuthType = Literal["none", "bearer_token", "api_key_header", "basic"]
OperationStatus = Literal["active", "inactive"]
ConnectionStatus = Literal["active", "inactive"]
Effect = Literal["read", "write"]
FieldType = Literal["text", "number", "boolean", "object", "list"]
FieldLocation = Literal["path", "query", "body"]
ResponseFormat = Literal["json"]


class ExternalOperationRequestField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_key: str = Field(max_length=64)
    display_name: str = Field(max_length=120)
    type: FieldType
    required: bool = False
    location: FieldLocation


class ExternalOperationResponseField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_key: str = Field(max_length=64)
    display_name: str = Field(max_length=120)
    type: FieldType
    required: bool = False
    source_path: list[str] = Field(min_length=1, max_length=8)


class ExternalOperationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: str = Field(max_length=64)
    display_name: str = Field(max_length=120)
    status: OperationStatus = "active"
    effect: Effect
    method: str = Field(max_length=10)
    path: str = Field(max_length=500)
    request_fields: list[ExternalOperationRequestField] = Field(default_factory=list, max_length=30)
    response_format: ResponseFormat = "json"
    response_fields: list[ExternalOperationResponseField] = Field(default_factory=list, max_length=30)
    sample_response: Optional[dict[str, Any]] = None


class ExternalOperationUpdateRequest(BaseModel):
    """Partial operation update.

    ``operation_id`` is intentionally absent: it comes from the path and can
    never be rewritten, because a contract change must create a new id.
    """

    model_config = ConfigDict(extra="forbid")

    display_name: Optional[str] = Field(default=None, max_length=120)
    status: Optional[OperationStatus] = None
    effect: Optional[Effect] = None
    method: Optional[str] = Field(default=None, max_length=10)
    path: Optional[str] = Field(default=None, max_length=500)
    request_fields: Optional[list[ExternalOperationRequestField]] = Field(default=None, max_length=30)
    response_format: Optional[ResponseFormat] = None
    response_fields: Optional[list[ExternalOperationResponseField]] = Field(default=None, max_length=30)
    sample_response: Optional[dict[str, Any]] = None


class CreateExternalConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: str = Field(max_length=64)
    display_name: str = Field(max_length=120)
    base_url: str = Field(max_length=500)
    auth_type: AuthType = "none"
    auth_config: dict[str, Any] = Field(default_factory=dict)
    # Write-only. Never echoed back in any response.
    secret: Optional[str] = Field(default=None, max_length=4096)
    operations: list[ExternalOperationPayload] = Field(default_factory=list, max_length=50)


class UpdateExternalConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: Optional[str] = Field(default=None, max_length=120)
    base_url: Optional[str] = Field(default=None, max_length=500)
    auth_type: Optional[AuthType] = None
    auth_config: Optional[dict[str, Any]] = None
    secret: Optional[str] = Field(default=None, max_length=4096)
    status: Optional[ConnectionStatus] = None
