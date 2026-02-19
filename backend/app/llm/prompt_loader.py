from __future__ import annotations

from functools import lru_cache
from pathlib import Path

PROMPT_ROOT = Path(__file__).resolve().parent / "prompts"


@lru_cache(maxsize=64)
def load_prompt(layer: str, name: str) -> str:
    path = PROMPT_ROOT / layer / f"{name}.md"
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()
