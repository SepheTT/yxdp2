from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.storage import (
    STORAGE_BACKEND_LOCAL,
    STORAGE_STATUS_AVAILABLE,
    build_file_storage_key,
    get_storage,
    resolve_legacy_stored_path,
)
from app.services.skill_authoring_service import resolve_skill_authoring_bundle
from app.services.clinical_method_bundle_service import normalize_reasoning_schema_execution_mode
from app.services.skill_config_service import (
    infer_skill_scope,
    normalize_capability_type,
    normalize_optional_json_object,
    normalize_skill_config,
)
from app.services.data_table_service import delete_skill_data_tables
from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER
from app.services.default_agent_substrate_marker import default_agent_substrate_exclusion_sql
from app.services.external_operation_skill_tools import (
    AMBIGUOUS_OPERATION_ID_CODE,
    external_operations_runtime_eligible,
    find_ambiguous_operation_ids,
)
from app.services.managed_external_connection_service import (
    ManagedConnectionError,
    build_binding_proof,
    normalize_external_operation_bindings,
    resolve_binding,
)
from app.services.managed_external_operation_executor import executed_external_write_modes
from app.services.skill_package_service import create_skill_package, update_skill_package_materialization
from app.services.skill_predicates import is_skill_drift
from app.services.output_artifact_contract_service import normalize_output_artifact_contract
from app.services.tool_runtime.tool_authority import load_tool_runtime_tools, normalize_tool_runtime_tools
from app.skills_runtime.compiler import compile_skill
from app.skills_runtime.validator import validate_compiled_skill

logger = logging.getLogger(__name__)


def _assert_external_operations_allowed(
    conn: Any,
    bindings: list[dict[str, str]],
    *,
    execution_profile: str,
    runtime_mode: str,
    execution_protocol: str,
    skill_id: str = "",
    runtime_adapter: str = "",
) -> None:
    """Gate the *write* of an external operation binding on a new version.

    This is the first of three checks that share one eligibility rule
    (``external_operations_runtime_eligible``). Runtime assembly and the publish
    gate re-derive the same rule from the live rows, because package import,
    blueprint creation, version cloning and bootstrap also write
    ``skill_config_json`` without passing through here.
    """

    if not bindings:
        return
    if not external_operations_runtime_eligible(
        execution_profile=execution_profile,
        runtime_mode=runtime_mode,
        execution_protocol=execution_protocol,
        skill_id=skill_id,
        runtime_adapter=runtime_adapter,
    ):
        raise ValueError(
            "external_operations_runtime_not_supported: "
            f"{execution_profile or '?'}/{runtime_mode or '?'}/{execution_protocol or '?'}"
        )
    identities: list[tuple[str, str, str]] = []
    for binding in bindings:
        try:
            resolved = resolve_binding(
                conn,
                connection_id=binding["connection_id"],
                operation_id=binding["operation_id"],
                require_ready=True,
            )
        except ManagedConnectionError as exc:
            raise ValueError(
                f"external_operation_unavailable:{binding['connection_id']}/{binding['operation_id']}:{exc.code}"
            ) from exc
        identities.append(
            (
                str(resolved["operation"].get("effect") or ""),
                binding["operation_id"],
                binding["connection_id"],
            )
        )
    # The model can only name an operation_id, so one id must mean one system
    # inside one tool. Refuse the binding rather than let a write land in
    # whichever connection happened to be resolved last.
    ambiguous = find_ambiguous_operation_ids(identities)
    if ambiguous:
        raise ValueError(f"{AMBIGUOUS_OPERATION_ID_CODE}:{','.join(ambiguous)}")


def _assert_external_operation_publish_proof(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    runtime_mode: str,
    owner_user_id: str,
) -> None:
    """Publish gate for an ordinary Skill bound to managed external operations.

    One line of logic, two callers: this raises, and
    :func:`external_operation_publish_readiness` reports the same verdict
    read-only so the editor can show it *before* the user presses 发布.  Both go
    through :func:`_resolve_external_operation_publish_proof`, so the screen can
    never promise something the gate would then refuse.
    """

    verdict = _resolve_external_operation_publish_proof(
        conn,
        skill_id=skill_id,
        version_id=version_id,
        runtime_mode=runtime_mode,
        owner_user_id=owner_user_id,
        lock=True,
    )
    if verdict["blocking_message"]:
        raise ValueError(verdict["blocking_message"])


