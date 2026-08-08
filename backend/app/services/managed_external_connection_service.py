"""Single owner of hospital-managed external systems and their operations.

Scope discipline (frozen contract, M2):

- One table (``managed_external_connections``); no second connection store, no
  per-connection ACL, no domain allowlist, no capability hash, no secret
  versioning, no OAuth, no scripts and no DELETE verb.
- Authors never see ``base_url``, auth config or secrets. They only pick a
  business operation from the member-safe catalog.
- Secrets live only in ``encrypted_secret_json`` (AES-GCM through the existing
  settings key manager) and never leave this module in clear text except to the
  shared executor, which puts them straight into one outbound header.
- Operation execution contracts referenced by a published Skill / Workflow are
  immutable in place. Only ``display_name`` and ``status`` may still change.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.llm.key_manager import (
    EncryptionKeyMismatch,
    EncryptionKeyMissing,
    get_key_manager,
)

# -- frozen vocabulary -----------------------------------------------------

AUTH_TYPES = ("none", "bearer_token", "api_key_header", "basic")
CONNECTION_STATUSES = ("active", "inactive")
OPERATION_STATUSES = ("active", "inactive")
EFFECTS = ("read", "write")
FIELD_TYPES = ("text", "number", "boolean", "object", "list")
FIELD_LOCATIONS = ("path", "query", "body")
RESPONSE_FORMATS = ("json",)

READ_METHODS = ("GET", "POST")
WRITE_METHODS = ("POST", "PUT", "PATCH")

CHECK_STATUSES = ("needs_recheck", "success", "failed")

# V1 transport limits are fixed for every connection: no per-connection retry
# or timeout policy exists, by design.
CONNECT_TIMEOUT_SECONDS = 5.0
TOTAL_TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_FIELD_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")

MAX_OPERATIONS_PER_CONNECTION = 50
MAX_REQUEST_FIELDS = 30
MAX_RESPONSE_FIELDS = 30


class ManagedConnectionError(ValueError):
    """Stable, user-safe failure of the connection owner."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


# -- small helpers ---------------------------------------------------------


def _text(raw: Any) -> str:
    return str(raw or "").strip()


def _require_identifier(raw: Any, *, field: str) -> str:
    value = _text(raw)
    if not _ID_RE.fullmatch(value):
        raise ManagedConnectionError(
            "invalid_identifier",
            f"{field} must match [a-z][a-z0-9_]{{0,63}}",
        )
    return value


def _require_display_name(raw: Any, *, field: str) -> str:
    value = _text(raw)
    if not value or len(value) > 120:
        raise ManagedConnectionError("invalid_display_name", f"{field} must be 1-120 characters")
    return value


def _normalize_base_url(raw: Any) -> str:
    value = _text(raw).rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"}:
        raise ManagedConnectionError("invalid_base_url", "base_url must be http or https")
    if not parts.hostname:
        raise ManagedConnectionError("invalid_base_url", "base_url must contain a host")
    if parts.username or parts.password:
        raise ManagedConnectionError("invalid_base_url", "base_url must not embed credentials")
    if parts.query or parts.fragment:
        raise ManagedConnectionError("invalid_base_url", "base_url must not contain query or fragment")
    return value


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


# -- auth ------------------------------------------------------------------


def normalize_auth(
    auth_type: Any,
    auth_config: Any,
    secret: Any,
    *,
    existing_secret_present: bool = False,
) -> tuple[str, dict[str, Any], dict[str, Any] | None]:
    """Split an auth declaration into (auth_type, public config, secret payload).

    ``secret`` is write-only. ``None`` means "keep whatever is stored"; a
    non-empty value replaces it. The returned secret payload is plaintext and
    must be encrypted by the caller before it touches the database.
    """

    kind = _text(auth_type) or "none"
    if kind not in AUTH_TYPES:
        raise ManagedConnectionError("invalid_auth_type", f"unsupported auth_type: {kind}")
    config = auth_config if isinstance(auth_config, dict) else {}
    secret_value = None if secret is None else _text(secret)

    if kind == "none":
        if config:
            raise ManagedConnectionError("invalid_auth_config", "auth_type=none takes no auth_config")
        if secret_value:
            raise ManagedConnectionError("invalid_auth_secret", "auth_type=none takes no secret")
        return kind, {}, {}

    if kind == "bearer_token":
        if config:
            raise ManagedConnectionError("invalid_auth_config", "bearer_token takes no auth_config fields")
        public: dict[str, Any] = {}
        secret_field = "token"
    elif kind == "api_key_header":
        if set(config) != {"header_name"}:
            raise ManagedConnectionError(
                "invalid_auth_config", "api_key_header requires exactly header_name"
            )
        header_name = _text(config.get("header_name"))
        if not _FIELD_KEY_RE.fullmatch(header_name.replace("-", "_")):
            raise ManagedConnectionError("invalid_auth_config", "header_name is not a valid header")
        public = {"header_name": header_name}
        secret_field = "api_key"
    else:  # basic
        if set(config) != {"username"}:
            raise ManagedConnectionError("invalid_auth_config", "basic requires exactly username")
        username = _text(config.get("username"))
        if not username or len(username) > 200:
            raise ManagedConnectionError("invalid_auth_config", "username must be 1-200 characters")
        public = {"username": username}
        secret_field = "password"

    if secret_value:
        return kind, public, {secret_field: secret_value}
    if secret is None and existing_secret_present:
        return kind, public, None
    raise ManagedConnectionError("auth_secret_required", f"auth_type={kind} requires a secret")


