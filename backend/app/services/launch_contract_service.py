"""LaunchContract inference for skill metadata.

Derives the frontend launch contract from skill/version fields.
See tasks/skill-types-implementation-plan.md (v7) D0/D9.

V3 adds a host-interpreted ``completion`` sub-contract. Only evidence the host
can observe and verify may mark a Default Agent child run ``success``; see
tasks/default-agent-child-skill-host-verified-completion-contract-plan-2026-07-31.md.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Optional

from app.services.clinical_method_bundle_service import (
    CLINICAL_EVENT_RUNTIME_ADAPTER,
    CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER,
    CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
)
from app.services.skill_config_service import infer_skill_scope

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Valid combinations (discriminated union):
#   job   -> review_detail | artifact_preview | table_batch_report
#   chat  -> chat_session
#   workspace -> workspace_editor
# ---------------------------------------------------------------------------

_VALID_SURFACES = {
    "job": {"review_detail", "artifact_preview", "table_batch_report"},
    "chat": {"chat_session"},
    "workspace": {"workspace_editor"},
}
_VALID_RUNNER_SCOPES = {"case", "general"}
_TABLE_BATCH_FILE_TYPES = ["xlsx", "xls", "csv"]
_CASE_PDF_FILE_TYPES = ["pdf"]
_DEFAULT_MAX_FILES_PER_RUN = 1
_DEFAULT_MAX_FILE_SIZE_MB = 50

_DEFAULT_CONTRACT: dict[str, Any] = {
    "contract_schema_version": "v2",
    "mode": "job",
    "entry_label": "开始分析",
    "result_surface": "review_detail",
    "supports_inline_edit": False,
    "export_formats": [],
    "history_mode": "runs",
    "runner_scope": "case",
    "accepts_file_types": _CASE_PDF_FILE_TYPES,
    "requires_upload": True,
    "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
    "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
    "needs_kb_docs": False,
    "needs_rule_assets": False,
    "generates_rule_assets": False,
    "uses_legacy_rule_reasoner": True,
    "needs_case_pdf": True,
}


# ---------------------------------------------------------------------------
# V3 completion sub-contract
# ---------------------------------------------------------------------------

CONTRACT_SCHEMA_VERSION_V2 = "v2"
CONTRACT_SCHEMA_VERSION_V3 = "v3"
# Anything outside this set — including a schema version newer than this host
# understands — fails closed instead of being normalised down to v2.
KNOWN_CONTRACT_SCHEMA_VERSIONS = frozenset({"", "v1", "v2", "v3"})

COMPLETION_SCHEMA_VERSION_V1 = "completion_v1"
COMPLETION_KIND_TEXT = "text"
COMPLETION_KIND_ARTIFACT = "artifact"
COMPLETION_KINDS = frozenset({COMPLETION_KIND_TEXT, COMPLETION_KIND_ARTIFACT})
COMPLETION_MIN_COUNT_MIN = 1
COMPLETION_MIN_COUNT_MAX = 20

# V1 supports exactly two surfaces. Anything else (workspace_editor,
# table_batch_report, review_detail) has no host completion verifier yet and
# must not be guessed from the surface.
COMPLETION_SURFACE_KIND = {
    "chat_session": COMPLETION_KIND_TEXT,
    "artifact_preview": COMPLETION_KIND_ARTIFACT,
}

_COMPLETION_TEXT_KEYS = frozenset({"schema_version", "kind"})
_COMPLETION_ARTIFACT_KEYS = frozenset(
    {"schema_version", "kind", "min_count", "formats", "validator_ids"}
)

COMPLETION_STATUS_VALID_V3 = "valid_v3"
COMPLETION_STATUS_LEGACY_V2 = "legacy_v2"
COMPLETION_STATUS_MISSING = "missing"
COMPLETION_STATUS_INVALID = "invalid"
COMPLETION_STATUS_VALIDATOR_UNAVAILABLE = "validator_unavailable"

COMPLETION_ERROR_MISSING = "completion_contract_missing"
COMPLETION_ERROR_LEGACY = "completion_contract_legacy"
COMPLETION_ERROR_INVALID = "completion_contract_invalid"
COMPLETION_ERROR_VALIDATOR_UNAVAILABLE = "completion_validator_unavailable"

_COMPLETION_STATUS_ERROR = {
    COMPLETION_STATUS_MISSING: COMPLETION_ERROR_MISSING,
    COMPLETION_STATUS_LEGACY_V2: COMPLETION_ERROR_LEGACY,
    COMPLETION_STATUS_INVALID: COMPLETION_ERROR_INVALID,
    COMPLETION_STATUS_VALIDATOR_UNAVAILABLE: COMPLETION_ERROR_VALIDATOR_UNAVAILABLE,
}

COMPLETION_SOURCE_NONE = "none"
COMPLETION_SOURCE_EXPLICIT_V2 = "explicit_v2"
COMPLETION_SOURCE_EXPLICIT_V3 = "explicit_v3"
COMPLETION_SOURCE_EXPLICIT_INVALID = "explicit_invalid"


class CompletionContractError(ValueError):
    """Explicit contract rejection carrying the stable host error code."""

    def __init__(self, error_code: str, message: str = "") -> None:
        super().__init__(message or error_code)
        self.error_code = error_code
        self.detail = message or error_code


@dataclass(frozen=True)
class CompletionContractResolution:
    """Authoritative completion verdict for one stored launch contract.

    ``status`` is the only thing delegation, publish and runtime may branch on.
    A contract that merely parses is never enough: ``valid_v3`` additionally
    means every declared verifier has a deterministic host owner and covers the
    mandatory set derived from the version's own metadata.
    """

    status: str
    source: str
    contract: dict[str, Any] | None = None
    completion: dict[str, Any] | None = None
    error_code: str | None = None
    detail: str = ""

    @property
    def is_valid_v3(self) -> bool:
        return self.status == COMPLETION_STATUS_VALID_V3

    @property
    def kind(self) -> str | None:
        return (self.completion or {}).get("kind")

    @property
    def formats(self) -> list[str]:
        return list((self.completion or {}).get("formats") or [])

    @property
    def min_count(self) -> int:
        return int((self.completion or {}).get("min_count") or 0)

    @property
    def validator_ids(self) -> list[str]:
        return list((self.completion or {}).get("validator_ids") or [])

    def to_public_dict(self) -> dict[str, Any]:
        """Read-only projection. Metadata only — never file contents."""
        return {
            "status": self.status,
            "source": self.source,
            "kind": self.kind,
            "formats": self.formats,
            "min_count": self.min_count or None,
            "validator_ids": self.validator_ids,
            "error_code": self.error_code,
        }


def _resolution(
    status: str,
    *,
    source: str,
    contract: dict[str, Any] | None = None,
    completion: dict[str, Any] | None = None,
    detail: str = "",
    error_code: str | None = None,
) -> CompletionContractResolution:
    if status == COMPLETION_STATUS_VALID_V3:
        resolved_error = None
    else:
        resolved_error = error_code or _COMPLETION_STATUS_ERROR.get(status, COMPLETION_ERROR_INVALID)
    return CompletionContractResolution(
        status=status,
        source=source,
        contract=contract,
        completion=completion,
        error_code=resolved_error,
        detail=detail,
    )


def _normalise_format_list(raw: Any) -> list[str] | None:
    """Lower-cased, dot-stripped, de-duplicated format list. None when malformed."""
    if not isinstance(raw, list):
        return None
    values: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            return None
        value = item.strip().lower().lstrip(".")
        if not value:
            return None
        if value in seen:
            continue
        seen.add(value)
        values.append(value)
    return values


def _normalise_completion(
    raw: Any,
    *,
    result_surface: str,
    raw_runner_scope: str,
    export_formats: list[str],
) -> dict[str, Any]:
    from app.services.artifact_file_validation import (
        completion_format_has_host_verifier,
        completion_validator_has_host_owner,
    )

    if not isinstance(raw, dict) or not raw:
        raise CompletionContractError(COMPLETION_ERROR_INVALID, "completion must be a non-empty object")
    schema_version = str(raw.get("schema_version") or "").strip()
    if schema_version != COMPLETION_SCHEMA_VERSION_V1:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID,
            f"unsupported completion schema_version: {schema_version or '<missing>'}",
        )
    kind = str(raw.get("kind") or "").strip()
    if kind not in COMPLETION_KINDS:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, f"unsupported completion kind: {kind or '<missing>'}"
        )
    expected_kind = COMPLETION_SURFACE_KIND.get(result_surface)
    if expected_kind is None:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID,
            f"completion is not supported on result_surface={result_surface}",
        )
    if expected_kind != kind:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID,
            f"result_surface={result_surface} requires completion.kind={expected_kind}",
        )

    if kind == COMPLETION_KIND_TEXT:
        unknown = sorted(set(raw) - _COMPLETION_TEXT_KEYS)
        if unknown:
            raise CompletionContractError(
                COMPLETION_ERROR_INVALID, f"unknown completion fields for kind=text: {unknown}"
            )
        return {"schema_version": COMPLETION_SCHEMA_VERSION_V1, "kind": COMPLETION_KIND_TEXT}

    unknown = sorted(set(raw) - _COMPLETION_ARTIFACT_KEYS)
    if unknown:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, f"unknown completion fields for kind=artifact: {unknown}"
        )
    # A Default Agent artifact child must opt into the general runner explicitly;
    # otherwise _should_honor_explicit_contract() could silently downgrade the
    # explicit job contract to chat and the completion gate would never run.
    if raw_runner_scope != "general":
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID,
            "completion.kind=artifact requires an explicit runner_scope=general",
        )
    min_count = raw.get("min_count")
    if isinstance(min_count, bool) or not isinstance(min_count, int):
        raise CompletionContractError(COMPLETION_ERROR_INVALID, "completion.min_count must be an integer")
    if not COMPLETION_MIN_COUNT_MIN <= min_count <= COMPLETION_MIN_COUNT_MAX:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID,
            f"completion.min_count must be within {COMPLETION_MIN_COUNT_MIN}..{COMPLETION_MIN_COUNT_MAX}",
        )
    formats = _normalise_format_list(raw.get("formats"))
    if not formats:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, "completion.formats must be a non-empty list of strings"
        )
    if not export_formats:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID,
            "a v3 artifact contract must declare non-empty export_formats",
        )
    outside = [value for value in formats if value not in set(export_formats)]
    if outside:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID,
            f"completion.formats must be a subset of export_formats: {outside}",
        )
    validator_ids = _normalise_format_list(raw.get("validator_ids"))
    if not validator_ids:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, "completion.validator_ids must be a non-empty list of strings"
        )
    unowned_formats = [value for value in formats if not completion_format_has_host_verifier(value)]
    if unowned_formats:
        raise CompletionContractError(
            COMPLETION_ERROR_VALIDATOR_UNAVAILABLE,
            f"no deterministic host verifier for formats: {unowned_formats}",
        )
    unowned_validators = [
        value for value in validator_ids if not completion_validator_has_host_owner(value)
    ]
    if unowned_validators:
        raise CompletionContractError(
            COMPLETION_ERROR_VALIDATOR_UNAVAILABLE,
            f"no deterministic host owner for validator_ids: {unowned_validators}",
        )
    return {
        "schema_version": COMPLETION_SCHEMA_VERSION_V1,
        "kind": COMPLETION_KIND_ARTIFACT,
        "min_count": min_count,
        "formats": formats,
        "validator_ids": validator_ids,
    }


def normalize_launch_contract_payload(contract: Any) -> dict[str, Any]:
    """Canonical write-path normaliser. Raises :class:`CompletionContractError`.

    A v3 contract keeps its ``completion`` block verbatim in canonical form;
    nothing here may silently drop it or downgrade the schema version. A
    ``completion`` block without ``contract_schema_version=v3`` is a malformed
    contract, not a v2 contract with extra keys.
    """
    if not isinstance(contract, dict):
        raise CompletionContractError(COMPLETION_ERROR_INVALID, "launch_contract must be an object")
    declared = str(contract.get("contract_schema_version") or "").strip().lower()
    if declared not in KNOWN_CONTRACT_SCHEMA_VERSIONS:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, f"unknown contract_schema_version: {declared}"
        )
    mode = str(contract.get("mode", "")).strip()
    if mode not in _VALID_SURFACES:
        raise CompletionContractError(COMPLETION_ERROR_INVALID, f"invalid mode: {mode or '<missing>'}")
    surface = str(contract.get("result_surface", "")).strip()
    if surface not in _VALID_SURFACES[mode]:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, f"invalid result_surface for mode={mode}: {surface or '<missing>'}"
        )
    normalised = _normalise(contract, mode, surface)
    if not normalised:
        raise CompletionContractError(COMPLETION_ERROR_INVALID, "launch_contract is invalid")

    has_completion = "completion" in contract
    if declared != CONTRACT_SCHEMA_VERSION_V3:
        if has_completion:
            raise CompletionContractError(
                COMPLETION_ERROR_INVALID,
                "completion requires contract_schema_version=v3",
            )
        return normalised
    if not has_completion:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, "contract_schema_version=v3 requires a completion block"
        )
    # A text contract legitimately declares no export formats; only the artifact
    # branch below requires a non-empty list. An absent key is an empty list, a
    # malformed value is still a hard rejection.
    raw_export_formats = contract.get("export_formats")
    export_formats = [] if raw_export_formats is None else _normalise_format_list(raw_export_formats)
    if export_formats is None:
        raise CompletionContractError(
            COMPLETION_ERROR_INVALID, "export_formats must be a list of strings"
        )
    completion = _normalise_completion(
        contract.get("completion"),
        result_surface=surface,
        raw_runner_scope=str(contract.get("runner_scope") or "").strip().lower(),
        export_formats=export_formats,
    )
    normalised["contract_schema_version"] = CONTRACT_SCHEMA_VERSION_V3
    normalised["export_formats"] = export_formats
    normalised["completion"] = completion
    return normalised


def validate_launch_contract(contract: dict[str, Any]) -> dict[str, Any] | None:
    """Validate a launch contract dict.  Returns normalised contract or None if invalid."""
    try:
        return normalize_launch_contract_payload(contract) or None
    except CompletionContractError:
        return None


def _loads_json_value(raw: Any, default: Any = None) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    from app.core.database import loads_json

    return loads_json(raw, default)


def _structured_completion_family_keys(version_meta: dict[str, Any]) -> list[str]:
    """Stable registry keys for the family validators a version must satisfy.

    Only structured (non-generic) output object types and explicitly enabled
    evidence-family contracts produce keys. Generic deliverables carry no family
    obligation; nothing here is inferred from a Skill name or keyword.
    """
    from app.services.artifact_file_validation import GENERIC_OUTPUT_OBJECT_TYPES

    keys: list[str] = []
    seen: set[str] = set()

    raw_types = version_meta.get("output_object_types")
    if not isinstance(raw_types, list):
        raw_types = _loads_json_value(version_meta.get("output_object_types_json"), None)
    for item in raw_types if isinstance(raw_types, list) else []:
        value = str(item or "").strip()
        if not value or value in GENERIC_OUTPUT_OBJECT_TYPES:
            continue
        key = f"output_object_type:{value}"
        if key not in seen:
            seen.add(key)
            keys.append(key)

    evidence = version_meta.get("evidence_convergence")
    if not isinstance(evidence, dict):
        evidence = _loads_json_value(version_meta.get("evidence_convergence_json"), None)
    # Publish-time obligation is independent of the runtime kill switch: a
    # version that declares the evidence family still needs its host receipt.
    if isinstance(evidence, dict) and evidence.get("enabled") is True and "evidence_contract" not in seen:
        seen.add("evidence_contract")
        keys.append("evidence_contract")
    return keys


def resolve_required_completion_validators(
    version_meta: Optional[dict[str, Any]],
    *,
    completion: Optional[dict[str, Any]] = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return ``(mandatory_validator_ids, unresolved_family_keys)``.

    Two obligations, deliberately independent:

    * ``json_nonempty_v1`` is a *file-format* obligation, so it applies only when
      the deliverable is JSON.
    * A structured ``output_object_type`` or an enabled evidence family is a
      *result* obligation. It comes from the version's own metadata and has
      nothing to do with the file extension, so it must be resolved for every
      artifact contract. Gating it behind the JSON branch let a version declare
      ``formats=["pptx"]`` and satisfy a structured/evidence result with
      ``artifact_file_v1`` alone — exactly the "it produced a file, therefore the
      domain task is done" claim the completion gate must never make.

    An unmapped family key stays unresolved, which fails closed at publish and at
    delegation rather than silently downgrading to "no requirement".
    """
    from app.services.artifact_file_validation import (
        COMPLETION_VALIDATOR_ARTIFACT_FILE,
        COMPLETION_VALIDATOR_JSON_NONEMPTY,
        resolve_family_completion_validators,
    )

    meta = version_meta if isinstance(version_meta, dict) else {}
    if completion is None:
        completion = meta.get("completion") if isinstance(meta.get("completion"), dict) else None
    if not isinstance(completion, dict) or completion.get("kind") != COMPLETION_KIND_ARTIFACT:
        return ((), ())

    mandatory: list[str] = [COMPLETION_VALIDATOR_ARTIFACT_FILE]
    unresolved: list[str] = []
    if "json" in {str(value).strip().lower() for value in completion.get("formats") or ()}:
        mandatory.append(COMPLETION_VALIDATOR_JSON_NONEMPTY)
    family_ids, family_unresolved = resolve_family_completion_validators(
        _structured_completion_family_keys(meta)
    )
    mandatory.extend(family_ids)
    unresolved.extend(family_unresolved)
    return tuple(dict.fromkeys(mandatory)), tuple(dict.fromkeys(unresolved))