def _resolve_external_operation_publish_proof(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    runtime_mode: str,
    owner_user_id: str,
    lock: bool,
) -> dict[str, Any]:
    """Whether this exact Version may be published, and why not if it may not.

    The verdict trusts nothing the client sends and nothing stored on the
    Version:

    1. It re-reads the binding from this exact Version and re-derives runtime
       eligibility from the live rows, so a binding smuggled in by package
       import, cloning or direct SQL onto a clinical, workflow or code-block
       version blocks publishing instead of quietly shipping.
    2. It re-resolves every operation against the live connection owner — with
       ``lock=True`` under the same row locks the operation editor takes, so an
       inactive connection, a stale ``config_revision``, a removed operation or
       a concurrent in-place contract edit blocks publishing.  The read-only
       projection passes ``lock=False``: a screen refresh must not take publish
       locks.
    3. It then *queries* ``general_runs`` for a successful, terminal,
       ``run_purpose='studio_eval'`` full run of this exact version whose stored
       snapshot matches the freshly recomputed binding hash, connection revisions
       and operation contract snapshots.
    4. The test mode of every bound write comes from that run's host-written
       events, i.e. from writes the host actually executed and that actually
       succeeded — never from a snapshot of what the caller intended.
    5. Node tests, failed runs, cancelled runs, production runs and client
       supplied run ids can never satisfy it, and no "tested" flag is written
       back to the Version.

    ``blocking_message`` is the exact string the publish path raises; the rest of
    the payload is business-safe fact for the editor.
    """

    verdict: dict[str, Any] = {
        "applicable": False,
        "ready": True,
        "reason_code": None,
        "blocking_message": None,
        "write_operations": [],
        "tested_write_modes": {},
        "test_mode": None,
    }
    if runtime_mode == "workflow":
        # V2 Workflow proof (definition/dependency/input hashes) is owned by the
        # V2 publish path; external bindings are never stored on those versions.
        return verdict
    version_row = fetch_one(
        conn,
        """
        SELECT sv.skill_config_json, sv.runtime_mode, sv.execution_protocol, sv.runtime_adapter,
               s.execution_profile, s.skill_id
          FROM skill_versions sv
          JOIN skills s ON s.skill_id = sv.skill_id
         WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    config = loads_json((version_row or {}).get("skill_config_json"), {}) or {}
    bindings = normalize_external_operation_bindings(
        config.get("external_operations") if isinstance(config, dict) else None
    )
    if not bindings:
        return verdict
    verdict["applicable"] = True

    def _blocked(reason_code: str, message: str) -> dict[str, Any]:
        verdict["ready"] = False
        verdict["reason_code"] = reason_code
        verdict["blocking_message"] = message
        return verdict

    if not external_operations_runtime_eligible(
        execution_profile=(version_row or {}).get("execution_profile"),
        runtime_mode=(version_row or {}).get("runtime_mode"),
        execution_protocol=(version_row or {}).get("execution_protocol"),
        skill_id=(version_row or {}).get("skill_id"),
        runtime_adapter=(version_row or {}).get("runtime_adapter"),
    ):
        return _blocked(
            "external_operations_runtime_not_supported",
            "cannot publish: external_operations_runtime_not_supported for this version",
        )

    # lock=True holds the connection rows for the rest of the publish
    # transaction, so an operation edit cannot slip in between this
    # recomputation and the version being marked published.
    current = build_binding_proof(conn, bindings, lock=lock)
    if current["external_unresolved_bindings"]:
        first = current["external_unresolved_bindings"][0]
        return _blocked(
            str(first.get("error_code") or "external_operation_unavailable"),
            "cannot publish: external_operation_unavailable:"
            f"{first['connection_id']}/{first['operation_id']}:{first['error_code']}",
        )

    def _effect_of(item: dict[str, str]) -> str:
        snapshot = current["external_operation_contract_snapshots"].get(
            f"{item['connection_id']}:{item['operation_id']}"
        )
        return str((snapshot or {}).get("effect") or "")

    ambiguous = find_ambiguous_operation_ids(
        (_effect_of(item), item["operation_id"], item["connection_id"]) for item in bindings
    )
    if ambiguous:
        return _blocked(
            AMBIGUOUS_OPERATION_ID_CODE,
            f"cannot publish: {AMBIGUOUS_OPERATION_ID_CODE}:{','.join(ambiguous)}",
        )

    required_write_keys = {
        f"{item['connection_id']}:{item['operation_id']}"
        for item in bindings
        if _effect_of(item) == "write"
    }
    verdict["write_operations"] = _external_write_operation_names(
        conn, [item for item in bindings if _effect_of(item) == "write"]
    )

    # The publish authorization path treats `owner_user_id or updated_by` as the
    # effective owner for legacy rows, so this filter must use the same value.
    # An empty set would otherwise mean "accept anyone's studio_eval run", which
    # is the opposite of the intended restriction — so it fails closed instead.
    allowed_users = {value for value in (str(owner_user_id or "").strip(),) if value}
    if not allowed_users:
        return _blocked(
            "external_operation_proof_owner_unknown",
            "cannot publish: external_operation_proof_owner_unknown — this skill has no "
            "owner to attribute the saved-version test to",
        )
    rows = fetch_all(
        conn,
        """
        SELECT run_id, user_id, skill_version_snapshot_json
          FROM general_runs
         WHERE skill_id = %s
           AND skill_version_id = %s
           AND run_purpose = 'studio_eval'
           AND status = 'success'
         ORDER BY created_at DESC
         LIMIT 50
        """,
        (skill_id, version_id),
    )
    for row in rows:
        if str(row.get("user_id") or "") not in allowed_users:
            continue
        snapshot = loads_json(row.get("skill_version_snapshot_json"), {}) or {}
        proof = snapshot.get("external_operation_proof") if isinstance(snapshot, dict) else None
        if not isinstance(proof, dict):
            continue
        if proof.get("external_binding_hash") != current["external_binding_hash"]:
            continue
        if proof.get("external_connection_config_revisions") != current[
            "external_connection_config_revisions"
        ]:
            continue
        if proof.get("external_operation_contract_snapshots") != current[
            "external_operation_contract_snapshots"
        ]:
            continue
        # Both sample and real writes support publishing, but every bound write
        # must have actually been executed and succeeded inside this run. The
        # modes come from host-written run events, which no client can forge.
        executed = executed_external_write_modes(conn, str(row.get("run_id") or ""))
        if required_write_keys - set(executed):
            continue
        verdict["tested_write_modes"] = {
            key: executed[key] for key in sorted(required_write_keys) if key in executed
        }
        modes = set(verdict["tested_write_modes"].values())
        # "real" only when every bound write was really sent: one sampled write
        # in the run means the publish evidence is a sample.
        verdict["test_mode"] = (
            "real" if modes == {"real"} else "sample" if modes else None
        )
        return verdict

    return _blocked(
        "external_operation_proof_required",
        "cannot publish: external_operation_proof_required — run a full saved-version test "
        "with the current external operation binding first",
    )


def _external_write_operation_names(
    conn: Any, bindings: list[dict[str, str]]
) -> list[dict[str, str]]:
    """Business names of the bound writes, for the confirmation and the gate copy.

    Address, auth and secret state are structurally absent from what is read
    here — only the two display names a user needs to recognise the target.
    """

    from app.services.managed_external_connection_service import resolve_binding

    named: list[dict[str, str]] = []
    for binding in bindings:
        try:
            resolved = resolve_binding(
                conn,
                connection_id=binding["connection_id"],
                operation_id=binding["operation_id"],
                require_ready=True,
            )
        except ManagedConnectionError:
            continue
        named.append({
            "connection_id": binding["connection_id"],
            "operation_id": binding["operation_id"],
            "system_name": str(resolved["connection"].get("display_name") or ""),
            "operation_name": str(resolved["operation"].get("display_name") or ""),
        })
    return named


def external_operation_publish_readiness(
    conn: Any, *, skill_id: str, version_id: str, owner_user_id: str
) -> dict[str, Any]:
    """Read-only publish verdict for one exact Version, for the editor.

    Same resolver as the gate, without its locks and without raising: the editor
    can therefore say 「已用样例测试过，可以发布」 or name the exact reason it cannot,
    *before* the user presses 发布 — and the answer survives a refresh because it
    is a host read rather than a run the page happened to witness.
    """

    row = fetch_one(
        conn,
        "SELECT runtime_mode FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s",
        (skill_id, version_id),
    )
    verdict = _resolve_external_operation_publish_proof(
        conn,
        skill_id=skill_id,
        version_id=version_id,
        runtime_mode=str((row or {}).get("runtime_mode") or ""),
        owner_user_id=owner_user_id,
        lock=False,
    )
    # `blocking_message` is the publish path's own English string; the editor
    # renders business copy from the stable code instead.
    return {key: value for key, value in verdict.items() if key != "blocking_message"}


def set_version_external_operations(
    conn,
    *,
    skill_id: str,
    version_id: str,
    bindings: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Write a managed binding onto one exact, *unpublished* Version.

    The package-materialised deep-agent path creates its Version through the
    package importer rather than :func:`create_skill_version`, and that importer
    deliberately refuses to carry a binding (a third-party package must never
    self-authorize).  So the authoring Apply writes it here instead — through the
    *same* eligibility/resolution gate ``create_skill_version`` uses, never
    through a second rule.

    Refuses on a published Version: a binding is version-owned capability, and
    editing a live one would change what the published Skill can reach.
    """

    normalized = normalize_external_operation_bindings(bindings)
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_config_json, sv.runtime_mode, sv.execution_protocol, sv.runtime_adapter,
               sv.is_published, s.execution_profile, s.skill_scope
          FROM skill_versions sv
          JOIN skills s ON s.skill_id = sv.skill_id
         WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise ValueError("skill version not found")
    if row.get("is_published"):
        raise ValueError("external_operations_published_version_immutable")
    _assert_external_operations_allowed(
        conn,
        normalized,
        execution_profile=str(row.get("execution_profile") or ""),
        runtime_mode=str(row.get("runtime_mode") or ""),
        execution_protocol=str(row.get("execution_protocol") or ""),
        skill_id=skill_id,
        runtime_adapter=str(row.get("runtime_adapter") or ""),
    )
    scope = infer_skill_scope(
        row.get("skill_scope"), execution_profile=str(row.get("execution_profile") or "")
    )
    config = normalize_skill_config(scope, loads_json(row.get("skill_config_json"), {}) or {})
    config["external_operations"] = normalized
    execute(
        conn,
        "UPDATE skill_versions SET skill_config_json = %s WHERE skill_id = %s AND skill_version_id = %s",
        (dumps_json(config), skill_id, version_id),
    )
    return normalized


def _assert_can_transition_to_published(skill: dict | None) -> None:
    if not skill:
        raise ValueError("skill not found")
    if (skill.get("status") or "") == "archived":
        raise ValueError("skill_archived_must_restore_first")
    if is_skill_drift(skill):
        raise ValueError("skill_drift_repair_required")


REVIEW_TYPE_KEYWORDS: list[tuple[str, list[str]]] = [
    ("stroke_medication_review", ["脑卒中", "脑梗", "缺血性卒中", "卒中", "二级预防"]),
    ("pneumonia_medication_review", ["肺炎", "呼吸道感染", "社区获得性肺炎", "院内肺炎"]),
    ("ppi_medication_review", ["ppi", "质子泵", "奥美拉唑", "泮托拉唑", "艾司奥美拉唑", "上消化道"]),
    ("antibiotic_medication_review", ["抗菌", "抗生素", "抗感染", "药敏", "培养", "头孢", "青霉素", "碳青霉烯"]),
]

ALLOWED_EXECUTION_PROFILES = {"medical_strict", "general_flexible"}
ALLOWED_SKILL_KINDS = {"prompt", "package", "workflow"}
ALLOWED_DOMAIN_ENGINES = {"general", "clinical"}
ALLOWED_RUNTIME_ADAPTERS = {
    "prompt",
    "tool_runtime",
    "deep_agent",
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    "workflow",
    "clinical_case",
    "clinical_event",
    "clinical_table_batch",
    "clinical_prescription_json",
    "consult",
    "research",
    "compliance",
}
ALLOWED_ENTRY_SHELL_POLICIES = {"auto", "chat", "case_workspace"}
_SKILL_SCRIPT_REF_RE = re.compile(r"/skill/scripts/([A-Za-z0-9_.-]+)")


def _normalize_text(value: str) -> str:
    return "\n".join(line.rstrip() for line in str(value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def _slug_text(value: str) -> str:
    base = str(value or "").strip().lower()
    base = re.sub(r"[^a-z0-9_]+", "_", base)
    base = re.sub(r"_+", "_", base).strip("_")
    return base


def _json_like_equal(left: Any, right: Any) -> bool:
    return dumps_json(left) == dumps_json(right)


def _referenced_skill_scripts(logic_notes: Any) -> list[str]:
    text = str(logic_notes or "")
    seen: set[str] = set()
    scripts: list[str] = []
    for match in _SKILL_SCRIPT_REF_RE.finditer(text):
        name = match.group(1).strip()
        if not name or name in {".", ".."} or "/" in name or "\\" in name:
            continue
        if name not in seen:
            seen.add(name)
            scripts.append(name)
    return scripts


def _resolve_version_bundle_root(conn: Any, version: dict[str, Any]) -> str:
    raw_root = str(version.get("bundle_root_path") or "").strip()
    if not raw_root:
        package_id = str(version.get("package_id") or "").strip()
        if package_id:
            row = fetch_one(
                conn,
                "SELECT bundle_root_path FROM skill_packages WHERE package_id = %s",
                (package_id,),
            )
            raw_root = str((row or {}).get("bundle_root_path") or "").strip()
    return str(resolve_legacy_stored_path(raw_root)) if raw_root else ""


def _validate_referenced_skill_scripts(conn: Any, version: dict[str, Any]) -> None:
    referenced = _referenced_skill_scripts(version.get("logic_notes"))
    if not referenced:
        return
    bundle_root = _resolve_version_bundle_root(conn, version)
    if not bundle_root:
        raise ValueError("referenced_skill_scripts_bundle_missing")
    scripts_dir = Path(bundle_root) / "scripts"
    if not scripts_dir.is_dir():
        raise ValueError("referenced_skill_scripts_bundle_missing")
    missing = [name for name in referenced if not (scripts_dir / name).is_file()]
    if missing:
        raise ValueError("referenced_skill_scripts_missing: " + ", ".join(missing))


def _normalize_optional_short_text(raw: Any, *, field_name: str, max_len: int = 120) -> str | None:
    value = str(raw or "").strip()
    if not value:
        return None
    if len(value) > max_len:
        raise ValueError(f"{field_name} must be <= {max_len} chars")
    return value


def _normalize_skill_kind(raw: Any, *, runtime_mode: str = "default") -> str:
    value = str(raw or "").strip().lower()
    if value:
        if value not in ALLOWED_SKILL_KINDS:
            raise ValueError("skill_kind must be prompt, package, or workflow")
        return value
    return "workflow" if runtime_mode == "workflow" else "package"


def _coerce_skill_kind(raw: Any, *, runtime_mode: str = "default") -> str:
    try:
        return _normalize_skill_kind(raw, runtime_mode=runtime_mode)
    except ValueError:
        return _normalize_skill_kind(None, runtime_mode=runtime_mode)


def _normalize_domain_engine(raw: Any, *, execution_profile: str = "") -> str:
    value = str(raw or "").strip().lower()
    if value:
        if value not in ALLOWED_DOMAIN_ENGINES:
            raise ValueError("domain_engine must be general or clinical")
        return value
    return "general" if str(execution_profile or "").strip() == "general_flexible" else "clinical"


def _coerce_domain_engine(raw: Any, *, execution_profile: str = "") -> str:
    try:
        return _normalize_domain_engine(raw, execution_profile=execution_profile)
    except ValueError:
        return _normalize_domain_engine(None, execution_profile=execution_profile)


def _normalize_capability_family(
    raw: Any,
    *,
    capability_type: Any = None,
    execution_profile: str = "",
    runtime_mode: str = "default",
) -> str:
    explicit = _normalize_optional_short_text(raw, field_name="capability_family")
    if explicit:
        return explicit
    legacy = normalize_capability_type(capability_type)
    if legacy:
        return legacy
    if str(execution_profile or "").strip() == "medical_strict":
        return "evaluate"
    if runtime_mode == "workflow":
        return "automate"
    return "utility"


def _normalize_domain_profile(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("domain_profile must be an object")
    return raw


def _normalize_runtime_adapter(raw: Any, *, execution_profile: str = "", runtime_mode: str = "default") -> str:
    value = str(raw or "").strip()
    if value:
        if value not in ALLOWED_RUNTIME_ADAPTERS:
            raise ValueError(
                "runtime_adapter must be one of: "
                + ", ".join(sorted(ALLOWED_RUNTIME_ADAPTERS))
            )
        return value
    if runtime_mode == "workflow":
        return "workflow"
    if runtime_mode == "deep_agent":
        return "deep_agent"
    if str(execution_profile or "").strip() == "medical_strict":
        return "clinical_case"
    return "prompt"


def _coerce_runtime_adapter(raw: Any, *, execution_profile: str = "", runtime_mode: str = "default") -> str:
    try:
        return _normalize_runtime_adapter(
            raw,
            execution_profile=execution_profile,
            runtime_mode=runtime_mode,
        )
    except ValueError:
        return _normalize_runtime_adapter(
            None,
            execution_profile=execution_profile,
            runtime_mode=runtime_mode,
        )


def _normalize_entry_shell_policy(raw: Any, *, field_name: str = "entry_shell_policy") -> str:
    value = str(raw or "").strip().lower()
    if not value:
        return "auto"
    if value == "general_run":
        return "chat"
    if value not in ALLOWED_ENTRY_SHELL_POLICIES:
        raise ValueError(
            f"{field_name} must be one of: " + ", ".join(sorted(ALLOWED_ENTRY_SHELL_POLICIES))
        )
    return value


def _coerce_entry_shell_policy(raw: Any) -> str:
    try:
        return _normalize_entry_shell_policy(raw)
    except ValueError:
        return "auto"


def _normalize_output_object_types(
    raw: Any,
    *,
    execution_profile: str = "",
    runtime_mode: str = "default",
) -> list[str]:
    if isinstance(raw, list):
        values: list[str] = []
        seen: set[str] = set()
        for item in raw:
            value = str(item or "").strip()
            if not value or value in seen:
                continue
            seen.add(value)
            values.append(value)
        if values:
            return values
    if str(execution_profile or "").strip() == "medical_strict":
        return ["finding"]
    if runtime_mode in {"deep_agent", "workflow"}:
        return ["artifact"]
    return ["consult_answer"]


def _normalize_launch_contract_payload(raw: Any, *, field_name: str) -> dict[str, Any] | None:
    """Canonicalise an explicit launch contract for persistence.

    A v3 contract round-trips with its ``completion`` block intact. Any explicit
    contract that fails validation raises with the stable completion error code
    so callers surface a config failure instead of persisting bad state.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{field_name} must be an object")
    from app.services.launch_contract_service import (
        CompletionContractError,
        normalize_launch_contract_payload,
    )

    try:
        return normalize_launch_contract_payload(raw)
    except CompletionContractError as exc:
        raise ValueError(f"{field_name} is invalid: {exc.error_code}: {exc.detail}") from exc


def _refresh_launch_contract_for_publish(
    skill_row: dict[str, Any],
    version: dict[str, Any],
) -> dict[str, Any] | None:
    """Recompute the persisted launch contract for a publish transition.

    A stored v3 contract is authored state, not something inference may
    re-derive: publish re-canonicalises it so ``completion`` round-trips
    verbatim. Only versions without a v3 contract fall back to inference.
    """
    from app.services.launch_contract_service import (
        CONTRACT_SCHEMA_VERSION_V3,
        infer_launch_contract,
        normalize_launch_contract_payload,
    )

    raw = loads_json((version or {}).get("launch_contract_json"), None)
    if (
        isinstance(raw, dict)
        and str(raw.get("contract_schema_version") or "").strip().lower() == CONTRACT_SCHEMA_VERSION_V3
    ):
        return normalize_launch_contract_payload(raw)
    return infer_launch_contract(skill=skill_row or {}, version=version)


def _apply_skill_canonical_fields(skill: dict[str, Any], version: dict[str, Any] | None = None) -> dict[str, Any]:
    item = dict(skill)
    runtime_mode = str((version or {}).get("runtime_mode") or "").strip() or "default"
    item["skill_scope"] = infer_skill_scope(
        item.get("skill_scope"),
        execution_profile=str(item.get("execution_profile") or ""),
    )
    item["capability_type"] = normalize_capability_type(item.get("capability_type"))
    item["skill_kind"] = _coerce_skill_kind(item.get("skill_kind"), runtime_mode=runtime_mode)
    item["domain_engine"] = _coerce_domain_engine(
        item.get("domain_engine"),
        execution_profile=str(item.get("execution_profile") or ""),
    )
    item["capability_family"] = _normalize_capability_family(
        item.get("capability_family"),
        capability_type=item.get("capability_type"),
        execution_profile=str(item.get("execution_profile") or ""),
        runtime_mode=runtime_mode,
    )
    item["domain_profile"] = loads_json(item.get("domain_profile_json"), None)
    item["default_launch_contract"] = loads_json(item.get("default_launch_contract_json"), None)
    if version:
        item["runtime_adapter"] = _coerce_runtime_adapter(
            version.get("runtime_adapter"),
            execution_profile=str(item.get("execution_profile") or ""),
            runtime_mode=runtime_mode,
        )
        item["output_object_types"] = _normalize_output_object_types(
            loads_json(version.get("output_object_types_json"), None),
            execution_profile=str(item.get("execution_profile") or ""),
            runtime_mode=runtime_mode,
        )
    return item


def _resolve_runner_scope_for_skill(
    skill: dict[str, Any] | None,
    *,
    version: dict[str, Any] | None = None,
) -> str:
    item = dict(skill or {})
    if version:
        runtime_mode = str(version.get("runtime_mode") or "default")
        item["runtime_adapter"] = _coerce_runtime_adapter(
            version.get("runtime_adapter"),
            execution_profile=str(item.get("execution_profile") or ""),
            runtime_mode=runtime_mode,
        )

    runtime_adapter = str(item.get("runtime_adapter") or "").strip().lower()
    domain_engine = str(item.get("domain_engine") or "").strip().lower()
    execution_profile = str(item.get("execution_profile") or "").strip().lower()

    if runtime_adapter == "clinical_event":
        return "general"
    if runtime_adapter == "clinical_table_batch":
        return "case"
    if runtime_adapter == "clinical_case" or domain_engine == "clinical":
        return "case"
    if runtime_adapter in {"prompt", "workflow", "deep_agent", DEFAULT_AGENT_RUNTIME_ADAPTER} or domain_engine == "general":
        return "general"
    if execution_profile == "general_flexible":
        return "general"
    if execution_profile == "medical_strict":
        return "case"
    return infer_skill_scope(item.get("skill_scope"), execution_profile=execution_profile)


def resolve_preferred_entry_shell(
    skill: dict[str, Any] | None,
    version: dict[str, Any] | None = None,
    *,
    launch_contract: dict[str, Any] | None = None,
) -> str | None:
    runner_scope = _resolve_runner_scope_for_skill(skill, version=version)
    if runner_scope == "case":
        return "case_workspace"
    if launch_contract and str(launch_contract.get("mode") or "").strip() != "chat":
        return None
    return "chat"


def _apply_skill_package_summary(skill: dict[str, Any], version: dict[str, Any] | None = None) -> dict[str, Any]:
    item = dict(skill)
    package_fields = {
        "package_id": None,
        "package_source_type": None,
        "package_source_ref": None,
        "package_source_repo": None,
        "package_source_path": None,
        "package_source_branch": None,
        "package_import_status": None,
        "package_pack_format": None,
    }
    if version:
        package_fields = {
            "package_id": version.get("package_id"),
            "package_source_type": version.get("package_source_type"),
            "package_source_ref": version.get("package_source_ref"),
            "package_source_repo": version.get("package_source_repo"),
            "package_source_path": version.get("package_source_path"),
            "package_source_branch": version.get("package_source_branch"),
            "package_import_status": version.get("package_import_status"),
            "package_pack_format": version.get("package_pack_format"),
        }
    item.update(package_fields)
    return item


def _safe_skill_code(review_type: str, file_name: str) -> str:
    review_slug = _slug_text(review_type.replace("_medication_review", "")) or "skill"
    file_slug = _slug_text(file_name.rsplit(".", 1)[0])[:24]
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    rand = uuid.uuid4().hex[:6]
    if file_slug:
        return f"md_{review_slug}_{file_slug}_{timestamp}_{rand}"
    return f"md_{review_slug}_{timestamp}_{rand}"


def _extract_markdown_title(markdown_text: str, file_name: str) -> str:
    for line in markdown_text.splitlines():
        text = line.strip()
        if not text:
            continue
        if text.startswith("#"):
            title = re.sub(r"^#+\s*", "", text).strip()
            if title:
                return title[:80]
        if len(text) >= 4:
            return text[:80]
    stem = file_name.rsplit(".", 1)[0].strip()
    return stem[:80] if stem else "导入Skill"


def _detect_review_type(markdown_text: str) -> str:
    lowered = markdown_text.lower()
    scored: list[tuple[int, str]] = []
    for review_type, keywords in REVIEW_TYPE_KEYWORDS:
        hit = sum(1 for token in keywords if token.lower() in lowered)
        if hit > 0:
            scored.append((hit, review_type))
    if not scored:
        return "stroke_medication_review"
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def _detect_skill_category(markdown_text: str) -> str:
    lowered = markdown_text.lower()
    if any(token in lowered for token in ["处方", "药物", "用药", "剂量", "疗程"]):
        return "drug"
    return "disease"


def _extract_section(markdown_text: str, heading_keywords: list[str], *, max_chars: int = 1800) -> str:
    lines = markdown_text.splitlines()
    for idx, line in enumerate(lines):
        title = line.strip().lstrip("#").strip().lower()
        if not title:
            continue
        if not any(keyword.lower() in title for keyword in heading_keywords):
            continue
        collected: list[str] = []
        for inner in lines[idx + 1 :]:
            if inner.strip().startswith("#"):
                break
            collected.append(inner.rstrip())
            if len("\n".join(collected)) >= max_chars:
                break
        section_text = _normalize_text("\n".join(collected))
        if section_text:
            return section_text[:max_chars]
    return ""


def _split_by_headings(markdown_text: str) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    current_title = "文档主体"
    current_level = 1
    current_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_lines, sections, current_title, current_level
        body = _normalize_text("\n".join(current_lines))
        if not body:
            current_lines = []
            return
        sections.append(
            {
                "title": current_title[:80] or "未命名章节",
                "level": current_level,
                "body": body,
                "section_idx": len(sections),
            }
        )
        current_lines = []

    for raw in markdown_text.splitlines():
        heading = re.match(r"^(#{1,6})\s*(.+?)\s*$", raw.strip())
        if heading:
            _flush()
            current_level = len(heading.group(1))
            current_title = heading.group(2).strip() or "未命名章节"
            continue
        current_lines.append(raw.rstrip())
    _flush()
    if not sections and _normalize_text(markdown_text):
        sections.append({"title": "文档主体", "level": 1, "body": _normalize_text(markdown_text), "section_idx": 0})
    return sections


def _classify_section(title: str) -> tuple[str, str]:
    title_text = str(title or "").strip().lower()
    info_keywords = [
        "输入", "信息采集", "信息要求", "基本信息", "检验", "影像", "用药清单", "采集", "输出规范", "话术", "模板",
    ]
    decision_keywords = [
        "规则", "策略", "点评", "判定", "风险", "处理", "建议", "禁忌", "叠加", "再启动", "监测", "抗栓",
        "调脂", "胃", "感染", "活血", "循环", "保护", "电解质", "边缘", "自检",
    ]
    if any(token in title_text for token in info_keywords):
        return "info_check", "high"
    if any(token in title_text for token in decision_keywords):
        return "decision", "high"
    return "decision", "low"


def _extract_list_items(body: str) -> list[str]:
    items: list[str] = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        content = ""
        if line.startswith(("-", "*")):
            content = line[1:].strip()
        elif re.match(r"^\d+[.)、]\s+", line):
            content = re.sub(r"^\d+[.)、]\s+", "", line).strip()
        if len(content) >= 6:
            items.append(content)
    return items


def _extract_paragraph_rules(body: str) -> list[str]:
    rules: list[str] = []
    paragraphs = [seg.strip() for seg in re.split(r"\n\s*\n", body) if seg.strip()]
    trigger_pattern = re.compile(r"(若|如果|当|但若|但如果).{2,}(则|应|需|建议|禁用|停用|恢复|考虑|避免|不应)")
    for paragraph in paragraphs:
        if "|" in paragraph:
            continue
        first = paragraph.lstrip().splitlines()[0].strip() if paragraph.splitlines() else paragraph
        if first.startswith(("-", "*")) or re.match(r"^\d+[.)、]\s+", first):
            continue
        normalized = " ".join(paragraph.split())
        if len(normalized) < 12:
            continue
        if trigger_pattern.search(normalized) or "→" in normalized or "->" in normalized:
            rules.append(normalized[:260])
    return rules


def _extract_table_rules(body: str) -> list[str]:
    rules: list[str] = []
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if len(lines) < 3:
        return rules

    idx = 0
    header_tokens = ("条件", "处理", "建议", "禁忌", "措施", "风险", "阈值", "动作", "判定")
    while idx + 2 < len(lines):
        header_line = lines[idx]
        sep_line = lines[idx + 1]
        if "|" not in header_line or "|" not in sep_line or "---" not in sep_line:
            idx += 1
            continue
        header_cells = [cell.strip() for cell in header_line.strip("|").split("|")]
        if not header_cells or not any(token in "".join(header_cells) for token in header_tokens):
            idx += 1
            continue
        idx += 2
        while idx < len(lines) and "|" in lines[idx]:
            row = lines[idx]
            row_cells = [cell.strip() for cell in row.strip("|").split("|")]
            merged = "；".join(cell for cell in row_cells if cell and cell != "-")
            if len(merged) >= 8:
                rules.append(merged[:260])
            idx += 1
    return rules


def _extract_action_from_context(section: dict[str, Any], item_text: str, section_type: str) -> str:
    if section_type == "info_check":
        return "补充病历关键信息并标注缺失项"
    text = " ".join([str(section.get("title") or ""), str(item_text or "")])
    if any(token in text for token in ("停用", "暂停", "降阶")):
        return "评估停药或降阶，并明确再启动条件"
    if any(token in text for token in ("剂量", "疗程", "给药")):
        return "核对适应证、剂量与疗程并给出调整建议"
    if any(token in text for token in ("监测", "复查", "随访")):
        return "补充监测指标与复评时间点"
    return "结合病历与文献证据输出可执行建议"


def _normalize_text_hash(value: str) -> str:
    text = "".join(str(value or "").strip().lower().split())
    if not text:
        return ""
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:12]


def _rule_text_hash(rule: dict[str, Any]) -> str:
    return _normalize_text_hash(str(rule.get("condition") or rule.get("check") or rule.get("checkpoint") or ""))


def _extract_rules_from_markdown(markdown_text: str, *, limit: int = 200) -> tuple[list[dict], dict]:
    sections = _split_by_headings(markdown_text)
    rules: list[dict] = []
    stats = {
        "decision_count": 0,
        "info_check_count": 0,
        "list_rule_count": 0,
        "paragraph_rule_count": 0,
        "table_rule_count": 0,
        "truncated": False,
        "unparsed_decision_sections": [],
        "low_confidence_sections": [],
    }

    for section in sections:
        section_type, confidence = _classify_section(str(section.get("title") or ""))
        if confidence == "low":
            stats["low_confidence_sections"].append(str(section.get("title") or ""))

        extracted: list[tuple[str, str]] = []
        extracted.extend((item, "list") for item in _extract_list_items(str(section.get("body") or "")))
        extracted.extend((item, "paragraph") for item in _extract_paragraph_rules(str(section.get("body") or "")))
        extracted.extend((item, "table") for item in _extract_table_rules(str(section.get("body") or "")))
        if section_type == "decision" and not extracted:
            stats["unparsed_decision_sections"].append(str(section.get("title") or ""))

        for local_idx, (item_text, source_kind) in enumerate(extracted, start=1):
            text = " ".join(str(item_text or "").split())[:260]
            if len(text) < 6:
                continue
            source_anchor = {
                "section_idx": int(section.get("section_idx") or 0),
                "item_idx": local_idx,
                "source_kind": source_kind,
                "text_hash": _normalize_text_hash(text),
            }
            rule = {
                "id": f"md_rule_{int(section.get('section_idx') or 0) + 1}_{local_idx}",
                "check": text[:160],
                "condition": text[:220],
                "action": _extract_action_from_context(section, text, section_type),
                "rule_type": section_type,
                "section_title": str(section.get("title") or "")[:80],
                "_source_section": int(section.get("level") or 1),
                "source_anchor": source_anchor,
                "emits_finding": section_type == "decision",
            }
            if section_type == "decision":
                stats["decision_count"] += 1
            else:
                stats["info_check_count"] += 1
            if source_kind == "list":
                stats["list_rule_count"] += 1
            if source_kind == "paragraph":
                stats["paragraph_rule_count"] += 1
            if source_kind == "table":
                stats["table_rule_count"] += 1
            rules.append(rule)
            if len(rules) >= limit:
                stats["truncated"] = True
                return rules, stats
    return rules, stats


def _protect_import_semantics(compiled_rules: list[dict], original_templates: list[dict]) -> tuple[list[dict], float]:
    protected_keys = {"rule_type", "emits_finding", "section_title", "_source_section", "source_anchor"}
    by_id: dict[str, dict] = {}
    by_anchor_hash: dict[str, dict] = {}
    by_text_hash: dict[str, dict] = {}
    for template in original_templates:
        rid = str(template.get("id") or template.get("rule_id") or "").strip()
        if rid and rid not in by_id:
            by_id[rid] = template
        anchor = template.get("source_anchor") or {}
        anchor_hash = str(anchor.get("text_hash") or "").strip()
        if anchor_hash and anchor_hash not in by_anchor_hash:
            by_anchor_hash[anchor_hash] = template
        text_hash = _rule_text_hash(template)
        if text_hash and text_hash not in by_text_hash:
            by_text_hash[text_hash] = template

    matched = 0
    total = len(compiled_rules)
    for idx, rule in enumerate(compiled_rules):
        origin = None
        rid = str(rule.get("id") or rule.get("rule_id") or "").strip()
        if rid:
            origin = by_id.get(rid)
        if not origin:
            anchor = rule.get("source_anchor") or {}
            origin = by_anchor_hash.get(str(anchor.get("text_hash") or "").strip())
        if not origin:
            origin = by_text_hash.get(_rule_text_hash(rule))
        if not origin and idx < len(original_templates):
            origin = original_templates[idx]
        if not origin:
            continue
        matched += 1
        if not rule.get("id") and origin.get("id"):
            rule["id"] = origin.get("id")
        for key in protected_keys:
            current = rule.get(key)
            if key in origin and (key not in rule or current in ("", None, [], {})):
                rule[key] = origin[key]

    if total == 0:
        coverage = 0.0 if original_templates else 1.0
    else:
        coverage = matched / total
    return compiled_rules, round(float(coverage), 4)


def _extract_contraindication_notes(markdown_text: str, *, limit: int = 12) -> str:
    lines = markdown_text.splitlines()
    hits: list[str] = []
    keywords = ["禁忌", "慎用", "避免", "不推荐", "停用", "过敏", "出血风险", "不良反应"]
    for raw in lines:
        line = raw.strip()
        if len(line) < 4:
            continue
        if any(token in line for token in keywords):
            hits.append(line)
            if len(hits) >= limit:
                break
    return "；".join(hits)[:1800]


def _extract_clinical_intent(markdown_text: str, title: str) -> str:
    section = _extract_section(markdown_text, ["目标", "适用范围", "总体结论", "点评思路"], max_chars=1200)
    if section:
        return section
    summary = _normalize_text(markdown_text[:1200])
    if summary:
        return f"{title}：{summary[:1000]}"
    return title


def _default_risk_mapping_rules() -> list[dict]:
    return [
        {"when": "存在禁忌证/严重相互作用/高危不良反应", "risk_level": "high"},
        {"when": "证据不足或需补充检验/病程信息", "risk_level": "medium"},
        {"when": "符合指南且风险可控", "risk_level": "low"},
    ]


def _write_import_source_file(conn, *, file_name: str, markdown_text: str) -> tuple[str, str]:
    """Save markdown to storage and record in files table.

    Returns (file_id, stored_path_str).
    """
    file_id = str(uuid.uuid4())
    storage_key = build_file_storage_key("skill-imports", file_id, file_name or "import.md")
    storage = get_storage()
    storage.save(storage_key, markdown_text.encode("utf-8"))
    stored_path = storage.local_path(storage_key)
    raw = markdown_text.encode("utf-8")
    execute(
        conn,
        """
        INSERT INTO files(file_id, original_name, stored_path, storage_backend, storage_key, storage_status,
                          file_sha256, file_size_bytes, created_at,
                          visibility_scope, owner_user_id, source_channel, lifecycle_status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            file_id,
            file_name,
            str(stored_path),
            STORAGE_BACKEND_LOCAL,
            storage_key,
            STORAGE_STATUS_AVAILABLE,
            hashlib.sha256(raw).hexdigest(),
            len(raw),
            utc_now_iso(),
            "system",
            "system",
            "system_seed",
            "active",
        ),
    )
    return file_id, str(stored_path)


def _create_auto_sandbox_run_for_import(
    conn,
    *,
    skill_version_id: str,
    test_file_id: str,
    validation_result: str,
    validation_messages: list[str],
    rule_templates: list[dict],
) -> bool:
    passed = bool(validation_result in {"pass", "warn"} and len(rule_templates) > 0)
    response = {
        "matched_rules": [
            {
                "rule_id": str(item.get("id") or f"md_rule_{idx + 1}"),
                "finding_type": "to_verify",
                "risk_level": "medium",
                "trigger_conditions": [str(item.get("condition") or "")[:180]],
            }
            for idx, item in enumerate(rule_templates[:8])
        ],
        "generated_findings": [],
        "evidence_hits": [],
        "warnings": list(dict.fromkeys(["auto_sandbox_from_markdown_import"] + list(validation_messages or []))),
        "hard_blockers": [] if passed else ["markdown_import_rule_templates_empty_or_invalid"],
    }
    execute(
        conn,
        """
        INSERT INTO sandbox_runs(
          sandbox_run_id, skill_version_id, test_file_id, kb_snapshot_id,
          run_mode, passed, response_json, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(uuid.uuid4()),
            skill_version_id,
            test_file_id,
            "kb_snapshot_current",
            "quick",
            1 if passed else 0,
            dumps_json(response),
            utc_now_iso(),
        ),
    )
    return passed


def _hydrate_version(row: dict, *, conn=None) -> dict:
    item = dict(row)
    # Publish snapshots already record the exact version's first publication.
    # created_at/skill.updated_at/listing.published_at are different events.
    item['published_at'] = None
    if row.get('snapshot_path'):
        from app.services.skill_snapshot_service import get_version_snapshot
        try:
            snapshot = get_version_snapshot(row['skill_id'], row['skill_version_id'])
            if (isinstance(snapshot, dict) and snapshot.get('skill_id') == row['skill_id']
                    and snapshot.get('version_id') == row['skill_version_id']):
                timestamp = snapshot.get('published_at')
                if isinstance(timestamp, str) and timestamp.strip():
                    item['published_at'] = timestamp
        except (OSError, ValueError):
            pass  # Missing/unreadable historical records remain explicitly unknown.
    from app.services.workflow_cards_service import workflow_cards_display_snapshot
    cards_display = workflow_cards_display_snapshot(row, conn=conn)
    if cards_display:
        item['workflow_cards_display_snapshot'] = cards_display
    item["entry_shell_policy"] = _coerce_entry_shell_policy(item.get("entry_shell_policy"))
    item["input_schema"] = loads_json(item.pop("input_schema_json"), {})
    item["output_schema"] = loads_json(item.pop("output_schema_json"), {})
    item["skill_config"] = normalize_skill_config(
        infer_skill_scope(item.get("skill_scope"), execution_profile=str(item.get("execution_profile") or "")),
        loads_json(item.pop("skill_config_json", None), {}),
    )
    # Display the same material budget selected by run_record_agent, rather
    # than the generic agent_policy (whose step loop this runtime bypasses).
    item["material_runtime_limits"] = None
    if (item.get('runtime_mode') == 'deep_agent' and item.get('execution_protocol') == 'tool_runtime_v1'
            and ((item['output_schema'] or {}).get('result_contract') or {}).get('kind') == 'patient_record_report'):
        from app.services.material_blocks.templates import normalize_material_config
        try:
            material_config = normalize_material_config(item['skill_config'], item['input_schema'])
            if material_config.get('material_plan'):
                item['material_runtime_limits'] = material_config['material_plan']['limits']
        except ValueError:
            pass  # Invalid declarations must not be advertised as runnable limits.
    item["section_schema"] = loads_json(item.pop("section_schema_json", None), None)
    item["facts_contract"] = loads_json(item.pop("facts_contract_json", None), None)
    item["report_template"] = loads_json(item.pop("report_template_json", None), None)
    item["authoring_meta"] = loads_json(item.pop("authoring_meta_json", None), None)
    item["reasoning_schema"] = loads_json(item.pop("reasoning_schema_json", None), None)
    item["rule_templates"] = loads_json(item.pop("rule_templates_json"), [])
    item["risk_mapping_rules"] = loads_json(item.pop("risk_mapping_rules_json"), [])
    item["compiled_dsl"] = loads_json(item.pop("compiled_dsl_json"), {})
    item["validation_messages"] = loads_json(item.pop("validation_messages_json"), [])
    item["runtime_bundle"] = loads_json(item.get("runtime_bundle_json"), None)
    item["authoring_bundle"] = loads_json(item.get("authoring_bundle_json"), None)
    item["output_object_types"] = _normalize_output_object_types(
        loads_json(item.get("output_object_types_json"), None),
        execution_profile=str(item.get("execution_profile") or ""),
        runtime_mode=str(item.get("runtime_mode") or "default"),
    )
    item = _apply_skill_canonical_fields(item, version=item)
    item = _apply_skill_package_summary(item, version=item)
    item["is_published"] = bool(item.get("is_published"))
    item["default_agent_auto_select_enabled"] = bool(item.get("default_agent_auto_select_enabled"))
    item["has_bundle"] = bool(item.get("bundle_root_path"))
    from app.services.launch_contract_service import infer_launch_contract

    item["launch_contract"] = infer_launch_contract(
        skill=item,
        version=item,
        reasoning_schema=item.get("reasoning_schema"),
    )
    item["preferred_entry_shell"] = resolve_preferred_entry_shell(
        item,
        item,
        launch_contract=item["launch_contract"],
    )
    from app.services.default_agent_capability_service import (
        evaluate_default_agent_auto_select,
        resolve_default_agent_execution_route,
    )

    auto_select = evaluate_default_agent_auto_select(
        skill=item,
        version=item,
        published_version_count=int(item.get("published_version_count") or 0),
        role="admin",
        can_run=(
            str(item.get("skill_status") or "") == "published"
            and str(item.get("execution_profile") or "") == "general_flexible"
            and not item.get("archived_at")
            and not item.get("replaced_by_skill_id")
        ),
        display_name=str(item.get("skill_name") or ""),
        display_description=str(item.get("public_listing_description") or item.get("clinical_intent") or ""),
        execution_route=resolve_default_agent_execution_route(item.get("preferred_entry_shell")),
        require_opt_in=False,
    )
    item["default_agent_auto_select_eligible"] = bool(auto_select["eligible"])
    item["default_agent_auto_select_reason"] = auto_select["reason"]
    catalog_id = str(item.get("catalog_id") or "").strip()
    if catalog_id and not catalog_id.startswith("__"):
        try:
            from app.services.skill_normalizer.chart_qc_catalog_library import load_catalog_detail

            item["chart_qc_catalog"] = load_catalog_detail(catalog_id)
        except Exception as exc:
            item["chart_qc_catalog"] = {
                "catalog_id": catalog_id,
                "error": str(exc),
                "rules": [],
            }
    return item


def list_skills(
    conn,
    category: Optional[str] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    analysis_only: bool = False,
    *,
    user_id: str = "system",
    role: str = "viewer",  # safe default: only see shared/system skills
    is_department_head: bool = False,
    department: str | None = None,
    include_run_summary: bool = False,
    active_published: bool = False,
    lifecycle_state: Optional[str] = None,
    capability_type: Optional[str] = None,
    execution_profile: Optional[str] = None,
    visibility_scope: Optional[str] = None,
    tag: Optional[str] = None,
    sort_by: str = "updated_at",
    sort_order: str = "desc",
) -> list[dict]:
    from app.services.visibility_policy import visibility_where
    vis_sql, vis_params = visibility_where(
        user_id=user_id, role=role, table_alias="",
        is_department_head=is_department_head, department=department,
    )
    query = f"SELECT * FROM skills WHERE ({vis_sql})"
    params: list = list(vis_params)
    query += f" AND {default_agent_substrate_exclusion_sql(skill_alias='skills')}"

    lifecycle_state = str(lifecycle_state or "").strip() or None
    if lifecycle_state and lifecycle_state not in {"drift", "replaced"}:
        raise ValueError("unsupported_lifecycle_state")

    if category:
        query += " AND skill_category = %s"
        params.append(category)
    if capability_type:
        query += " AND capability_type = %s"
        params.append(capability_type)
    if execution_profile:
        query += " AND execution_profile = %s"
        params.append(execution_profile)
    if visibility_scope:
        query += " AND visibility_scope = %s"
        params.append(visibility_scope)
    if lifecycle_state == "replaced":
        query += " AND NULLIF(BTRIM(replaced_by_skill_id), '') IS NOT NULL"
    elif lifecycle_state == "drift":
        query += " AND status != 'archived' AND NULLIF(BTRIM(archived_at), '') IS NOT NULL"
    else:
        if status:
            query += " AND status = %s"
            params.append(status)
        elif role != "admin":
            # Non-admin users don't see archived or drift skills by default.
            query += " AND status != 'archived'"
        if role != "admin":
            query += " AND NULLIF(BTRIM(archived_at), '') IS NULL"
        if not status:
            query += " AND NULLIF(BTRIM(replaced_by_skill_id), '') IS NULL"
    if keyword:
        # ILIKE: case-insensitive substring. Chinese is case-neutral so LIKE/ILIKE
        # are equivalent for 中文, but English names/codes/tags benefit.
        query += (
            " AND (skill_name ILIKE %s OR skill_code ILIKE %s"
            " OR skill_id IN ("
            "   SELECT sv2.skill_id FROM skill_versions sv2"
            "   WHERE sv2.clinical_intent ILIKE %s AND sv2.is_published = 1"
            " )"
            " OR skill_id IN ("
            "   SELECT l2.skill_id FROM skill_market_listings l2"
            "   WHERE l2.display_name ILIKE %s OR l2.display_description ILIKE %s OR l2.tags ILIKE %s"
            " ))"
        )
        kw_pat = f"%{keyword}%"
        params.extend([kw_pat, kw_pat, kw_pat, kw_pat, kw_pat, kw_pat])
    if tag:
        query += (
            " AND skill_id IN ("
            "   SELECT ltag.skill_id FROM skill_market_listings ltag"
            "   WHERE ltag.tags ILIKE %s"
            " )"
        )
        params.append(f"%{tag}%")
    if analysis_only:
        query += " AND execution_profile = 'medical_strict' AND applicable_review_type != 'general_task' AND status = 'published' AND NULLIF(BTRIM(archived_at), '') IS NULL"
    if active_published:
        query += " AND status = 'published' AND NULLIF(BTRIM(archived_at), '') IS NULL"

    sort_columns = {
        "updated_at": "updated_at",
        "created_at": "created_at",
        "name": "skill_name",
        "category": "skill_category",
    }
    if sort_by not in sort_columns:
        raise ValueError("unsupported_sort_by")
    direction = str(sort_order or "desc").strip().lower()
    if direction not in {"asc", "desc"}:
        raise ValueError("unsupported_sort_order")
    query += f" ORDER BY {sort_columns[sort_by]} {direction.upper()}, skill_id ASC"
    rows = fetch_all(conn, query, tuple(params))

    # Batch-fetch latest and published versions in a single query
    skill_ids = [row["skill_id"] for row in rows]
    latest_map: dict[str, str] = {}
    published_map: dict[str, str] = {}
    intent_map: dict[str, str] = {}
    listing_tags_map: dict[str, list[str]] = {}
    # For launch_contract inference: store the "best" version row per skill
    _lc_version_map: dict[str, dict] = {}
    if skill_ids:
        version_rows = fetch_all(
            conn,
            """
            WITH ranked AS (
                SELECT skill_id, version_label, is_published, clinical_intent,
                       runtime_mode, runtime_adapter, output_object_types_json,
                       launch_contract_json, reasoning_schema_json, entry_shell_policy,
                       package_id, package_source_type, package_source_ref,
                       package_source_repo, package_source_path, package_source_branch,
                       package_import_status, package_pack_format,
                       ROW_NUMBER() OVER (PARTITION BY skill_id ORDER BY created_at DESC) AS rn_latest,
                       ROW_NUMBER() OVER (PARTITION BY skill_id, is_published ORDER BY created_at DESC) AS rn_pub
                FROM (
                    SELECT sv.skill_id, sv.version_label, sv.is_published, sv.clinical_intent,
                           sv.runtime_mode, sv.runtime_adapter, sv.output_object_types_json,
                           sv.launch_contract_json, sv.reasoning_schema_json, sv.entry_shell_policy, sv.package_id,
                           p.source_type AS package_source_type,
                           p.source_ref AS package_source_ref,
                           p.source_repo AS package_source_repo,
                           p.source_path AS package_source_path,
                           p.source_branch AS package_source_branch,
                           p.import_status AS package_import_status,
                           p.pack_format AS package_pack_format,
                           sv.created_at
                    FROM skill_versions sv
                    LEFT JOIN skill_packages p ON p.package_id = sv.package_id
                    WHERE sv.skill_id = ANY(%s)
                ) ranked_source
            )
            SELECT skill_id, version_label, is_published, clinical_intent,
                   runtime_mode, runtime_adapter, output_object_types_json,
                   launch_contract_json, reasoning_schema_json, entry_shell_policy,
                   package_id, package_source_type, package_source_ref,
                   package_source_repo, package_source_path, package_source_branch,
                   package_import_status, package_pack_format,
                   rn_latest, rn_pub
            FROM ranked
            WHERE rn_latest = 1 OR (is_published = 1 AND rn_pub = 1)
            """,
            (skill_ids,),
        )
        for vr in version_rows:
            sid = vr["skill_id"]
            if vr["rn_latest"] == 1:
                latest_map[sid] = vr["version_label"]
                if vr.get("clinical_intent"):
                    intent_map[sid] = vr["clinical_intent"]
            if vr["is_published"] and vr["rn_pub"] == 1:
                published_map[sid] = vr["version_label"]
                if vr.get("clinical_intent"):
                    intent_map[sid] = vr["clinical_intent"]
            # Prefer published version for launch_contract, fallback to latest
            if sid not in _lc_version_map or (vr["is_published"] and vr["rn_pub"] == 1):
                _lc_version_map[sid] = vr
        listing_rows = fetch_all(
            conn,
            """
            SELECT DISTINCT ON (skill_id) skill_id, tags
            FROM skill_market_listings
            WHERE skill_id = ANY(%s)
            ORDER BY skill_id, (status = 'published') DESC, updated_at DESC NULLS LAST
            """,
            (skill_ids,),
        )
        for listing in listing_rows:
            parsed_tags = loads_json(listing.get("tags"), [])
            if not isinstance(parsed_tags, list):
                parsed_tags = []
            listing_tags_map[str(listing.get("skill_id"))] = [
                str(value).strip()
                for value in parsed_tags
                if str(value or "").strip()
            ]

    from app.services.launch_contract_service import infer_launch_contract

    for idx, row in enumerate(rows):
        sid = row["skill_id"]
        row = _apply_skill_canonical_fields(row, version=_lc_version_map.get(sid))
        row = _apply_skill_package_summary(row, version=_lc_version_map.get(sid))
        pub_ver = published_map.get(sid)
        row["current_version"] = pub_ver if pub_ver else latest_map.get(sid)
        row["published_version"] = pub_ver
        row["clinical_intent"] = intent_map.get(sid)
        row["tags"] = listing_tags_map.get(sid, [])
        row["launch_contract"] = infer_launch_contract(
            skill=row,
            version=_lc_version_map.get(sid),
        )
        row["entry_shell_policy"] = _coerce_entry_shell_policy(
            (_lc_version_map.get(sid) or {}).get("entry_shell_policy")
        )
        row["preferred_entry_shell"] = resolve_preferred_entry_shell(
            row,
            _lc_version_map.get(sid),
            launch_contract=row["launch_contract"],
        )
        rows[idx] = row

    # Optionally append run summary (can_run / block_reason / install_source)
    if include_run_summary and rows:
        from app.services.skill_run_service import batch_run_summary
        summary = batch_run_summary(
            conn, skill_ids,
            user_id=user_id,
            is_admin=(role == "admin"),
        )
        for row in rows:
            sid = row["skill_id"]
            s = summary.get(sid, {})
            row["can_run"] = s.get("can_run", False)
            row["run_block_reason"] = s.get("run_block_reason")
            row["effective_install_source"] = s.get("effective_install_source")

    return rows


def get_skill_detail(conn, skill_id: str, *, version_id: str | None = None) -> Optional[dict]:
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        return None
    version_clause = " AND sv.skill_version_id = %s AND sv.is_published = 1" if version_id else ""
    version_params = (skill_id, version_id) if version_id else (skill_id,)
    best_version = fetch_one(
        conn,
        f"""
        SELECT skill_id, version_label, is_published, clinical_intent,
               runtime_mode, runtime_adapter, output_object_types_json,
               launch_contract_json, reasoning_schema_json, entry_shell_policy,
               sv.package_id,
               p.source_type AS package_source_type,
               p.source_ref AS package_source_ref,
               p.source_repo AS package_source_repo,
               p.source_path AS package_source_path,
               p.source_branch AS package_source_branch,
               p.import_status AS package_import_status,
               p.pack_format AS package_pack_format
        FROM skill_versions sv
        LEFT JOIN skill_packages p ON p.package_id = sv.package_id
        WHERE sv.skill_id = %s{version_clause}
        ORDER BY sv.is_published DESC, sv.created_at DESC
        LIMIT 1
        """,
        version_params,
    )
    if version_id and not best_version:
        return None
    skill = _apply_skill_canonical_fields(skill, version=best_version)
    skill = _apply_skill_package_summary(skill, version=best_version)
    raw_product_profile = skill.get("agent_product_profile_json")
    skill["agent_product_profile"] = (
        raw_product_profile
        if isinstance(raw_product_profile, dict)
        else loads_json(raw_product_profile, None)
    )

    if version_id:
        published = latest = best_version
    else:
        published = fetch_one(
            conn,
            """
            SELECT version_label
            FROM skill_versions
            WHERE skill_id = %s AND is_published = 1
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (skill_id,),
        )
        latest = fetch_one(
            conn,
            """
            SELECT version_label
            FROM skill_versions
            WHERE skill_id = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (skill_id,),
        )

    skill["current_version"] = published["version_label"] if published else (latest["version_label"] if latest else None)
    skill["published_version"] = published["version_label"] if published else None
    from app.services.launch_contract_service import infer_launch_contract

    skill["launch_contract"] = infer_launch_contract(
        skill=skill,
        version=best_version,
    )
    skill["entry_shell_policy"] = _coerce_entry_shell_policy(
        (best_version or {}).get("entry_shell_policy")
    )
    skill["preferred_entry_shell"] = resolve_preferred_entry_shell(
        skill,
        best_version,
        launch_contract=skill["launch_contract"],
    )
    if best_version:
        skill["runtime_adapter"] = _coerce_runtime_adapter(
            best_version.get("runtime_adapter"),
            execution_profile=str(skill.get("execution_profile") or ""),
            runtime_mode=str(best_version.get("runtime_mode") or "default"),
        )
        skill["output_object_types"] = _normalize_output_object_types(
            loads_json(best_version.get("output_object_types_json"), None),
            execution_profile=str(skill.get("execution_profile") or ""),
            runtime_mode=str(best_version.get("runtime_mode") or "default"),
        )
    return skill


def list_skill_versions(
    conn,
    skill_id: str,
    *,
    viewer_user_id: Optional[str] = None,
    is_admin: bool = False,
    version_id: str | None = None,
) -> list[dict]:
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,)):
        raise ValueError("skill not found")

    version_clause = " AND sv.skill_version_id = %s AND sv.is_published = 1" if version_id else ""
    rows = fetch_all(
        conn,
        f"""
        SELECT sv.*, s.skill_name, s.status AS skill_status, s.archived_at, s.replaced_by_skill_id,
               s.skill_scope, s.capability_type, s.execution_profile,
               s.skill_kind, s.domain_engine, s.capability_family,
               s.domain_profile_json, s.default_launch_contract_json,
               (SELECT COUNT(*) FROM skill_versions sv_count
                 WHERE sv_count.skill_id = s.skill_id AND sv_count.is_published = 1) AS published_version_count,
               (SELECT l.display_description FROM skill_market_listings l
                 WHERE l.skill_id = s.skill_id
                 ORDER BY (l.status = 'published') DESC, l.updated_at DESC NULLS LAST
                 LIMIT 1) AS public_listing_description,
               p.source_type AS package_source_type,
               p.source_ref AS package_source_ref,
               p.source_repo AS package_source_repo,
               p.source_path AS package_source_path,
               p.source_branch AS package_source_branch,
               p.import_status AS package_import_status,
               p.pack_format AS package_pack_format
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN skill_packages p ON p.package_id = sv.package_id
        WHERE sv.skill_id = %s{version_clause}
        ORDER BY sv.created_at DESC
        """,
        (skill_id, version_id) if version_id else (skill_id,),
    )
    items = [_hydrate_version(row, conn=conn) for row in rows]
    if is_admin or not viewer_user_id:
        return items

    skill = fetch_one(
        conn,
        "SELECT owner_user_id, updated_by FROM skills WHERE skill_id = %s",
        (skill_id,),
    ) or {}
    owner = skill.get("owner_user_id") or skill.get("updated_by")
    if owner == viewer_user_id:
        return items

    return [
        item
        for item in items
        if bool(item.get("is_published")) or str(item.get("authoring_source") or "manual") == "manual"
    ]


def set_default_agent_auto_select(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    enabled: bool,
    actor_user_id: str,
) -> dict[str, Any]:
    """Set the exact Version opt-in after a Skill -> Version locked eligibility check."""

    skill = fetch_one(
        conn,
        "SELECT * FROM skills WHERE skill_id = %s FOR UPDATE",
        (skill_id,),
    )
    if not skill:
        raise ValueError("skill not found")
    versions = list(fetch_all(
        conn,
        """SELECT * FROM skill_versions
             WHERE skill_id = %s
             ORDER BY created_at DESC, skill_version_id DESC
             FOR UPDATE""",
        (skill_id,),
    ) or [])
    target = next(
        (dict(row) for row in versions if str(row.get("skill_version_id") or "") == version_id),
        None,
    )
    if target is None:
        raise ValueError("version not found")

    if enabled:
        from app.services.default_agent_capability_service import (
            evaluate_default_agent_auto_select,
            resolve_default_agent_execution_route,
        )
        from app.services.launch_contract_service import infer_launch_contract
        from app.services.skill_runtime_policy import resolve_runtime_policy

        decision = resolve_runtime_policy(
            conn,
            skill_id,
            user_id=actor_user_id,
            is_admin=True,
            purpose="default_agent_auto_select_toggle",
            require_general=True,
            explicit_version_id=version_id,
            prefetched_skill=dict(skill),
        )
        listing = fetch_one(
            conn,
            """SELECT display_description
                 FROM skill_market_listings
                WHERE skill_id = %s
                ORDER BY (status = 'published') DESC, updated_at DESC NULLS LAST
                LIMIT 1""",
            (skill_id,),
        ) or {}
        launch_contract = infer_launch_contract(skill=dict(skill), version=target)
        preferred_entry_shell = resolve_preferred_entry_shell(
            dict(skill),
            target,
            launch_contract=launch_contract,
        )
        verdict = evaluate_default_agent_auto_select(
            skill=dict(skill),
            version=target,
            published_version_count=sum(bool(row.get("is_published")) for row in versions),
            role="admin",
            can_run=bool(decision.get("can_run")) and str(decision.get("version_id") or "") == version_id,
            display_name=str(skill.get("skill_name") or ""),
            display_description=str(listing.get("display_description") or target.get("clinical_intent") or ""),
            execution_route=resolve_default_agent_execution_route(preferred_entry_shell),
            require_opt_in=False,
        )
        if not verdict["eligible"]:
            raise ValueError(f"default_agent_auto_select_ineligible:{verdict['reason']}")

    execute(
        conn,
        """UPDATE skill_versions
              SET default_agent_auto_select_enabled = %s
            WHERE skill_id = %s AND skill_version_id = %s""",
        (bool(enabled), skill_id, version_id),
    )
    return {
        "skill_id": skill_id,
        "skill_version_id": version_id,
        "default_agent_auto_select_enabled": bool(enabled),
    }


def create_skill(conn, payload: dict) -> str:
    now = utc_now_iso()
    skill_id = str(uuid.uuid4())
    execution_profile = str(payload.get("execution_profile", "medical_strict")).strip() or "medical_strict"
    if execution_profile not in ALLOWED_EXECUTION_PROFILES:
        raise ValueError(
            f"invalid execution_profile: {execution_profile}. "
            "allowed: medical_strict, general_flexible"
        )
    skill_scope = infer_skill_scope(
        payload.get("skill_scope"),
        execution_profile=execution_profile,
        strict=payload.get("skill_scope") is not None,
    )
    capability_type = normalize_capability_type(payload.get("capability_type"))
    skill_kind = _normalize_skill_kind(payload.get("skill_kind"))
    domain_engine = _normalize_domain_engine(
        payload.get("domain_engine"),
        execution_profile=execution_profile,
    )
    capability_family = _normalize_capability_family(
        payload.get("capability_family"),
        capability_type=capability_type,
        execution_profile=execution_profile,
    )
    domain_profile = _normalize_domain_profile(payload.get("domain_profile"))
    default_launch_contract = _normalize_launch_contract_payload(
        payload.get("default_launch_contract"),
        field_name="default_launch_contract",
    )

    execute(
        conn,
        """
        INSERT INTO skills(
          skill_id, skill_name, skill_code, skill_category, applicable_review_type,
          skill_scope, capability_type, status, execution_profile,
          skill_kind, domain_engine, capability_family, domain_profile_json, default_launch_contract_json,
          updated_by, owner_user_id, visibility_scope, department_id, created_at, updated_at, agent_product_profile_json
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            skill_id,
            payload["skill_name"],
            payload["skill_code"],
            payload["skill_category"],
            payload["applicable_review_type"],
            skill_scope,
            capability_type,
            "draft",
            execution_profile,
            skill_kind,
            domain_engine,
            capability_family,
            dumps_json(domain_profile) if domain_profile is not None else None,
            dumps_json(default_launch_contract) if default_launch_contract is not None else None,
            payload.get("updated_by", "system"),
            payload.get("owner_user_id") or payload.get("updated_by", "system"),
            payload.get("visibility_scope", "user"),
            payload.get("department_id"),
            now,
            now,
            dumps_json(normalize_optional_json_object(payload.get("agent_product_profile"), field_name="agent_product_profile")) if payload.get("agent_product_profile") is not None else None,
        ),
    )
    return skill_id


def agent_policy_requests_network(agent_policy: Any) -> bool:
    return isinstance(agent_policy, dict) and agent_policy.get("network_enabled") is True


def assert_network_policy_edit_allowed(agent_policy: Any, *, caller_is_admin: bool = False) -> None:
    if agent_policy_requests_network(agent_policy) and not caller_is_admin:
        raise ValueError("network_permission_admin_required")


def stored_validation_messages(workflow_messages: list[Any] | None) -> list[Any]:
    """A validated workflow with no messages is clean; only an unvalidated one is "not compiled"."""
    return list(workflow_messages) if workflow_messages is not None else ["not compiled"]


def create_skill_version(
    conn,
    skill_id: str,
    payload: dict,
    *,
    caller_is_admin: bool = False,
    caller_user_id: str | None = None,
    catalog_privileged: bool | None = None,
    content_release_metadata: dict | None = None,
) -> str:
    if content_release_metadata is not None:
        from app.services.general_skill_release_codec import validate_source_provenance
        validate_source_provenance(content_release_metadata)
        if not caller_is_admin or set(content_release_metadata) != {"source_ref"} or not str(content_release_metadata["source_ref"]).startswith("content_release:"):
            raise ValueError("invalid_content_release_metadata")
    from app.services.patient_record_skill_input import validate_declaration
    from app.services.patient_record_result_contract import normalize_result_contract, REPORT_FORMAT_NOTICE

    validate_declaration(payload.get("input_schema", {}), payload.get("output_schema", {}))
    payload = dict(payload)
    normalized_output = dict(payload.get("output_schema") or {})
    report_format_changed = normalize_result_contract(payload.get("input_schema"), normalized_output)
    if report_format_changed:
        payload["output_schema"] = normalized_output
    skill_row = fetch_one(
        conn,
        """SELECT skill_id, execution_profile, skill_scope, capability_type,
                  applicable_review_type, owner_user_id, updated_by, visibility_scope
           FROM skills WHERE skill_id = %s""",
        (skill_id,),
    )
    if not skill_row:
        raise ValueError("skill not found")

    # Enforce: medical_strict cannot use advanced runtime modes
    runtime_mode = payload.get("runtime_mode", "default")
    if runtime_mode not in ("default", "deep_agent", "workflow"):
        raise ValueError("invalid runtime_mode: must be 'default', 'deep_agent', or 'workflow'")
    if runtime_mode in ("deep_agent", "workflow") and skill_row.get("execution_profile") == "medical_strict":
        raise ValueError(f"medical_strict skills cannot use runtime_mode={runtime_mode}")
    if runtime_mode == "workflow" and not isinstance(payload.get("workflow_definition"), dict):
        raise ValueError("workflow_definition is required for runtime_mode=workflow")
    # Inherit execution_protocol, bundle_root_path, and package_id from previous
    # published version if not explicitly set.
    prev_version = fetch_one(
        conn,
        "SELECT execution_protocol, bundle_root_path, package_id FROM skill_versions WHERE skill_id = %s AND is_published = 1 ORDER BY created_at DESC LIMIT 1",
        (skill_id,),
    )
    prev_structured_version = fetch_one(
        conn,
        """
        SELECT section_schema_json, facts_contract_json, report_template_json, authoring_meta_json,
               reasoning_schema_json,
               input_schema_json, output_schema_json, skill_config_json, rule_templates_json,
               risk_mapping_rules_json, compiled_dsl_json, validation_result, validation_messages_json,
               logic_notes, runtime_mode, evidence_convergence_json, tool_runtime_tools_json
        FROM skill_versions
        WHERE skill_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    prev_protocol = (prev_version or {}).get("execution_protocol", "code_block_v1")
    prev_bundle = (prev_version or {}).get("bundle_root_path")
    package_id = payload.get("package_id") if "package_id" in payload else (prev_version or {}).get("package_id")
    # Host-only override for version-owned bundles (general authoring revise stages a
    # fresh package instead of writing into the baseline's directory).  Callers that
    # do not pass it keep the historical "inherit from published version" semantics.
    explicit_bundle = str(payload.get("bundle_root_path") or "").strip() or None
    effective_bundle = explicit_bundle or prev_bundle

    execution_protocol = payload.get("execution_protocol") or prev_protocol or "code_block_v1"
    if runtime_mode != "deep_agent" or execution_protocol not in ("code_block_v1", "tool_runtime_v1"):
        execution_protocol = "code_block_v1"
    # Block tool_runtime_v1 if no bundle exists (neither inherited nor new)
    if execution_protocol == "tool_runtime_v1" and not effective_bundle:
        execution_protocol = "code_block_v1"

    agent_policy = None if runtime_mode == "workflow" else payload.get("agent_policy")
    assert_network_policy_edit_allowed(agent_policy, caller_is_admin=caller_is_admin)
    agent_policy_json = dumps_json(agent_policy) if agent_policy else None
    runtime_adapter = _normalize_runtime_adapter(
        payload.get("runtime_adapter"),
        execution_profile=str(skill_row.get("execution_profile") or ""),
        runtime_mode=runtime_mode,
    )
    raw_launch_contract = payload.get("launch_contract")
    # An explicit contract is the author's declaration of completion semantics.
    # Silently swallowing its validation error and falling back to inference is
    # exactly how an invalid contract used to become a loosely-succeeding Skill,
    # so the error now propagates and no version row is written. Inference stays
    # available only when the caller submitted no contract at all.
    launch_contract = _normalize_launch_contract_payload(
        raw_launch_contract,
        field_name="launch_contract",
    )
    output_object_types = _normalize_output_object_types(
        payload.get("output_object_types"),
        execution_profile=str(skill_row.get("execution_profile") or ""),
        runtime_mode=runtime_mode,
    )
    entry_shell_policy = _normalize_entry_shell_policy(payload.get("entry_shell_policy"))
    skill_scope = infer_skill_scope(
        skill_row.get("skill_scope"),
        execution_profile=str(skill_row.get("execution_profile") or ""),
    )
    skill_config = normalize_skill_config(skill_scope, payload.get("skill_config") or {}, strict=True)
    # Managed external operations are version-owned capability. An edit that
    # does not carry skill_config at all (inline editors, re-saves) must not
    # silently unbind, while an explicit skill_config is authoritative — that
    # is how a binding is added *and* removed, always into a new version.
    if "skill_config" not in payload:
        previous_config = loads_json((prev_structured_version or {}).get("skill_config_json"), {}) or {}
        for key in ("material_plan", "template", "packet_execution", "shared_instructions", "local_rules", "object_scope", "check_runner"):
            if key in previous_config:
                skill_config[key] = previous_config[key]
        # A packet declaration and its existing v1 marker are one contract.
        # Keep legacy non-packet re-save defaults unchanged.
        if "packet_execution" in previous_config or "object_scope" in previous_config or previous_config.get("local_rules"):
            for key in ("table_review_contract", "record_reading_contract"):
                if key in previous_config:
                    skill_config[key] = previous_config[key]
        skill_config["external_operations"] = normalize_external_operation_bindings(
            previous_config.get("external_operations") if isinstance(previous_config, dict) else None
        )
    from app.services.material_blocks.templates import normalize_material_config, assert_template_selection
    skill_config = normalize_material_config(skill_config, payload.get('input_schema') or {},
        runtime_mode=runtime_mode, execution_protocol=execution_protocol, new_version=True)
    from app.services.check_items_contract import declaration as check_items_declaration
    from app.services.check_runner.contract import declaration as runner_declaration
    runner_declaration(dict(skill_config=skill_config, output_schema=payload.get('output_schema') or {},
        input_schema=payload.get('input_schema') or {}, runtime_mode=runtime_mode, execution_protocol=execution_protocol,
        authoring_meta=payload.get('authoring_meta') or {}))
    check_items_declaration(dict(skill_config=skill_config,output_schema=payload.get('output_schema') or {}))
    assert_template_selection(skill_config, privileged=caller_is_admin)
    _assert_external_operations_allowed(
        conn,
        skill_config.get("external_operations") or [],
        execution_profile=str(skill_row.get("execution_profile") or ""),
        runtime_mode=runtime_mode,
        execution_protocol=execution_protocol,
        skill_id=skill_id,
        runtime_adapter=runtime_adapter,
    )

    def _load_previous_optional_object(column_name: str) -> dict[str, Any] | None:
        if not prev_structured_version:
            return None
        raw_value = loads_json(prev_structured_version.get(column_name), None)
        return raw_value if isinstance(raw_value, dict) else None

    def _resolve_structured_object(field_name: str, column_name: str) -> dict[str, Any] | None:
        if field_name in payload:
            return normalize_optional_json_object(payload.get(field_name), field_name=field_name)
        return _load_previous_optional_object(column_name)

    section_schema = _resolve_structured_object("section_schema", "section_schema_json")
    facts_contract = _resolve_structured_object("facts_contract", "facts_contract_json")
    report_template = _resolve_structured_object("report_template", "report_template_json")
    authoring_meta = _resolve_structured_object("authoring_meta", "authoring_meta_json")
    if isinstance(authoring_meta, dict):
        authoring_meta.pop("encounter_trial_approval", None)
    reasoning_schema = _resolve_structured_object("reasoning_schema", "reasoning_schema_json")
    # Evidence-convergence (ECL) config: the editor/API save path does NOT carry
    # evidence_convergence (it's not in CreateSkillVersionRequest), so when the
    # caller omits the key we inherit it from the latest version instead of
    # silently NULLing it on every re-save. An explicit key (incl. null) overrides.
    if "evidence_convergence" in payload:
        evidence_convergence_json = (
            dumps_json(payload["evidence_convergence"])
            if payload["evidence_convergence"] is not None
            else None
        )
    else:
        evidence_convergence_json = (prev_structured_version or {}).get("evidence_convergence_json")
    if "tool_runtime_tools" in payload:
        tool_runtime_tools = normalize_tool_runtime_tools(
            payload.get("tool_runtime_tools"),
            runtime_mode=runtime_mode,
            execution_protocol=execution_protocol,
        )
        tool_runtime_tools_json = dumps_json(tool_runtime_tools) if tool_runtime_tools else None
    elif runtime_mode == "deep_agent" and execution_protocol == "tool_runtime_v1":
        tool_runtime_tools_json = (prev_structured_version or {}).get("tool_runtime_tools_json")
    else:
        tool_runtime_tools_json = None
    from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
    tools = normalize_runtime_declarations(input_schema=payload.get("input_schema") or {},
        output_schema=payload.get("output_schema") or {}, runtime_mode=runtime_mode,
        execution_protocol=execution_protocol, tools=loads_json(tool_runtime_tools_json, None),
        evidence_required=(authoring_meta or {}).get("evidence_required", False),
        material_plan=skill_config.get("material_plan"), template=skill_config.get("template"),
        skill_config=skill_config, logic_notes=payload.get("logic_notes"), bundle_root_path=effective_bundle)
    tool_runtime_tools_json = dumps_json(tools) if tools else None
    if launch_contract is None:
        from app.services.launch_contract_service import infer_launch_contract

        launch_contract = infer_launch_contract(
            skill=skill_row,
            version={
                "runtime_mode": runtime_mode,
                "runtime_adapter": runtime_adapter,
            },
            reasoning_schema=reasoning_schema,
        )
    resolved_authoring_bundle = resolve_skill_authoring_bundle(
        review_type=str(skill_row.get("applicable_review_type") or ""),
        capability_type=normalize_capability_type(skill_row.get("capability_type")),
        section_schema=section_schema,
        facts_contract=facts_contract,
        report_template=report_template,
        authoring_meta=authoring_meta,
        fill_missing=True,
        explicit_fields={
            field_name
            for field_name in ("section_schema", "facts_contract", "report_template", "authoring_meta")
            if field_name in payload
        },
    )
    section_schema = resolved_authoring_bundle.get("section_schema")
    facts_contract = resolved_authoring_bundle.get("facts_contract")
    report_template = resolved_authoring_bundle.get("report_template")
    authoring_meta = resolved_authoring_bundle.get("authoring_meta")
    reasoning_schema = normalize_reasoning_schema_execution_mode(
        reasoning_schema,
        authoring_bundle=resolved_authoring_bundle,
        validate_deterministic_policy=True,
    )
    authoring_bundle = payload.get("authoring_bundle")
    if authoring_bundle is None:
        authoring_bundle = {
            "section_schema": section_schema,
            "facts_contract": facts_contract,
            "report_template": report_template,
            "authoring_meta": authoring_meta,
            "reasoning_schema": reasoning_schema,
        }
    elif isinstance(authoring_bundle, dict):
        authoring_bundle = {
            **authoring_bundle,
            "section_schema": section_schema,
            "facts_contract": facts_contract,
            "report_template": report_template,
            "authoring_meta": authoring_meta,
            "reasoning_schema": reasoning_schema,
        }
    from app.services.runtime_capability_catalog_service import assert_new_catalog_declarations
    assert_new_catalog_declarations(conn,
        {**payload, 'runtime_mode': runtime_mode, 'execution_protocol': execution_protocol,
         'tool_runtime_tools': tools, 'skill_config': skill_config},
        privileged=caller_is_admin if catalog_privileged is None else catalog_privileged,
        user_id=caller_user_id or payload.get('updated_by'),parent_skill_id=skill_id)
    compiled_dsl = {}
    workflow_validation_result: str | None = None
    # V1 emits plain strings; V2 emits structured {code, message, node_id, field}.
    workflow_validation_messages: list[Any] | None = None
    if runtime_mode == "workflow":
        raw_workflow = payload.get("workflow_definition") or {}
        workflow_format = str(raw_workflow.get("format") or "workflow_v1")
        if workflow_format == "workflow_v1":
            from app.services.workflow_service import normalize_workflow_definition

            compiled_dsl = normalize_workflow_definition(raw_workflow)
        elif workflow_format == "general_workflow_v1":
            from app.services.general_workflow_service import validate_general_workflow_definition

            workflow_validation_result, workflow_validation_messages, compiled_dsl = validate_general_workflow_definition(
                conn,
                parent_skill=dict(skill_row),
                workflow_definition=raw_workflow,
                user_id=str(skill_row.get("owner_user_id") or skill_row.get("updated_by") or ""),
                is_admin=caller_is_admin,
                freeze_versions=True,
            )
            if workflow_validation_result == "error":
                raise ValueError(
                    "general_workflow_invalid: " + "; ".join((workflow_validation_messages or [])[:8])
                )
        elif workflow_format == "general_workflow_v2":
            # V2 has its own registry/validator/runtime; it never falls back to
            # a V1 executor, and the feature flag gates creation as well.
            from app.services.general_workflow_v2_service import compile_workflow_v2_for_version

            workflow_validation_result, workflow_validation_messages, compiled_dsl = compile_workflow_v2_for_version(
                conn,
                parent_skill=dict(skill_row),
                workflow_definition=raw_workflow,
                user_id=str(skill_row.get("owner_user_id") or skill_row.get("updated_by") or ""),
                is_admin=caller_is_admin,
                freeze_dependencies=False,
            )
            if workflow_validation_result == "error":
                raise ValueError(
                    "general_workflow_v2_invalid: "
                    + "; ".join(str(item.get("code")) for item in (workflow_validation_messages or [])[:8])
                )
        else:
            raise ValueError("workflow_format_unsupported")

    # Auto-detect and normalize skill_meta for general_flexible skills
    output_schema = payload.get("output_schema", {})
    if not isinstance(output_schema, dict):
        output_schema = {}
    previous_output_schema = _load_previous_optional_object("output_schema_json") or {}
    raw_output_artifact_contract = output_schema.get("output_artifact_contract")
    if raw_output_artifact_contract is None and isinstance(previous_output_schema, dict):
        raw_output_artifact_contract = previous_output_schema.get("output_artifact_contract")
    output_artifact_contract = normalize_output_artifact_contract(raw_output_artifact_contract)
    if output_artifact_contract:
        output_schema = {**output_schema, "output_artifact_contract": output_artifact_contract}
    if skill_row.get("execution_profile") == "general_flexible":
        existing_meta = output_schema.get("skill_meta")
        if isinstance(existing_meta, dict) and "declared_patterns" in existing_meta:
            # Caller (e.g. Studio handler) already computed skill_meta → trust it, don't overwrite
            pass
        else:
            # No skill_meta in payload (e.g. InlineSkillEditor) → inherit full
            # skill_meta from latest version, then merge incremental engine
            # detections from new logic_notes (preserves frontmatter-only
            # detections from the original import that we can't re-derive here).
            from app.skills_runtime.skillmd_parser import (
                _normalize_pattern_list,
                detect_patterns,
                normalize_skill_meta,
            )
            prev = fetch_one(
                conn,
                """SELECT output_schema_json, logic_notes FROM skill_versions
                   WHERE skill_id = %s ORDER BY created_at DESC LIMIT 1""",
                (skill_id,),
            )
            prev_meta: dict = {}
            if prev:
                import json as _json
                try:
                    prev_schema = _json.loads(prev.get("output_schema_json") or "{}")
                except (ValueError, TypeError):
                    prev_schema = {}
                if isinstance(prev_schema, dict):
                    prev_meta = prev_schema.get("skill_meta", {})
                    if not isinstance(prev_meta, dict):
                        prev_meta = {}

            logic_notes = payload.get("logic_notes") or ""

            if not prev_meta:
                # No previous skill_meta at all → fresh compute
                _sm = normalize_skill_meta(
                    declared_raw=None, frontmatter={}, body=logic_notes,
                    source_type="api",
                )
            else:
                # Inherit previous skill_meta as baseline
                _sm = dict(prev_meta)
                # Re-run engine on new body to pick up new structural patterns
                new_engine = detect_patterns({}, logic_notes)
                # Merge: previous detected ∪ new engine ∪ declared (union, not replace)
                prev_detected = set(_sm.get("detected_patterns", []))
                merged = prev_detected | set(new_engine) | set(_sm.get("declared_patterns", []))
                _sm["detected_patterns"] = _normalize_pattern_list(list(merged))
                # Refresh detected_at only if logic_notes actually changed
                if logic_notes != (prev.get("logic_notes") or ""):
                    from datetime import datetime, timezone
                    _sm["detected_at"] = datetime.now(timezone.utc).isoformat()

            output_schema = {**output_schema, "skill_meta": _sm}

    compiled_source_version = dict(prev_structured_version or {})
    previous_compiled_dsl = loads_json(compiled_source_version.get("compiled_dsl_json"), {})
    if runtime_mode != "workflow" and not previous_compiled_dsl:
        try:
            compiled_candidate = fetch_one(
                conn,
                """
                SELECT input_schema_json, output_schema_json, skill_config_json, rule_templates_json,
                       risk_mapping_rules_json, compiled_dsl_json, validation_result, validation_messages_json,
                       logic_notes, runtime_mode
                FROM skill_versions
                WHERE skill_id = %s
                  AND compiled_dsl_json IS NOT NULL
                  AND compiled_dsl_json NOT IN ('', '{}', 'null')
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (skill_id,),
            )
        except StopIteration:
            compiled_candidate = None
        if compiled_candidate:
            compiled_source_version = dict(compiled_candidate)
            previous_compiled_dsl = loads_json(compiled_source_version.get("compiled_dsl_json"), {})

    previous_rule_templates = loads_json(compiled_source_version.get("rule_templates_json"), [])
    previous_risk_mapping_rules = loads_json(compiled_source_version.get("risk_mapping_rules_json"), [])
    previous_validation_result = str(compiled_source_version.get("validation_result") or "warn")
    previous_validation_messages = loads_json(compiled_source_version.get("validation_messages_json"), ["not compiled"])

    compile_inputs_unchanged = (
        runtime_mode != "workflow"
        and str(payload.get("logic_notes") or "") == str(compiled_source_version.get("logic_notes") or "")
        and _json_like_equal(payload.get("rule_templates", []), previous_rule_templates)
        and _json_like_equal(payload.get("risk_mapping_rules", []), previous_risk_mapping_rules)
        and str(compiled_source_version.get("runtime_mode") or "default") == runtime_mode
    )

    validation_result = workflow_validation_result or "warn"
    validation_messages: list[Any] = stored_validation_messages(workflow_validation_messages)
    explicit_compiled_dsl = payload.get("compiled_dsl")
    if runtime_mode != "workflow" and isinstance(explicit_compiled_dsl, dict) and explicit_compiled_dsl:
        compiled_dsl = explicit_compiled_dsl
        validation_result = str(payload.get("validation_result") or "ok")
        raw_messages = payload.get("validation_messages")
        validation_messages = raw_messages if isinstance(raw_messages, list) else ["compiled_dsl_supplied"]
    elif runtime_mode == "workflow" and workflow_validation_result is None:
        validation_messages = ["workflow_not_validated"]
    elif compile_inputs_unchanged and previous_compiled_dsl:
        compiled_dsl = previous_compiled_dsl
        validation_result = previous_validation_result
        validation_messages = previous_validation_messages

    version_id = str(uuid.uuid4())
    version_label = payload.get("version_label") or f"draft-{utc_now_iso()}"
    if report_format_changed:
        validation_messages = [*validation_messages, dict(REPORT_FORMAT_NOTICE)]

    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          contraindication_notes, input_schema_json, output_schema_json, skill_config_json,
          section_schema_json, facts_contract_json, report_template_json, authoring_meta_json,
          reasoning_schema_json,
          rule_templates_json, risk_mapping_rules_json, compiled_dsl_json,
          validation_result, validation_messages_json, is_published, release_note,
          runtime_mode, execution_protocol, agent_policy_json, bundle_root_path,
          package_id, runtime_adapter, runtime_bundle_json, authoring_bundle_json,
          launch_contract_json, entry_shell_policy, output_object_types_json,
          method_version, method_compile_hash, evidence_convergence_json, tool_runtime_tools_json, created_at,
          source_type,source_ref,bundle_status,authoring_source,pack_format,asset_source_mode,default_agent_auto_select_enabled
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            version_id,
            skill_id,
            version_label,
            payload.get("clinical_intent"),
            payload.get("logic_notes"),
            payload.get("contraindication_notes"),
            dumps_json(payload.get("input_schema", {})),
            dumps_json(output_schema),
            dumps_json(skill_config),
            dumps_json(section_schema) if section_schema is not None else None,
            dumps_json(facts_contract) if facts_contract is not None else None,
            dumps_json(report_template) if report_template is not None else None,
            dumps_json(authoring_meta) if authoring_meta is not None else None,
            dumps_json(reasoning_schema) if reasoning_schema is not None else None,
            dumps_json(payload.get("rule_templates", [])),
            dumps_json(payload.get("risk_mapping_rules", [])),
            dumps_json(compiled_dsl),
            validation_result,
            dumps_json(validation_messages),
            0,
            None,
            runtime_mode,
            execution_protocol,
            agent_policy_json,
            effective_bundle,  # explicit version-owned bundle, else inherit from previous version
            package_id,
            runtime_adapter,
            dumps_json(payload.get("runtime_bundle")) if isinstance(payload.get("runtime_bundle"), dict) else None,
            dumps_json(authoring_bundle) if isinstance(authoring_bundle, dict) else None,
            dumps_json(launch_contract) if launch_contract is not None else None,
            entry_shell_policy,
            dumps_json(output_object_types),
            payload.get("method_version"),
            payload.get("method_compile_hash"),
            evidence_convergence_json,
            tool_runtime_tools_json,
            utc_now_iso(),
            "content_release" if content_release_metadata else None,
            content_release_metadata["source_ref"] if content_release_metadata else None,
            "staging" if content_release_metadata else None,
            payload.get("authoring_source", "manual") if content_release_metadata else "manual",
            payload.get("pack_format", "native_json") if content_release_metadata else "native_json",
            payload.get("asset_source_mode") if content_release_metadata else None,
            payload.get("default_agent_auto_select_enabled", False) if content_release_metadata else False,
        ),
    )
    return version_id


def delete_skill(conn, skill_id: str) -> None:
    """Delete a skill and all directly associated records in one transaction."""
    row = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,))
    if not row:
        raise ValueError("skill not found")

    # Eval tables: delete in FK order (feedback → gradings → runs → iterations → cases)
    execute(conn, "DELETE FROM skill_eval_feedback WHERE case_id IN (SELECT case_id FROM skill_eval_cases WHERE skill_id = %s)", (skill_id,))
    execute(conn, "DELETE FROM skill_eval_gradings WHERE eval_run_id IN (SELECT eval_run_id FROM skill_eval_runs WHERE iteration_id IN (SELECT iteration_id FROM skill_eval_iterations WHERE skill_id = %s))", (skill_id,))
    execute(conn, "DELETE FROM skill_eval_runs WHERE iteration_id IN (SELECT iteration_id FROM skill_eval_iterations WHERE skill_id = %s)", (skill_id,))
    execute(conn, "DELETE FROM skill_eval_iterations WHERE skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM skill_eval_cases WHERE skill_id = %s", (skill_id,))

    execute(
        conn,
        """DELETE FROM sandbox_runs WHERE skill_version_id IN
           (SELECT skill_version_id FROM skill_versions WHERE skill_id = %s)""",
        (skill_id,),
    )
    execute(
        conn,
        """UPDATE general_runs
           SET parent_run_id = NULL
           WHERE parent_run_id IN (SELECT run_id FROM general_runs WHERE skill_id = %s)""",
        (skill_id,),
    )
    execute(
        conn,
        """DELETE FROM library_saved_artifacts
           WHERE run_id IN (SELECT run_id FROM general_runs WHERE skill_id = %s)""",
        (skill_id,),
    )
    execute(
        conn,
        """DELETE FROM general_run_events
           WHERE run_id IN (SELECT run_id FROM general_runs WHERE skill_id = %s)""",
        (skill_id,),
    )
    execute(conn, "DELETE FROM general_runs WHERE skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM skill_installs WHERE installed_skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM skill_market_listings WHERE skill_id = %s", (skill_id,))
    delete_skill_data_tables(conn, skill_id)
    execute(conn, "DELETE FROM skill_kb_bindings WHERE skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM skill_versions WHERE skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_id,))


def create_skill_from_markdown(
    conn,
    *,
    file_name: str,
    markdown_text: str,
    overrides: Optional[dict] = None,
    caller_is_admin: bool = False,
) -> dict:
    content = _normalize_text(markdown_text)
    if not content:
        raise ValueError("markdown content is empty")

    overrides = overrides or {}

    # Frontmatter detection and profile inference
    parse_result = None
    if content.startswith("---"):
        from app.skills_runtime.skillmd_parser import parse_skill_md
        parse_result = parse_skill_md(content)
        # Merge: parser overrides as base, caller overrides win (when non-None)
        merged = {**parse_result.overrides}
        merged.update({k: v for k, v in overrides.items() if v is not None})
        overrides = merged

    # Route by execution_profile
    execution_profile = str(overrides.get("execution_profile") or "medical_strict").strip()
    if execution_profile not in ALLOWED_EXECUTION_PROFILES:
        raise ValueError(
            f"invalid execution_profile: {execution_profile}. "
            "allowed: medical_strict, general_flexible"
        )

    if execution_profile == "general_flexible":
        return _create_general_skill(
            conn,
            file_name,
            content,
            parse_result,
            overrides,
            raw_text=markdown_text,
            caller_is_admin=caller_is_admin,
        )

    # Medical path: pass body (sans frontmatter) to avoid frontmatter polluting rule extraction
    medical_content = parse_result.body if parse_result else content
    return _create_medical_skill(conn, file_name, medical_content, parse_result, overrides, raw_text=markdown_text)


def _create_general_skill(
    conn,
    file_name: str,
    content: str,
    parse_result,
    overrides: dict,
    *,
    raw_text: str = "",
    caller_is_admin: bool = False,
) -> dict:
    """General skill path: store full SKILL.md, skip rule extraction/compilation."""
    # Validate the declaration/selection before creating any Skill or source file.
    from app.services.material_blocks.templates import normalize_material_config, assert_template_selection
    config = normalize_material_config(overrides.get("skill_config") or {}, overrides.get("input_schema") or {},
        runtime_mode=overrides.get("runtime_mode", "default"),
        execution_protocol=overrides.get("execution_protocol", "code_block_v1"), new_version=True)
    assert_template_selection(config, privileged=caller_is_admin)
    from app.services.runtime_capability_catalog_service import assert_new_catalog_declarations
    assert_new_catalog_declarations(conn, {**overrides, 'skill_config': config}, privileged=caller_is_admin,
        user_id=overrides.get('updated_by') or overrides.get('owner_user_id'))
    overrides = {**overrides, "skill_config":config}
    skill_name = str(overrides.get("skill_name") or _extract_markdown_title(content, file_name)).strip()[:120]
    requested_code = str(overrides.get("skill_code") or "").strip()
    skill_code = requested_code or _safe_skill_code("general_task", file_name)
    package_owner_user_id = str(
        overrides.get("owner_user_id")
        or overrides.get("updated_by")
        or "system"
    ).strip() or "system"
    existing_package_id = str(overrides.get("package_id") or "").strip() or None
    materialize_package = bool(overrides.get("materialize_package"))
    import_marks_chart_qc = (
        str(overrides.get("applicable_review_type") or "").strip() == "chart_qc_case_review"
        or normalize_capability_type(overrides.get("capability_type")) == "chart_qc"
    )
    if import_marks_chart_qc and not materialize_package:
        raise ValueError("chart_qc_markdown_import_requires_nl_authoring")

    skill_category = str(overrides.get("skill_category") or "general").strip()
    create_payload = {
        "skill_name": skill_name,
        "skill_code": skill_code,
        "skill_category": skill_category,
        "applicable_review_type": "general_task",
        "execution_profile": "general_flexible",
    }
    # Pass through department_id, updated_by, owner_user_id, visibility_scope from overrides
    for _pass_key in ("department_id", "updated_by", "owner_user_id", "visibility_scope", "skill_scope", "capability_type"):
        if overrides.get(_pass_key) is not None:
            create_payload[_pass_key] = overrides[_pass_key]
    skill_id, skill_code = _create_skill_with_retry(conn, create_payload, file_name, "general_task", user_provided_code=bool(requested_code))

    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.patient_record_result_contract import REPORT_FORMAT_NOTICE
    encounter_input = has_encounter_input({"input_schema": overrides.get("input_schema") or {}})
    if encounter_input:
        materialize_package = True
    # Standard markdown import auto-publishes; Package Studio materialize keeps draft.
    if not materialize_package:
        execute(conn, "UPDATE skills SET status = 'published' WHERE skill_id = %s", (skill_id,))

    # Store full SKILL.md (with frontmatter, no truncation) — use raw_text for bit-for-bit round-trip
    full_content = raw_text or (parse_result.full_content if parse_result else content)
    skill_md_file_id, stored_path = _write_import_source_file(conn, file_name=file_name, markdown_text=full_content)

    # Compute pattern metadata via unified helper
    from app.skills_runtime.skillmd_parser import normalize_skill_meta
    _fm = parse_result.frontmatter if parse_result else {}
    _metadata = _fm.get("metadata", {}) if isinstance(_fm.get("metadata"), dict) else {}
    _declared_raw = _metadata.get("patterns") or _metadata.get("pattern")  # accept both plural and singular
    _body = parse_result.body if parse_result else content
    _skill_meta = normalize_skill_meta(
        declared_raw=_declared_raw,
        frontmatter=_fm,
        body=_body,
        source_type="frontmatter",
    )

    if existing_package_id:
        package_id = existing_package_id
    else:
        package_id = create_skill_package(
            conn,
            owner_user_id=package_owner_user_id,
            source_type="upload_file",
            source_ref=stored_path,
            pack_format="skill_md",
            manifest={
                "entry": "SKILL.md",
                "source": "import_markdown",
                "skill_name": skill_name,
            },
            file_manifest=[
                {"path": file_name, "role": "entrypoint", "media_type": "text/markdown"},
            ],
            compatibility_status="compatible",
            compatibility_report={"status": "compatible", "source": "markdown_import"},
            import_status="materialized",
            materialized_skill_id=skill_id,
        )

    # Create version with pack_format + skill_md_path (is_published=1)
    version_id = _create_general_version(
        conn,
        skill_id,
        overrides,
        stored_path,
        skill_md_file_id,
        full_content,
        skill_meta=_skill_meta,
        package_id=package_id,
        is_published=not materialize_package,
        caller_is_admin=caller_is_admin,
    )
    update_skill_package_materialization(
        conn,
        package_id,
        materialized_skill_id=skill_id,
        materialized_version_id=version_id,
        import_status="materialized",
    )

    listing_id = None
    if not materialize_package:
        # Create a draft listing for later explicit market publish. Markdown import
        # transfers/creates the skill; it does not grant market or system runtime access.
        now = utc_now_iso()
        listing_id = str(uuid.uuid4())
        execute(conn, """INSERT INTO skill_market_listings
                   (listing_id, skill_id, version_id, source_type, status, display_name,
                    created_at, updated_at)
                   VALUES (%s, %s, %s, 'local', 'draft', %s, %s, %s)""",
                (listing_id, skill_id, version_id, skill_name, now, now))

    return {
        "skill_id": skill_id,
        "version_id": version_id,
        "package_id": package_id,
        "listing_id": listing_id,
        "skill_name": skill_name,
        "skill_code": skill_code,
        "skill_category": skill_category,
        "skill_scope": "general",
        "capability_type": normalize_capability_type(create_payload.get("capability_type")),
        "applicable_review_type": "general_task",
        "execution_profile": "general_flexible",
        "detected_review_type": "general_task",
        "detected_skill_category": skill_category,
        "parse_summary": {
            "title": skill_name,
            "rule_template_count": 0,
            "decision_rule_count": 0,
            "info_check_rule_count": 0,
            "list_rule_count": 0,
            "paragraph_rule_count": 0,
            "table_rule_count": 0,
            "truncated": False,
            "unparsed_decision_sections": [],
            "low_confidence_sections": [],
            "has_contraindication_notes": False,
            "markdown_chars": len(content),
        },
        "validation_result": "pass",
        "validation_messages": [dict(REPORT_FORMAT_NOTICE)] if encounter_input else [],
        "auto_sandbox_passed": True,
    }


def _create_general_version(
    conn,
    skill_id: str,
    overrides: dict,
    stored_path: str,
    skill_md_file_id: str | None,
    full_content: str,
    *,
    skill_meta: dict | None = None,
    package_id: str | None = None,
    is_published: bool = True,
    caller_is_admin: bool = False,
) -> str:
    """Create skill_version for a general_flexible skill with markdown round-trip metadata."""
    version_id = str(uuid.uuid4())
    version_label = str(
        overrides.get("version_label")
        or f"md-import-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    )
    runtime_mode = overrides.get("runtime_mode", "default")
    if runtime_mode not in ("default", "deep_agent"):
        runtime_mode = "default"
    execution_protocol = overrides.get("execution_protocol", "code_block_v1")
    if runtime_mode != "deep_agent" or execution_protocol not in ("code_block_v1", "tool_runtime_v1"):
        execution_protocol = "code_block_v1"
    agent_policy = overrides.get("agent_policy")
    assert_network_policy_edit_allowed(agent_policy, caller_is_admin=caller_is_admin)
    agent_policy_json = dumps_json(agent_policy) if agent_policy else None
    tool_runtime_tools = normalize_tool_runtime_tools(
        overrides.get("tool_runtime_tools"),
        runtime_mode=runtime_mode,
        execution_protocol=execution_protocol,
    )
    tool_runtime_tools_json = dumps_json(tool_runtime_tools) if tool_runtime_tools else None
    launch_contract = _normalize_launch_contract_payload(
        overrides.get("launch_contract"),
        field_name="launch_contract",
    )
    output_artifact_contract = normalize_output_artifact_contract(
        overrides.get("output_artifact_contract")
    )
    skill_config = normalize_skill_config("general", overrides.get("skill_config") or {})
    from app.services.material_blocks.templates import normalize_material_config, assert_template_selection
    skill_config = normalize_material_config(skill_config, overrides.get("input_schema") or {},
        runtime_mode=runtime_mode, execution_protocol=execution_protocol, new_version=True)
    assert_template_selection(skill_config, privileged=caller_is_admin)
    output_schema = dict(overrides.get("output_schema") or {})
    if skill_meta:
        output_schema["skill_meta"] = skill_meta
    input_schema = dict(overrides.get("input_schema") or {"source": "skill_md"})
    authoring_meta = dict(overrides.get("authoring_meta") or {})
    authoring_meta.pop("encounter_trial_approval", None)
    from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
    tool_runtime_tools = normalize_runtime_declarations(input_schema=input_schema, output_schema=output_schema,
        runtime_mode=runtime_mode, execution_protocol=execution_protocol,
        tools=overrides.get("tool_runtime_tools"), evidence_required=authoring_meta.get("evidence_required", False),
        material_plan=skill_config.get("material_plan"), template=skill_config.get("template"),
        skill_config=skill_config, logic_notes=full_content, bundle_files=overrides.get("bundle_files", []), bundle_root_path=overrides.get("bundle_root_path"))
    tool_runtime_tools_json = dumps_json(tool_runtime_tools) if tool_runtime_tools else None
    from app.services.runtime_capability_catalog_service import assert_new_catalog_declarations
    assert_new_catalog_declarations(conn, {**overrides, 'input_schema': input_schema,
        'runtime_mode': runtime_mode, 'execution_protocol': execution_protocol,
        'tool_runtime_tools': tool_runtime_tools, 'skill_config': skill_config}, privileged=caller_is_admin,
        user_id=overrides.get('updated_by') or overrides.get('owner_user_id'))
    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.patient_record_result_contract import REPORT_FORMAT_NOTICE
    encounter_input = has_encounter_input({"input_schema": input_schema})
    if encounter_input:
        is_published = False
    if output_artifact_contract:
        output_schema["output_artifact_contract"] = output_artifact_contract

    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          contraindication_notes, input_schema_json, output_schema_json, skill_config_json,
          rule_templates_json, risk_mapping_rules_json, compiled_dsl_json,
          validation_result, validation_messages_json, is_published, release_note,
          pack_format, skill_md_path, skill_md_file_id,
          runtime_mode, execution_protocol, agent_policy_json, package_id,
          launch_contract_json, evidence_convergence_json, tool_runtime_tools_json,
          authoring_meta_json, runtime_adapter, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            version_id,
            skill_id,
            version_label,
            overrides.get("clinical_intent") or overrides.get("description", ""),
            full_content,
            None,
            dumps_json(input_schema),
            dumps_json(output_schema),
            dumps_json(skill_config),
            dumps_json([]),
            dumps_json([]),
            dumps_json({"rules": [], "compile_meta": {"general_skill": True}}),
            "pass",
            dumps_json([dict(REPORT_FORMAT_NOTICE)] if encounter_input else []),
            1 if is_published else 0,
            None,
            "skill_md",
            stored_path,
            skill_md_file_id,
            runtime_mode,
            execution_protocol,
            agent_policy_json,
            package_id,
            dumps_json(launch_contract) if launch_contract is not None else None,
            dumps_json(overrides.get("evidence_convergence")) if overrides.get("evidence_convergence") is not None else None,
            tool_runtime_tools_json,
            dumps_json(authoring_meta),
            "deep_agent" if runtime_mode == "deep_agent" else "prompt",
            utc_now_iso(),
        ),
    )
    return version_id


