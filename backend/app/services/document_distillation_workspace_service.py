from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.document_distillation_lifecycle_service import (
    list_versions,
    resolve_current_source_run,
)
from app.services.document_distillation_pipeline import (
    ACTIVE_STAGES,
    ENQUEUE_UNKNOWN_STAGE,
    DocumentDistillationError,
    human_decision_progress,
    load_manifest,
    redacted_status,
)
from app.services.document_distillation_publish_service import reviewed_decisions_hash
from app.services.document_target_merge_service import (
    current_version_merge_refs,
    current_version_merge_refs_by_document,
)
from app.services.document_target_result_service import (
    apply_source_anchor_rule,
    list_all_target_results,
    target_result_summary,
)


def _task_label(status: dict[str, Any], feedback_count: int) -> str:
    if feedback_count:
        return "处理反馈"
    action = str(status.get("next_action") or "")
    if status.get("run_kind") == "source_ingest" and action == "refresh":
        return "等待原文解析完成"
    return {
        "preflight": "开始预检",
        "confirm_scope": "确认整理范围",
        "start": "开始整理",
        "refresh": "等待整理完成",
        "review_content": "审核候选内容",
        "remediate_coverage": "处理覆盖阻断",
        "validate_pack": "校验蒸馏结果",
        "import_staging": "发布审核结果",
        "done": "查看当前版本",
        "retry": "处理运行失败",
        "legacy_coverage_unproven": "按当前流程重新整理",
        "ask_document": "问这份文档",
        "retry_source_index": "重新建立索引",
    }.get(action, "查看文档")