def resolve_completion_contract(
    raw_launch_contract: Any,
    version_meta: Optional[dict[str, Any]] = None,
) -> CompletionContractResolution:
    """Authoritative completion verdict for a stored raw launch contract.

    This is the single owner of "may the Default Agent delegate this version".
    It reads the raw persisted contract — never the inferred one — so a version
    whose explicit contract is invalid can never re-enter delegation through
    ``infer_launch_contract()``'s legacy UI fallback. Every non-``valid_v3``
    outcome carries a stable, non-retryable config error code.
    """
    meta = version_meta if isinstance(version_meta, dict) else {}
    raw = _loads_json_value(raw_launch_contract, None)
    if not isinstance(raw, dict) or not raw:
        return _resolution(COMPLETION_STATUS_MISSING, source=COMPLETION_SOURCE_NONE)

    declared = str(raw.get("contract_schema_version") or "").strip().lower()
    has_completion = "completion" in raw
    if declared not in KNOWN_CONTRACT_SCHEMA_VERSIONS:
        return _resolution(
            COMPLETION_STATUS_INVALID,
            source=COMPLETION_SOURCE_EXPLICIT_INVALID,
            detail=f"unknown contract_schema_version: {declared}",
        )
    if declared != CONTRACT_SCHEMA_VERSION_V3:
        if has_completion:
            return _resolution(
                COMPLETION_STATUS_INVALID,
                source=COMPLETION_SOURCE_EXPLICIT_INVALID,
                detail="completion requires contract_schema_version=v3",
            )
        # A v2 contract carries launch semantics only. It must never be reported
        # as an implicit text completion.
        return _resolution(
            COMPLETION_STATUS_LEGACY_V2,
            source=COMPLETION_SOURCE_EXPLICIT_V2,
            contract=raw,
            detail="version predates the v3 completion contract",
        )

    try:
        normalised = normalize_launch_contract_payload(raw)
    except CompletionContractError as exc:
        status = (
            COMPLETION_STATUS_VALIDATOR_UNAVAILABLE
            if exc.error_code == COMPLETION_ERROR_VALIDATOR_UNAVAILABLE
            else COMPLETION_STATUS_INVALID
        )
        return _resolution(
            status,
            source=COMPLETION_SOURCE_EXPLICIT_INVALID,
            detail=exc.detail,
            error_code=exc.error_code,
        )

    completion = normalised.get("completion")
    if not isinstance(completion, dict):
        return _resolution(
            COMPLETION_STATUS_INVALID,
            source=COMPLETION_SOURCE_EXPLICIT_INVALID,
            detail="normalised v3 contract lost its completion block",
        )
    # The explicit contract must survive the launch-inference honor rule too;
    # a contract that would be downgraded to chat cannot govern an artifact child.
    if not _should_honor_explicit_contract(raw, normalised, str(normalised.get("runner_scope") or "")):
        return _resolution(
            COMPLETION_STATUS_INVALID,
            source=COMPLETION_SOURCE_EXPLICIT_INVALID,
            contract=normalised,
            completion=completion,
            detail="explicit v3 contract would not be honored by launch inference",
        )

    mandatory, unresolved = resolve_required_completion_validators(meta, completion=completion)
    if unresolved:
        return _resolution(
            COMPLETION_STATUS_VALIDATOR_UNAVAILABLE,
            source=COMPLETION_SOURCE_EXPLICIT_V3,
            contract=normalised,
            completion=completion,
            detail=f"no registered host validator for: {list(unresolved)}",
        )
    declared_ids = set(completion.get("validator_ids") or ())
    uncovered = [value for value in mandatory if value not in declared_ids]
    if uncovered:
        return _resolution(
            COMPLETION_STATUS_VALIDATOR_UNAVAILABLE,
            source=COMPLETION_SOURCE_EXPLICIT_V3,
            contract=normalised,
            completion=completion,
            detail=f"completion.validator_ids must cover mandatory validators: {uncovered}",
        )
    return _resolution(
        COMPLETION_STATUS_VALID_V3,
        source=COMPLETION_SOURCE_EXPLICIT_V3,
        contract=normalised,
        completion=completion,
    )


