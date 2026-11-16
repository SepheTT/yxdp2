"""Provider-independent chat-template compatibility, without rewriting history."""
from typing import Any

SYSTEM_REMINDER_PREFIX = '【系统提示】\n'


def normalize_chat_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only the first message eligible for system authority.

    Host reminders stay at their original position, as labelled user messages.
    Return new containers for converted messages so compactor bookkeeping and
    durable history retain their original roles/content. Applying this to an
    already normalized request is a no-op, including its cached prefix.
    """
    result = []
    for index, message in enumerate(messages):
        if index == 0 or message.get('role') != 'system':
            result.append(message)
            continue
        content = message.get('content')
        if isinstance(content, str):
            content = SYSTEM_REMINDER_PREFIX + content
        elif isinstance(content, list):
            content = [dict(type='text', text=SYSTEM_REMINDER_PREFIX), *content]
        else:
            raise ValueError('chat_system_content_invalid')
        result.append({**message, 'role': 'user', 'content': content})
    return result
