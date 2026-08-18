"""Transient encrypted recovery envelope for an unaccepted Agent prepare prefix.

The Python binding remains the durable control-plane truth and stores only the
prepare hash.  While a run is still provisioning, this separate row retains the
minimum encrypted request needed by the production reconciler.  It is deleted
as soon as Node acceptance is activated, so plaintext prompts never become a
long-lived binding field and raw grant tokens are never stored here.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings
from app.core.database import execute, fetch_one
from app.services.agent_runtime_contracts import canonical_domain_hash

_KEY_DOMAIN = b"yxdp2-agent-prepare-envelope-v1\x00"


class AgentPrepareEnvelopeError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _active_key() -> tuple[bytes, str]:
    secret = get_settings().agent_runtime_grant_derivation_key.encode("utf-8")
    if len(secret) < 32:
        raise AgentPrepareEnvelopeError("agent_prepare_envelope_key_invalid")
    key = hashlib.sha256(_KEY_DOMAIN + secret).digest()
    return key, hashlib.sha256(key).hexdigest()[:16]


def _associated_data(*, run_id: str, request_id: str, prepare_request_hash: str) -> bytes:
    return json.dumps(
        {
            "prepare_request_hash": prepare_request_hash,
            "request_id": request_id,
            "run_id": run_id,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def store_prepare_envelope(conn, *, body: dict[str, Any], prepare_request_hash: str) -> None:
    if canonical_domain_hash("prepare_request_hash", body) != prepare_request_hash:
        raise AgentPrepareEnvelopeError("agent_prepare_envelope_hash_mismatch")
    key, fingerprint = _active_key()
    run_id = str(body["run_id"])
    request_id = str(body["prepare_request_id"])
    plaintext = json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    nonce = secrets.token_bytes(12)
    cipher = AESGCM(key).encrypt(
        nonce,
        plaintext,
        _associated_data(
            run_id=run_id,
            request_id=request_id,
            prepare_request_hash=prepare_request_hash,
        ),
    )
    encoded = base64.b64encode(nonce + cipher).decode("ascii")
    row = fetch_one(
        conn,
        """
        INSERT INTO agent_run_prepare_envelopes (
          run_id, request_id, prepare_request_hash, prepare_body_cipher,
          derivation_key_fingerprint
        ) VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (run_id) DO NOTHING
        RETURNING run_id
        """,
        (run_id, request_id, prepare_request_hash, encoded, fingerprint),
    )
    if row is not None:
        return
    existing = fetch_one(
        conn,
        """
        SELECT run_id, request_id, prepare_request_hash, derivation_key_fingerprint
        FROM agent_run_prepare_envelopes
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if existing is None or any(
        str(existing.get(field) or "") != expected
        for field, expected in {
            "request_id": request_id,
            "prepare_request_hash": prepare_request_hash,
            "derivation_key_fingerprint": fingerprint,
        }.items()
    ):
        raise AgentPrepareEnvelopeError("agent_prepare_envelope_conflict")


def load_prepare_envelope(conn, binding: dict[str, Any]) -> dict[str, Any] | None:
    run_id = str(binding["run_id"])
    request_id = str(binding["request_id"])
    prepare_request_hash = str(binding["prepare_request_hash"])
    row = fetch_one(
        conn,
        "SELECT * FROM agent_run_prepare_envelopes WHERE run_id = %s",
        (run_id,),
    )
    if row is None:
        return None
    key, fingerprint = _active_key()
    if (
        str(row.get("request_id") or "") != request_id
        or str(row.get("prepare_request_hash") or "") != prepare_request_hash
        or str(row.get("derivation_key_fingerprint") or "") != fingerprint
    ):
        raise AgentPrepareEnvelopeError("agent_prepare_envelope_identity_mismatch")
    try:
        raw = base64.b64decode(str(row["prepare_body_cipher"]), validate=True)
        if len(raw) <= 12:
            raise ValueError("ciphertext too short")
        plaintext = AESGCM(key).decrypt(
            raw[:12],
            raw[12:],
            _associated_data(
                run_id=run_id,
                request_id=request_id,
                prepare_request_hash=prepare_request_hash,
            ),
        )
        decoded = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - collapse all integrity failures
        raise AgentPrepareEnvelopeError("agent_prepare_envelope_decryption_failed") from exc
    if not isinstance(decoded, dict):
        raise AgentPrepareEnvelopeError("agent_prepare_envelope_payload_invalid")
    body = dict(decoded)
    if canonical_domain_hash("prepare_request_hash", body) != prepare_request_hash:
        raise AgentPrepareEnvelopeError("agent_prepare_envelope_hash_mismatch")
    return body


def delete_prepare_envelope(conn, *, run_id: str) -> None:
    execute(conn, "DELETE FROM agent_run_prepare_envelopes WHERE run_id = %s", (run_id,))


def active_prepare_envelope_key_fingerprint() -> str:
    return _active_key()[1]