def _create_skill_with_retry(
    conn, payload: dict, file_name: str, review_type: str, *, user_provided_code: bool = False,
) -> tuple[str, str]:
    """Create skill with auto-retry on unique code conflicts.

    Returns (skill_id, final_skill_code).
    When user_provided_code=True, no retry — unique conflict raises directly.
    """
    if user_provided_code:
        skill_id = create_skill(conn, payload)
        return skill_id, payload["skill_code"]

    last_error: Exception | None = None
    skill_id = ""
    for _ in range(5):
        try:
            skill_id = create_skill(conn, payload)
            last_error = None
            break
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            is_unique = False
            try:
                import psycopg.errors
                is_unique = isinstance(exc, psycopg.errors.UniqueViolation)
            except Exception:
                is_unique = "unique" in str(exc).lower()
            if not is_unique:
                raise
            payload["skill_code"] = _safe_skill_code(review_type, file_name)
    if last_error is not None:
        raise last_error
    return skill_id, payload["skill_code"]


def _create_medical_skill(conn, file_name: str, content: str, parse_result, overrides: dict, *, raw_text: str = "") -> dict:
    """Medical skill path: full rule extraction → compilation → validation → sandbox."""
    title = _extract_markdown_title(content, file_name)
    detected_review_type = _detect_review_type(content)
    detected_category = _detect_skill_category(content)
    clinical_intent = _extract_clinical_intent(content, title)
    logic_notes = content[:12000]
    contraindication_notes = _extract_contraindication_notes(content)
    rule_templates, extract_stats = _extract_rules_from_markdown(content)
    risk_mapping_rules = _default_risk_mapping_rules()

    execution_profile = "medical_strict"
    existing_package_id = str(overrides.get("package_id") or "").strip() or None

    skill_name = str(overrides.get("skill_name") or title).strip()[:120]
    applicable_review_type = str(overrides.get("applicable_review_type") or detected_review_type).strip()
    skill_category = str(overrides.get("skill_category") or detected_category).strip() or "drug"
    requested_code = str(overrides.get("skill_code") or "").strip()
    skill_code = requested_code or _safe_skill_code(applicable_review_type, file_name)

    # Enforce medical review_type whitelist
    if applicable_review_type not in {
        "stroke_medication_review",
        "pneumonia_medication_review",
        "ppi_medication_review",
        "antibiotic_medication_review",
    }:
        applicable_review_type = detected_review_type

    medical_create_payload = {
        "skill_name": skill_name,
        "skill_code": skill_code,
        "skill_category": skill_category,
        "applicable_review_type": applicable_review_type,
        "execution_profile": execution_profile,
    }
    for _pass_key in ("department_id", "updated_by", "owner_user_id", "visibility_scope", "skill_scope", "capability_type"):
        if overrides.get(_pass_key) is not None:
            medical_create_payload[_pass_key] = overrides[_pass_key]
    skill_id, skill_code = _create_skill_with_retry(conn, medical_create_payload, file_name, applicable_review_type, user_provided_code=bool(requested_code))

    version_payload = {
        "version_label": str(overrides.get("version_label") or f"md-import-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"),
        "clinical_intent": clinical_intent,
        "logic_notes": logic_notes,
        "contraindication_notes": contraindication_notes,
        "input_schema": {
            "review_types": [applicable_review_type],
            "source": "markdown_import",
        },
        "output_schema": {
            "finding_type": "reasonable|unreasonable|to_verify|insufficient_info",
            "risk_level": "high|medium|low",
            "evidence_required": True,
        },
        "rule_templates": rule_templates,
        "risk_mapping_rules": risk_mapping_rules,
        "skill_config": overrides.get("skill_config") or {},
    }
    version_id = create_skill_version(conn, skill_id, version_payload)
    compile_result = compile_version(conn, skill_id, version_id)

    # Save source file for audit trail
    import_file_id, _ = _write_import_source_file(conn, file_name=file_name, markdown_text=content)

    # Also store full SKILL.md (with frontmatter) for export round-trip
    if parse_result:
        full_md = raw_text or parse_result.full_content
        full_md_file_id, stored_path = _write_import_source_file(
            conn, file_name=f"full_{file_name}", markdown_text=full_md,
        )
        execute(
            conn,
            "UPDATE skill_versions SET skill_md_path = %s, skill_md_file_id = %s, pack_format = 'skill_md' WHERE skill_version_id = %s",
            (stored_path, full_md_file_id, version_id),
        )

    auto_sandbox_passed = _create_auto_sandbox_run_for_import(
        conn,
        skill_version_id=version_id,
        test_file_id=import_file_id,
        validation_result=str(compile_result.get("validation_result") or ""),
        validation_messages=list(compile_result.get("validation_messages") or []),
        rule_templates=rule_templates,
    )

    if existing_package_id:
        execute(
            conn,
            "UPDATE skill_versions SET package_id = %s WHERE skill_version_id = %s",
            (existing_package_id, version_id),
        )
        update_skill_package_materialization(
            conn,
            existing_package_id,
            materialized_skill_id=skill_id,
            materialized_version_id=version_id,
            import_status="materialized",
        )

    result = {
        "skill_id": skill_id,
        "version_id": version_id,
        "skill_name": skill_name,
        "skill_code": skill_code,
        "skill_category": skill_category,
        "skill_scope": infer_skill_scope(
            medical_create_payload.get("skill_scope"),
            execution_profile=execution_profile,
        ),
        "capability_type": normalize_capability_type(medical_create_payload.get("capability_type")),
        "applicable_review_type": applicable_review_type,
        "detected_review_type": detected_review_type,
        "detected_skill_category": detected_category,
        "execution_profile": execution_profile,
        "parse_summary": {
            "title": title,
            "rule_template_count": len(rule_templates),
            "decision_rule_count": int(extract_stats.get("decision_count") or 0),
            "info_check_rule_count": int(extract_stats.get("info_check_count") or 0),
            "list_rule_count": int(extract_stats.get("list_rule_count") or 0),
            "paragraph_rule_count": int(extract_stats.get("paragraph_rule_count") or 0),
            "table_rule_count": int(extract_stats.get("table_rule_count") or 0),
            "truncated": bool(extract_stats.get("truncated")),
            "unparsed_decision_sections": list(extract_stats.get("unparsed_decision_sections") or []),
            "low_confidence_sections": list(extract_stats.get("low_confidence_sections") or []),
            "has_contraindication_notes": bool(contraindication_notes),
            "markdown_chars": len(content),
        },
        "validation_result": compile_result.get("validation_result"),
        "validation_messages": compile_result.get("validation_messages", []),
        "auto_sandbox_passed": auto_sandbox_passed,
    }
    if existing_package_id:
        result["package_id"] = existing_package_id
    return result


