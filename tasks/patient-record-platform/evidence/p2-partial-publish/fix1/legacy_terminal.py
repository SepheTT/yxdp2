# Frozen HEAD oracle: backend/app/services/agent_controlled_excerpt_tool_service.py
def _terminal(
    *,
    phase: str,
    publication_result: dict[str, Any],
    host_state: dict[str, Any],
    contract_version: str = TOOL_CONTRACT_VERSION,
) -> dict[str, Any]:
    return {
        "contract_version": contract_version,
        "ok": True,
        "status": "success",
        "phase": phase,
        "terminal": True,
        "terminal_reason": TERMINAL_REASON,
        "allowed_actions": [],
        "publication_result": publication_result,
        "_host_state": host_state,
        "_host_state_hash": canonical_sha256(host_state),
    }