# ---------------------------------------------------------------------------
# Runtime completion verdict (shared by tool_runtime_v1 and code_block_v1)
# ---------------------------------------------------------------------------

FAILURE_CLASS_CONFIG = "config"
FAILURE_CLASS_EXECUTION = "execution"

COMPLETION_ERROR_ARTIFACT_MISSING = "required_artifact_missing"
COMPLETION_ERROR_ARTIFACT_INVALID = "required_artifact_invalid"
COMPLETION_ERROR_ARTIFACT_FORMAT_MISMATCH = "required_artifact_format_mismatch"
COMPLETION_ERROR_ARTIFACT_PERSIST_FAILED = "required_artifact_persist_failed"
# The v1 table fixes "output.strip() non-empty" as the host evidence for a text
# contract; enforcing it needs its own execution-class code.
COMPLETION_ERROR_OUTPUT_TEXT_MISSING = "required_output_text_missing"

_CONFIG_ERROR_CODES = frozenset(
    {
        COMPLETION_ERROR_MISSING,
        COMPLETION_ERROR_LEGACY,
        COMPLETION_ERROR_INVALID,
        COMPLETION_ERROR_VALIDATOR_UNAVAILABLE,
    }
)

_COMPLETION_FAILURE_TEXT = {
    COMPLETION_ERROR_ARTIFACT_MISSING: "未产出任何符合完成契约的交付文件",
    COMPLETION_ERROR_ARTIFACT_INVALID: "交付文件未通过宿主校验",
    COMPLETION_ERROR_ARTIFACT_FORMAT_MISMATCH: "已持久化文件中满足声明格式的数量不足",
    COMPLETION_ERROR_ARTIFACT_PERSIST_FAILED: "合法交付文件未能持久化",
    COMPLETION_ERROR_OUTPUT_TEXT_MISSING: "文本完成契约要求非空输出",
    COMPLETION_ERROR_MISSING: "版本没有宿主可验证的完成契约",
    COMPLETION_ERROR_LEGACY: "版本仍使用旧版启动契约",
    COMPLETION_ERROR_INVALID: "完成契约不合法",
    COMPLETION_ERROR_VALIDATOR_UNAVAILABLE: "完成契约声明的校验器没有宿主实现",
}


