from __future__ import annotations

from typing import Optional


def get_chunk(chunk_id: str, chunks: list[dict]) -> Optional[dict]:
    for chunk in chunks:
        if chunk.get("chunk_id") == chunk_id:
            return chunk
    return None
