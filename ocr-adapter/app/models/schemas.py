from __future__ import annotations

import base64
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class LayoutParsingRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    file: str = Field(min_length=1)

    @field_validator("file")
    @classmethod
    def validate_file_data_uri(cls, value: str) -> str:
        prefix = "data:application/pdf;base64,"
        if not value.startswith(prefix):
            raise ValueError("file must be a data:application/pdf;base64 URI")
        encoded = value[len(prefix):]
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("file contains invalid base64") from exc
        if len(decoded) > MAX_UPLOAD_BYTES:
            raise ValueError(f"file exceeds {MAX_UPLOAD_BYTES} bytes")
        return value


class LayoutParsingResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    md_results: str | list[Any]
    layout_details: list[Any] | None = None
    data_info: dict[str, Any] | None = None
    structured_content: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    request_id: str | None = None
