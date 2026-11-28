"""Host-owned recognition snapshots. No inferred human approval or OCR repair.

Snapshots travel beside source identity, never inside its hash preimage. The
versioned publication extension hashes them together with the published body.
There is currently no authoritative table human-review/defect ledger: unknown
is intentional, not an alias for reviewed or for a confirmed extraction error.
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any

from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_public_view import NOTICE, neutral_note  # NOTICE is re-exported

SCHEMA = "document-evidence-recognition/v1"
BLOCK_SCHEMA = "document-evidence-recognition/v2"
LEGACY_NOTICE = "文献依据 · 程序识别；人工核验状态未确认。"
POLICY = """Recognition policy: Host source identity verification is not human review or extraction accuracy. Unreviewed or structure-pending content remains usable evidence, not model general knowledge. Interpret program-recognized relationships with their specific limitations, never as human-confirmed relationships. Missing header bindings and untrusted matrices alone do not make source claims unsupported. Attribute uncertain relations to the program-recognized source and include any meaning-changing limitation in the candidate BEFORE review. Never fill missing symbols/cells, infer absent conditions, or use known damaged content for definite claims. Position is not proof of a semantic group. Source identity, support, completeness and patient-applicability checks remain unchanged.

Reader-facing expression: give the supported answer directly, with a short plain-language qualification wherever recognition uncertainty changes its meaning. Explain the consequence, not the internal issue-code name or an audit of every cell. Do not repeat the same limitation in an opening, each item and a closing summary. The Host already appends the generic program-recognition/human-review status and retains full source units in evidence cards; do not duplicate that generic notice in the candidate. This does not permit omitting a meaning-changing limitation or treating an uncertain mapping as certain. Unless the user explicitly requests transcription or structural explanation, do not copy the full raw row, headers and +/- sequence into the answer before restating their interpretation, and never show internal IDs or hashes. Review the concise interpretation against the supplied evidence itself: absence of a raw-table transcription is not missing support or incomplete coverage. Continue rejecting unsupported relationships, missing requested facts or lost qualifiers; verbosity is not evidence of completeness."""


def object_hash(value: Any) -> str:
    # RFC 8785, the form the Agent Runtime uses (30.0 and 30 hash alike).
    return "sha256:" + canonical_sha256(value)


def text_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode()).hexdigest()


def block_snapshot(candidate: dict, receipt: dict) -> dict:
    # The reading service supplies the ordinary projection receipt, never the IR proof.
    return {
        "schema_version": BLOCK_SCHEMA,
        "origin": "program_recognized",
        "human_review": "unknown",
        "scope": {
            "document_id": candidate["doc_id"],
            "parse_run_id": candidate["parse_run_id"],
            "projection_id": candidate["projection_id"],
            "chunk_id": candidate["chunk_id"],
            "content_hash": candidate["evidence_text_hash"],
        },
        "issue_codes": list(receipt.get("quality_issues") or []),
        "review_receipts": [],
    }


FIGURE_TEXT_SCHEMA = "document-figure-text-recognition/v1"
FIGURE_TEXT_NOTICE = "图中文字：程序识别、未人工核对；不包含图中连线或路径。"


def figure_text_snapshot(candidate: dict, structural: dict) -> dict:
    boundary = structural["source_boundary_receipt"]
    return {"schema_version": FIGURE_TEXT_SCHEMA, "origin": "program_recognized",
        "human_review": "unreviewed", "text_layer_verified": False,
        "notice": FIGURE_TEXT_NOTICE, "text_only": True,
        "scope": {"document_id": boundary["document_id"], "parse_run_id": boundary["parse_run_id"],
            "projection_id": structural["projection_id"],
            "chunk_id": candidate.get("chunk_id") or candidate.get("kb_chunk_id"),
            "content_hash": candidate["evidence_text_hash"], "figure_id": boundary["figure_id"],
            "node_id": boundary["node_id"], "node_text_hash": boundary["node_text_hash"]},
        "issue_codes": ["image_text_not_human_verified"], "review_receipts": []}


def validate_figure_text_snapshot(snapshot: Any, candidate: dict, structural: dict) -> None:
    if snapshot != figure_text_snapshot(candidate, structural):
        raise ValueError("figure_text_recognition_invalid")


class EvidenceRecognitionScopeError(ValueError):
    """The exact table row's recognition scope could not be verified."""

    def __init__(self) -> None:
        super().__init__("evidence_recognition_scope_invalid")