def _current_source_projection(
    run: dict[str, Any] | None,
    source_identity: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Keep legacy full-distillation state out of the source-first UI.

    A migrated document may use a legacy run as the owner of its successful
    parse.  The run remains available in ``runs`` for technical history, while
    its source projection reflects only whether that exact parse is searchable.
    """
    if (
        not run
        or not source_identity
        or run.get("run_kind") == "source_ingest"
        or str(run.get("run_id") or "")
        != str(source_identity.get("source_run_id") or "")
    ):
        return run
    ready = int(source_identity.get("source_chunk_count") or 0) > 0
    projected = dict(run)
    projected.update(
        {
            "run_kind": "source_ingest",
            "targeted_status": None,
            "source_file_id": source_identity.get("source_file_id")
            or run.get("source_file_id"),
            "stage": "source_ready" if ready else "source_index_failed",
            "status": "completed" if ready else "failed",
            "next_action": "ask_document" if ready else "retry_source_index",
            "blocking_reasons": [] if ready else ["source_index_failed"],
            "progress_percent": 100 if ready else 0,
            "completed_units": int(source_identity.get("source_chunk_count") or 0),
            "total_units": int(source_identity.get("source_chunk_count") or 0),
            "candidate_count": 0,
            "decided_count": 0,
            "accepted_count": 0,
            "review_ready": None,
        }
    )
    return projected


def _read_run(run_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    status = redacted_status(run_dir)
    governance = manifest.get("document_governance")
    if not isinstance(governance, dict):
        governance = {}
    progress: dict[str, Any] = {}
    try:
        progress = human_decision_progress(run_dir)
    except Exception:  # noqa: BLE001 - a partial run is still listable
        progress = {}
    return {
        "run_id": run_dir.name,
        "document_id": str(governance.get("document_id") or "") or None,
        # Carried so callers can detect a manifest that has drifted away from
        # the document row it claims to belong to.
        "logical_source_key": str(governance.get("logical_source_key") or "") or None,
        "source_file_id": str(manifest.get("source_file_id") or "") or None,
        "parse_strategy": str(manifest.get("parse_strategy") or "fast"),
        "source_title": str(manifest.get("source_title") or run_dir.name),
        "source_authority": str(manifest.get("source_authority") or "unknown"),
        "source_doc_type": str(manifest.get("source_doc_type") or "other"),
        "artifact_mode": str(manifest.get("artifact_mode") or ""),
        "run_kind": str(manifest.get("run_kind") or "legacy_full"),
        "targeted_status": str(manifest.get("targeted_status") or "") or None,
        "source_run_id": str(manifest.get("source_run_id") or "") or None,
        "source_document_id": str(manifest.get("source_document_id") or "") or None,
        "source_parse_run_id": str(
            manifest.get("source_parse_run_id") or manifest.get("parse_run_id") or ""
        )
        or None,
        "source_document_ir_hash": str(
            manifest.get("source_document_ir_hash")
            or manifest.get("document_ir_hash")
            or ""
        )
        or None,
        "objective_text": str(manifest.get("objective_text") or ""),
        # Creation-time lineage only. This is deliberately *not* a publish
        # baseline any more: comparing it against the document's current version
        # is what made publishing one target expire every other pending target.
        # Older manifests wrote the same fact under `expected_current_version_id`.
        "created_against_version_id": str(
            manifest.get("created_against_version_id")
            or manifest.get("expected_current_version_id")
            or ""
        )
        or None,
        "stage": str(status.get("stage") or "prepared"),
        "status": str(status.get("status") or "prepared"),
        "next_action": str(status.get("next_action") or "refresh"),
        "blocking_reasons": list(status.get("blocking_reasons") or []),
        "progress_percent": int(status.get("progress_percent") or 0),
        "completed_units": int(status.get("completed_units") or 0),
        "total_units": int(status.get("total_units") or 0),
        "review_ready": (status.get("coverage") or {}).get("review_ready"),
        "candidate_count": int(progress.get("candidate_count") or 0),
        "decided_count": int(progress.get("decided_count") or 0),
        "accepted_count": int(progress.get("accepted_count") or 0),
        # Live review snapshot, used only to decide whether a saved target result
        # still represents the current review. `None` means "could not be read",
        # which is deliberately distinct from `""` (the real hash of "no decision
        # file yet") — an unreadable snapshot must never be mistaken for an
        # unchanged one, so callers refuse to keep showing 已保存.
        "current_scope_hash": _current_scope_hash(run_dir),
        "current_decisions_hash": _current_decisions_hash(run_dir, manifest),
        "updated_at": str(status.get("updated_at") or manifest.get("created_at") or ""),
        # Creation time as the manifest recorded it. Deliberately *not* defaulted
        # to `updated_at`: a task detail that shows the last touch under 创建时间
        # is a fabricated fact, so an old manifest without the field reports
        # nothing here and the caller falls back to the document row instead.
        "created_at": str(manifest.get("created_at") or "") or None,
        "needs_attention": False,
    }


def _current_scope_hash(run_dir: Path) -> str | None:
    """`scope_hash` as it stands on disk right now.

    Read from `scope_contract.json` rather than the manifest: the contract is
    what the scope editor rewrites, so a manifest copy can lag behind the very
    edit this value exists to detect.
    """
    try:
        contract = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    value = contract.get("scope_hash")
    return str(value) if isinstance(value, str) and value else None


def _current_decisions_hash(run_dir: Path, manifest: dict[str, Any]) -> str | None:
    """The same hash `save-result` verifies, computed from the same function.

    Reusing `reviewed_decisions_hash` is the point: if this drifted to its own
    definition, a target could look unchanged here while save-result considered
    it changed. Its `""` for "no decisions file yet" is preserved as-is.
    """
    try:
        return reviewed_decisions_hash(run_dir, manifest)
    except Exception:  # noqa: BLE001 - unreadable snapshot, not an empty one
        return None


def _scan_runs(workbench_root: Path) -> list[dict[str, Any]]:
    root = workbench_root.resolve()
    if not root.exists():
        return []
    rows: list[dict[str, Any]] = []
    for candidate in sorted(root.iterdir(), key=lambda path: path.name):
        if not candidate.is_dir() or candidate.is_symlink():
            continue
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
            rows.append(_read_run(resolved))
        except (DocumentDistillationError, OSError, ValueError, json.JSONDecodeError) as exc:
            rows.append(
                {
                    "run_id": candidate.name,
                    "document_id": None,
                    "source_file_id": None,
                    "parse_strategy": "fast",
                    "source_title": candidate.name,
                    "source_authority": "unknown",
                    "source_doc_type": "other",
                    "artifact_mode": "",
                    "stage": "needs_attention",
                    "status": "needs_attention",
                    "next_action": "inspect_run",
                    "blocking_reasons": [getattr(exc, "code", exc.__class__.__name__)],
                    "progress_percent": 0,
                    "review_ready": False,
                    "candidate_count": 0,
                    "decided_count": 0,
                    "accepted_count": 0,
                    "updated_at": "",
                    "created_at": None,
                    "needs_attention": True,
                }
            )
    return rows


# ─── 一文多目标 aggregation ───────────────────────────────────────────
#
# A document row is a summary of *all* its targets, so no caller may keep reading
# a single `derivation_run` as the whole picture. The pair `{run, target_result}`
# is the unit: the run says what the pipeline did, the result says whether a
# person saved it, and 已保存 is only ever the second one.

TARGET_ANCHOR_KEYS = (
    ("source_document_id", "source_document_id"),
    ("source_run_id", "source_run_id"),
    ("parse_run_id", "source_parse_run_id"),
    ("document_ir_hash", "source_document_ir_hash"),
)


def _run_source_anchor_matches(run: dict[str, Any], source: dict[str, Any] | None) -> bool:
    if not source:
        return True
    return all(
        str(source.get(source_key) or "") == str(run.get(run_key) or "")
        for source_key, run_key in TARGET_ANCHOR_KEYS
    )


def _target_pair_status(
    run: dict[str, Any],
    result: dict[str, Any] | None,
    *,
    source: dict[str, Any] | None,
) -> str:
    """One derived status per target, in refusal-first order.

    `saved` outranks `review_pending` on purpose: a saved target may still be
    re-reviewed, but counting it as 待审核 is what made the header claim work that
    was already done.
    """
    targeted_status = str(run.get("targeted_status") or "")
    if targeted_status == "source_stale" or not _run_source_anchor_matches(run, source):
        return "stale"
    if result is not None and str(result.get("status") or "") == "stale":
        return "stale"
    if targeted_status in {"discarded", "cancelled"}:
        return targeted_status
    if targeted_status == "partially_failed" or run.get("needs_attention") or str(run.get("status") or "") == "failed":
        return "failed"
    if str(run.get("stage") or "") in ACTIVE_STAGES or targeted_status == "running":
        return "running"
    if targeted_status == "prepared":
        return "prepared"
    if result is not None and str(result.get("status") or "") == "saved":
        # Saved only counts as done while it still describes the current review.
        # Re-opening a target and changing decisions (or the scope) leaves the run
        # in `review_pending` with no new result row, so without this comparison
        # the work would look finished and drop out of the task queue forever.
        if _saved_result_matches_current_review(run, result):
            return "saved"
        return "review_pending"
    if targeted_status == "review_pending":
        return "review_pending"
    return targeted_status or "unknown"


def _saved_result_matches_current_review(run: dict[str, Any], result: dict[str, Any]) -> bool:
    """Whether a saved result still matches the run's live review snapshot.

    Fails closed on purpose. A snapshot that cannot be read is `None`, and that
    is not evidence of agreement — treating it as a match is how a drifted target
    would keep claiming 已保存. The source anchor is checked by the caller before
    this point, so only scope and decisions are compared here.
    """
    for run_key, result_key in (
        ("current_scope_hash", "scope_hash"),
        ("current_decisions_hash", "decisions_hash"),
    ):
        current = run.get(run_key)
        if current is None:
            return False
        if str(current) != str(result.get(result_key) or ""):
            return False
    return True


def _updated_since_current(
    results: list[dict[str, Any]],
    merge_refs: dict[str, Any] | None,
) -> list[str]:
    """Saved results the current merge version does not already contain.

    Empty when no merge version exists yet: nothing has been merged, so nothing is
    "有更新待合并" — the honest state there is simply "not published".
    """
    if not merge_refs:
        return []
    recorded = {
        str(ref.get("target_result_id") or ""): int(ref.get("revision") or 0)
        for ref in merge_refs.get("input_refs") or []
        if isinstance(ref, dict)
    }
    return sorted(
        str(row["target_result_id"])
        for row in results
        if str(row.get("status") or "") == "saved"
        and int(row.get("revision") or 0) > recorded.get(str(row["target_result_id"]), -1)
    )


def build_document_target_projection(
    *,
    runs: list[dict[str, Any]],
    results: list[dict[str, Any]],
    source: dict[str, Any] | None,
    merge_refs: dict[str, Any] | None,
) -> dict[str, Any]:
    """`{ run, target_result }` pairs plus the counts every caller reads."""
    result_by_run = {str(row["target_run_id"]): row for row in results}
    pairs: list[dict[str, Any]] = []
    for run in runs:
        result = result_by_run.get(str(run.get("run_id") or ""))
        pairs.append(
            {
                "run": run,
                "target_result": target_result_summary(result) if result else None,
                "status": _target_pair_status(run, result, source=source),
            }
        )
    pairs.sort(key=lambda pair: (str(pair["run"].get("updated_at") or ""), str(pair["run"]["run_id"])), reverse=True)
    updated_since_current = _updated_since_current(results, merge_refs)
    counted = [pair for pair in pairs if pair["status"] not in {"discarded", "cancelled"}]
    latest_times = [str(pair["run"].get("updated_at") or "") for pair in pairs] + [
        str(row.get("updated_at") or "") for row in results
    ]
    summary = {
        "running_count": sum(1 for pair in counted if pair["status"] == "running"),
        "prepared_count": sum(1 for pair in counted if pair["status"] == "prepared"),
        "review_pending_count": sum(1 for pair in counted if pair["status"] == "review_pending"),
        "saved_count": sum(1 for pair in counted if pair["status"] == "saved"),
        "stale_count": sum(1 for pair in counted if pair["status"] == "stale"),
        "failed_count": sum(1 for pair in counted if pair["status"] == "failed"),
        "target_count": len(counted),
        "updated_since_current_count": len(updated_since_current),
        "latest_updated_at": max([value for value in latest_times if value], default="") or None,
    }
    return {
        "pairs": pairs,
        "target_summary": summary,
        "updated_since_current_target_result_ids": updated_since_current,
    }


def organization_headline_state(
    summary: dict[str, Any],
    *,
    current_version_id: str | None,
) -> str:
    """One server-owned organization headline; a document shell is irrelevant."""
    if int(summary.get("failed_count") or 0) or int(summary.get("stale_count") or 0):
        return "needs_attention"
    if int(summary.get("running_count") or 0):
        return "running"
    if int(summary.get("prepared_count") or 0):
        return "prepared"
    if int(summary.get("review_pending_count") or 0):
        return "review_pending"
    current = str(current_version_id or "").strip() or None
    if current and int(summary.get("updated_since_current_count") or 0):
        return "published_with_updates"
    if not current and int(summary.get("saved_count") or 0):
        return "saved"
    if current:
        return "published"
    return "not_started"


def _batch_structure_limitations(conn: Any, parse_run_ids: list[str]) -> dict[str, list[str]]:
    """Read structural capability in three bounded queries for the whole page."""
    run_ids = [str(value) for value in dict.fromkeys(parse_run_ids) if str(value)]
    limitations: dict[str, set[str]] = {run_id: set() for run_id in run_ids}
    if not run_ids:
        return {}
    try:
        table_rows = fetch_all(
            conn,
            """SELECT parse_run_id,matrix_status,COUNT(*) AS table_count
                 FROM document_tables
                WHERE parse_run_id = ANY(%s)
                GROUP BY parse_run_id,matrix_status""",
            (run_ids,),
        )
        figure_rows = fetch_all(
            conn,
            """SELECT parse_run_id,figure_id,graph_extraction_status,graph_hash
                 FROM document_figures
                WHERE parse_run_id = ANY(%s)""",
            (run_ids,),
        )
        visual_rows = fetch_all(
            conn,
            """SELECT parse_run_id,COUNT(*) AS visual_count
                 FROM document_blocks
                WHERE parse_run_id = ANY(%s)
                  AND LOWER(COALESCE(block_kind,'')) = ANY(%s)
                GROUP BY parse_run_id""",
            (run_ids, ["figure", "image", "chart", "flowchart", "diagram"]),
        )
        review_rows = fetch_all(
            conn,
            """SELECT review_id,parse_run_id,figure_id,graph_hash,decision,reviewed_at
                 FROM document_figure_structure_reviews
                WHERE parse_run_id = ANY(%s)
                ORDER BY reviewed_at DESC,review_id DESC""",
            (run_ids,),
        )
    except Exception:  # noqa: BLE001 - an unreadable capability projection is never "fully available"
        return {run_id: ["structure_capabilities_unknown"] for run_id in run_ids}
    for row in table_rows:
        run_id = str(row.get("parse_run_id") or "")
        if str(row.get("matrix_status") or "") != "matrix_safe":
            limitations.setdefault(run_id, set()).add("table_structure_untrusted")
    latest_reviews: dict[tuple[str, str], dict[str, Any]] = {}
    for row in review_rows:
        key = (str(row.get("parse_run_id") or ""), str(row.get("figure_id") or ""))
        if key not in latest_reviews:
            latest_reviews[key] = dict(row)
    figure_count: dict[str, int] = {}
    for row in figure_rows:
        run_id = str(row.get("parse_run_id") or "")
        figure_id = str(row.get("figure_id") or "")
        graph_hash = str(row.get("graph_hash") or "")
        figure_count[run_id] = figure_count.get(run_id, 0) + 1
        review = latest_reviews.get((run_id, figure_id)) or {}
        if (
            str(row.get("graph_extraction_status") or "") != "structured"
            or not graph_hash
            or str(review.get("decision") or "") != "accepted"
            or str(review.get("graph_hash") or "") != graph_hash
        ):
            limitations.setdefault(run_id, set()).add("figure_structure_unavailable")
    for row in visual_rows:
        run_id = str(row.get("parse_run_id") or "")
        if int(row.get("visual_count") or 0) > int(figure_count.get(run_id) or 0):
            limitations.setdefault(run_id, set()).add("figure_structure_unavailable")
    return {run_id: sorted(values) for run_id, values in limitations.items()}


def batch_structure_limitations(conn: Any, parse_run_ids: list[str]) -> dict[str, list[str]]:
    """Resolve structure limits once for a whole library/workspace request."""

    return _batch_structure_limitations(conn, parse_run_ids)


def source_qa_state_for_availability(
    availability_state: str,
    structural_limitations: list[str],
) -> str:
    """Map served-source lifecycle to the shared source-QA state vocabulary."""

    state = str(availability_state or "failed")
    if state == "available":
        return "available_with_limits" if structural_limitations else "available"
    if state == "building":
        return "processing"
    return "failed"


QUEUE_TAB_RUNNING = "running"
QUEUE_TAB_REVIEW = "review"
QUEUE_TAB_ATTENTION = "attention"
QUEUE_TABS = (QUEUE_TAB_RUNNING, QUEUE_TAB_REVIEW, QUEUE_TAB_ATTENTION)

# Target states that represent finished-for-now work. `saved` only reaches this
# set once its snapshot still matches (see `_target_pair_status`), and a
# `source_stale` target is surfaced in the library instead — keeping it here
# would pin an old 原文's leftovers to the queue forever.
_QUEUE_EXCLUDED_TARGET_STATUS = {"saved", "stale", "discarded", "cancelled"}
_QUEUE_ATTENTION_TARGET_STATUS = {"failed"}


def _queue_tab_for_target(status: str) -> str | None:
    if status in _QUEUE_EXCLUDED_TARGET_STATUS:
        return None
    if status in _QUEUE_ATTENTION_TARGET_STATUS:
        return QUEUE_TAB_ATTENTION
    if status == "review_pending":
        return QUEUE_TAB_REVIEW
    if status in {"running", "prepared"}:
        return QUEUE_TAB_RUNNING
    return None


AVAILABILITY_FAILED = "failed"


def _document_availability(conn: Any, document_id: str) -> tuple[str, str]:
    """The queue's 原文 gate, kept identical to the library's `available`.

    Returns the reason too: a queue row has to explain what is wrong, and only
    the resolver knows whether chat refused because the 原文 is still indexing or
    because a published version stopped being consumable.

    Imported lazily so the availability module can keep importing lifecycle
    helpers without a cycle back through this one.
    """
    from app.services.document_knowledge_availability_service import (
        classify_document_availability,
    )

    return classify_document_availability(conn, document_id)


def _source_run_failed(source_run: dict[str, Any] | None) -> bool:
    """Whether the 原文 run itself is stuck, as opposed to still working."""
    if not source_run:
        return False
    return (
        str(source_run.get("status") or "") == "failed"
        or bool(source_run.get("needs_attention"))
        or str(source_run.get("stage") or "") == "source_index_failed"
    )


CREATED_AT_SOURCE_MANIFEST = "manifest"
CREATED_AT_SOURCE_DOCUMENT_FALLBACK = "document_fallback"

# The one place a projection may drop a single document without failing the page.
PROJECTION_STATE_READY = "ready"
PROJECTION_STATE_UNAVAILABLE = "unavailable"

LIBRARY_PROJECTION_MAX_DOCUMENT_IDS = 100

# Ordered by what a person has to do about it. A document may hold several
# unfinished targets at once, and the library row can only name one, so 需要处理
# outranks 等待审核 outranks 进行中 — never the other way round, which would hide
# a failed target behind a running one.
_LATEST_TARGET_TAB_PRIORITY = (QUEUE_TAB_ATTENTION, QUEUE_TAB_REVIEW, QUEUE_TAB_RUNNING)


def _task_created_at(
    run: dict[str, Any] | None, document: dict[str, Any]
) -> tuple[str, str]:
    """Real creation time plus where it came from.

    `updated_at` is never used here. A manifest that recorded `created_at` is the
    truth; anything else falls back to the document row and says so, because a
    task detail claiming a creation time it does not have is exactly the kind of
    invented fact the queue is not allowed to render.
    """
    manifest_created_at = str((run or {}).get("created_at") or "").strip()
    if manifest_created_at:
        return manifest_created_at, CREATED_AT_SOURCE_MANIFEST
    return str(document.get("created_at") or ""), CREATED_AT_SOURCE_DOCUMENT_FALLBACK


def _document_snapshot(
    conn: Any,
    document: dict[str, Any],
    *,
    document_runs: list[dict[str, Any]],
    results: list[dict[str, Any]],
    merge_refs: dict[str, Any] | None,
) -> dict[str, Any]:
    """One document's queue rows and target summary, from one set of judgements.

    Both `/workspace` and the library projection read this. Two implementations of
    "is this document's 原文 a task?" would let the two surfaces disagree about the
    same run, which is precisely the split this function exists to prevent.
    """
    document_id = str(document["document_id"])
    try:
        source_identity: dict[str, Any] | None = resolve_current_source_run(conn, document_id)
    except ValueError:
        source_identity = None

    tasks: list[dict[str, Any]] = []
    # 原文 is a task only while it cannot answer — judged by the same predicate
    # the library uses for 具备文档知识, so a document cannot fall through both
    # surfaces.
    availability_state, availability_reason = _document_availability(conn, document_id)
    if availability_state != "available":
        source_run = next(
            (row for row in document_runs if row.get("run_kind") == "source_ingest"),
            None,
        )
        # The tab comes from *why* chat refused, not from the source run's own
        # status. A published version whose collection, coverage, consumable
        # items or KB projection went bad leaves the source run sitting at
        # `source_ready`; deriving the tab from that would file an unactionable
        # problem under 进行中 and have the page poll every 5s for a background
        # job that does not exist.
        stalled = availability_state == AVAILABILITY_FAILED or _source_run_failed(source_run)
        created_at, created_at_source = _task_created_at(source_run, document)
        tasks.append(
            {
                "task_kind": "source",
                "document_id": document_id,
                "document_title": document.get("title"),
                "run_id": str((source_run or {}).get("run_id") or "") or None,
                "queue_tab": QUEUE_TAB_ATTENTION if stalled else QUEUE_TAB_RUNNING,
                # Carry the resolver's own reason so the row can say what is
                # actually wrong instead of always claiming 原文构建中.
                "queue_reason": availability_reason or ("source_index_failed" if stalled else "source_building"),
                "stage": str((source_run or {}).get("stage") or "prepared"),
                "progress_percent": int((source_run or {}).get("progress_percent") or 0),
                "objective_text": None,
                "updated_at": str((source_run or {}).get("updated_at") or document.get("updated_at") or ""),
                "created_at": created_at,
                "created_at_source": created_at_source,
            }
        )

    derivations = [row for row in document_runs if row.get("run_kind") == "targeted_derivation"]
    # Read-only: the anchor rule is applied by the single-document workspace,
    # not here, so the queue never writes while rendering a list.
    projection = build_document_target_projection(
        runs=derivations,
        results=results,
        source=source_identity,
        merge_refs=merge_refs,
    )
    for pair in projection["pairs"]:
        tab = _queue_tab_for_target(str(pair["status"]))
        if tab is None:
            continue
        run = pair["run"]
        created_at, created_at_source = _task_created_at(run, document)
        tasks.append(
            {
                "task_kind": "target",
                "document_id": document_id,
                "document_title": document.get("title"),
                "run_id": str(run.get("run_id") or ""),
                "queue_tab": tab,
                "queue_reason": str(pair["status"]),
                "stage": str(run.get("stage") or ""),
                "progress_percent": int(run.get("progress_percent") or 0),
                "objective_text": str(run.get("objective_text") or ""),
                "updated_at": str(run.get("updated_at") or ""),
                "created_at": created_at,
                "created_at_source": created_at_source,
            }
        )

    return {
        "tasks": tasks,
        "target_summary": projection["target_summary"],
        "availability_state": availability_state,
        "availability_reason": availability_reason,
    }


def _workspace_snapshot(
    conn: Any,
    workbench_root: Path,
    *,
    projection_document_ids: list[str] | None = None,
) -> dict[str, Any]:
    """One workbench walk behind every cross-document read.

    `_scan_runs` is called exactly once per request here, and the same run /
    result / source judgements produce the public task list, the global counts and
    — for the document ids the library asked about — their target summaries.

    A single document whose projection blows up is dropped to
    `projection_state=unavailable` *only* when it was explicitly requested. The
    queue keeps failing loudly, because there a missing document is a missing row
    of work, not a degraded cell in a table.
    """
    runs = _scan_runs(workbench_root)
    runs_by_document: dict[str, list[dict[str, Any]]] = {}
    for row in runs:
        if row.get("document_id"):
            runs_by_document.setdefault(str(row["document_id"]), []).append(row)

    documents = fetch_all(
        conn,
        """SELECT d.document_id,d.title,d.source_authority,
                  v.version_id AS current_version_id,
                  d.source_document_id,d.created_at,d.updated_at,k.active_parse_run_id
             FROM distilled_documents d
             LEFT JOIN distilled_document_versions v
               ON v.document_id=d.document_id AND v.lifecycle_status='current'
             LEFT JOIN kb_documents k ON k.doc_id=d.source_document_id
            WHERE d.status='active'
            ORDER BY d.updated_at DESC,d.document_id""",
    )
    results_by_document = list_all_target_results(conn)
    requested = [str(value) for value in dict.fromkeys(projection_document_ids or [])]
    requested_set = set(requested)
    # One batched read for the whole page. Per-document `current_version_merge_refs`
    # here would be an N+1 hidden behind a table render.
    merge_refs_by_document = (
        current_version_merge_refs_by_document(conn, requested) if requested else {}
    )
    limitations_by_run = _batch_structure_limitations(
        conn,
        [str(row.get("active_parse_run_id") or "") for row in documents if str(row.get("document_id") or "") in requested_set],
    )

    tasks: list[dict[str, Any]] = []
    projections: dict[str, dict[str, Any]] = {}
    for document in documents:
        document_id = str(document["document_id"])
        wanted = document_id in requested_set
        try:
            snapshot = _document_snapshot(
                conn,
                document,
                document_runs=list(runs_by_document.get(document_id) or []),
                results=results_by_document.get(document_id) or [],
                merge_refs=merge_refs_by_document.get(document_id) if wanted else None,
            )
        except Exception:  # noqa: BLE001 - one bad document must not blank the table
            if not wanted:
                raise
            projections[document_id] = {
                "target_summary": None,
                "source_task": None,
                "latest_target_task": None,
                "source_qa": None,
                "organization": None,
                "projection_state": PROJECTION_STATE_UNAVAILABLE,
            }
            continue
        tasks.extend(snapshot["tasks"])
        if wanted:
            target_summary = snapshot["target_summary"]
            parse_run_id = str(document.get("active_parse_run_id") or "") or None
            structural_limitations = (
                limitations_by_run.get(str(parse_run_id), [])
                if parse_run_id
                else ["structure_capabilities_unknown"]
            )
            availability_state = str(snapshot.get("availability_state") or "failed")
            source_state = source_qa_state_for_availability(
                availability_state,
                structural_limitations,
            )
            projections[document_id] = {
                "target_summary": target_summary,
                "source_task": _source_task_of(snapshot["tasks"]),
                "latest_target_task": _latest_target_task_of(snapshot["tasks"]),
                "source_qa": {
                    "state": source_state,
                    "document_id": document_id,
                    "source_document_id": document.get("source_document_id"),
                    "parse_run_id": parse_run_id,
                    "limitations": structural_limitations,
                    "reason": snapshot.get("availability_reason"),
                },
                "organization": {
                    "headline_state": organization_headline_state(
                        target_summary,
                        current_version_id=document.get("current_version_id"),
                    ),
                    "target_summary": target_summary,
                    "current_version_id": document.get("current_version_id"),
                },
                "projection_state": PROJECTION_STATE_READY,
            }

    tasks.sort(key=lambda row: (str(row.get("updated_at") or ""), str(row.get("run_id") or "")), reverse=True)
    counts = {tab: sum(1 for row in tasks if row["queue_tab"] == tab) for tab in QUEUE_TABS}
    return {
        "tasks": tasks,
        "counts": counts,
        "total": len(tasks),
        "documents": projections,
    }


def _source_task_of(tasks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """This document's own unfinished 原文 task, if it has one."""
    return next((row for row in tasks if row["task_kind"] == "source"), None)


def _latest_target_task_of(tasks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one unfinished target the library row is allowed to name.

    Chosen from the queue's own eligibility, never re-derived: a saved target is
    already absent from `tasks`, so it can never be dressed back up as work in
    progress. Within the same tab, the most recently touched one wins.
    """
    targets = [row for row in tasks if row["task_kind"] == "target"]
    if not targets:
        return None
    return min(
        targets,
        key=lambda row: (
            _LATEST_TARGET_TAB_PRIORITY.index(row["queue_tab"])
            if row["queue_tab"] in _LATEST_TARGET_TAB_PRIORITY
            else len(_LATEST_TARGET_TAB_PRIORITY),
            # Newest first inside a tab; string dates are ISO, so reversing the
            # comparison is enough and no parsing is needed.
            _descending(str(row.get("updated_at") or "")),
            str(row.get("run_id") or ""),
        ),
    )


class _descending:
    """Sort one string field in reverse inside an otherwise ascending key."""

    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        self.value = value

    def __lt__(self, other: "_descending") -> bool:
        return self.value > other.value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _descending) and self.value == other.value


def list_workspace_tasks(conn: Any, workbench_root: Path) -> dict[str, Any]:
    """Unfinished work only — one row per task, never per document.

    This backs `/document-distillation`, which is a queue rather than a document
    index. A document that is fully answerable with every target saved produces
    no rows at all; it belongs to the library. Deliberately *not* returned:
    completed documents, a full document list, and any result payload.

    It also does not close stale state. The global queue no longer walks finished
    documents, so anchor drift is converged lazily by the single-document
    workspace, save-result and merge preview instead.
    """
    snapshot = _workspace_snapshot(conn, workbench_root)
    return {
        "tasks": snapshot["tasks"],
        "counts": snapshot["counts"],
        "total": snapshot["total"],
    }


def build_library_projection(
    conn: Any, workbench_root: Path, document_ids: list[str]
) -> dict[str, Any]:
    """The 资料库 file table's read-only 文档知识 column, plus the 管理 counts.

    Deliberately payload-free: target *counts* and the two task identities the row
    needs, never `result_items_json`, never a candidate, never a review decision.
    A document id that is unknown, inactive or not requested simply does not
    appear — the library never learns about a document from this endpoint that it
    could not already see.
    """
    requested = [
        str(value).strip()
        for value in dict.fromkeys(document_ids or [])
        if str(value or "").strip()
    ]
    snapshot = _workspace_snapshot(conn, workbench_root, projection_document_ids=requested)
    return {
        "activity": {
            "running_count": int(snapshot["counts"].get(QUEUE_TAB_RUNNING) or 0),
            "review_pending_count": int(snapshot["counts"].get(QUEUE_TAB_REVIEW) or 0),
            "attention_count": int(snapshot["counts"].get(QUEUE_TAB_ATTENTION) or 0),
            "total_count": int(snapshot.get("total") or 0),
        },
        "documents": snapshot["documents"],
    }


def scan_unfinished_task_counts(conn: Any, workbench_root: Path) -> dict[str, Any]:
    """The 资料库 entry chip: how much unfinished work exists, by queue tab.

    Counts *tasks*, matching what `/document-distillation` shows. Counting
    documents or saved results instead is what let the chip claim work on a
    document whose targets were all saved — the number the user clicked through
    on had no corresponding row in the queue.
    """
    queue = list_workspace_tasks(conn, workbench_root)
    counts = queue["counts"]
    return {
        "running_count": int(counts.get(QUEUE_TAB_RUNNING) or 0),
        "review_pending_count": int(counts.get(QUEUE_TAB_REVIEW) or 0),
        "attention_count": int(counts.get(QUEUE_TAB_ATTENTION) or 0),
        "total_count": int(queue.get("total") or 0),
    }


def scan_target_activity_counts(conn: Any, workbench_root: Path) -> dict[str, Any]:
    """Admin activity counts for the 资料库 entry: *target* counts, not documents.

    Deliberately a separate, tiny read. Pulling the whole workspace list to
    render one chip is what made an unrelated page depend on the document list.
    """
    runs = [row for row in _scan_runs(workbench_root) if row.get("run_kind") == "targeted_derivation"]
    documents = {
        str(row["document_id"])
        for row in fetch_all(conn, "SELECT document_id FROM distilled_documents WHERE status='active'")
    }
    results_by_document = list_all_target_results(conn)
    running = prepared = review_pending = saved = stale = failed = 0
    document_ids: set[str] = set()
    for document_id in sorted(documents):
        document_runs = [row for row in runs if str(row.get("document_id") or "") == document_id]
        if not document_runs and document_id not in results_by_document:
            continue
        try:
            source: dict[str, Any] | None = resolve_current_source_run(conn, document_id)
        except ValueError:
            source = None
        results = results_by_document.get(document_id) or []
        projection = build_document_target_projection(
            runs=document_runs, results=results, source=source, merge_refs=None
        )
        summary = projection["target_summary"]
        running += int(summary["running_count"])
        prepared += int(summary["prepared_count"])
        review_pending += int(summary["review_pending_count"])
        saved += int(summary["saved_count"])
        stale += int(summary["stale_count"])
        failed += int(summary["failed_count"])
        if int(summary["running_count"]):
            document_ids.add(document_id)
    return {
        "running_count": running,
        "prepared_count": prepared,
        "review_pending_count": review_pending,
        "saved_count": saved,
        "stale_count": stale,
        "failed_count": failed,
        "running_document_count": len(document_ids),
    }


def list_document_remediation_cases(conn: Any, document_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """SELECT c.* FROM document_distillation_remediation_cases c
           JOIN distilled_document_versions v ON v.version_id=c.version_id
           WHERE v.document_id=%s
           ORDER BY c.created_at DESC,c.case_id""",
        (document_id,),
    )


# ─── document-scoped exact 原文 recovery ─────────────────────────────
#
# One read-only helper answers "may this document's own 原文 run be re-enqueued?"
# for both the workspace projection and the document-scoped retry endpoint. Two
# implementations of that question would be one too many: the page would offer a
# 重试 button the endpoint then refuses, or worse, the reverse.
#
# The only input is a `document_id`. A client-supplied run id is never a source of
# truth here — it is precisely what would let a caller retry someone else's run —
# and neither is `file_sha256`: a byte-identical re-upload under another owner is
# a different document with its own parse, and inheriting it is the failure mode
# the exact-binding resolver already refuses as `identity_unproven`.

SOURCE_READINESS_READY = "ready"
SOURCE_READINESS_UNAVAILABLE = "unavailable"

SOURCE_REASON_READY = "ready"
SOURCE_REASON_RUN_NOT_READY = "source_run_not_ready"
SOURCE_REASON_INDEX_UNAVAILABLE = "document_source_index_unavailable"

# `targeted_derivation` runs work *over* an established source and can never be
# the source run. Manifests written before `run_kind` existed read back as
# `legacy_full`; those count only when they carry explicit source-file evidence.
_SOURCE_RUN_KINDS = {"source_ingest", "legacy_full"}


def _no_recovery(document_id: str, reason: str, *, run_id: str | None = None) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "retryable": False,
        "run_id": run_id,
        "reason": reason,
        "run_state": None,
    }


def _exact_source_run_candidates(
    document_id: str, runs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    candidates = [
        run
        for run in runs
        if str(run.get("document_id") or "") == str(document_id)
        and run.get("run_kind") in _SOURCE_RUN_KINDS
        and str(run.get("source_file_id") or "").strip()
        and str(run.get("run_id") or "").strip()
    ]
    return sorted(
        candidates,
        key=lambda run: (str(run.get("updated_at") or ""), str(run.get("run_id") or "")),
        reverse=True,
    )


def resolve_document_source_recovery(
    conn: Any,
    workbench_root: Path,
    document_id: str,
    *,
    runs: list[dict[str, Any]] | None = None,
    document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Whether *this* document's own 原文 run may be re-enqueued, and which run.

    Returns ``{document_id, retryable, run_id, reason, run_state}``. ``retryable``
    is true only when a single run manifest proves, field by field, that it is
    this document's source run:

    ``document_id`` + ``source_file_id`` + ``owner`` + ``source_authority`` +
    ``logical_source_key`` must all agree with the ``distilled_documents`` and
    ``files`` rows, and any existing ``document_parse_runs`` row must name the
    same file. Anything unproven fails closed — a document with no manifest, a
    manifest that has drifted from its document row, a file owned by someone
    else, or a terminally blocked run are all "not retryable", never "probably
    fine".

    Read-only by construction: no Redis, no writes, no job creation. Liveness is
    ARQ's answer and belongs to the retry endpoint, so a persisted
    ``queued``/``parsing`` stage is reported as retryable
    (``needs_verification``) and `enqueue_document_distillation` decides whether
    that job is actually still alive.
    """
    if document is None:
        document = fetch_one(
            conn, "SELECT * FROM distilled_documents WHERE document_id=%s", (document_id,)
        )
    if not document:
        return _no_recovery(document_id, "distilled_document_not_found")
    if str(document.get("status") or "") != "active":
        return _no_recovery(document_id, "distilled_document_inactive")

    # An existing current source is never recovered by re-ingesting: an empty
    # slice index is `/source-index/retry`'s job, and a readable one needs
    # nothing at all. Re-parsing here would throw away a good parse.
    try:
        current_source = resolve_current_source_run(conn, document_id)
    except ValueError:
        pass
    else:
        if _source_is_answerable(current_source):
            return _no_recovery(document_id, "current_source_available")
        return _no_recovery(document_id, "document_source_index_unavailable")

    scanned = _scan_runs(workbench_root) if runs is None else runs
    candidates = _exact_source_run_candidates(document_id, scanned)
    if not candidates:
        return _no_recovery(document_id, "no_exact_source_run")
    source_file_ids = {str(run.get("source_file_id")) for run in candidates}
    if len(source_file_ids) > 1:
        # Two manifests claiming this document with different files: which one is
        # "the" source is exactly what is unproven.
        return _no_recovery(document_id, "ambiguous_source_run")

    run = candidates[0]
    run_id = str(run.get("run_id"))
    source_file_id = str(run.get("source_file_id"))

    file_row = fetch_one(conn, "SELECT * FROM files WHERE file_id=%s", (source_file_id,))
    if not file_row:
        return _no_recovery(document_id, "source_file_not_found", run_id=run_id)
    if str(file_row.get("owner_user_id") or "") != str(document.get("owner_user_id") or ""):
        return _no_recovery(document_id, "source_file_owner_mismatch", run_id=run_id)
    if str(file_row.get("lifecycle_status") or "") != "active":
        return _no_recovery(document_id, "source_file_inactive", run_id=run_id)

    # The manifest and the document row must still describe the same source. A
    # manifest claiming another authority or logical key has diverged from the
    # document it points at; re-enqueuing on top of that would let the drifted
    # manifest re-point an existing document's source.
    for manifest_value, document_value in (
        (run.get("source_authority"), document.get("source_authority")),
        (run.get("logical_source_key"), document.get("logical_source_key")),
    ):
        if not str(manifest_value or "").strip() or str(manifest_value) != str(
            document_value or ""
        ):
            return _no_recovery(document_id, "binding_drift", run_id=run_id)

    # A parse row is the database's own record of which file this document was
    # parsed from. If one exists and names another file, the manifest is not the
    # binding it claims to be.
    for row in fetch_all(
        conn,
        "SELECT DISTINCT source_file_id FROM document_parse_runs WHERE document_id=%s",
        (document_id,),
    ):
        bound = str(row.get("source_file_id") or "").strip()
        if bound and bound != source_file_id:
            return _no_recovery(document_id, "binding_drift", run_id=run_id)

    try:
        state = redacted_status(workbench_root / run_id)
    except (DocumentDistillationError, OSError, ValueError, json.JSONDecodeError):
        # No readable artifacts left to retry. Creating a replacement run is a
        # different, write-side decision and never happens on this path.
        return _no_recovery(document_id, "run_artifacts_missing", run_id=run_id)

    stage = str(state.get("stage") or run.get("stage") or "")
    job_id = str(state.get("job_id") or "")
    if stage in ACTIVE_STAGES:
        run_state = "needs_verification"
    elif stage == "prepared":
        run_state = "prepared_no_job" if not job_id else "needs_verification"
    elif stage == "orphaned_job":
        run_state = "orphaned_job"
    elif stage == ENQUEUE_UNKNOWN_STAGE:
        # An enqueue whose outcome Redis could neither confirm nor deny. It is
        # recoverable, but only through the retry endpoint, which re-checks the
        # preserved job id first — never by incrementing the attempt blindly.
        run_state = ENQUEUE_UNKNOWN_STAGE
    elif stage == "failed" and state.get("retryable"):
        run_state = "retryable_failed"
    else:
        # Blocked, non-retryable, or reporting success the database does not
        # corroborate. Re-enqueuing would bump the attempt and overwrite the
        # terminal stage that explains what went wrong.
        return _no_recovery(document_id, "terminal_not_recoverable", run_id=run_id)

    return {
        "document_id": document_id,
        "retryable": True,
        "run_id": run_id,
        "reason": "recoverable_source_run",
        "run_state": run_state,
    }


def _source_readiness_projection(
    conn: Any,
    workbench_root: Path,
    document_id: str,
    *,
    document: dict[str, Any],
    current_source: dict[str, Any] | None,
    runs: list[dict[str, Any]],
) -> dict[str, Any]:
    """What the single-document page is allowed to mount, and what it may offer.

    `source_run` is a historical processing record, so the page must not derive
    "可以重试" from its existence; `source_run_retryable` comes from the same
    exact-recovery helper the retry endpoint enforces.
    """
    if current_source is not None:
        if _source_is_answerable(current_source):
            return {
                "source_readiness": SOURCE_READINESS_READY,
                "source_reason": SOURCE_REASON_READY,
                "source_run_retryable": False,
            }
        # A successful parse whose 原文 index is empty is repaired by
        # `/source-index/retry`, never by another OCR/source ingest.
        return {
            "source_readiness": SOURCE_READINESS_UNAVAILABLE,
            "source_reason": SOURCE_REASON_INDEX_UNAVAILABLE,
            "source_run_retryable": False,
        }
    recovery = resolve_document_source_recovery(
        conn, workbench_root, document_id, runs=runs, document=document
    )
    return {
        "source_readiness": SOURCE_READINESS_UNAVAILABLE,
        "source_reason": SOURCE_REASON_RUN_NOT_READY,
        "source_run_retryable": bool(recovery["retryable"]),
    }


def get_document_workspace(conn: Any, document_id: str, workbench_root: Path) -> dict[str, Any]:
    document = fetch_one(conn, "SELECT * FROM distilled_documents WHERE document_id=%s", (document_id,))
    if not document:
        raise ValueError("distilled_document_not_found")
    versions = list_versions(conn, document_id)
    runs = [row for row in _scan_runs(workbench_root) if row.get("document_id") == document_id]
    version_run_ids = {str(row.get("run_id") or "") for row in versions}
    known = {str(row["run_id"]): row for row in runs}
    for run_id in version_run_ids:
        if run_id and run_id not in known:
            run_dir = (workbench_root / run_id).resolve()
            try:
                run_dir.relative_to(workbench_root.resolve())
                if run_dir.is_dir() and not run_dir.is_symlink():
                    known[run_id] = _read_run(run_dir)
            except (OSError, ValueError, DocumentDistillationError, json.JSONDecodeError):
                continue
    ordered_runs = sorted(known.values(), key=lambda row: (str(row.get("updated_at") or ""), str(row["run_id"])), reverse=True)
    try:
        current_source = resolve_current_source_run(conn, document_id)
    except ValueError:
        current_source = None
    source_run = next(
        (
            row
            for row in ordered_runs
            if row.get("run_kind") == "source_ingest"
        ),
        None,
    )
    if source_run is None:
        source_run = next(
            (
                row
                for row in ordered_runs
                if current_source
                and row.get("run_id") == current_source.get("source_run_id")
            ),
            None,
        )
    if source_run is None:
        source_run = next(
            (
                row
                for row in ordered_runs
                if row.get("run_kind") != "targeted_derivation"
            ),
            None,
        )
    source_run = _current_source_projection(source_run, current_source)
    derivations = [
        row for row in ordered_runs if row.get("run_kind") == "targeted_derivation"
    ]
    current = next(
        (row for row in versions if row.get("lifecycle_status") == "current"),
        None,
    )
    current_run_id = str((current or {}).get("run_id") or "")
    merge_refs = current_version_merge_refs(conn, document_id)
    raw_results = fetch_all(
        conn,
        "SELECT * FROM document_target_results WHERE document_id=%s ORDER BY updated_at DESC,target_result_id",
        (document_id,),
    )
    results, newly_staled = apply_source_anchor_rule(
        conn, results=raw_results, source=current_source
    )
    projection = build_document_target_projection(
        runs=derivations, results=results, source=current_source, merge_refs=merge_refs
    )
    # Execution/recovery still occupies one serial slot; a saved or reviewable
    # target does not. `source_stale` is deliberately not in this set.
    active_derivations = [
        pair["run"] for pair in projection["pairs"] if pair["status"] in {"prepared", "running", "failed"}
    ]
    derivation_run = (
        active_derivations[0]
        if active_derivations
        else derivations[0]
        if derivations
        else None
    )
    active_run = derivation_run or source_run
    cases = list_document_remediation_cases(conn, document_id)
    return {
        "document": document,
        "current_version": current,
        "current_version_merge": merge_refs,
        "versions": versions,
        "runs": ordered_runs,
        "active_run": active_run,
        "source_run": source_run,
        "current_source": current_source,
        # The unit of the review workbench: what the pipeline did *and* whether a
        # person saved it. `derivation_run` stays only as a compatibility
        # projection of the one execution slot.
        "derivation_run": derivation_run,
        "targets": projection["pairs"],
        "target_summary": projection["target_summary"],
        "updated_since_current_target_result_ids": projection[
            "updated_since_current_target_result_ids"
        ],
        "staled_target_runs": [
            {"run_id": run_id, "document_id": document_id} for run_id in newly_staled
        ],
        **_source_readiness_projection(
            conn,
            workbench_root,
            document_id,
            document=document,
            current_source=current_source,
            runs=ordered_runs,
        ),
        "chat_status": (
            "ready" if _source_is_answerable(current_source) else "source_index_failed"
        ),
        "source_status": (
            "processing"
            if source_run
            and source_run.get("stage") in {"prepared", "queued", "parsing"}
            else "ready"
            if _source_is_answerable(current_source)
            else "failed"
        ),
        "remediation_cases": cases,
        "current_task": _task_label(active_run or {}, len([row for row in cases if row.get("status") not in {"resolved", "dismissed"}])),
    }


def _source_is_answerable(source_identity: dict[str, Any] | None) -> bool:
    """Can 问文档 read this document's source text right now?

    Two eras have to answer this correctly during the migration window:

    * a document that has been rebuilt answers from the canonical KB projection
      of its *active* parse run — it has no `document_source` chunks at all, so
      counting those would report a converged document as broken;
    * a document that has not been rebuilt still answers from its legacy
      `document_source` chunks.
    """
    identity = source_identity or {}
    if identity.get("canonical_source_ready"):
        return True
    return int(identity.get("source_chunk_count") or 0) > 0


# ─── 资料库文件 → 文档知识 relationship ──────────────────────────────
#
# Exact bindings and content-identity candidates are deliberately kept apart.
# Only an exact binding proves that *this* file_id belongs to a document; a
# matching content hash merely proves some document was registered under the
# same owner/authority/logical key.


def _exact_document_bindings(
    conn: Any, workbench_root: Path, file_id: str
) -> dict[str, dict[str, Any]]:
    """Document ids that this exact ``file_id`` is bound to, with their evidence.

    Three sources count during the migration window:

    * a legacy parse row or run manifest whose ``document_id`` names the
      workbench document;
    * a canonical ``distilled_documents.source_document_id`` pointing at the
      KB document whose ``source_file_id`` is this exact file; and
    * the canonical parse row itself, which deliberately leaves the legacy
      ``document_id`` column empty.

    The canonical document link is the durable binding. A parse row only appears
    once the document has actually been parsed, so the run manifest is still the
    *only* evidence during the legacy initial-intake and queued-new-version
    window.

    ``targeted_derivation`` runs are excluded because they are derivation work
    over an already-established source, not a source binding. Manifests written
    before ``run_kind`` existed carry no key at all and are read back as
    ``legacy_full``; those are real source bindings and must be honoured.
    """
    bindings: dict[str, dict[str, Any]] = {}
    for row in fetch_all(
        conn,
        "SELECT DISTINCT document_id FROM document_parse_runs WHERE source_file_id=%s",
        (file_id,),
    ):
        document_id = str(row.get("document_id") or "")
        if document_id:
            bindings.setdefault(document_id, {"document_id": document_id, "run": None})

    # Canonical ingest stores the source ownership on the KB document and the
    # workbench document points to it through ``source_document_id``. Its parse
    # row intentionally has no legacy ``document_id``, so the legacy query above
    # cannot discover this exact file→workbench binding. Resolve through the
    # canonical KB document instead of falling back to a content-hash candidate.
    for row in fetch_all(
        conn,
        """SELECT DISTINCT d.document_id
             FROM distilled_documents d
             JOIN kb_documents k ON k.doc_id = d.source_document_id
            WHERE d.status = 'active'
              AND k.source_file_id = %s
              AND NULLIF(BTRIM(COALESCE(d.source_document_id, '')), '') IS NOT NULL""",
        (file_id,),
    ):
        document_id = str(row.get("document_id") or "")
        if document_id:
            bindings.setdefault(document_id, {"document_id": document_id, "run": None})

    for run in _scan_runs(workbench_root):
        if str(run.get("source_file_id") or "") != str(file_id):
            continue
        if run.get("run_kind") == "targeted_derivation":
            continue
        document_id = str(run.get("document_id") or "")
        if not document_id:
            continue
        bindings.setdefault(document_id, {"document_id": document_id, "run": None})
        bindings[document_id]["run"] = run
    return bindings


def _identity_candidates(
    conn: Any, file_id: str, owner_user_id: str
) -> list[dict[str, Any]]:
    """Documents sharing this file's content identity, across every authority.

    Authority is deliberately *not* filtered in SQL: the caller needs to see a
    rival authority holding the same content in order to refuse recovery.
    """
    file_row = fetch_one(
        conn, "SELECT file_sha256 FROM files WHERE file_id=%s", (file_id,)
    )
    logical_source_key = f"source-file:{(file_row or {}).get('file_sha256') or file_id}"
    return list(
        fetch_all(
            conn,
            """SELECT * FROM distilled_documents
               WHERE owner_user_id=%s AND logical_source_key=%s AND status='active'""",
            (owner_user_id, logical_source_key),
        )
    )


def _document_has_exact_binding(
    conn: Any, workbench_root: Path, document_id: str
) -> bool:
    """Whether any file is already exactly bound to this document."""
    if fetch_all(
        conn,
        "SELECT parse_run_id FROM document_parse_runs WHERE document_id=%s LIMIT 1",
        (document_id,),
    ):
        return True
    return any(
        str(run.get("document_id") or "") == str(document_id)
        and run.get("run_kind") != "targeted_derivation"
        and str(run.get("source_file_id") or "")
        for run in _scan_runs(workbench_root)
    )


def resolve_document_knowledge_for_file(
    conn: Any,
    workbench_root: Path,
    *,
    file_id: str,
    owner_user_id: str,
    source_authority: str | None = None,
) -> dict[str, Any]:
    exact = _exact_document_bindings(conn, workbench_root, file_id)
    candidates = _identity_candidates(conn, file_id, owner_user_id)
    result = {
        "relationship_status": "unlinked",
        "document_id": None,
        "run_id": None,
        "run_state": None,
        "exact_document_count": len(exact),
        "hash_candidate_count": len(candidates),
    }
    if not exact:
        if not candidates:
            return result
        # Only a content-hash lead from here on. Anything that cannot be proven
        # to be *this* file's document fails closed rather than guessing.
        if not source_authority:
            return {**result, "relationship_status": "identity_unproven"}
        matching = [
            row
            for row in candidates
            if str(row.get("source_authority") or "") == str(source_authority)
        ]
        if len(matching) != 1 or len(candidates) != 1:
            return {**result, "relationship_status": "identity_unproven"}
        candidate_id = str(matching[0]["document_id"])
        if _document_has_exact_binding(conn, workbench_root, candidate_id):
            return {**result, "relationship_status": "identity_unproven"}
        return {
            **result,
            "relationship_status": "identity_only_orphan",
            "document_id": candidate_id,
        }

    owned: list[dict[str, Any]] = []
    for document_id, binding in exact.items():
        document = fetch_one(
            conn,
            "SELECT * FROM distilled_documents WHERE document_id=%s",
            (document_id,),
        )
        if (
            not document
            or document.get("status") != "active"
            or str(document.get("owner_user_id") or "") != str(owner_user_id)
        ):
            # Binding drift or a cross-owner document: never pick one of them.
            return {**result, "relationship_status": "ambiguous"}

        # The manifest and the document row must still describe the same source.
        # A manifest claiming a different authority or logical key than the
        # document it points at means the two records have diverged; acting on it
        # would let a drifted manifest re-point an existing document's source.
        run = binding.get("run") or {}
        for manifest_value, document_value in (
            (run.get("source_authority"), document.get("source_authority")),
            (run.get("logical_source_key"), document.get("logical_source_key")),
        ):
            if manifest_value and str(manifest_value) != str(document_value or ""):
                return {
                    **result,
                    "relationship_status": "ambiguous",
                    "run_state": "binding_drift",
                }
        owned.append(binding)
    if len(owned) > 1:
        return {**result, "relationship_status": "ambiguous"}

    document_id = str(owned[0]["document_id"])
    try:
        source = resolve_current_source_run(conn, document_id)
    except ValueError:
        source = None
    if source and int(source.get("source_chunk_count") or 0) > 0:
        return {**result, "relationship_status": "ready", "document_id": document_id}

    run = owned[0].get("run") or {}
    run_id = str(run.get("run_id") or "")
    if not run_id:
        # Bound by a parse row alone, and that parse is not usable. The document
        # exists and belongs to this file; recovery must rebuild its source
        # rather than send the user back to "建立文档知识".
        return {
            **result,
            "relationship_status": "recoverable_run",
            "document_id": document_id,
            "run_id": None,
            "run_state": "no_run_artifact",
        }
    try:
        state = redacted_status(workbench_root / run_id)
    except (DocumentDistillationError, OSError, ValueError, json.JSONDecodeError):
        state = {}
    stage = str(state.get("stage") or run.get("stage") or "")
    job_id = str(state.get("job_id") or "")
    if stage in ACTIVE_STAGES:
        # A persisted queued/running stage records intent, not liveness. Only
        # ARQ can prove the job exists, and this read-only path deliberately
        # does not touch Redis, so recovery must stay on the table.
        run_state = "needs_verification"
    elif stage == "prepared":
        run_state = "prepared_no_job" if not job_id else "needs_verification"
    elif stage == "orphaned_job":
        run_state = "orphaned_job"
    elif stage == ENQUEUE_UNKNOWN_STAGE:
        # Recoverable, not terminal: the retry endpoint re-checks the preserved
        # exact job id before it is allowed to create the next attempt.
        run_state = ENQUEUE_UNKNOWN_STAGE
    elif stage == "failed" and state.get("retryable"):
        run_state = "retryable_failed"
    else:
        # Blocked or non-retryable: still an established document owned by this
        # file. The user must be sent to the document to read why it failed —
        # never back to "建立文档知识", which would re-create it.
        run_state = "terminal_not_recoverable"
    return {
        **result,
        "relationship_status": "recoverable_run",
        "document_id": document_id,
        "run_id": run_id,
        "run_state": run_state,
    }