@dataclass(frozen=True)
class CompletionVerdict:
    """Host verdict for one finished run. Metadata only — never file contents."""

    ok: bool
    enforced: bool
    contract_status: str
    kind: str | None = None
    error_code: str | None = None
    failure_class: str | None = None
    retryable: bool = False
    qualifying_count: int = 0
    min_count: int = 0
    detail: str = ""
    trace: dict[str, Any] = None  # type: ignore[assignment]

    def to_trace(self) -> dict[str, Any]:
        return dict(self.trace or {})


def _completion_trace(
    *,
    status: str,
    kind: str | None,
    formats: list[str],
    min_count: int,
    enforced: bool,
    receipt: dict[str, Any] | None,
    qualifying_count: int,
    error_code: str | None,
    failure_class: str | None,
    retryable: bool,
) -> dict[str, Any]:
    receipt = receipt if isinstance(receipt, dict) else {}
    return {
        "status": status,
        "kind": kind,
        "formats": list(formats or []),
        "min_count": min_count or None,
        "enforced": enforced,
        "qualifying_count": qualifying_count,
        "persisted_count": len(receipt.get("persisted") or []),
        "rejected_count": len(receipt.get("rejected") or []),
        "persist_failure_count": len(receipt.get("persist_failures") or []),
        "rescued_count": len(receipt.get("rescued") or []),
        "error_code": error_code,
        "failure_class": failure_class,
        "retryable": retryable,
    }