def table_snapshot(candidate: dict, table: dict, row: dict, cells: dict) -> dict:
    # Search candidates carry the Gateway-validated version in exact scope;
    # exact Open rows also expose it at the top level. Neither shape may
    # silently override a conflicting identity from the other.
    exact = candidate.get("exact_evidence_scope") or {}
    if not isinstance(exact, dict):
        raise EvidenceRecognitionScopeError()
    identity = {}
    for key, scoped_keys in (
        ("doc_id", ("doc_id",)),
        ("parse_run_id", ("active_parse_run_id", "parse_run_id")),
        ("projection_id", ("active_projection_id", "projection_id")),
    ):
        values = [candidate.get(key), *(exact.get(name) for name in scoped_keys)]
        present = [value for value in values if value is not None and value != ""]
        if (not present or any(not isinstance(value, str) or not value.strip() for value in present)
            or len(set(present)) != 1):
            raise EvidenceRecognitionScopeError()
        identity[key] = present[0]
    # The verified projection row also includes matrix-inherited merged cells.
    # Bind the status to that exact row scope, not only physically owned cells.
    structural = candidate.get("structural_ref") or {}
    ids = structural.get("cell_ids")
    if (structural.get("table_id") != table["table_id"]
        or structural.get("row_id") != row["row_id"]
        or not isinstance(ids, list) or not ids
        or any(not isinstance(i, str) or not i or i not in cells for i in ids)
        or len(set(ids)) != len(ids)
        or not set(row.get("cell_ids") or []).issubset(ids)):
        raise EvidenceRecognitionScopeError()
    ids = list(ids)
    issues = sorted(set(str(v) for v in [*(table.get("slot_map_unknown_reasons") or []), *(table.get("recognition_issue_codes") or [])]))
    if not table.get("header_rows_json") and not table.get("header_rows"):
        issues = sorted(set([*issues, "header_binding_unconfirmed"]))
    return {
        "schema_version": SCHEMA, "origin": "program_recognized", "human_review": "unknown",
        "scope": {"document_id": identity["doc_id"], "parse_run_id": identity["parse_run_id"],
                  "projection_id": identity["projection_id"], "table_id": table["table_id"],
                  "row_id": row["row_id"], "cell_ids": ids},
        "structure_status": str(table.get("structure_status") or "unknown"),
        "matrix_status": str(table.get("matrix_status") or "unknown"),
        "issue_codes": issues,
        "empty_cell_ids": [i for i in ids if not str((cells.get(i) or {}).get("text") or "").strip()],
        "review_receipts": [],
    }