def compile_version(conn, skill_id: str, version_id: str) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT sv.*, s.applicable_review_type, s.execution_profile
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise ValueError("version not found")

    payload = {
        "clinical_intent": row["clinical_intent"],
        "logic_notes": row["logic_notes"],
        "rule_templates": loads_json(row["rule_templates_json"], []),
        "risk_mapping_rules": loads_json(row["risk_mapping_rules_json"], []),
    }

    dsl = compile_skill(payload)
    original_templates = payload.get("rule_templates") if isinstance(payload.get("rule_templates"), list) else []
    compiled_rules = dsl.get("rules") if isinstance(dsl.get("rules"), list) else []
    merge_coverage = 1.0
    if isinstance(compiled_rules, list):
        protected_rules, merge_coverage = _protect_import_semantics(compiled_rules, original_templates)
        dsl["rules"] = protected_rules
    elif original_templates:
        merge_coverage = 0.0
    compile_meta = dsl.get("compile_meta") if isinstance(dsl.get("compile_meta"), dict) else {}
    compile_meta["merge_coverage"] = round(float(merge_coverage), 4)
    compile_meta["original_rule_count"] = len(original_templates)
    compile_meta["compiled_rule_count"] = len(dsl.get("rules") or [])
    dsl["compile_meta"] = compile_meta

    review_type = str(row.get("applicable_review_type") or "")
    execution_profile = str(row.get("execution_profile") or "medical_strict")
    validation_result, validation_messages = validate_compiled_skill(
        dsl, review_type=review_type, execution_profile=execution_profile,
    )

    execute(
        conn,
        """
        UPDATE skill_versions
        SET compiled_dsl_json = %s, validation_result = %s, validation_messages_json = %s
        WHERE skill_version_id = %s
        """,
        (dumps_json(dsl), validation_result, dumps_json(validation_messages), version_id),
    )

    return {
        "compiled_dsl": dsl,
        "validation_result": validation_result,
        "validation_messages": validation_messages,
        "merge_coverage": compile_meta["merge_coverage"],
    }