def _artifact_format(artifact: dict[str, Any]) -> str:
    raw = str(artifact.get("path") or artifact.get("name") or "").strip()
    return raw.rsplit(".", 1)[-1].strip().lower() if "." in raw else ""


def evaluate_completion_contract(
    resolution: CompletionContractResolution,
    *,
    output_text: str = "",
    persist_receipt: Optional[dict[str, Any]] = None,
) -> CompletionVerdict:
    """Decide whether the host observed the declared completion evidence.

    Ordering is fixed by the plan and not interchangeable: the caller must
    already have collected ``/output``, rescued, validated and persisted before
    calling this. Only a ``valid_v3`` contract is enforced positively; a version
    that predates v3 keeps its legacy behaviour so existing direct/manual entries
    do not regress, while a version that opted into v3 and is broken fails closed.
    """
    from app.services.artifact_file_validation import (
        COMPLETION_VALIDATOR_ARTIFACT_FILE,
        validate_completion_artifact_file,
    )
    from pathlib import Path

    receipt = persist_receipt if isinstance(persist_receipt, dict) else {}
    status = resolution.status
    kind = resolution.kind
    formats = resolution.formats
    min_count = resolution.min_count

    if status in {COMPLETION_STATUS_LEGACY_V2, COMPLETION_STATUS_MISSING}:
        # Compatibility boundary: browsable and manually launchable, just not
        # delegatable. Delegation is refused by the resolver-owned gate instead.
        return CompletionVerdict(
            ok=True,
            enforced=False,
            contract_status=status,
            kind=None,
            trace=_completion_trace(
                status=status,
                kind=None,
                formats=[],
                min_count=0,
                enforced=False,
                receipt=receipt,
                qualifying_count=0,
                error_code=None,
                failure_class=None,
                retryable=False,
            ),
        )

    if status != COMPLETION_STATUS_VALID_V3:
        error_code = resolution.error_code or COMPLETION_ERROR_INVALID
        return CompletionVerdict(
            ok=False,
            enforced=True,
            contract_status=status,
            kind=kind,
            error_code=error_code,
            failure_class=FAILURE_CLASS_CONFIG,
            retryable=False,
            min_count=min_count,
            detail=resolution.detail or _COMPLETION_FAILURE_TEXT.get(error_code, ""),
            trace=_completion_trace(
                status=status,
                kind=kind,
                formats=formats,
                min_count=min_count,
                enforced=True,
                receipt=receipt,
                qualifying_count=0,
                error_code=error_code,
                failure_class=FAILURE_CLASS_CONFIG,
                retryable=False,
            ),
        )

    if kind == COMPLETION_KIND_TEXT:
        ok = bool(str(output_text or "").strip())
        error_code = None if ok else COMPLETION_ERROR_OUTPUT_TEXT_MISSING
        return CompletionVerdict(
            ok=ok,
            enforced=True,
            contract_status=status,
            kind=kind,
            error_code=error_code,
            failure_class=None if ok else FAILURE_CLASS_EXECUTION,
            retryable=not ok,
            detail="" if ok else _COMPLETION_FAILURE_TEXT[COMPLETION_ERROR_OUTPUT_TEXT_MISSING],
            trace=_completion_trace(
                status=status,
                kind=kind,
                formats=[],
                min_count=0,
                enforced=True,
                receipt=receipt,
                qualifying_count=0,
                error_code=error_code,
                failure_class=None if ok else FAILURE_CLASS_EXECUTION,
                retryable=not ok,
            ),
        )

    declared_formats = {value.lower() for value in formats}
    validator_ids = resolution.validator_ids or [COMPLETION_VALIDATOR_ARTIFACT_FILE]
    persisted = [item for item in receipt.get("persisted") or [] if isinstance(item, dict)]
    rejected = [item for item in receipt.get("rejected") or [] if isinstance(item, dict)]
    persist_failures = [item for item in receipt.get("persist_failures") or [] if isinstance(item, dict)]

    qualifying_count = 0
    format_matched_invalid = False
    for artifact in persisted:
        if _artifact_format(artifact) not in declared_formats:
            continue
        stored = str(artifact.get("stored_path") or "").strip()
        label = str(artifact.get("path") or artifact.get("name") or "").strip()
        if not stored:
            format_matched_invalid = True
            continue
        validation = validate_completion_artifact_file(
            Path(stored),
            label,
            validator_ids=validator_ids,
        )
        if validation.valid:
            qualifying_count += 1
        else:
            format_matched_invalid = True

    if qualifying_count >= min_count:
        return CompletionVerdict(
            ok=True,
            enforced=True,
            contract_status=status,
            kind=kind,
            qualifying_count=qualifying_count,
            min_count=min_count,
            trace=_completion_trace(
                status=status,
                kind=kind,
                formats=formats,
                min_count=min_count,
                enforced=True,
                receipt=receipt,
                qualifying_count=qualifying_count,
                error_code=None,
                failure_class=None,
                retryable=False,
            ),
        )

    def _matches(entry: dict[str, Any]) -> bool:
        raw = str(entry.get("path") or entry.get("name") or "").strip()
        suffix = raw.rsplit(".", 1)[-1].strip().lower() if "." in raw else ""
        return suffix in declared_formats

    if not persisted and not rejected and not persist_failures:
        error_code = COMPLETION_ERROR_ARTIFACT_MISSING
    elif any(_matches(entry) for entry in persist_failures):
        error_code = COMPLETION_ERROR_ARTIFACT_PERSIST_FAILED
    elif format_matched_invalid or any(_matches(entry) for entry in rejected):
        error_code = COMPLETION_ERROR_ARTIFACT_INVALID
    else:
        error_code = COMPLETION_ERROR_ARTIFACT_FORMAT_MISMATCH

    return CompletionVerdict(
        ok=False,
        enforced=True,
        contract_status=status,
        kind=kind,
        error_code=error_code,
        failure_class=FAILURE_CLASS_EXECUTION,
        retryable=True,
        qualifying_count=qualifying_count,
        min_count=min_count,
        detail=(
            f"{_COMPLETION_FAILURE_TEXT[error_code]}"
            f"（需要 {min_count} 个 {'/'.join(formats)}，实得 {qualifying_count} 个）"
        ),
        trace=_completion_trace(
            status=status,
            kind=kind,
            formats=formats,
            min_count=min_count,
            enforced=True,
            receipt=receipt,
            qualifying_count=qualifying_count,
            error_code=error_code,
            failure_class=FAILURE_CLASS_EXECUTION,
            retryable=True,
        ),
    )


