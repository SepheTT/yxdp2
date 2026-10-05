"""Content limits shared by the authoring API and host."""
AUTHORING_MAX_MESSAGE_CHARS = 32000
AUTHORING_MESSAGE_TOO_LONG = "单条需求最多支持 32000 字；请分段发送，已输入内容不会被截断。"


def validate_authoring_message(value: str) -> str:
    if len(value) > AUTHORING_MAX_MESSAGE_CHARS:
        raise ValueError(AUTHORING_MESSAGE_TOO_LONG)
    return value