def validate_snapshot(snapshot: Any, unit: dict, document: dict) -> None:
    if isinstance(snapshot, dict) and snapshot.get("schema_version") == FIGURE_TEXT_SCHEMA:
        # A published excerpt carries content_hash where a read unit carries evidence_text_hash.
        try:
            expected = figure_text_snapshot({"chunk_id": unit.get("chunk_id"),
                "evidence_text_hash": unit.get("content_hash")}, unit.get("structural_ref"))
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("evidence_recognition_invalid") from exc
        if (unit.get("source_type") != "figure_text" or snapshot != expected
                or any(not expected["scope"][k] or expected["scope"][k] != document.get(k)
                       for k in ("document_id", "parse_run_id", "projection_id"))):
            raise ValueError("evidence_recognition_invalid")
        return
    if isinstance(snapshot, dict) and snapshot.get("schema_version") == BLOCK_SCHEMA:
        scope = snapshot.get("scope")
        if (unit.get("source_type") == "table_row"
            or set(snapshot) != {"schema_version", "origin", "human_review", "scope", "issue_codes", "review_receipts"}
            or snapshot["origin"] != "program_recognized" or snapshot["human_review"] != "unknown"
            or snapshot["review_receipts"] != [] or not isinstance(scope, dict)
            or set(scope) != {"document_id", "parse_run_id", "projection_id", "chunk_id", "content_hash"}
            or any(not scope[k] or scope[k] != document.get(k) for k in ("document_id", "parse_run_id", "projection_id"))
            or scope["chunk_id"] != unit.get("chunk_id") or scope["content_hash"] != unit.get("content_hash")
            or not isinstance(snapshot["issue_codes"], list)
            or any(not isinstance(v, str) for v in snapshot["issue_codes"])):
            raise ValueError("evidence_recognition_invalid")
        return
    if not isinstance(snapshot, dict) or set(snapshot) != {
        "schema_version", "origin", "human_review", "scope", "structure_status", "matrix_status",
        "issue_codes", "empty_cell_ids", "review_receipts",
    }:
        raise ValueError("evidence_recognition_invalid")
    structural = unit.get("structural_ref") or {}
    scope = snapshot.get("scope")
    if (snapshot["schema_version"] != SCHEMA or snapshot["origin"] != "program_recognized"
        or snapshot["human_review"] != "unknown" or snapshot["review_receipts"] != []
        or not isinstance(scope, dict) or set(scope) != {
            "document_id", "parse_run_id", "projection_id", "table_id", "row_id", "cell_ids"}
        or any(scope.get(key) != document.get(key) for key in ("document_id", "parse_run_id", "projection_id"))
        or any(not scope.get(key) or scope.get(key) != structural.get(key) for key in ("table_id", "row_id"))
        or not isinstance(scope.get("cell_ids"), list)
        or scope["cell_ids"] != structural.get("cell_ids")
        or any(not isinstance(snapshot[key], str) or not snapshot[key] for key in ("structure_status", "matrix_status"))
        or any(not isinstance(snapshot[key], list) or any(not isinstance(v, str) or not v for v in snapshot[key])
               for key in ("issue_codes", "empty_cell_ids"))
        or not set(snapshot["empty_cell_ids"]).issubset(scope["cell_ids"])):
        raise ValueError("evidence_recognition_invalid")