def validate_version(conn, skill_id: str, version_id: str, dsl: dict) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.runtime_mode, sv.compiled_dsl_json,
               s.applicable_review_type, s.execution_profile, s.skill_id,
               s.visibility_scope, s.owner_user_id, s.updated_by
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise ValueError("version not found")

    runtime_mode = str(row.get("runtime_mode") or "default")
    if runtime_mode == "workflow":
        workflow_def = dsl if isinstance(dsl, dict) and dsl else loads_json(row.get("compiled_dsl_json"), {})
        workflow_format = str(workflow_def.get("format") or "workflow_v1") if isinstance(workflow_def, dict) else ""
        if workflow_format == "general_workflow_v2":
            # V2 owns its validator; the V1 normalizer would silently rewrite
            # the format and hand a V2 graph to the wrong contract.  This entry
            # carries no caller identity, so it stays a structural check
            # (freeze_dependencies=False); resource resolution happens in the
            # publish transaction, which does know the actor.
            from app.services.general_workflow_v2_service import compile_workflow_v2_for_version

            result, messages, normalized = compile_workflow_v2_for_version(
                conn,
                parent_skill=dict(row),
                workflow_definition=workflow_def,
                user_id=str(row.get("owner_user_id") or row.get("updated_by") or ""),
                is_admin=False,
                freeze_dependencies=False,
            )
            execute(
                conn,
                """
                UPDATE skill_versions
                SET compiled_dsl_json = %s,
                    validation_result = %s,
                    validation_messages_json = %s
                WHERE skill_version_id = %s
                """,
                (dumps_json(normalized), result, dumps_json(messages), version_id),
            )
            return {"validation_result": result, "validation_messages": messages}
        if workflow_format == "general_workflow_v1":
            from app.services.general_workflow_service import validate_general_workflow_definition

            result, messages, normalized = validate_general_workflow_definition(
                conn,
                parent_skill=dict(row),
                workflow_definition=workflow_def,
                user_id=str(row.get("owner_user_id") or row.get("updated_by") or ""),
                is_admin=False,
                freeze_versions=False,
            )
        elif workflow_format == "workflow_v1":
            from app.services.workflow_service import normalize_workflow_definition, validate_workflow_definition

            result, messages, normalized = validate_workflow_definition(
                conn,
                parent_skill=dict(row),
                workflow_definition=normalize_workflow_definition(workflow_def),
            )
        else:
            raise ValueError("workflow_format_unsupported")
        execute(
            conn,
            """
            UPDATE skill_versions
            SET compiled_dsl_json = %s,
                validation_result = %s,
                validation_messages_json = %s
            WHERE skill_version_id = %s
            """,
            (dumps_json(normalized), result, dumps_json(messages), version_id),
        )
        return {"validation_result": result, "validation_messages": messages}

    result, messages = validate_compiled_skill(
        dsl,
        review_type=str(row.get("applicable_review_type") or ""),
        execution_profile=str(row.get("execution_profile") or "medical_strict"),
    )
    execute(
        conn,
        "UPDATE skill_versions SET validation_result = %s, validation_messages_json = %s WHERE skill_version_id = %s",
        (result, dumps_json(messages), version_id),
    )
    return {"validation_result": result, "validation_messages": messages}


