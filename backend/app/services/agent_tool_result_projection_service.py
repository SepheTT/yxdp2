"""Pure projection helpers for the public result sent back to an agent model."""

from __future__ import annotations

from collections.abc import Collection
import json
from typing import Any

from app.services.agent_runtime_contracts import CONTRACT_ROOT


MODEL_TOOL_RESULT_MAX_CHARS = json.loads(
    (CONTRACT_ROOT / "model-gateway-request.schema.json").read_text(encoding="utf-8")
)["$defs"]["textContent"]["properties"]["text"]["maxLength"]


def project_document_source_failure_for_model(
    tool_name: str, result: dict[str, Any],
) -> dict[str, Any]:
    """Omit an oversized failure publication from transport, never the DB receipt.

    Fixed failure publications bind the entire authorized document directory.
    That directory is not read evidence and has no reading cursor. Keep the
    authoritative publication/hash in storage for the Python finalizer.
    """
    if tool_name != "document_source_quote" or result.get("ok") is not False:
        return result
    public = {k: v for k, v in result.items() if not k.startswith("_host_")}
    size = len(json.dumps(public, ensure_ascii=False, separators=(",", ":")))
    if size <= MODEL_TOOL_RESULT_MAX_CHARS or "publication_result" not in public:
        return result
    projected = {k: v for k, v in result.items() if k != "publication_result"}
    projected["result_size_limit"] = {
        "original_chars": size,
        "max_chars": MODEL_TOOL_RESULT_MAX_CHARS,
        "instruction": (
            "本次资料工具执行失败，过大的失败资料目录已省略；它不包含可引用的新证据。"
            "请遵守 allowed_actions 和 completion_instruction；没有允许动作时，"
            "结束本轮并向用户说明查证未完成，建议指定资料名或缩小问题后重试。"
            "若仍允许读取，只使用已签发的 read_ref/next_cursor 分段续读，不要重复请求完整目录。"
        ),
    }
    return projected


def normalize_public_tool_result_control(
    payload: dict[str, Any],
    *,
    capability_selection_terminal_reasons: Collection[str] = (),
) -> dict[str, Any]:
    """Return the idempotent public control projection used by the executor."""

    result = dict(payload)
    terminal_reason = str(result.get("terminal_reason") or "")
    if result.get("terminal") is True:
        result["control"] = (
            "request_user_selection"
            if terminal_reason in capability_selection_terminal_reasons
            else "terminate"
        )
    else:
        result["control"] = "continue"
    return result
