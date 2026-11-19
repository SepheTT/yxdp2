"""Content-free fatal transport reasons, persisted before further admission."""
import httpx
from app.llm.provider_quota import ProviderQuotaExhausted


class PacketRunStopped(RuntimeError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def fatal_reason(error):
    if isinstance(error, PacketRunStopped):
        return error.reason
    if isinstance(error, ProviderQuotaExhausted):
        return 'provider_quota_exhausted'
    if isinstance(error, ValueError) and str(error) in ('packet_frozen_route_changed', 'packet_frozen_capacity_changed'):
        return str(error)
    if not isinstance(error, httpx.HTTPStatusError):
        return None
    response = error.response
    if response.status_code in (401, 403):
        return 'packet_auth_rejected'
    if response.status_code == 402:
        return 'provider_quota_exhausted'
    if response.status_code == 413:
        return 'packet_context_length_rejected'
    try:
        body = response.json()
    except (ValueError, httpx.ResponseNotRead):
        return None
    value = body.get('error') if isinstance(body, dict) else None
    category = str(value.get('code') or value.get('type') or '').lower() if isinstance(value, dict) else ''
    if any(t in category for t in ('authentication', 'authorization', 'invalid_api_key', 'invalid_token', 'unauthorized', 'permission_denied')):
        return 'packet_auth_rejected'
    if any(t in category for t in ('quota', 'credit', 'balance', 'billing')):
        return 'provider_quota_exhausted'
    if any(t in category for t in ('context_length', 'context_window', 'max_tokens', 'max_input_tokens', 'token_limit', 'input_too_long', 'length_exceeded')):
        return 'packet_context_length_rejected'
    return None


def latch_stop(conn, run_id, reason):
    from app.core.database import execute
    execute(conn,"""UPDATE general_runs SET options_json=(COALESCE(options_json,'{}')::jsonb ||
        jsonb_build_object('_packet_v2_stop_reason',COALESCE(options_json::jsonb->>'_packet_v2_stop_reason',%s::text)))::text
        WHERE run_id=%s""",(reason,run_id))
    conn.commit()


def check_stop(conn, run_id):
    from app.core.database import fetch_one, loads_json
    from app.services.general_run_cancel_service import intent_requested
    row = fetch_one(conn,'SELECT options_json FROM general_runs WHERE run_id=%s',(run_id,))
    reason = (loads_json(row['options_json'],{}) if row else {}).get('_packet_v2_stop_reason')
    if reason:
        raise PacketRunStopped(reason)
    if row and intent_requested(conn, run_id):
        raise InterruptedError('cancelled')