def _run_deep_agent_preflight(conn, version_id: str, version: dict) -> tuple[str, Optional[str]]:
    """Run preflight checks for a deep_agent version. Returns (status, error_text)."""
    import json as _json
    from app.core.config import get_settings

    errors: list[str] = []

    # 1. Check sandbox image
    settings = get_settings()
    policy_raw = version.get("agent_policy_json")
    policy = {}
    if policy_raw:
        try:
            policy = _json.loads(policy_raw) if isinstance(policy_raw, str) else policy_raw
        except (ValueError, TypeError):
            errors.append("agent_policy_json is not valid JSON")
            policy = {}
    execution_protocol = str(version.get("execution_protocol") or "code_block_v1").strip()

    # Patient-record tools and bound-KB search execute in the host; Tool Runtime starts a sandbox
    # lazily only if a sandbox tool is dispatched. Do not require Docker merely
    # to apply a record-reading or knowledge-only candidate. Script/code/Node requirements still
    # use the original sandbox preflight, including for encounter skills.
    host_record_runtime = False
    from app.services.check_runner.contract import declaration as runner_declaration
    try:
        runner_declaration(version)
    except (ValueError, TypeError) as exc:
        errors.append(str(exc))
    input_schema = loads_json(version.get("input_schema_json"), {})
    has_encounter = any(
        isinstance(field, dict) and field.get("type") == "encounter"
        for field in input_schema.get("fields", [])
    )
    if execution_protocol == "tool_runtime_v1" and (has_encounter or version.get("tool_runtime_tools_json")):
        from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
        from app.services.tool_runtime.patient_record_tool_catalog import PATIENT_RECORD_TOOL_NAMES

        try:
            declared = normalize_runtime_declarations(
                input_schema=input_schema,
                output_schema=loads_json(version.get("output_schema_json"), {}),
                runtime_mode=version.get("runtime_mode"),
                execution_protocol=execution_protocol,
                tools=loads_json(version.get("tool_runtime_tools_json"), None),
                evidence_required=loads_json(version.get("authoring_meta_json"), {}).get("evidence_required"),
                material_plan=loads_json(version.get("skill_config_json"), {}).get("material_plan"),
                template=loads_json(version.get("skill_config_json"), {}).get("template"),
                skill_config=loads_json(version.get("skill_config_json"), {}), logic_notes=version.get("logic_notes"), bundle_root_path=version.get("bundle_root_path"),
            )
            compatibility = loads_json(version.get("compatibility_report_json"), {})
            capabilities = compatibility.get("required_capabilities") or []
            bundle_root = _resolve_version_bundle_root(conn, version)
            has_scripts = bool(bundle_root and (Path(bundle_root) / "scripts").is_dir()
                               and any((Path(bundle_root) / "scripts").rglob("*")))
            host_record_runtime = bool(
                declared and set(declared["enabled_tools"]) & (PATIENT_RECORD_TOOL_NAMES | {"search_skill_kb"})
                and not _referenced_skill_scripts(version.get("logic_notes"))
                and not has_scripts
                and not any(cap in {"code_execution", "node_runtime"} or str(cap).startswith("script:")
                            for cap in capabilities)
            )
        except (ValueError, TypeError) as exc:
            errors.append(str(exc))

    image = policy.get("sandbox_image") or settings.sandbox_image

    # Determine effective sandbox backend
    from app.services.sandbox_backend_adapter import resolve_effective_backend
    effective_backend = "host" if host_record_runtime else resolve_effective_backend()

    # 1. Strict-mode guard: if configured=nsjail but effective!=nsjail, reject early
    #    (matches create_sandbox_session runtime behavior — no Docker fallback in strict)
    if (
        settings.sandbox_backend == "nsjail"
        and not host_record_runtime
        and effective_backend != "nsjail"
        and settings.sandbox_nsjail_strict
    ):
        errors.append(
            "nsjail 不可用且 SANDBOX_NSJAIL_STRICT=true，无法执行 deep_agent preflight"
        )

    # 2. Non-default image routing (only when not already rejected by strict guard)
    if not errors and effective_backend == "nsjail" and image != "skill-runtime:latest":
        if settings.sandbox_nsjail_strict:
            errors.append(
                f"nsjail strict 模式仅支持默认运行时 (skill-runtime:latest)，当前为 '{image}'。"
            )
        else:
            effective_backend = "docker"  # will run Docker preflight below

    # 3. Backend-specific runtime check
    if not errors and effective_backend == "nsjail":
        from pathlib import Path as _Path
        rootfs = settings.nsjail_rootfs
        if not _Path(rootfs).is_dir():
            errors.append(f"nsjail rootfs 不存在: {rootfs}")
    elif not errors and effective_backend in ("docker", "none"):
        try:
            import subprocess
            result = subprocess.run(
                ["docker", "image", "inspect", image],
                capture_output=True, timeout=15,
            )
            if result.returncode != 0:
                errors.append(f"sandbox image '{image}' not found locally")
        except FileNotFoundError:
            errors.append("docker command not available")
        except Exception as exc:
            errors.append(f"docker inspect failed: {exc}")

    # 2. Validate agent_policy_json structure
    if not policy_raw:
        errors.append("agent_policy_json is required for deep_agent mode")
    elif policy:
        required_fields = {"sandbox_image"}
        if execution_protocol != "tool_runtime_v1":
            required_fields.add("allow_code_execution")
        missing = required_fields - set(policy.keys())
        if missing:
            errors.append(f"agent_policy_json missing fields: {', '.join(sorted(missing))}")
        max_steps = policy.get("max_steps")
        if isinstance(max_steps, (int, float)) and max_steps <= 0:
            errors.append("agent_policy_json.max_steps must be > 0")
        bundle_root = _resolve_version_bundle_root(conn, version)
        if execution_protocol == "tool_runtime_v1":
            if not bundle_root:
                errors.append("tool_runtime_v1 requires bundle_root_path")
            elif not Path(bundle_root).is_dir():
                errors.append(f"tool_runtime_v1 bundle_root_path does not exist: {bundle_root}")
        try:
            _validate_referenced_skill_scripts(conn, version)
        except ValueError as exc:
            errors.append(str(exc))

    # 3. Probe Node.js availability — only when the skill requires node_runtime.
    compat_raw = version.get("compatibility_report_json")
    needs_node = False
    if compat_raw:
        try:
            compat = _json.loads(compat_raw) if isinstance(compat_raw, str) else compat_raw
            needs_node = "node_runtime" in (compat.get("required_capabilities") or [])
        except (ValueError, TypeError):
            pass
    if not errors and needs_node:
        if effective_backend == "nsjail":
            # nsjail: actually execute node inside rootfs (not just file check)
            import subprocess as _sp, tempfile as _tf
            try:
                _w = _tf.mkdtemp(prefix="nsjail-node-probe-")
                probe = _sp.run(
                    [
                        settings.nsjail_bin, "--config", settings.nsjail_cfg,
                        "--bindmount_ro", f"{settings.nsjail_rootfs}:/",
                        "--bindmount", f"{_w}:/work",
                        "--bindmount", f"{_w}:/output",
                        "--bindmount_ro", f"{_w}:/input",
                        "--time_limit", "10",
                        "--", "node", "--version",
                    ],
                    capture_output=True, text=True, timeout=15,
                )
                import shutil as _sh
                _sh.rmtree(_w, ignore_errors=True)
                if probe.returncode != 0:
                    errors.append(
                        f"nsjail rootfs Node.js 不可用 (exit={probe.returncode}): {probe.stderr[:200]}"
                    )
            except Exception as exc:
                errors.append(f"nsjail Node.js probe failed: {exc}")
        else:
            # Docker: probe via docker run
            try:
                import subprocess
                probe = subprocess.run(
                    ["docker", "run", "--rm", "--network", "none", image, "node", "--version"],
                    capture_output=True, timeout=30,
                )
                if probe.returncode != 0:
                    errors.append(
                        f"sandbox image '{image}' does not have Node.js installed. "
                        f"Rebuild with: cd infra/skill-runtime && docker build -t {image} ."
                    )
            except Exception as exc:
                errors.append(f"Node.js probe failed: {exc}")

    if errors:
        error_text = "; ".join(errors)
        execute(
            conn,
            "UPDATE skill_versions SET runtime_status = 'failed', runtime_error_text = %s WHERE skill_version_id = %s",
            (error_text, version_id),
        )
        return "failed", error_text

    execute(
        conn,
        "UPDATE skill_versions SET runtime_status = 'ready', runtime_error_text = NULL WHERE skill_version_id = %s",
        (version_id,),
    )
    return "ready", None


