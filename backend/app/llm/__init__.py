from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.llm.client import LLMClient, get_llm_client


def __getattr__(name: str):
    if name in {"LLMClient", "get_llm_client"}:
        from app.llm.client import LLMClient, get_llm_client

        return {"LLMClient": LLMClient, "get_llm_client": get_llm_client}[name]
    raise AttributeError(f"module 'app.llm' has no attribute {name!r}")

__all__ = ["LLMClient", "get_llm_client"]