# -- operation contract ----------------------------------------------------


def _normalize_request_field(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ManagedConnectionError("invalid_request_field", "request_fields entries must be objects")
    allowed = {"field_key", "display_name", "type", "required", "location"}
    unknown = set(raw) - allowed
    if unknown:
        raise ManagedConnectionError(
            "invalid_request_field", f"unsupported request field keys: {sorted(unknown)}"
        )
    field_key = _text(raw.get("field_key"))
    if not _FIELD_KEY_RE.fullmatch(field_key):
        raise ManagedConnectionError("invalid_request_field", f"invalid field_key: {field_key!r}")
    field_type = _text(raw.get("type"))
    if field_type not in FIELD_TYPES:
        raise ManagedConnectionError("invalid_request_field", f"unsupported field type: {field_type!r}")
    location = _text(raw.get("location"))
    if location not in FIELD_LOCATIONS:
        raise ManagedConnectionError("invalid_request_field", f"unsupported location: {location!r}")
    required = bool(raw.get("required"))
    if location == "path" and not required:
        raise ManagedConnectionError("invalid_request_field", "path fields must be required")
    if location in {"path", "query"} and field_type in {"object", "list"}:
        raise ManagedConnectionError(
            "invalid_request_field", f"{location} fields cannot be {field_type}"
        )
    return {
        "field_key": field_key,
        "display_name": _require_display_name(raw.get("display_name") or field_key, field="display_name"),
        "type": field_type,
        "required": required,
        "location": location,
    }


def _normalize_response_field(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ManagedConnectionError("invalid_response_field", "response_fields entries must be objects")
    allowed = {"field_key", "display_name", "type", "required", "source_path"}
    unknown = set(raw) - allowed
    if unknown:
        raise ManagedConnectionError(
            "invalid_response_field", f"unsupported response field keys: {sorted(unknown)}"
        )
    field_key = _text(raw.get("field_key"))
    if not _FIELD_KEY_RE.fullmatch(field_key):
        raise ManagedConnectionError("invalid_response_field", f"invalid field_key: {field_key!r}")
    field_type = _text(raw.get("type"))
    if field_type not in FIELD_TYPES:
        raise ManagedConnectionError("invalid_response_field", f"unsupported field type: {field_type!r}")
    source_path = raw.get("source_path")
    if not isinstance(source_path, list) or not source_path or len(source_path) > 8:
        raise ManagedConnectionError("invalid_response_field", "source_path must be 1-8 segments")
    segments: list[str] = []
    for segment in source_path:
        text = _text(segment)
        if not text or len(text) > 120:
            raise ManagedConnectionError("invalid_response_field", "source_path segments must be non-empty text")
        segments.append(text)
    return {
        "field_key": field_key,
        "display_name": _require_display_name(raw.get("display_name") or field_key, field="display_name"),
        "type": field_type,
        "required": bool(raw.get("required")),
        "source_path": segments,
    }


def normalize_operation(raw: Any) -> dict[str, Any]:
    """Validate one operation against the frozen contract and canonicalize it."""

    if not isinstance(raw, dict):
        raise ManagedConnectionError("invalid_operation", "operation must be an object")
    allowed = {
        "operation_id",
        "display_name",
        "status",
        "effect",
        "method",
        "path",
        "request_fields",
        "response_format",
        "response_fields",
        "sample_response",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ManagedConnectionError("invalid_operation", f"unsupported operation keys: {sorted(unknown)}")

    operation_id = _require_identifier(raw.get("operation_id"), field="operation_id")
    display_name = _require_display_name(raw.get("display_name"), field="display_name")
    status = _text(raw.get("status")) or "active"
    if status not in OPERATION_STATUSES:
        raise ManagedConnectionError("invalid_operation", f"unsupported operation status: {status!r}")
    effect = _text(raw.get("effect"))
    if effect not in EFFECTS:
        raise ManagedConnectionError("invalid_operation", f"unsupported effect: {effect!r}")
    method = _text(raw.get("method")).upper()
    allowed_methods = READ_METHODS if effect == "read" else WRITE_METHODS
    if method not in allowed_methods:
        raise ManagedConnectionError(
            "invalid_operation", f"effect={effect} does not allow method {method!r}"
        )

    path = _text(raw.get("path"))
    if not path.startswith("/") or path.startswith("//"):
        raise ManagedConnectionError("invalid_operation", "path must be a relative path starting with /")
    if "://" in path or "?" in path or "#" in path:
        raise ManagedConnectionError("invalid_operation", "path must not contain a URL, query or fragment")
    if ".." in path.split("/"):
        raise ManagedConnectionError("invalid_operation", "path must not contain parent traversal")

    raw_request_fields = raw.get("request_fields") or []
    if not isinstance(raw_request_fields, list) or len(raw_request_fields) > MAX_REQUEST_FIELDS:
        raise ManagedConnectionError(
            "invalid_operation", f"request_fields must be a list of at most {MAX_REQUEST_FIELDS}"
        )
    request_fields = [_normalize_request_field(item) for item in raw_request_fields]
    keys = [item["field_key"] for item in request_fields]
    if len(set(keys)) != len(keys):
        raise ManagedConnectionError("invalid_operation", "duplicate request field_key")

    placeholders = [_text(item) for item in _PLACEHOLDER_RE.findall(path)]
    if any(not _FIELD_KEY_RE.fullmatch(item) for item in placeholders):
        raise ManagedConnectionError("invalid_operation", "path placeholders must be valid field keys")
    if len(set(placeholders)) != len(placeholders):
        raise ManagedConnectionError("invalid_operation", "duplicate path placeholder")
    path_field_keys = {item["field_key"] for item in request_fields if item["location"] == "path"}
    if path_field_keys != set(placeholders):
        raise ManagedConnectionError(
            "invalid_operation",
            "path placeholders and required path fields must match one to one",
        )

    body_fields = [item for item in request_fields if item["location"] == "body"]
    if method == "GET" and body_fields:
        raise ManagedConnectionError("invalid_operation", "GET operations cannot declare body fields")

    response_format = _text(raw.get("response_format")) or "json"
    if response_format not in RESPONSE_FORMATS:
        raise ManagedConnectionError("invalid_operation", "response_format must be json")

    raw_response_fields = raw.get("response_fields") or []
    if not isinstance(raw_response_fields, list) or len(raw_response_fields) > MAX_RESPONSE_FIELDS:
        raise ManagedConnectionError(
            "invalid_operation", f"response_fields must be a list of at most {MAX_RESPONSE_FIELDS}"
        )
    response_fields = [_normalize_response_field(item) for item in raw_response_fields]
    response_keys = [item["field_key"] for item in response_fields]
    if len(set(response_keys)) != len(response_keys):
        raise ManagedConnectionError("invalid_operation", "duplicate response field_key")

    sample_response = raw.get("sample_response")
    if sample_response is not None:
        if not isinstance(sample_response, dict):
            raise ManagedConnectionError("invalid_operation", "sample_response must be a JSON object")
        encoded = _canonical_json(sample_response)
        if len(encoded.encode("utf-8")) > 16 * 1024:
            raise ManagedConnectionError("invalid_operation", "sample_response must stay under 16 KiB")

    return {
        "operation_id": operation_id,
        "display_name": display_name,
        "status": status,
        "effect": effect,
        "method": method,
        "path": path,
        "request_fields": request_fields,
        "response_format": response_format,
        "response_fields": response_fields,
        "sample_response": sample_response,
    }


# Fields whose change breaks an already published reference. display_name and
# status are deliberately absent: renaming and deactivating stay allowed.
EXECUTION_CONTRACT_KEYS = (
    "effect",
    "method",
    "path",
    "request_fields",
    "response_format",
    "response_fields",
)


def operation_contract_snapshot(operation: dict[str, Any]) -> dict[str, Any]:
    """Deterministic execution-contract projection used by proofs and gates."""

    snapshot = {key: operation.get(key) for key in EXECUTION_CONTRACT_KEYS}
    snapshot["operation_id"] = operation.get("operation_id")
    return json.loads(_canonical_json(snapshot))


def operation_contract_hash(operation: dict[str, Any]) -> str:
    return _sha256(operation_contract_snapshot(operation))


# -- binding normalization -------------------------------------------------


def normalize_external_operation_bindings(raw: Any) -> list[dict[str, str]]:
    """Shape-only normalization of ``skill_config.external_operations``.

    Deduplicates and sorts ``{connection_id, operation_id}`` pairs. Existence,
    status and readiness are resolved separately against the live owner.
    """

    if raw in (None, "", []):
        return []
    if not isinstance(raw, list):
        raise ManagedConnectionError("invalid_external_operations", "external_operations must be a list")
    if len(raw) > 50:
        raise ManagedConnectionError("invalid_external_operations", "at most 50 external operations")
    seen: set[tuple[str, str]] = set()
    bindings: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"connection_id", "operation_id"}:
            raise ManagedConnectionError(
                "invalid_external_operations",
                "each binding must be {connection_id, operation_id}",
            )
        connection_id = _require_identifier(item.get("connection_id"), field="connection_id")
        operation_id = _require_identifier(item.get("operation_id"), field="operation_id")
        key = (connection_id, operation_id)
        if key in seen:
            continue
        seen.add(key)
        bindings.append({"connection_id": connection_id, "operation_id": operation_id})
    bindings.sort(key=lambda item: (item["connection_id"], item["operation_id"]))
    return bindings


def external_binding_hash(bindings: list[dict[str, str]]) -> str:
    return _sha256(
        [
            {"connection_id": item["connection_id"], "operation_id": item["operation_id"]}
            for item in bindings
        ]
    )


# -- row hydration ---------------------------------------------------------


@dataclass(frozen=True)
class ResolvedOperation:
    """Everything the shared executor needs for one outbound call."""

    connection_id: str
    connection_display_name: str
    base_url: str
    auth_type: str
    auth_config: dict[str, Any]
    secret: dict[str, Any]
    operation: dict[str, Any]
    config_revision: int


def _hydrate_row(row: dict[str, Any]) -> dict[str, Any]:
    operations_raw = loads_json(row.get("operations_json"), []) or []
    operations = operations_raw if isinstance(operations_raw, list) else []
    return {
        "connection_id": str(row.get("connection_id") or ""),
        "display_name": str(row.get("display_name") or ""),
        "status": str(row.get("status") or "active"),
        "base_url": str(row.get("base_url") or ""),
        "auth_type": str(row.get("auth_type") or "none"),
        "auth_config": loads_json(row.get("auth_config_json"), {}) or {},
        "secret_configured": bool(_text(row.get("encrypted_secret_json"))),
        "operations": operations,
        "config_revision": int(row.get("config_revision") or 0),
        "last_checked_revision": int(row.get("last_checked_revision") or 0),
        "last_check_status": str(row.get("last_check_status") or "needs_recheck"),
        "last_checked_at": row.get("last_checked_at"),
        "created_by": row.get("created_by"),
        "updated_by": row.get("updated_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def connection_ready(connection: dict[str, Any]) -> bool:
    """A connection is runnable only when it is active and freshly checked."""

    return (
        connection.get("status") == "active"
        and connection.get("last_check_status") == "success"
        and int(connection.get("config_revision") or 0) == int(connection.get("last_checked_revision") or 0)
    )


def connection_readiness_reason(connection: dict[str, Any]) -> str | None:
    if connection.get("status") != "active":
        return "connection_inactive"
    if int(connection.get("config_revision") or 0) != int(connection.get("last_checked_revision") or 0):
        return "connection_not_ready"
    if connection.get("last_check_status") != "success":
        return "connection_not_ready"
    return None


def _project_connection(connection: dict[str, Any], *, usage: dict[str, int] | None = None) -> dict[str, Any]:
    """Admin-facing projection. Never contains secret material."""

    operations = [
        {
            **operation,
            "in_use_count": int((usage or {}).get(str(operation.get("operation_id") or "")) or 0),
        }
        for operation in connection.get("operations") or []
    ]
    return {
        "connection_id": connection["connection_id"],
        "display_name": connection["display_name"],
        "status": connection["status"],
        "base_url": connection["base_url"],
        "auth_type": connection["auth_type"],
        "auth_config": connection["auth_config"],
        "secret_configured": connection["secret_configured"],
        "operations": operations,
        "config_revision": connection["config_revision"],
        "last_checked_revision": connection["last_checked_revision"],
        "last_check_status": connection["last_check_status"],
        "last_checked_at": connection["last_checked_at"],
        "ready": connection_ready(connection),
        "in_use_count": sum(item["in_use_count"] for item in operations),
        "created_by": connection["created_by"],
        "updated_by": connection["updated_by"],
        "created_at": connection["created_at"],
        "updated_at": connection["updated_at"],
    }


def _load_raw_row(conn: Any, connection_id: str, *, for_update: bool = False) -> dict[str, Any]:
    """Raw DB row, including the ciphertext. Never leaves this module."""

    row = fetch_one(
        conn,
        "SELECT * FROM managed_external_connections WHERE connection_id = %s"
        + (" FOR UPDATE" if for_update else ""),
        (connection_id,),
    )
    if not row:
        raise ManagedConnectionError("connection_not_found", f"connection {connection_id} not found")
    return row


def _load_row(conn: Any, connection_id: str, *, for_update: bool = False) -> dict[str, Any]:
    return _hydrate_row(_load_raw_row(conn, connection_id, for_update=for_update))


# -- secret handling -------------------------------------------------------


def _encrypt_secret(payload: dict[str, Any]) -> str | None:
    if not payload:
        return None
    try:
        manager = get_key_manager()
    except EncryptionKeyMissing as exc:
        # Fail closed: a credential must never be stored in clear text just
        # because the deployment has no persistent encryption key.
        raise ManagedConnectionError(
            "encryption_key_missing",
            "SETTINGS_ENCRYPTION_KEY is required before saving credentials",
        ) from exc
    return manager.encrypt(_canonical_json(payload))


def _decrypt_secret(cipher: Any) -> dict[str, Any]:
    raw = _text(cipher)
    if not raw:
        return {}
    try:
        plaintext = get_key_manager().decrypt(raw)
    except (EncryptionKeyMissing, EncryptionKeyMismatch) as exc:
        raise ManagedConnectionError(
            "authentication_failed",
            "stored credential cannot be decrypted by the active encryption key",
        ) from exc
    payload = loads_json(plaintext, {})
    return payload if isinstance(payload, dict) else {}


# -- published reference resolver -----------------------------------------


def resolve_published_operation_references(conn: Any) -> dict[tuple[str, str], list[dict[str, str]]]:
    """Scan every published reference to a managed operation.

    Three reference shapes are normalized by this one host resolver:

    * published ordinary Skill exact-version
      ``skill_config_json.external_operations``;
    * published ``general_workflow_v2`` ``external_action`` nodes;
    * the operations a published V2 Workflow reaches *indirectly*, through the
      exact child Skill Version frozen in its ``skill`` steps.

    The third one matters because a frozen child Version keeps running after the
    child publishes a newer one: without it, the older Version's operation would
    drop out of the usage count and become editable while a published Workflow
    still calls it. The UI never counts usage itself.
    """

    usage: dict[tuple[str, str], list[dict[str, str]]] = {}

    def _record(connection_id: str, operation_id: str, entry: dict[str, str]) -> None:
        if not connection_id or not operation_id:
            return
        usage.setdefault((connection_id, operation_id), []).append(entry)

    rows = fetch_all(
        conn,
        """
        SELECT skill_id, skill_version_id, skill_config_json, compiled_dsl_json
          FROM skill_versions
         WHERE is_published = 1
        """,
    )
    for row in rows:
        skill_id = str(row.get("skill_id") or "")
        version_id = str(row.get("skill_version_id") or "")
        config = loads_json(row.get("skill_config_json"), {}) or {}
        if isinstance(config, dict):
            raw_bindings = config.get("external_operations")
            if isinstance(raw_bindings, list):
                for item in raw_bindings:
                    if not isinstance(item, dict):
                        continue
                    _record(
                        _text(item.get("connection_id")),
                        _text(item.get("operation_id")),
                        {"kind": "skill", "skill_id": skill_id, "skill_version_id": version_id},
                    )
        compiled = loads_json(row.get("compiled_dsl_json"), {}) or {}
        if isinstance(compiled, dict) and compiled.get("format") == "general_workflow_v2":
            for node in _workflow_v2_external_action_nodes(compiled.get("nodes")):
                node_config = node.get("config") if isinstance(node.get("config"), dict) else {}
                _record(
                    _text(node_config.get("connection_id")),
                    _text(node_config.get("operation_id")),
                    {"kind": "workflow", "skill_id": skill_id, "skill_version_id": version_id},
                )
            frozen = compiled.get("frozen_dependencies")
            frozen_skills = frozen.get("skills") if isinstance(frozen, dict) else None
            for node_id, entry in (frozen_skills or {}).items():
                if not isinstance(entry, dict):
                    continue
                for binding in entry.get("external_bindings") or []:
                    if not isinstance(binding, dict):
                        continue
                    _record(
                        _text(binding.get("connection_id")),
                        _text(binding.get("operation_id")),
                        {
                            "kind": "workflow_child_skill",
                            "skill_id": skill_id,
                            "skill_version_id": version_id,
                            "child_skill_version_id": _text(entry.get("skill_version_id")),
                            "node_id": _text(node_id),
                        },
                    )
    return usage


def _workflow_v2_external_action_nodes(nodes: Any) -> list[dict[str, Any]]:
    """Every ``external_action`` node in one V2 definition, bodies included.

    V2 allows exactly one level of ``iteration``, and an iteration body may
    contain ``external_action``. The walk is therefore explicitly two levels
    deep rather than an open recursion: a third level would mean the definition
    violated the single-level iteration rule, and this resolver must not
    quietly accept a shape the validator rejects.
    """

    found: list[dict[str, Any]] = []

    def _collect(candidates: Any, *, allow_body: bool) -> None:
        if not isinstance(candidates, list):
            return
        for node in candidates:
            if not isinstance(node, dict):
                continue
            node_type = str(node.get("type") or "")
            config = node.get("config") if isinstance(node.get("config"), dict) else {}
            if node_type == "external_action":
                found.append(node)
            elif node_type == "iteration" and allow_body:
                body = config.get("body")
                if isinstance(body, dict):
                    _collect(body.get("nodes"), allow_body=False)

    _collect(nodes, allow_body=True)
    return found


def _usage_counts_for_connection(
    usage: dict[tuple[str, str], list[dict[str, str]]], connection_id: str
) -> dict[str, int]:
    return {
        operation_id: len(entries)
        for (conn_id, operation_id), entries in usage.items()
        if conn_id == connection_id
    }


# -- CRUD ------------------------------------------------------------------


def list_connections(conn: Any) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        "SELECT * FROM managed_external_connections ORDER BY display_name, connection_id",
    )
    usage = resolve_published_operation_references(conn)
    return [
        _project_connection(
            _hydrate_row(row),
            usage=_usage_counts_for_connection(usage, str(row.get("connection_id") or "")),
        )
        for row in rows
    ]


def get_connection(conn: Any, connection_id: str) -> dict[str, Any]:
    connection = _load_row(conn, connection_id)
    usage = resolve_published_operation_references(conn)
    return _project_connection(
        connection, usage=_usage_counts_for_connection(usage, connection["connection_id"])
    )


def create_connection(conn: Any, payload: dict[str, Any], *, actor: str) -> dict[str, Any]:
    connection_id = _require_identifier(payload.get("connection_id"), field="connection_id")
    if fetch_one(
        conn,
        "SELECT 1 FROM managed_external_connections WHERE connection_id = %s",
        (connection_id,),
    ):
        raise ManagedConnectionError("connection_exists", f"connection {connection_id} already exists")

    display_name = _require_display_name(payload.get("display_name"), field="display_name")
    base_url = _normalize_base_url(payload.get("base_url"))
    auth_type, auth_config, secret_payload = normalize_auth(
        payload.get("auth_type"),
        payload.get("auth_config"),
        payload.get("secret"),
        existing_secret_present=False,
    )
    raw_operations = payload.get("operations") or []
    if not isinstance(raw_operations, list) or len(raw_operations) > MAX_OPERATIONS_PER_CONNECTION:
        raise ManagedConnectionError(
            "invalid_operation", f"operations must be a list of at most {MAX_OPERATIONS_PER_CONNECTION}"
        )
    operations = [normalize_operation(item) for item in raw_operations]
    ids = [item["operation_id"] for item in operations]
    if len(set(ids)) != len(ids):
        raise ManagedConnectionError("invalid_operation", "duplicate operation_id")

    cipher = _encrypt_secret(secret_payload or {})
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO managed_external_connections(
          connection_id, display_name, status, base_url, auth_type, auth_config_json,
          encrypted_secret_json, operations_json, config_revision, last_checked_revision,
          last_check_status, last_checked_at, created_by, updated_by, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            connection_id,
            display_name,
            "active",
            base_url,
            auth_type,
            dumps_json(auth_config),
            cipher,
            dumps_json(operations),
            1,
            0,
            "needs_recheck",
            None,
            actor,
            actor,
            now,
            now,
        ),
    )
    return get_connection(conn, connection_id)


def update_connection(
    conn: Any, connection_id: str, payload: dict[str, Any], *, actor: str
) -> dict[str, Any]:
    """Update connection-level configuration.

    Only ``base_url``, ``auth_type``/``auth_config`` and ``secret`` are
    execution-relevant, so only they bump ``config_revision`` and force a
    re-check. Renaming or deactivating leaves the revision untouched.
    """

    raw_row = _load_raw_row(conn, connection_id, for_update=True)
    current = _hydrate_row(raw_row)
    unknown = set(payload) - {"display_name", "base_url", "auth_type", "auth_config", "secret", "status"}
    if unknown:
        raise ManagedConnectionError("invalid_update", f"unsupported fields: {sorted(unknown)}")

    display_name = (
        _require_display_name(payload.get("display_name"), field="display_name")
        if "display_name" in payload
        else current["display_name"]
    )
    status = current["status"]
    if "status" in payload:
        status = _text(payload.get("status"))
        if status not in CONNECTION_STATUSES:
            raise ManagedConnectionError("invalid_update", f"unsupported status: {status!r}")

    base_url = (
        _normalize_base_url(payload.get("base_url")) if "base_url" in payload else current["base_url"]
    )

    if "auth_type" in payload or "auth_config" in payload or "secret" in payload:
        requested_auth_type = _text(payload.get("auth_type")) or current["auth_type"]
        auth_type_unchanged = requested_auth_type == current["auth_type"]
        # Switching auth_type invalidates the stored credential, so the caller
        # must supply both the new config and the new secret in that request.
        requested_auth_config = (
            payload.get("auth_config")
            if "auth_config" in payload
            else (current["auth_config"] if auth_type_unchanged else {})
        )
        auth_type, auth_config, secret_payload = normalize_auth(
            requested_auth_type,
            requested_auth_config,
            payload.get("secret"),
            existing_secret_present=current["secret_configured"] and auth_type_unchanged,
        )
    else:
        auth_type, auth_config, secret_payload = current["auth_type"], current["auth_config"], None

    secret_changed = bool(secret_payload)
    cipher_sql_value: str | None
    if secret_changed:
        cipher_sql_value = _encrypt_secret(secret_payload or {})
    elif auth_type == "none":
        # Dropping auth also drops the stored credential; leaving it behind
        # would keep an unreachable secret in the row forever.
        cipher_sql_value = None
    else:
        cipher_sql_value = raw_row.get("encrypted_secret_json")

    config_changed = (
        base_url != current["base_url"]
        or auth_type != current["auth_type"]
        or auth_config != current["auth_config"]
        or secret_changed
    )
    config_revision = current["config_revision"] + 1 if config_changed else current["config_revision"]
    last_check_status = "needs_recheck" if config_changed else current["last_check_status"]

    execute(
        conn,
        """
        UPDATE managed_external_connections
           SET display_name = %s, status = %s, base_url = %s, auth_type = %s,
               auth_config_json = %s, encrypted_secret_json = %s,
               config_revision = %s, last_check_status = %s,
               updated_by = %s, updated_at = %s
         WHERE connection_id = %s
        """,
        (
            display_name,
            status,
            base_url,
            auth_type,
            dumps_json(auth_config),
            cipher_sql_value,
            config_revision,
            last_check_status,
            actor,
            utc_now_iso(),
            connection_id,
        ),
    )
    return get_connection(conn, connection_id)


def _write_operations(conn: Any, connection_id: str, operations: list[dict[str, Any]], *, actor: str) -> None:
    execute(
        conn,
        """
        UPDATE managed_external_connections
           SET operations_json = %s, updated_by = %s, updated_at = %s
         WHERE connection_id = %s
        """,
        (dumps_json(operations), actor, utc_now_iso(), connection_id),
    )


def create_operation(
    conn: Any, connection_id: str, payload: dict[str, Any], *, actor: str
) -> dict[str, Any]:
    current = _load_row(conn, connection_id, for_update=True)
    operation = normalize_operation(payload)
    operations = list(current["operations"])
    if any(str(item.get("operation_id")) == operation["operation_id"] for item in operations):
        raise ManagedConnectionError(
            "operation_exists", f"operation {operation['operation_id']} already exists"
        )
    if len(operations) >= MAX_OPERATIONS_PER_CONNECTION:
        raise ManagedConnectionError(
            "invalid_operation", f"at most {MAX_OPERATIONS_PER_CONNECTION} operations per connection"
        )
    operations.append(operation)
    _write_operations(conn, connection_id, operations, actor=actor)
    return get_connection(conn, connection_id)


def update_operation(
    conn: Any, connection_id: str, operation_id: str, payload: dict[str, Any], *, actor: str
) -> dict[str, Any]:
    current = _load_row(conn, connection_id, for_update=True)
    operations = list(current["operations"])
    index = next(
        (i for i, item in enumerate(operations) if str(item.get("operation_id")) == operation_id),
        None,
    )
    if index is None:
        raise ManagedConnectionError("operation_not_found", f"operation {operation_id} not found")
    existing = operations[index]

    merged = {**existing, **payload, "operation_id": operation_id}
    candidate = normalize_operation(merged)

    usage = resolve_published_operation_references(conn)
    if usage.get((connection_id, operation_id)):
        before = operation_contract_snapshot(normalize_operation(existing))
        after = operation_contract_snapshot(candidate)
        if before != after:
            raise ManagedConnectionError(
                "operation_contract_immutable",
                "this operation is referenced by a published version; create a new operation_id instead",
            )

    operations[index] = candidate
    _write_operations(conn, connection_id, operations, actor=actor)
    return get_connection(conn, connection_id)


def delete_operation(conn: Any, connection_id: str, operation_id: str, *, actor: str) -> dict[str, Any]:
    current = _load_row(conn, connection_id, for_update=True)
    operations = list(current["operations"])
    if not any(str(item.get("operation_id")) == operation_id for item in operations):
        raise ManagedConnectionError("operation_not_found", f"operation {operation_id} not found")
    usage = resolve_published_operation_references(conn)
    if usage.get((connection_id, operation_id)):
        raise ManagedConnectionError(
            "operation_referenced_by_published",
            "this operation is referenced by a published version and cannot be deleted",
        )
    operations = [item for item in operations if str(item.get("operation_id")) != operation_id]
    _write_operations(conn, connection_id, operations, actor=actor)
    return get_connection(conn, connection_id)


# -- connection check ------------------------------------------------------


def build_auth_headers(auth_type: str, auth_config: dict[str, Any], secret: dict[str, Any]) -> dict[str, str]:
    """Translate one stored credential into exactly one outbound header."""

    if auth_type == "none":
        return {}
    if auth_type == "bearer_token":
        token = _text(secret.get("token"))
        if not token:
            raise ManagedConnectionError("authentication_failed", "bearer token is not configured")
        return {"Authorization": f"Bearer {token}"}
    if auth_type == "api_key_header":
        header_name = _text(auth_config.get("header_name"))
        api_key = _text(secret.get("api_key"))
        if not header_name or not api_key:
            raise ManagedConnectionError("authentication_failed", "api key header is not configured")
        return {header_name: api_key}
    username = _text(auth_config.get("username"))
    password = _text(secret.get("password"))
    if not username or not password:
        raise ManagedConnectionError("authentication_failed", "basic credential is not configured")
    import base64

    encoded = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {encoded}"}


def check_connection(conn: Any, connection_id: str, *, actor: str) -> dict[str, Any]:
    """Side-effect-free reachability + credential check against ``base_url``.

    It never calls a business operation. Any HTTP answer other than 401/403
    proves the host is reachable and the credential is accepted, so a 404 on
    the service root still counts as a successful check.
    """

    import httpx

    raw_row = _load_raw_row(conn, connection_id, for_update=True)
    current = _hydrate_row(raw_row)
    secret = _decrypt_secret(raw_row.get("encrypted_secret_json"))
    ok = False
    detail = ""
    try:
        headers = build_auth_headers(current["auth_type"], current["auth_config"], secret)
    except ManagedConnectionError as exc:
        detail = exc.code
    else:
        try:
            response = httpx.request(
                "GET",
                current["base_url"] + "/",
                headers={"Accept": "application/json", **headers},
                timeout=httpx.Timeout(TOTAL_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            detail = "network_timeout"
        except httpx.HTTPError as exc:
            detail = f"network_error:{type(exc).__name__}"
        else:
            if int(response.status_code) in {401, 403}:
                detail = "authentication_failed"
            else:
                ok = True
                detail = f"http_{int(response.status_code)}"

    now = utc_now_iso()
    if ok:
        execute(
            conn,
            """
            UPDATE managed_external_connections
               SET last_check_status = 'success', last_checked_revision = config_revision,
                   last_checked_at = %s, updated_by = %s, updated_at = %s
             WHERE connection_id = %s
            """,
            (now, actor, now, connection_id),
        )
    else:
        execute(
            conn,
            """
            UPDATE managed_external_connections
               SET last_check_status = 'failed', last_checked_at = %s,
                   updated_by = %s, updated_at = %s
             WHERE connection_id = %s
            """,
            (now, actor, now, connection_id),
        )
    projected = get_connection(conn, connection_id)
    projected["check_result"] = {"ok": ok, "detail": detail}
    return projected


# -- resolution for authors and runtimes -----------------------------------


def build_operation_catalog(conn: Any) -> dict[str, Any]:
    """Member-safe catalog for authors and the authoring model.

    Only active + ready connections and active operations appear, and only with
    business names, effect and field contracts. No URL, no auth, no secret
    metadata, no revision internals.
    """

    connections: list[dict[str, Any]] = []
    for row in fetch_all(
        conn,
        "SELECT * FROM managed_external_connections ORDER BY display_name, connection_id",
    ):
        connection = _hydrate_row(row)
        if not connection_ready(connection):
            continue
        operations = [
            {
                "operation_id": operation.get("operation_id"),
                "display_name": operation.get("display_name"),
                "effect": operation.get("effect"),
                "request_fields": [
                    {
                        "field_key": item.get("field_key"),
                        "display_name": item.get("display_name"),
                        "type": item.get("type"),
                        "required": item.get("required"),
                    }
                    for item in operation.get("request_fields") or []
                ],
                "response_fields": [
                    {
                        "field_key": item.get("field_key"),
                        "display_name": item.get("display_name"),
                        "type": item.get("type"),
                        "required": item.get("required"),
                    }
                    for item in operation.get("response_fields") or []
                ],
            }
            for operation in connection["operations"]
            if str(operation.get("status") or "") == "active"
        ]
        if not operations:
            continue
        connections.append(
            {
                "connection_id": connection["connection_id"],
                "display_name": connection["display_name"],
                "operations": operations,
            }
        )
    return {"schema_version": 1, "connections": connections}


def resolve_binding(
    conn: Any,
    *,
    connection_id: str,
    operation_id: str,
    effect: str | None = None,
    require_ready: bool = True,
    lock: bool = False,
) -> dict[str, Any]:
    """Resolve one binding to its live operation, failing closed on any gap.

    Raises ``ManagedConnectionError`` whose ``code`` is already one of the
    frozen stable error codes, so callers can surface it verbatim.

    ``lock=True`` takes the same row lock ``update_operation`` /
    ``delete_operation`` take, so a publish transaction and an in-place
    operation edit serialize instead of both succeeding on stale snapshots.
    """

    row = fetch_one(
        conn,
        "SELECT * FROM managed_external_connections WHERE connection_id = %s"
        + (" FOR UPDATE" if lock else ""),
        (connection_id,),
    )
    if not row:
        raise ManagedConnectionError("connection_not_found", f"connection {connection_id} not found")
    connection = _hydrate_row(row)
    if connection["status"] != "active":
        raise ManagedConnectionError("connection_inactive", f"connection {connection_id} is inactive")
    if require_ready and not connection_ready(connection):
        raise ManagedConnectionError(
            "connection_not_ready", f"connection {connection_id} must be checked again"
        )
    operation = next(
        (
            item
            for item in connection["operations"]
            if str(item.get("operation_id") or "") == operation_id
        ),
        None,
    )
    if operation is None:
        raise ManagedConnectionError("operation_not_found", f"operation {operation_id} not found")
    if str(operation.get("status") or "") != "active":
        raise ManagedConnectionError("operation_not_found", f"operation {operation_id} is inactive")
    if effect is not None and str(operation.get("effect") or "") != effect:
        raise ManagedConnectionError(
            "operation_contract_mismatch",
            f"operation {operation_id} does not have effect {effect}",
        )
    return {
        "connection": connection,
        "operation": normalize_operation(operation),
        "encrypted_secret_json": row.get("encrypted_secret_json"),
    }


def resolve_operation_for_execution(
    conn: Any, *, connection_id: str, operation_id: str, effect: str | None = None
) -> ResolvedOperation:
    resolved = resolve_binding(
        conn, connection_id=connection_id, operation_id=operation_id, effect=effect, require_ready=True
    )
    connection = resolved["connection"]
    return ResolvedOperation(
        connection_id=connection["connection_id"],
        connection_display_name=connection["display_name"],
        base_url=connection["base_url"],
        auth_type=connection["auth_type"],
        auth_config=connection["auth_config"],
        secret=_decrypt_secret(resolved["encrypted_secret_json"]),
        operation=resolved["operation"],
        config_revision=connection["config_revision"],
    )


def resolve_bindings_for_version(
    conn: Any, bindings: list[dict[str, str]], *, require_ready: bool = True
) -> list[dict[str, Any]]:
    """Resolve a whole exact-version binding list for tool assembly.

    Bindings that cannot be resolved are dropped rather than raised: a stale
    binding must make the tool disappear, not break the whole run. The publish
    gate resolves the same list with hard failures instead.
    """

    resolved: list[dict[str, Any]] = []
    for binding in bindings:
        try:
            item = resolve_binding(
                conn,
                connection_id=binding["connection_id"],
                operation_id=binding["operation_id"],
                require_ready=require_ready,
            )
        except ManagedConnectionError:
            continue
        resolved.append(
            {
                "connection_id": item["connection"]["connection_id"],
                "connection_display_name": item["connection"]["display_name"],
                "operation": item["operation"],
                "config_revision": item["connection"]["config_revision"],
            }
        )
    return resolved


def lock_connections_for_publish(conn: Any, bindings: list[dict[str, str]]) -> list[str]:
    """Lock every referenced connection row in a stable order.

    ``update_operation`` / ``delete_operation`` already lock the connection row
    before scanning published references. Taking the same locks here — sorted by
    ``connection_id`` so two concurrent publishes cannot deadlock — makes the
    two paths serialize: a publish either sees the edit or blocks it, never both.
    """

    connection_ids = sorted({str(item["connection_id"]) for item in bindings})
    for connection_id in connection_ids:
        fetch_one(
            conn,
            "SELECT connection_id FROM managed_external_connections WHERE connection_id = %s FOR UPDATE",
            (connection_id,),
        )
    return connection_ids


def build_binding_proof(
    conn: Any, bindings: list[dict[str, str]], *, lock: bool = False
) -> dict[str, Any]:
    """Deterministic proof payload for run snapshots and the publish gate.

    Unresolvable bindings are recorded as ``unresolved`` so a proof taken while
    a connection was broken can never match a later publish-time recomputation.

    ``lock=True`` is used by the publish transaction so the recomputation and
    the publish write happen under the same row locks the operation editor takes.
    """

    if lock:
        lock_connections_for_publish(conn, bindings)
    contract_snapshots: dict[str, Any] = {}
    revisions: dict[str, int] = {}
    unresolved: list[dict[str, str]] = []
    for binding in bindings:
        key = f"{binding['connection_id']}:{binding['operation_id']}"
        try:
            item = resolve_binding(
                conn,
                connection_id=binding["connection_id"],
                operation_id=binding["operation_id"],
                require_ready=True,
            )
        except ManagedConnectionError as exc:
            unresolved.append({**binding, "error_code": exc.code})
            continue
        contract_snapshots[key] = operation_contract_snapshot(item["operation"])
        revisions[binding["connection_id"]] = int(item["connection"]["config_revision"])
    return {
        "external_bindings": [dict(item) for item in bindings],
        "external_binding_hash": external_binding_hash(bindings),
        "external_operation_contract_snapshots": contract_snapshots,
        "external_connection_config_revisions": dict(sorted(revisions.items())),
        "external_unresolved_bindings": unresolved,
    }