def revalidate_version(conn, skill_id: str, version_id: str) -> dict:
    """Re-run deep_agent preflight for a published version."""
    version = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s",
        (skill_id, version_id),
    )
    if not version:
        raise ValueError("version not found")
    if (version.get("runtime_mode") or "default") != "deep_agent":
        raise ValueError("revalidate is only for deep_agent versions")

    status, error_text = _run_deep_agent_preflight(conn, version_id, version)
    return {"runtime_status": status, "runtime_error_text": error_text}


def _publish_reference_skill_ids(conn, skill_row, version):
    """Pure composition uses its pinned published reviewers' reference bindings.

    A workflow that also reasons/retrieves keeps its own reference requirement.
    """
    own = [skill_row['skill_id']]
    if skill_row.get('execution_profile') != 'general_flexible' or version.get('runtime_mode') != 'workflow':
        return own
    graph = loads_json(version.get('compiled_dsl_json'), {})
    if not isinstance(graph, dict) or graph.get('format') != 'general_workflow_v2':
        return own
    frozen = (graph.get('frozen_dependencies') or {}).get('skills') or {}
    refs = []
    passive = {'start_input', 'output', 'iteration', 'template_transform', 'table_prepare', 'table_review_result', 'document_prepare', 'document_merge'}
    def scan(nodes):
        for node in nodes:
            kind, config = node.get('type'), node.get('config') or {}
            if kind == 'skill':
                pinned = frozen.get(node.get('id')) or {}
                sid, vid = config.get('skill_id'), config.get('skill_version_id') or pinned.get('skill_version_id')
                if (not sid or not vid or pinned.get('skill_id') != sid or pinned.get('skill_version_id') != vid):
                    return False
                child = fetch_one(conn, "SELECT sv.skill_id FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id "
                    "WHERE sv.skill_id=%s AND sv.skill_version_id=%s AND sv.is_published=1 AND s.status='published' AND s.archived_at IS NULL", (sid, vid))
                if not child:
                    return False
                refs.append(sid)
            elif kind not in passive:
                return False
            if kind == 'iteration' and not scan((config.get('body') or {}).get('nodes') or []):
                return False
        return True
    return list(dict.fromkeys(refs)) if scan(graph.get('nodes') or []) and refs else own


def _should_warn_missing_kb_bindings(skill_row: dict | None, version: dict | None, *, conn=None) -> bool:
    """Return whether publish should warn about missing reference KB bindings."""

    skill_row = skill_row or {}
    version = version or {}
    if (skill_row.get("execution_profile") or "") != "general_flexible":
        return True
    if (version.get("runtime_mode") or "default") != "deep_agent":
        return True
    if (version.get("execution_protocol") or "code_block_v1") != "tool_runtime_v1":
        return True

    raw_tools = version.get("tool_runtime_tools_json")
    if raw_tools in (None, "", {}, []):
        return False

    tools = load_tool_runtime_tools(raw_tools)
    if tools is None:
        return True
    return "search_skill_kb" in set(tools.get("enabled_tools") or [])


def publish_version(
    conn,
    skill_id: str,
    version_id: str,
    release_note: Optional[str],
    *,
    user_id: Optional[str] = None,
    is_admin: bool = False,
    approval_token_id: Optional[str] = None,
    caller: str = "publish_version_internal",
    internal_actor: bool = False,
) -> list[str]:
    from app.services.launch_contract_service import infer_launch_contract
    from app.services.skill_normalizer.publish_gate import validate_skill_publish
    from app.services.skill_normalizer.publish_readiness import resolve_publish_readiness
    from app.services.skill_normalizer.restriction import consume_approval_token

    allowed_internal_callers = {
        "publish_version_internal",
        "rollback_skill",
    }
    if not user_id:
        if not internal_actor:
            raise ValueError("publish_actor_required")
        if caller not in allowed_internal_callers:
            raise ValueError("publish_internal_caller_not_allowed")
    actor_user_id = user_id or "system"
    actor_is_admin = bool(is_admin or internal_actor)

    # All publish-state mutations use one lock order. This lock must precede
    # workflow normalization/freeze because those paths write the Version row.
    skill_row = fetch_one(
        conn,
        """
        SELECT skill_id, skill_code, skill_name, status, archived_at, execution_profile, visibility_scope,
               owner_user_id, updated_by, publish_restricted, applicable_review_type, capability_type
          FROM skills
         WHERE skill_id = %s
         FOR UPDATE
        """,
        (skill_id,),
    )
    _assert_can_transition_to_published(skill_row)

    version = fetch_one(
        conn,
        """
        SELECT skill_version_id, package_id, validation_result, clinical_intent, rule_templates_json, input_schema_json,
               logic_notes, runtime_mode, execution_protocol, agent_policy_json, bundle_root_path,
               origin_listing_id, compiled_dsl_json,
               authoring_source, source_type, method_source_doc_id, source_doc_ids_json,
               method_version, method_compile_hash, last_dryrun_run_id, dryrun_approved_at,
               runtime_adapter, section_schema_json, facts_contract_json, report_template_json,
               facts_contract_id, catalog_id, catalog_version, catalog_hash, report_template_id,
               authoring_bundle_json, launch_contract_json, evidence_convergence_json,
               tool_runtime_tools_json, authoring_meta_json, output_schema_json,
               skill_config_json, compatibility_report_json
        FROM skill_versions
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not version:
        raise ValueError("version not found")

    from app.services.per_check_packet_contract import validate_packet_declaration
    validate_packet_declaration(version)
    from app.services.per_check_packet_contract import validate_object_scope
    validate_object_scope(version)

    if version.get("runtime_mode") == "workflow":
        from app.services.document_section_organize import assert_published_child
        assert_published_child(conn,loads_json(version.get('compiled_dsl_json'),{}))
        from app.services.batch_check_service import fixed_batch_child
        definition = loads_json(version.get("compiled_dsl_json"), {})
        if isinstance(definition, dict) and fixed_batch_child(conn, definition) is not None and not actor_is_admin:
            raise ValueError("batch_admin_publish_required")

    # Imported bundles must be published via publish_listing()
    if version.get("origin_listing_id"):
        raise ValueError(
            "imported bundle 必须通过 POST /listings/{id}/publish 发布，"
            "不能使用通用 publish API"
        )
    validation_result = str(version.get("validation_result") or "").strip().lower()
    if validation_result == "error":
        raise ValueError("cannot publish: validation_result is error")

    # General flexible skills skip sandbox requirement.
    is_general = (skill_row or {}).get("execution_profile") == "general_flexible"
    _validate_referenced_skill_scripts(conn, version)

    validate_skill_publish(
        conn,
        skill_id,
        version_id,
        caller=caller,
        user_id=actor_user_id,
        is_admin=actor_is_admin,
        prefetched_version=version,
        prefetched_skill=skill_row,
    )

    runtime_mode = (version.get("runtime_mode") or "default")
    if runtime_mode == "workflow":
        workflow_def = loads_json(version.get("compiled_dsl_json"), {})
        workflow_format = str(workflow_def.get("format") or "") if isinstance(workflow_def, dict) else ""
        if workflow_format == "workflow_v1":
            from app.services.workflow_service import (
                freeze_workflow_definition,
                normalize_workflow_definition,
                validate_workflow_definition,
            )

            workflow_def = normalize_workflow_definition(workflow_def)
            wf_result, wf_messages, normalized = validate_workflow_definition(
                conn,
                parent_skill=dict(skill_row or {}),
                workflow_definition=workflow_def,
            )
            frozen = freeze_workflow_definition(conn, normalized) if wf_result != "error" else normalized
        elif workflow_format == "general_workflow_v1":
            from app.services.general_workflow_service import validate_general_workflow_definition

            wf_result, wf_messages, frozen = validate_general_workflow_definition(
                conn,
                parent_skill=dict(skill_row or {}),
                workflow_definition=workflow_def,
                user_id=actor_user_id,
                is_admin=actor_is_admin,
                freeze_versions=False,
            )
            normalized = frozen
        elif workflow_format == "general_workflow_v2":
            from app.services.general_workflow_v2_service import (
                assert_workflow_v2_publish_proof,
                compile_workflow_v2_for_version,
            )

            wf_result, wf_messages, frozen = compile_workflow_v2_for_version(
                conn,
                parent_skill=dict(skill_row or {}),
                workflow_definition=workflow_def,
                user_id=actor_user_id,
                is_admin=actor_is_admin,
                freeze_dependencies=True,
            )
            normalized = frozen
            if wf_result != "error":
                # The proof is queried from a real successful studio_eval run of
                # the freshly recomputed definition; it is never a flag on the
                # Version and never a run id the client supplies.
                assert_workflow_v2_publish_proof(
                    conn,
                    skill_id=skill_id,
                    version_id=version_id,
                    workflow_definition=frozen,
                    owner_user_id=str(
                        (skill_row or {}).get("owner_user_id")
                        or (skill_row or {}).get("updated_by")
                        or ""
                    ),
                )
        else:
            raise ValueError("workflow_format_unsupported")
        execute(
            conn,
            """
            UPDATE skill_versions
            SET compiled_dsl_json = %s,
                validation_result = %s,
                validation_messages_json = %s
            WHERE skill_version_id = %s
            """,
            (dumps_json(normalized), wf_result, dumps_json(wf_messages), version_id),
        )
        if wf_result == "error":
            raise ValueError("cannot publish: workflow validation failed")
        execute(
            conn,
            """
            UPDATE skill_versions
            SET compiled_dsl_json = %s
            WHERE skill_version_id = %s
            """,
            (dumps_json(frozen), version_id),
        )

    _assert_external_operation_publish_proof(
        conn,
        skill_id=skill_id,
        version_id=version_id,
        runtime_mode=runtime_mode,
        # Same effective owner the rest of the publish path uses for legacy
        # rows that only carry updated_by.
        owner_user_id=str(
            (skill_row or {}).get("owner_user_id") or (skill_row or {}).get("updated_by") or ""
        ),
    )

    readiness = resolve_publish_readiness(
        conn,
        skill_id,
        version_id,
        prefetched_skill=skill_row,
        prefetched_version=version,
    )
    if readiness.kind == "sandbox_required" and not readiness.approved:
        sandbox = None if readiness.source_run_id is None else {"sandbox_run_id": readiness.source_run_id}
        if sandbox is None:
            input_schema = loads_json(version.get("input_schema_json"), {})
            source = str(input_schema.get("source") or "").strip().lower()
            if source == "markdown_import":
                clinical_intent = str(version.get("clinical_intent") or "").strip()
                rule_templates = loads_json(version.get("rule_templates_json"), [])
                auto_text = "\n".join(
                    [
                        "# auto sandbox from markdown import",
                        clinical_intent[:1200] if clinical_intent else "",
                        *[str((item or {}).get("condition") or "") for item in (rule_templates or [])[:12]],
                    ]
                ).strip()
                test_file_id, _ = _write_import_source_file(
                    conn,
                    file_name="auto_sandbox_from_markdown.md",
                    markdown_text=auto_text or "auto sandbox from markdown import",
                )
                _create_auto_sandbox_run_for_import(
                    conn,
                    skill_version_id=version_id,
                    test_file_id=test_file_id,
                    validation_result=str(version.get("validation_result") or ""),
                    validation_messages=[],
                    rule_templates=rule_templates if isinstance(rule_templates, list) else [],
                )
                readiness = resolve_publish_readiness(
                    conn,
                    skill_id,
                    version_id,
                    prefetched_skill=skill_row,
                    prefetched_version=version,
                )
        if not readiness.approved:
            raise ValueError("latest sandbox run must pass before publish")
    elif readiness.kind == "dryrun_required" and not readiness.approved:
        raise ValueError("dryrun_not_approved")
    elif not readiness.approved:
        raise ValueError(readiness.reason or "publish_readiness_not_approved")

    if (
        not is_general
        and (skill_row or {}).get("publish_restricted")
        and not consume_approval_token(
            conn,
            skill_id=skill_id,
            token_id=approval_token_id,
            consumed_by=actor_user_id,
        )
    ):
        raise ValueError("publish_restricted_requires_approval_token")

    bundle_assets_meta = loads_json(version.get("authoring_meta_json"), {}) or {}
    if "bundle_assets" in bundle_assets_meta:
        from app.services.authoring_bundle_asset_service import verify_result_bundle
        verify_result_bundle(resolve_legacy_stored_path(_resolve_version_bundle_root(conn, version)).resolve(),
                             bundle_assets_meta["bundle_assets"])

    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))
    refreshed_launch_contract = _refresh_launch_contract_for_publish(skill_row or {}, version)
    execute(
        conn,
        """
        UPDATE skill_versions
        SET is_published = 1, release_note = %s, launch_contract_json = %s
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (
            release_note,
            dumps_json(refreshed_launch_contract) if refreshed_launch_contract is not None else None,
            skill_id,
            version_id,
        ),
    )
    execute(conn, "UPDATE skills SET status = %s, updated_at = %s WHERE skill_id = %s", ("published", utc_now_iso(), skill_id))

    # Phase B: Create immutable snapshot on publish. If a bundle exists, the
    # snapshot copies it and the published version is repointed at that immutable
    # copy so scripts/resources survive local template cleanup.
    try:
        from app.services.skill_snapshot_service import create_version_snapshot
        snapshot_manifest = create_version_snapshot(conn, skill_id, version_id)
        snapshot_bundle_root = str(snapshot_manifest.get("bundle_root_path") or "").strip()
        if snapshot_bundle_root:
            execute(
                conn,
                """
                UPDATE skill_versions
                   SET bundle_root_path = %s, bundle_status = 'ready'
                 WHERE skill_id = %s AND skill_version_id = %s
                """,
                (snapshot_bundle_root, skill_id, version_id),
            )
            version = {**version, "bundle_root_path": snapshot_bundle_root, "bundle_status": "ready"}
        elif version.get("source_type") == "content_release" and runtime_mode == "workflow":
            # No filesystem bundle exists; successful publication/snapshot closes staging.
            execute(conn, "UPDATE skill_versions SET bundle_status='ready' WHERE skill_id=%s AND skill_version_id=%s",
                    (skill_id, version_id))

    except Exception as exc:
        logger.warning("Snapshot creation failed for %s/%s: %s", skill_id[:8], version_id[:8], exc)
        if "bundle_assets" in bundle_assets_meta or _referenced_skill_scripts(version.get("logic_notes")):
            raise ValueError(f"cannot publish: bundle snapshot failed: {exc}") from exc

    # Deep agent preflight: run on publish for deep_agent versions
    preflight_error = None
    if runtime_mode == "deep_agent":
        pf_status, pf_error = _run_deep_agent_preflight(conn, version_id, version)
        if pf_status == "failed":
            preflight_error = pf_error

    # Check KB bindings and return warnings
    warnings: list[str] = []
    reference_skills = _publish_reference_skill_ids(conn, skill_row, version)
    missing = [sid for sid in reference_skills if not int((fetch_one(conn,
        "SELECT COUNT(1) AS cnt FROM skill_kb_bindings WHERE skill_id = %s AND enabled IS TRUE "
        "AND (binding_role IS NULL OR binding_role = 'reference')", (sid,)) or {}).get('cnt', 0))]
    if missing and _should_warn_missing_kb_bindings(skill_row, version, conn=conn):
        if reference_skills != [skill_id]:
            warnings.append("被调用审核者尚未绑定知识库参考文档，推理时将缺少指南证据支持：" + "、".join(missing))
        else:
            warnings.append("该 Skill 尚未绑定任何知识库文档，推理时将缺少指南证据支持")
    if preflight_error:
        authoring_meta = loads_json(version.get("authoring_meta_json"), {})
        if (
            isinstance(authoring_meta, dict)
            and authoring_meta.get("schema_version") == "general_authoring_apply_v1"
        ):
            raise ValueError(f"deep_agent preflight failed: {preflight_error}")
        warnings.append(f"deep_agent preflight 失败: {preflight_error}")
    from app.services.authoring_table_batch_service import materialize_table_batch_after_publish
    materialize_table_batch_after_publish(conn, skill_id=skill_id, version_id=version_id)
    hook_warning = _run_external_interface_profile_publish_hook(conn, skill_id, version_id)
    if hook_warning:
        warnings.append(hook_warning)
    return warnings


