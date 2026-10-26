"""Optional provider usage fields; missing measurements remain unknown."""
from typing import Any


def cached_prompt_tokens(usage: Any) -> int | None:
    details = usage.get("prompt_tokens_details") if isinstance(usage, dict) else None
    value = details.get("cached_tokens") if isinstance(details, dict) else None
    return value if type(value) is int and value >= 0 else None


def billable_prompt_tokens(usage: Any) -> int | None:
    """Prompt tokens the provider actually computed; prefix-cache hits are not new work.

    Same cache field as llm_call_audit.cached_prompt_tokens; without it the
    whole prompt counts. None when the provider reported no prompt size.
    """
    prompt = usage.get("prompt_tokens") if isinstance(usage, dict) else None
    if type(prompt) is not int or prompt < 0:
        return None
    return max(0, prompt - (cached_prompt_tokens(usage) or 0))