# New -> old validation contract, plus the new template. Older objects never
# enter this branch and are never rewritten or queried for current status.
VERSIONS = {
    "document-source-excerpt-publication/v8": ("document-source-excerpt-publication/v6", "document-source-excerpt-literal-markdown/v6", "document-source-excerpt-literal-markdown/v8"),
    "document-source-excerpt-publication/v9": ("document-source-excerpt-publication/v7", "document-source-excerpt-literal-markdown/v7", "document-source-excerpt-literal-markdown/v9"),
    "document-source-limited-explanation-publication/v10": ("document-source-limited-explanation-publication/v8", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v6"),
    "document-source-limited-explanation-publication/v11": ("document-source-limited-explanation-publication/v9", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v6"),
}
BLOCK_VERSIONS = {
    "document-source-excerpt-publication/v10": ("document-source-excerpt-publication/v6", "document-source-excerpt-literal-markdown/v6", "document-source-excerpt-literal-markdown/v10"),
    "document-source-excerpt-publication/v11": ("document-source-excerpt-publication/v7", "document-source-excerpt-literal-markdown/v7", "document-source-excerpt-literal-markdown/v11"),
    "document-source-limited-explanation-publication/v12": ("document-source-limited-explanation-publication/v8", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v7"),
    "document-source-limited-explanation-publication/v13": ("document-source-limited-explanation-publication/v9", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v7"),
}
VERSIONS.update(BLOCK_VERSIONS)
NEUTRAL_VERSIONS = {
    "document-source-excerpt-publication/v12": (
        "document-source-excerpt-publication/v6",
        "document-source-excerpt-literal-markdown/v6",
        "document-source-excerpt-literal-markdown/v12",
    ),
    "document-source-excerpt-publication/v13": (
        "document-source-excerpt-publication/v7",
        "document-source-excerpt-literal-markdown/v7",
        "document-source-excerpt-literal-markdown/v13",
    ),
    "document-source-limited-explanation-publication/v14": (
        "document-source-limited-explanation-publication/v8",
        "document-source-limited-explanation-plain/v5",
        "document-source-limited-explanation-plain/v8",
    ),
    "document-source-limited-explanation-publication/v15": (
        "document-source-limited-explanation-publication/v9",
        "document-source-limited-explanation-plain/v5",
        "document-source-limited-explanation-plain/v8",
    ),
}
VERSIONS.update(NEUTRAL_VERSIONS)


def recognition_note(statuses: dict, excerpts: list[dict] | None = None, *, neutral: bool = False) -> str:
    if neutral:
        return neutral_note(statuses, excerpts)
    lines = [LEGACY_NOTICE]
    pending, empty = [], []
    # JSONB does not preserve object insertion order. Citation array order is
    # the persisted authority for numbered notices, including after replay.
    refs = [u["source_ref"] for u in excerpts if u["source_ref"] in statuses] if excerpts is not None else sorted(statuses)
    for index, ref in enumerate(refs, 1):
        status = statuses[ref]
        if status["schema_version"] == FIGURE_TEXT_SCHEMA:
            lines.append(f"引用 {index}：{FIGURE_TEXT_NOTICE}")
            continue
        if status["schema_version"] == BLOCK_SCHEMA:
            if status["issue_codes"]:
                lines.append(f"引用 {index}：PDF 文字层核对未确认一致，本次采用 MinerU 识别结果。")
            continue
        if status["issue_codes"] or status["matrix_status"] in {"untrusted", "unknown"} or status["structure_status"] == "needs_human_review":
            pending.append(str(index))
        if status["empty_cell_ids"]:
            empty.append(str(index))
    if pending:
        lines.append(f"表格引用 {'、'.join(pending)}：结构待核验；表头或行列关系以程序识别为准，不代表已人工确认。")
    if empty:
        lines.append(f"表格引用 {'、'.join(empty)}：存在空单元格，不能据此补齐符号或推断否定结论。")
    return "\n\n" + "\n".join(lines)


def extend_publication(publication: dict, statuses: dict) -> dict:
    if not statuses:
        return publication
    version = next((v for v, (old, _, _) in NEUTRAL_VERSIONS.items() if old == publication["schema_version"]), None)
    if version is None:
        raise ValueError("evidence_recognition_version_invalid")
    result = copy.deepcopy(publication)
    result.update(schema_version=version, template_version=VERSIONS[version][2], evidence_status_by_source_ref=copy.deepcopy(statuses))
    result["body_markdown"] += recognition_note(statuses, result["excerpts"], neutral=True)
    result["rendered_body_hash"] = text_hash(result["body_markdown"])
    result.pop("publication_hash", None)
    result["publication_hash"] = object_hash(result)
    return result


def validate_extension(publication: dict) -> dict:
    """Validate the *original* new object, then validate its old core separately.

    The returned transient core is never persisted, exported, or presented as
    the original record; the caller must still run the complete old validator.
    """
    version = publication.get("schema_version")
    if version not in VERSIONS:
        if "evidence_status_by_source_ref" in publication:
            raise ValueError("evidence_recognition_version_invalid")
        return publication
    old, old_template, template = VERSIONS[version]
    statuses = publication.get("evidence_status_by_source_ref")
    if (publication.get("template_version") != template or not isinstance(statuses, dict) or not statuses
        or publication.get("publication_hash") != object_hash({k:v for k,v in publication.items() if k != "publication_hash"})
        or publication.get("rendered_body_hash") != text_hash(publication.get("body_markdown", ""))):
        raise ValueError("evidence_recognition_publication_invalid")
    tables = {u["source_ref"]: u for u in publication.get("excerpts", []) if u.get("source_type") == "table_row"}
    units = {u["source_ref"]: u for u in publication.get("excerpts", [])}
    if (
        not set(tables).issubset(statuses)
        or not set(statuses).issubset(units)
        or (version not in BLOCK_VERSIONS and version not in NEUTRAL_VERSIONS and set(statuses) != set(tables))
    ):
        raise ValueError("evidence_recognition_sources_invalid")
    for ref, status in statuses.items():
        unit = units[ref]
        validate_snapshot(status, unit, unit.get("document") or publication.get("document") or {})
    note = recognition_note(statuses, publication["excerpts"], neutral=version in NEUTRAL_VERSIONS)
    if not publication["body_markdown"].endswith(note):
        raise ValueError("evidence_recognition_notice_invalid")
    core = copy.deepcopy(publication)
    core.pop("evidence_status_by_source_ref")
    core.update(schema_version=old, template_version=old_template, body_markdown=core["body_markdown"][:-len(note)])
    core["rendered_body_hash"] = text_hash(core["body_markdown"])
    core.pop("publication_hash")
    core["publication_hash"] = object_hash(core)
    return core