def _run_external_interface_profile_publish_hook(conn, skill_id: str, version_id: str) -> str | None:
    """Best-effort profile materialization after a skill version is marked published.

    The API dependency owns the outer commit, so this hook cannot reliably open a
    separate post-commit transaction from inside publish_version(). A SAVEPOINT
    keeps hook failures from poisoning the publish transaction.
    """
    savepoint = "external_interface_profile_publish_hook"
    try:
        execute(conn, f"SAVEPOINT {savepoint}")
        from app.services.external_interface_profile_materialization_service import (
            materialize_matching_external_interface_profile_for_version,
        )

        materialize_matching_external_interface_profile_for_version(
            conn,
            skill_id=skill_id,
            skill_version_id=version_id,
            dry_run=False,
        )
        execute(conn, f"RELEASE SAVEPOINT {savepoint}")
    except Exception as exc:
        try:
            execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint}")
            execute(conn, f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            logger.warning("Failed to rollback external interface publish hook savepoint", exc_info=True)
        logger.warning(
            "External interface profile publish hook failed for %s/%s: %s",
            str(skill_id)[:8],
            str(version_id)[:8],
            exc,
        )
        return "external interface profile publish hook failed (see server log)"
    return None


def assert_workflow_v2_publish_route(
    conn,
    *,
    skill_id: str,
    version_id: str,
    caller: str,
) -> None:
    """Re-run the V2 test-proof gate on a route that bypasses ``publish_version``.

    Rollback and alert promotion can set ``is_published = 1`` directly, so a V2
    Version must satisfy the same proof there.  A no-op for every other format,
    so no V1 lifecycle behaviour changes.
    """

    row = fetch_one(
        conn,
        """SELECT sv.runtime_mode, sv.compiled_dsl_json,
                  s.skill_id, s.owner_user_id, s.updated_by, s.visibility_scope,
                  s.execution_profile, s.applicable_review_type
             FROM skill_versions sv
             JOIN skills s ON s.skill_id = sv.skill_id
            WHERE sv.skill_id = %s AND sv.skill_version_id = %s""",
        (skill_id, version_id),
    )
    if not row or str(row.get("runtime_mode") or "") != "workflow":
        return
    definition = loads_json(row.get("compiled_dsl_json"), {}) or {}
    from app.services.general_workflow_v2_service import (
        assert_workflow_v2_publish_proof,
        compile_workflow_v2_for_version,
        is_workflow_v2_definition,
    )

    if not is_workflow_v2_definition(definition):
        return
    logger.info("workflow_v2 publish gate re-run on bypass route %s", caller)
    owner_user_id = str(row.get("owner_user_id") or row.get("updated_by") or "")
    # Equivalent to the main publish path, not a cheaper lookalike: the flag is
    # re-checked, the dependencies are re-resolved against live rows, and the
    # proof is matched against the *freshly* recomputed hashes.  Comparing the
    # stale hashes stored on the Version would let a rollback re-activate a V2
    # whose knowledge, models or connections have since drifted.
    wf_result, wf_messages, frozen = compile_workflow_v2_for_version(
        conn,
        parent_skill=dict(row),
        workflow_definition=definition,
        user_id=owner_user_id,
        is_admin=True,
        freeze_dependencies=True,
    )
    if wf_result == "error":
        raise ValueError(
            f"cannot publish: workflow_v2_revalidation_failed:{caller}:"
            + "; ".join(str(item.get("message") or "") for item in (wf_messages or [])[:3])
        )
    execute(
        conn,
        "UPDATE skill_versions SET compiled_dsl_json = %s WHERE skill_version_id = %s",
        (dumps_json(frozen), version_id),
    )
    assert_workflow_v2_publish_proof(
        conn,
        skill_id=skill_id,
        version_id=version_id,
        workflow_definition=frozen,
        owner_user_id=owner_user_id,
    )


def rollback_skill(conn, skill_id: str, target_version: str) -> None:
    from app.services.skill_normalizer.publish_gate import validate_skill_publish

    skill_row = fetch_one(
        conn,
        """SELECT skill_id, status, archived_at, applicable_review_type, capability_type
             FROM skills WHERE skill_id = %s FOR UPDATE""",
        (skill_id,),
    )
    _assert_can_transition_to_published(skill_row)
    row = fetch_one(
        conn,
        """SELECT skill_version_id FROM skill_versions
             WHERE skill_id = %s AND version_label = %s FOR UPDATE""",
        (skill_id, target_version),
    )
    if not row:
        raise ValueError("target version not found")
    validate_skill_publish(
        conn,
        skill_id,
        str(row["skill_version_id"]),
        caller="rollback_skill",
        user_id="system",
        is_admin=True,
        prefetched_skill=skill_row,
    )
    assert_workflow_v2_publish_route(
        conn,
        skill_id=skill_id,
        version_id=str(row["skill_version_id"]),
        caller="rollback_skill",
    )

    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))
    execute(conn, "UPDATE skill_versions SET is_published = 1 WHERE skill_version_id = %s", (row["skill_version_id"],))
    execute(conn, "UPDATE skills SET status = %s, updated_at = %s WHERE skill_id = %s", ("published", utc_now_iso(), skill_id))


# ─── Export ────────────────────────────────────────────────────────


def export_skill_as_md(conn, skill_id: str, version_id: Optional[str] = None) -> str:
    """Export skill as SKILL.md format.

    Default: latest published version. With version_id: allows draft (for debugging).
    Returns full SKILL.md content (with frontmatter).
    Raises ValueError when skill not found or no published version.
    """
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise ValueError(f"skill not found: {skill_id}")

    if version_id:
        version = fetch_one(
            conn,
            "SELECT * FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s",
            (version_id, skill_id),
        )
    else:
        version = fetch_one(
            conn,
            """SELECT * FROM skill_versions WHERE skill_id = %s AND is_published = 1
               ORDER BY created_at DESC LIMIT 1""",
            (skill_id,),
        )

    if not version:
        raise ValueError("no published version found for export")

    # Priority 1: skill_md_file_id original content (storage-backed round-trip)
    if version.get("skill_md_file_id"):
        content = _read_skill_md_file_safe(conn, str(version["skill_md_file_id"]))
        if content:
            return content

    # Priority 2: skill_md_path original content (legacy path-based round-trip)
    if version.get("skill_md_path"):
        content = _read_skill_md_safe(version["skill_md_path"])
        if content:
            return content

    # Priority 3: reconstruct from DB metadata (fallback for legacy skills)
    import yaml as _yaml
    fm: dict[str, Any] = {
        "name": skill["skill_name"],
        "description": version.get("clinical_intent") or "",
    }
    if skill.get("execution_profile") == "medical_strict":
        fm["pharma-profile"] = "medical_strict"
        fm["pharma-review-type"] = skill.get("applicable_review_type") or ""
        fm["pharma-category"] = skill.get("skill_category") or ""
    else:
        # Preserve declared_patterns in exported frontmatter for round-trip
        _output_raw = version.get("output_schema_json")
        if isinstance(_output_raw, str):
            import json as _json
            try:
                _output_raw = _json.loads(_output_raw)
            except (ValueError, TypeError):
                _output_raw = {}
        if isinstance(_output_raw, dict):
            _sm = _output_raw.get("skill_meta", {})
            if isinstance(_sm, dict):
                _dp = _sm.get("declared_patterns", [])
                if _dp:
                    fm.setdefault("metadata", {})["patterns"] = _dp

    body = version.get("logic_notes") or ""
    return f"---\n{_yaml.dump(fm, allow_unicode=True, default_flow_style=False)}---\n\n{body}"


def _read_skill_md_safe(md_path_str: str) -> Optional[str]:
    """Read skill markdown file with path traversal protection."""
    settings = get_settings()
    storage_root = settings.storage_root.resolve()
    try:
        md_path = Path(md_path_str)
        if not md_path.is_absolute():
            md_path = storage_root / md_path
        resolved = md_path.resolve()
        if not resolved.is_relative_to(storage_root):
            return None
        if resolved.is_file():
            text = resolved.read_text(encoding="utf-8")
            return text if text.strip() else None
    except Exception:
        pass
    return None


def _read_skill_md_file_safe(conn: Any, file_id: str) -> Optional[str]:
    """Read skill markdown via files table + resolver, falling back safely on failure."""
    from app.core.storage import require_local_path

    try:
        row = fetch_one(
            conn,
            """
            SELECT file_id, storage_backend, storage_key, stored_path
            FROM files
            WHERE file_id = %s
              AND lifecycle_status = 'active'
            """,
            (file_id,),
        )
        if not row:
            return None
        path = require_local_path(row)
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
        return text if text.strip() else None
    except Exception:
        return None


# ─── Listing-level publish/unpublish ────────────────────────────────


def publish_listing(conn, listing_id: str, *, version_id: Optional[str] = None) -> dict:
    """Atomically promote skill + version + listing → published.

    Validates:
    1. version.origin_listing_id = listing_id (provenance)
    2. version.compatibility_status != 'incompatible'
    3. version.runtime_status = 'ready' (if deep_agent)
    4. version.bundle_status = 'ready' (if bundle version)
    """
    listing = fetch_one(
        conn,
        "SELECT * FROM skill_market_listings WHERE listing_id = %s",
        (listing_id,),
    )
    if not listing:
        raise ValueError(f"listing not found: {listing_id}")

    # Determine which version to publish
    if not version_id:
        version_id = listing.get("latest_imported_version_id") or listing.get("version_id")
    if not version_id:
        raise ValueError("no version specified and no latest_imported_version_id on listing")

    skill_id = str(listing["skill_id"])
    skill_row = fetch_one(
        conn,
        """SELECT skill_id, status, archived_at, applicable_review_type, capability_type
             FROM skills WHERE skill_id = %s FOR UPDATE""",
        (skill_id,),
    )
    _assert_can_transition_to_published(skill_row)

    version = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_version_id = %s FOR UPDATE",
        (version_id,),
    )
    if not version:
        raise ValueError(f"version not found: {version_id}")

    from app.services.general_workflow_v2_service import assert_no_workflow_v2_definition

    # An imported listing has no saved-version test proof of its own, so it is
    # never a route to publish a V2 Workflow.
    assert_no_workflow_v2_definition(version.get("compiled_dsl_json"), caller="publish_listing")

    if version["skill_id"] != skill_id:
        raise ValueError("version does not belong to this listing's skill")

    # Validation 1: imported listings require provenance. Local listings may point
    # at an existing local version that predates origin_listing_id.
    if listing.get("source_type") in {"github", "external"} and version.get("origin_listing_id") != listing_id:
        raise ValueError("version was not created by this listing (origin_listing_id mismatch)")

    # Validation 2: compatibility
    if version.get("compatibility_status") == "incompatible":
        raise ValueError("cannot publish incompatible version")

    # Validation 3: deep_agent readiness
    if (version.get("runtime_mode") or "default") == "deep_agent":
        if version.get("runtime_status") != "ready":
            raise ValueError(
                f"deep_agent version must have runtime_status='ready', "
                f"got '{version.get('runtime_status')}'"
            )

    # Validation 4: bundle readiness
    if version.get("bundle_status") is not None:
        if version.get("bundle_status") != "ready":
            raise ValueError(
                f"bundle version must have bundle_status='ready', "
                f"got '{version.get('bundle_status')}'"
            )

    if (
        str((skill_row or {}).get("applicable_review_type") or "").strip() == "chart_qc_case_review"
        or str((skill_row or {}).get("capability_type") or "").strip() == "chart_qc"
    ):
        raise ValueError("chart_qc_listing_publish_forbidden")

    # Listing publish is a second route to published/active state, so it runs the
    # same Child completion gate as the publish API.
    from app.services.skill_normalizer.publish_gate import assert_child_completion_contract

    assert_child_completion_contract(conn, version, caller="publish_listing")

    now = utc_now_iso()

    # Step 1: Unpublish old versions of this skill
    execute(
        conn,
        "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s AND is_published = 1",
        (skill_id,),
    )

    # Step 2: Publish version + skill
    execute(
        conn,
        "UPDATE skill_versions SET is_published = 1 WHERE skill_version_id = %s",
        (version_id,),
    )
    execute(
        conn,
        "UPDATE skills SET status = 'published', updated_at = %s WHERE skill_id = %s",
        (now, skill_id),
    )

    # Step 3-6: Update listing
    execute(
        conn,
        """UPDATE skill_market_listings
           SET version_id = %s,
               status = 'published',
               published_at = COALESCE(published_at, %s),
               compatibility_status = %s,
               compatibility_report_json = %s,
               source_ref = %s,
               updated_at = %s
           WHERE listing_id = %s""",
        (
            version_id,
            now,
            version.get("compatibility_status"),
            version.get("compatibility_report_json"),
            version.get("source_ref"),
            now,
            listing_id,
        ),
    )

    return {
        "listing_id": listing_id,
        "version_id": version_id,
        "status": "published",
    }


def unpublish_listing(conn, listing_id: str) -> dict:
    """Set listing status to draft. Skill/version status unchanged."""
    listing = fetch_one(
        conn,
        "SELECT * FROM skill_market_listings WHERE listing_id = %s",
        (listing_id,),
    )
    if not listing:
        raise ValueError(f"listing not found: {listing_id}")

    execute(
        conn,
        "UPDATE skill_market_listings SET status = 'draft', updated_at = %s WHERE listing_id = %s",
        (utc_now_iso(), listing_id),
    )
    return {"listing_id": listing_id, "status": "draft"}
