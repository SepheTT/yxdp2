from __future__ import annotations

from pydantic import BaseModel


class UploadFilesResponse(BaseModel):
    file_ids: list[str]