def completion_failure_is_config(error_code: Any) -> bool:
    return str(error_code or "").strip() in _CONFIG_ERROR_CODES


def finalize_runtime_completion(
    version_meta: Optional[dict[str, Any]],
    *,
    output_text: str = "",
    persist_receipt: Optional[dict[str, Any]] = None,
) -> CompletionVerdict:
    """Runtime entry point: resolve the pinned raw contract, then judge the run.

    Both Deep Agent protocols call this with the same inputs so a deliverable can
    never succeed on one protocol and fail on the other.
    """
    meta = version_meta if isinstance(version_meta, dict) else {}
    resolution = resolve_completion_contract(meta.get("launch_contract_json"), version_meta=meta)
    return evaluate_completion_contract(
        resolution,
        output_text=output_text,
        persist_receipt=persist_receipt,
    )


def resolve_version_completion_contract(
    version: Optional[dict[str, Any]],
    *,
    skill: Optional[dict[str, Any]] = None,
) -> CompletionContractResolution:
    """Resolve the completion contract for a stored ``skill_versions`` row."""
    version = version or {}
    return resolve_completion_contract(
        version.get("launch_contract_json"),
        version_meta=build_completion_version_meta(version, skill=skill),
    )


def build_completion_version_meta(
    version: Optional[dict[str, Any]],
    *,
    skill: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Minimal metadata the completion resolver needs, straight off the row."""
    version = version or {}
    skill = skill or {}
    return {
        "skill_id": version.get("skill_id") or skill.get("skill_id"),
        "skill_version_id": version.get("skill_version_id"),
        "runtime_mode": version.get("runtime_mode"),
        "runtime_adapter": version.get("runtime_adapter") or skill.get("runtime_adapter"),
        "execution_protocol": version.get("execution_protocol"),
        "output_object_types_json": version.get("output_object_types_json"),
        "evidence_convergence_json": version.get("evidence_convergence_json"),
    }


def validate_encounter_launch_contract(version: dict[str, Any]) -> None:
    """S2 resource runs use only the existing general deep_agent tool runtime."""
    if (version.get("runtime_mode") != "deep_agent"
            or version.get("runtime_adapter") != "deep_agent"
            or version.get("execution_protocol") != "tool_runtime_v1"):
        raise ValueError("PATIENT_RECORD_ENCOUNTER_RUNTIME_INVALID")
    raw = version.get("launch_contract")
    if raw is None:
        raw = version.get("launch_contract_json")
        if isinstance(raw, str) and raw:
            raw = json.loads(raw)
    if raw is not None:
        contract = normalize_launch_contract_payload(raw)
        if (contract.get("runner_scope") == "case" or contract.get("requires_upload") or contract.get("needs_case_pdf")
                or raw.get("input_mode") in {"case", "case_pdf", "single_file", "table_batch"}):
            raise ValueError("PATIENT_RECORD_ENCOUNTER_LAUNCH_CONTRACT_INVALID")


def infer_launch_contract(
    *,
    skill: dict[str, Any],
    version: Optional[dict[str, Any]],
    reasoning_schema: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Infer launch_contract from skill + version fields.

    Priority:
    1. Explicit launch_contract stored on version (validated)
    2. Explicit default_launch_contract stored on skill (validated)
    3. Infer from runtime_mode / reasoning_schema
    4. Default: job + review_detail
    """
    from app.core.database import loads_json

    runtime_adapter = _resolve_runtime_adapter(skill, version)
    runner_scope = _resolve_runner_scope(skill, version)

    # 1. Explicit contract on version
    if version:
        explicit = loads_json(version.get("launch_contract_json"), None)
        if isinstance(explicit, dict):
            validated = validate_launch_contract(explicit)
            if validated:
                if _should_honor_explicit_contract(explicit, validated, runner_scope):
                    return _enrich_v2_fields(
                        validated,
                        skill=skill,
                        version=version,
                        runtime_adapter=runtime_adapter,
                        runner_scope=runner_scope,
                        reasoning_schema=reasoning_schema,
                    )
            else:
                logger.warning(
                    "Skill %s has invalid explicit launch_contract, falling back to inference",
                    skill.get("skill_id"),
                )

    # 2. Explicit default contract on skill
    explicit_default = loads_json(skill.get("default_launch_contract_json"), None)
    if isinstance(explicit_default, dict):
        validated = validate_launch_contract(explicit_default)
        if validated:
            if _should_honor_explicit_contract(explicit_default, validated, runner_scope):
                return _enrich_v2_fields(
                    validated,
                    skill=skill,
                    version=version,
                    runtime_adapter=runtime_adapter,
                    runner_scope=runner_scope,
                    reasoning_schema=reasoning_schema,
                )
        else:
            logger.warning(
                "Skill %s has invalid default_launch_contract, falling back to inference",
                skill.get("skill_id"),
            )

    if runner_scope != "case":
        return _enrich_v2_fields(
            _chat_contract(),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope=runner_scope,
            reasoning_schema=reasoning_schema,
        )

    # 3. Infer from runtime_mode / runtime_adapter
    runtime_mode = ""
    if version:
        runtime_mode = str(version.get("runtime_mode") or "").strip()

    if runtime_mode == "chat":
        return _enrich_v2_fields(
            _chat_contract(),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope="general",
            reasoning_schema=reasoning_schema,
        )

    if runtime_mode in ("artifact_editor", "deep_agent_workspace"):
        return _enrich_v2_fields(
            _workspace_contract(),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope=runner_scope,
            reasoning_schema=reasoning_schema,
        )

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return _enrich_v2_fields(
            _job_contract(result_surface="artifact_preview"),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope="general",
            reasoning_schema=reasoning_schema,
        )

    if not runtime_mode:
        if runtime_adapter == "deep_agent":
            return _enrich_v2_fields(
                _workspace_contract(),
                skill=skill,
                version=version,
                runtime_adapter=runtime_adapter,
                runner_scope=runner_scope,
                reasoning_schema=reasoning_schema,
            )
        if runtime_adapter == "workflow":
            return _enrich_v2_fields(
                _job_contract(result_surface="artifact_preview"),
                skill=skill,
                version=version,
                runtime_adapter=runtime_adapter,
                runner_scope=runner_scope,
                reasoning_schema=reasoning_schema,
            )

    # 4. Infer from reasoning_schema
    if reasoning_schema is None and version:
        reasoning_schema = loads_json(version.get("reasoning_schema_json"), None)

    if _has_document_units(reasoning_schema):
        return _enrich_v2_fields(
            _job_contract(result_surface="artifact_preview"),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope=runner_scope,
            reasoning_schema=reasoning_schema,
        )

    # 5. Default
    return _enrich_v2_fields(
        _job_contract(result_surface="review_detail"),
        skill=skill,
        version=version,
        runtime_adapter=runtime_adapter,
        runner_scope=runner_scope,
        reasoning_schema=reasoning_schema,
    )


def _has_document_units(reasoning_schema: Optional[dict[str, Any]]) -> bool:
    """Check if reasoning_schema has summary or education units."""
    if not isinstance(reasoning_schema, dict):
        return False
    units = reasoning_schema.get("reasoning_units")
    if not isinstance(units, list):
        return False
    return any(
        isinstance(u, dict) and u.get("unit_type") in ("summary", "education")
        for u in units
    )


def _should_honor_explicit_contract(
    raw: dict[str, Any],
    validated: dict[str, Any],
    runner_scope: str,
) -> bool:
    """Keep general skills chat-first unless they intentionally declare file/job IO.

    Older general skills may have inherited generic job launch_contract rows. Those
    should not silently move from chat to the run form. A contract that explicitly
    opts into general runner scope, upload requirements, or accepted file types is
    treated as intentional and honored.
    """
    if runner_scope == "case":
        return True
    if validated.get("mode") == "chat":
        return True
    raw_runner_scope = str(raw.get("runner_scope") or "").strip().lower()
    if raw_runner_scope == "general":
        return True
    if "accepts_file_types" in raw or "requires_upload" in raw or "input_mode" in raw:
        return True
    return False


def _resolve_runner_scope(skill: dict[str, Any], version: Optional[dict[str, Any]]) -> str:
    runtime_adapter = _resolve_runtime_adapter(skill, version).lower()
    domain_engine = str((skill or {}).get("domain_engine") or "").strip().lower()
    execution_profile = str((skill or {}).get("execution_profile") or "").strip().lower()

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return "general"
    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        return "case"
    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return "case"
    if runtime_adapter == "clinical_case" or domain_engine == "clinical":
        return "case"
    if runtime_adapter in {"prompt", "workflow", "deep_agent"} or domain_engine == "general":
        return "general"
    return infer_skill_scope((skill or {}).get("skill_scope"), execution_profile=execution_profile)


def _resolve_runtime_adapter(skill: dict[str, Any], version: Optional[dict[str, Any]]) -> str:
    return str((version or {}).get("runtime_adapter") or (skill or {}).get("runtime_adapter") or "").strip()


def _enrich_v2_fields(
    contract: dict[str, Any],
    *,
    skill: dict[str, Any],
    version: Optional[dict[str, Any]],
    runtime_adapter: str,
    runner_scope: str,
    reasoning_schema: Optional[dict[str, Any]],
) -> dict[str, Any]:
    enriched = dict(contract)
    # A canonical v3 contract keeps its schema version and completion block through
    # enrichment; downgrading it here would re-open the "normalizer silently ate
    # completion, then succeeded loosely without a contract" hole.
    preserved_completion = (
        enriched.get("completion")
        if str(enriched.get("contract_schema_version") or "").strip().lower() == CONTRACT_SCHEMA_VERSION_V3
        and isinstance(enriched.get("completion"), dict)
        else None
    )
    # Clinical adapter branches below force their own v2 shape; a stray completion
    # block must not ride along with a downgraded schema version.
    enriched.pop("completion", None)
    runner_scope = runner_scope if runner_scope in _VALID_RUNNER_SCOPES else str(enriched.get("runner_scope") or "case")
    if runner_scope not in _VALID_RUNNER_SCOPES:
        runner_scope = "case"

    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        enriched.update(
            {
                "contract_schema_version": "v2",
                "runner_scope": "case",
                "result_surface": "table_batch_report",
                "accepts_file_types": list(_TABLE_BATCH_FILE_TYPES),
                "requires_upload": True,
                "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
                "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
                "needs_kb_docs": True,
                "needs_rule_assets": True,
                "generates_rule_assets": False,
                "uses_legacy_rule_reasoner": False,
                "needs_case_pdf": False,
            }
        )
        return enriched

    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        enriched.update(
            {
                "contract_schema_version": "v2",
                "runner_scope": "case",
                "result_surface": "table_batch_report",
                "accepts_file_types": [],
                "requires_upload": False,
                "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
                "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
                "needs_kb_docs": True,
                "needs_rule_assets": True,
                "generates_rule_assets": False,
                "uses_legacy_rule_reasoner": False,
                "needs_case_pdf": False,
                "input_mode": "json_text",
                "inline_input_key": "prescription_json",
            }
        )
        return enriched

    if enriched.get("result_surface") == "table_batch_report":
        logger.warning(
            "Skill %s declares table_batch_report on runtime_adapter=%s; downgrading to review_detail",
            skill.get("skill_id"),
            runtime_adapter,
        )
        enriched["result_surface"] = "review_detail"

    from app.core.database import loads_json
    meta = loads_json((version or {}).get("authoring_meta_json"), {}) or {}
    meta = meta if isinstance(meta, dict) else {}
    form_source = meta.get("form_source") or {}
    form_source = form_source if isinstance(form_source, dict) else {}
    if (enriched.get("mode") == "chat" and form_source.get("processing") == "material"
            and not enriched.get("accepts_file_types")):
        enriched["accepts_file_types"] = [".pdf", ".docx", ".txt", ".md"]
        enriched["requires_upload"] = False
    accepts = _normalise_accepts(enriched.get("accepts_file_types"))
    if accepts is None:
        accepts = []
    if runner_scope == "case" and not accepts:
        accepts = list(_CASE_PDF_FILE_TYPES)
    if runner_scope == "general" and enriched.get("mode") == "chat" and form_source.get("processing") != "material":
        accepts = []

    enriched["contract_schema_version"] = (
        CONTRACT_SCHEMA_VERSION_V3 if preserved_completion else CONTRACT_SCHEMA_VERSION_V2
    )
    if preserved_completion:
        enriched["completion"] = preserved_completion
    enriched["runner_scope"] = runner_scope
    enriched["accepts_file_types"] = accepts
    enriched["requires_upload"] = bool(
        enriched.get("requires_upload", runner_scope == "case" and bool(accepts))
    )
    enriched["max_files_per_run"] = _positive_int(
        enriched.get("max_files_per_run"),
        default=_DEFAULT_MAX_FILES_PER_RUN,
    )
    enriched["max_file_size_mb"] = _positive_int(
        enriched.get("max_file_size_mb"),
        default=_DEFAULT_MAX_FILE_SIZE_MB,
    )
    enriched["needs_kb_docs"] = bool(enriched.get("needs_kb_docs", False))
    enriched["needs_rule_assets"] = bool(enriched.get("needs_rule_assets", False))
    enriched["generates_rule_assets"] = bool(enriched.get("generates_rule_assets", False))
    enriched["uses_legacy_rule_reasoner"] = bool(enriched.get("uses_legacy_rule_reasoner", False))
    enriched["needs_case_pdf"] = bool(enriched.get("needs_case_pdf", False))
    return enriched


# ---------------------------------------------------------------------------
# Contract builders
# ---------------------------------------------------------------------------

def _job_contract(result_surface: str = "review_detail") -> dict[str, Any]:
    return {
        "contract_schema_version": "v2",
        "mode": "job",
        "entry_label": "开始分析",
        "result_surface": result_surface,
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "runs",
        "runner_scope": "case",
        "accepts_file_types": list(_CASE_PDF_FILE_TYPES),
        "requires_upload": True,
        "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
        "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
        "needs_kb_docs": False,
        "needs_rule_assets": False,
        "generates_rule_assets": False,
        "uses_legacy_rule_reasoner": True,
        "needs_case_pdf": True,
    }


def _chat_contract() -> dict[str, Any]:
    return {
        "contract_schema_version": "v2",
        "mode": "chat",
        "entry_label": "开始对话",
        "result_surface": "chat_session",
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "session",
        "runner_scope": "general",
        "accepts_file_types": [],
        "requires_upload": False,
        "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
        "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
        "needs_kb_docs": False,
        "needs_rule_assets": False,
        "generates_rule_assets": False,
        "uses_legacy_rule_reasoner": False,
        "needs_case_pdf": False,
    }


def _workspace_contract() -> dict[str, Any]:
    return {
        "contract_schema_version": "v2",
        "mode": "workspace",
        "entry_label": "打开工作台",
        "result_surface": "workspace_editor",
        "supports_inline_edit": True,
        "export_formats": [],
        "history_mode": "session",
        "runner_scope": "case",
        "accepts_file_types": list(_CASE_PDF_FILE_TYPES),
        "requires_upload": True,
        "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
        "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
        "needs_kb_docs": False,
        "needs_rule_assets": False,
        "generates_rule_assets": False,
        "uses_legacy_rule_reasoner": False,
        "needs_case_pdf": True,
    }


def _normalise(raw: dict[str, Any], mode: str, surface: str) -> dict[str, Any]:
    """Normalise a raw contract dict to canonical shape."""
    accepts = _normalise_accepts(raw.get("accepts_file_types"))
    if accepts is None:
        return {}
    max_files = _positive_int(raw.get("max_files_per_run"), default=_DEFAULT_MAX_FILES_PER_RUN)
    max_file_size = _positive_int(raw.get("max_file_size_mb"), default=_DEFAULT_MAX_FILE_SIZE_MB)
    if max_files < 1 or max_file_size < 1:
        return {}
    history = "session" if mode in ("chat", "workspace") else "runs"
    inline_edit = mode == "workspace"
    runner_scope = str(raw.get("runner_scope") or ("general" if mode == "chat" else "case")).strip().lower()
    if runner_scope not in _VALID_RUNNER_SCOPES:
        return {}
    if not accepts and runner_scope == "case":
        accepts = list(_CASE_PDF_FILE_TYPES)
    return {
        "contract_schema_version": "v2",
        "mode": mode,
        "entry_label": str(raw.get("entry_label") or _default_label(mode)),
        "result_surface": surface,
        "supports_inline_edit": bool(raw.get("supports_inline_edit", inline_edit)),
        "export_formats": list(raw.get("export_formats") or []),
        "history_mode": history,
        "runner_scope": runner_scope,
        "accepts_file_types": accepts,
        "requires_upload": bool(raw.get("requires_upload", runner_scope == "case" and bool(accepts))),
        "max_files_per_run": max_files,
        "max_file_size_mb": max_file_size,
        "needs_kb_docs": bool(raw.get("needs_kb_docs", False)),
        "needs_rule_assets": bool(raw.get("needs_rule_assets", False)),
        "generates_rule_assets": bool(raw.get("generates_rule_assets", False)),
        "uses_legacy_rule_reasoner": bool(raw.get("uses_legacy_rule_reasoner", runner_scope == "case")),
        "needs_case_pdf": bool(
            raw.get(
                "needs_case_pdf",
                runner_scope == "case" and "pdf" in accepts and not bool(set(accepts) & set(_TABLE_BATCH_FILE_TYPES)),
            )
        ),
    }


def _default_label(mode: str) -> str:
    return {"job": "开始分析", "chat": "开始对话", "workspace": "打开工作台"}.get(mode, "开始")


def _normalise_accepts(raw: Any) -> list[str] | None:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    values: list[str] = []
    seen: set[str] = set()
    for item in raw:
        value = str(item or "").strip().lower().lstrip(".")
        if not value or value in seen:
            continue
        seen.add(value)
        values.append(value)
    return values


def _positive_int(raw: Any, *, default: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return value if value > 0 else 0


validate_launch_contract_v2 = validate_launch_contract


def freeze_encounter_supplements(conn, version, raw, *, user_id, encounter):
    """Optional materials do not weaken the encounter/main-upload contract."""
    if raw:
        validate_encounter_launch_contract(version)
    from app.services.material_blocks.supplements import freeze_files
    return freeze_files(conn,raw,user_id=user_id,encounter=encounter)
