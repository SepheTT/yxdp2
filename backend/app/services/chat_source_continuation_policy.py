"""One server-selected, first-acceptance-frozen exact continuation choice."""
from typing import Any

KEY = 'source_continuation_selection'
VERSION = 'exact-source-continuation/v1'


def freeze(enabled: bool) -> dict[str, Any]:
    return {'schema_version': VERSION, 'enabled': bool(enabled)}


def selection(container: dict[str, Any]) -> dict[str, Any] | None:
    if KEY not in container:
        return None  # Existing requests retain A behavior, regardless of config.
    value = container[KEY]
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'enabled'}
            or value['schema_version'] != VERSION or type(value['enabled']) is not bool):
        raise ValueError('source_continuation_selection_invalid')
    return dict(value)


def enabled(container: dict[str, Any]) -> bool:
    value = selection(container)
    return value is not None and value['enabled'] is True
