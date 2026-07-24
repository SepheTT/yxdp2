#!/usr/bin/env python3
"""Read-only retrieval ablation for the Default Agent KB v2 long tail.

The experiment fixes one known failing prompt, one exact source quote, and one
permission-resolved corpus. It compares:

1. the historical Agent-generated retrieval queries;
2. the original user question;
3. a deterministic question-unit fanout capped at three queries.

It does not call an answer LLM and does not mutate PostgreSQL or Qdrant.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import fetch_all, get_conn  # noqa: E402
from app.retrieval.reranker import assert_reranker_ready, rerank  # noqa: E402
from app.services.default_agent_kb_scope_service import (  # noqa: E402
    MODE_ALL_READABLE_FORMAL_KB,
    resolve_default_agent_retrieval_scope,
)
from app.services.document_dual_layer_rag_service import (  # noqa: E402
    _v2_candidate_dedupe_key,
    canonicalize_extractive_text,
    retrieve_dual_layer_candidates_v2,
)


SCHEMA_VERSION = "yxdp2.default_agent_kb_retrieval_ablation.v1"
DEFAULT_HIT_RECEIPT = (
    ROOT / "tasks/default-agent-kb-grounding-v2-evidence/hit-final.json"
)
DEFAULT_PARTIAL_RECEIPT = (
    ROOT / "tasks/default-agent-kb-grounding-v2-evidence/partial-final.json"
)
DEFAULT_OUTPUT_JSON = (
    ROOT / "tasks/default-agent-kb-retrieval-ablation-2026-07-24.json"
)
DEFAULT_OUTPUT_MD = (
    ROOT / "tasks/default-agent-kb-retrieval-ablation-2026-07-24.md"
)
SOURCE_INSTRUCTION = "请只依据当前可读正式知识库或文献原文回答"


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected_object:{path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def split_question_units(question: str, *, limit: int = 3) -> list[str]:
    """Split a compound question without an LLM or domain-specific vocabulary."""

    text = canonicalize_extractive_text(question)
    text = re.sub(
        rf"[。；;，,\s]*{re.escape(SOURCE_INSTRUCTION)}[。！？!?]*$",
        "",
        text,
    ).strip()
    pieces = re.split(r"[？?；;。]+", text)
    units: list[str] = []
    seen: set[str] = set()
    for piece in pieces:
        unit = canonicalize_extractive_text(piece)
        unit = re.sub(r"^(?:并|同时|另外)?(?:请)?说明", "", unit).strip()
        unit = re.sub(r"^(?:并且|以及|还有)", "", unit).strip()
        if not unit or unit in seen:
            continue
        seen.add(unit)
        units.append(unit)
        if len(units) >= max(1, limit):
            break
    return units or [text]


def merge_candidate_sets(
    candidate_sets: Iterable[list[dict[str, Any]]],
    *,
    per_query_limit: int | None = None,
    max_total: int | None = None,
) -> list[dict[str, Any]]:
    """Round-robin query result sets with the production v2 dedupe identity."""

    bounded = [
        list(items)[:per_query_limit] if per_query_limit is not None else list(items)
        for items in candidate_sets
    ]
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    rank = 0
    while any(rank < len(items) for items in bounded):
        for items in bounded:
            if rank >= len(items):
                continue
            candidate = items[rank]
            key = _v2_candidate_dedupe_key(candidate)
            if key in seen:
                continue
            seen.add(key)
            merged.append(candidate)
            if max_total is not None and len(merged) >= max_total:
                return merged
        rank += 1
    return merged


def candidate_target_rank(
    candidates: list[dict[str, Any]],
    target_quote: str,
) -> int | None:
    target = canonicalize_extractive_text(target_quote)
    for index, candidate in enumerate(candidates, start=1):
        text = canonicalize_extractive_text(candidate.get("text"))
        if target and target in text:
            return index
    return None


def extract_target_quote(hit_receipt: dict[str, Any]) -> dict[str, Any]:
    citations: list[dict[str, Any]] = []
    for receipt in hit_receipt.get("receipts") or []:
        if not isinstance(receipt, dict) or receipt.get("passed") is not True:
            continue
        citations.extend(
            citation
            for citation in receipt.get("answer_citations") or []
            if isinstance(citation, dict) and citation.get("exact_quote")
        )
    if not citations:
        raise ValueError("no_passed_exact_quote_in_hit_receipt")
    counts = Counter(str(citation["exact_quote"]) for citation in citations)
    quote, count = counts.most_common(1)[0]
    citation = next(item for item in citations if str(item["exact_quote"]) == quote)
    return {
        "exact_quote": quote,
        "quote_hash": citation.get("quote_hash"),
        "source_chunk_id": citation.get("source_chunk_id"),
        "doc_title": citation.get("doc_title"),
        "page_no": citation.get("page_no"),
        "support_count": count,
        "passed_receipt_count": sum(
            1
            for receipt in hit_receipt.get("receipts") or []
            if isinstance(receipt, dict) and receipt.get("passed") is True
        ),
    }


def extract_planner_query(trace: dict[str, Any]) -> str:
    for step in trace.get("steps") or []:
        if not isinstance(step, dict) or step.get("tool") != "search_skill_kb":
            continue
        query = str((step.get("args") or {}).get("query") or "").strip()
        if query:
            return query
    raise ValueError("search_skill_kb_query_missing")


def summarize_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    durations = [int(run["duration_ms"]) for run in runs]
    critical_paths = [int(run["parallel_lower_bound_ms"]) for run in runs]
    fast_hits = sum(run["fast_target_rank"] is not None for run in runs)
    full_hits = sum(run["full_target_rank"] is not None for run in runs)
    statuses = Counter(
        status
        for run in runs
        for status in run.get("query_embedding_statuses") or []
    )
    with_remote = [
        run
        for run in runs
        if "remote_ok" in (run.get("query_embedding_statuses") or [])
    ]
    without_remote = [
        run
        for run in runs
        if "remote_ok" not in (run.get("query_embedding_statuses") or [])
    ]

    def group_outcome(group: list[dict[str, Any]]) -> dict[str, int]:
        return {
            "runs": len(group),
            "fast_target_hits": sum(
                run["fast_target_rank"] is not None for run in group
            ),
            "full_target_hits": sum(
                run["full_target_rank"] is not None for run in group
            ),
        }

    return {
        "repeat": len(runs),
        "fast_target_hits": fast_hits,
        "fast_target_recall": round(fast_hits / len(runs), 4) if runs else 0.0,
        "full_target_hits": full_hits,
        "full_target_recall": round(full_hits / len(runs), 4) if runs else 0.0,
        "duration_ms": {
            "p50": round(statistics.median(durations)) if durations else None,
            "max": max(durations) if durations else None,
        },
        "parallel_lower_bound_ms": {
            "p50": round(statistics.median(critical_paths)) if critical_paths else None,
            "max": max(critical_paths) if critical_paths else None,
        },
        "query_embedding_statuses": dict(sorted(statuses.items())),
        "embedding_outcome": {
            "at_least_one_remote_ok": group_outcome(with_remote),
            "no_remote_ok": group_outcome(without_remote),
        },
        "runs": runs,
    }


def historical_target_recall(
    partial_receipt: dict[str, Any],
    target_quote: str,
) -> dict[str, Any]:
    target = canonicalize_extractive_text(target_quote)
    hits = 0
    total = 0
    for receipt in partial_receipt.get("receipts") or []:
        if not isinstance(receipt, dict):
            continue
        total += 1
        quotes = [
            canonicalize_extractive_text(citation.get("exact_quote"))
            for citation in receipt.get("answer_citations") or []
            if isinstance(citation, dict)
        ]
        if target in quotes:
            hits += 1
    return {
        "repeat": total,
        "answer_target_hits": hits,
        "answer_target_recall": round(hits / total, 4) if total else 0.0,
    }


def choose_query_strategy(
    *,
    original: dict[str, Any],
    fanout: dict[str, Any],
    historical: dict[str, Any],
) -> dict[str, Any]:
    """Choose the smallest query strategy that closes the reproduced miss."""

    historical_recall = float(historical.get("answer_target_recall") or 0.0)
    if (
        float(original.get("fast_target_recall") or 0.0) == 1.0
        and historical_recall < 1.0
    ):
        return {
            "status": "GO",
            "strategy": "original_question",
            "reason": "单次原始问题查询达到重复实验 100% fast-pool 召回，并关闭历史漏召回",
        }
    if (
        float(fanout.get("fast_target_recall") or 0.0) == 1.0
        and historical_recall < 1.0
    ):
        return {
            "status": "GO",
            "strategy": "question_unit_fanout",
            "reason": "三查询受限 fanout 达到重复实验 100% capped-pool 召回，并关闭历史漏召回",
        }
    return {
        "status": "NO_GO",
        "strategy": None,
        "reason": "三种确定性策略均未在复现问题上达到重复实验 100% fast/capped 召回",
    }


def _retrieval_once(
    conn: Any,
    *,
    query: str,
    scope: dict[str, list[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], int]:
    started = time.perf_counter()
    fast, full, meta = retrieve_dual_layer_candidates_v2(
        conn,
        query=query,
        scope=scope,
        top_k=12,
    )
    duration_ms = round((time.perf_counter() - started) * 1000)
    return fast, full, meta, duration_ms


def _single_query_run(
    conn: Any,
    *,
    query: str,
    scope: dict[str, list[str]],
    target_quote: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fast, full, meta, duration_ms = _retrieval_once(
        conn,
        query=query,
        scope=scope,
    )
    return {
        "queries": [query],
        "duration_ms": duration_ms,
        "parallel_lower_bound_ms": duration_ms,
        "fast_candidate_count": len(fast),
        "full_candidate_count": len(full),
        "fast_target_rank": candidate_target_rank(fast, target_quote),
        "full_target_rank": candidate_target_rank(full, target_quote),
        "query_embedding_statuses": [meta.get("query_embedding_status")],
        "retrieval_modes": [meta.get("retrieval_mode")],
        "adapter_timings_ms": [meta.get("adapter_timings_ms")],
    }, full


def _fanout_run(
    conn: Any,
    *,
    units: list[str],
    scope: dict[str, list[str]],
    target_quote: str,
    per_unit_limit: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fast_sets: list[list[dict[str, Any]]] = []
    full_sets: list[list[dict[str, Any]]] = []
    metas: list[dict[str, Any]] = []
    durations: list[int] = []
    for unit in units:
        fast, full, meta, duration_ms = _retrieval_once(
            conn,
            query=unit,
            scope=scope,
        )
        fast_sets.append(fast)
        full_sets.append(full)
        metas.append(meta)
        durations.append(duration_ms)
    capped = merge_candidate_sets(
        fast_sets,
        per_query_limit=per_unit_limit,
        max_total=per_unit_limit * len(units),
    )
    full_union = merge_candidate_sets(full_sets)
    return {
        "queries": units,
        "duration_ms": sum(durations),
        "parallel_lower_bound_ms": max(durations, default=0),
        "per_query_duration_ms": durations,
        "fast_candidate_count": len(capped),
        "full_candidate_count": len(full_union),
        "fast_target_rank": candidate_target_rank(capped, target_quote),
        "full_target_rank": candidate_target_rank(full_union, target_quote),
        "query_embedding_statuses": [
            meta.get("query_embedding_status") for meta in metas
        ],
        "retrieval_modes": [meta.get("retrieval_mode") for meta in metas],
        "adapter_timings_ms": [
            meta.get("adapter_timings_ms") for meta in metas
        ],
    }, full_union


def benchmark_reranker(
    *,
    query: str,
    candidates: list[dict[str, Any]],
    target_quote: str,
    repeats: int,
    sizes: tuple[int, ...] = (12, 18, 36),
) -> dict[str, Any]:
    status = assert_reranker_ready(load_model=True)
    warmup_ms: int | None = None
    if candidates:
        started = time.perf_counter()
        warmup = rerank(
            query,
            candidates[:1],
            top_k=1,
            score_key="_ablation_rerank_score",
        )
        warmup_ms = round((time.perf_counter() - started) * 1000)
        if warmup and "_ablation_rerank_score" not in warmup[0]:
            raise RuntimeError("reranker_warmup_did_not_score")

    measurements: list[dict[str, Any]] = []
    for size in sizes:
        if len(candidates) < size:
            continue
        subset = candidates[:size]
        durations: list[int] = []
        output_ranks: list[int | None] = []
        for _ in range(max(1, repeats)):
            started = time.perf_counter()
            output = rerank(
                query,
                subset,
                top_k=12,
                score_key="_ablation_rerank_score",
            )
            durations.append(round((time.perf_counter() - started) * 1000))
            if output and any(
                "_ablation_rerank_score" not in item for item in output
            ):
                raise RuntimeError("reranker_measurement_did_not_score")
            output_ranks.append(candidate_target_rank(output, target_quote))
        measurements.append(
            {
                "input_count": size,
                "input_target_rank": candidate_target_rank(subset, target_quote),
                "output_target_ranks": output_ranks,
                "output_target_retained_all": all(
                    rank is not None for rank in output_ranks
                ),
                "duration_ms": {
                    "values": durations,
                    "p50": round(statistics.median(durations)),
                    "max": max(durations),
                },
            }
        )

    baseline = next(
        (item for item in measurements if item["input_count"] == 36),
        None,
    )
    eligible: list[dict[str, Any]] = []
    if baseline and int(baseline["duration_ms"]["p50"]) > 0:
        baseline_p50 = int(baseline["duration_ms"]["p50"])
        for item in measurements:
            item["p50_reduction_vs_36"] = round(
                1.0 - int(item["duration_ms"]["p50"]) / baseline_p50,
                4,
            )
            if (
                item["input_count"] < 36
                and item["input_target_rank"] is not None
                and item["output_target_retained_all"]
                and item["p50_reduction_vs_36"] >= 0.30
            ):
                eligible.append(item)
    selected = min(eligible, key=lambda item: item["input_count"], default=None)
    return {
        "reranker_status": {
            key: status.get(key)
            for key in (
                "enabled",
                "model_name",
                "model_is_local_path",
                "loaded",
                "load_failed",
            )
        },
        "warmup_ms": warmup_ms,
        "measurements": measurements,
        "decision": {
            "status": "GO" if selected else "NO_GO",
            "candidate_cap": selected["input_count"] if selected else None,
            "gate": "每轮重排后目标均保留在前 12，且 p50 相对 36 条候选至少改善 30%",
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    strategies = report["strategies"]
    original_embedding = strategies["original_question"]["embedding_outcome"]
    original_remote = original_embedding["at_least_one_remote_ok"]
    original_timeout = original_embedding["no_remote_ok"]
    lines = [
        "# Default Agent KB 检索消融报告",
        "",
        f"- 结论：**{report['decision']['overall_status']}**",
        f"- 查询策略：{report['decision']['query_strategy']['strategy'] or '不进入生产'}",
        f"- BGE 子门禁："
        f"{report['decision']['reranker_candidate_cap']['candidate_cap'] or '未通过'}"
        f"{'（仅受控延迟测试通过，未进入生产）' if report['decision']['overall_status'] != 'GO' else ''}",
        f"- 固定范围：{report['scope_summary']['doc_count']} 篇正式可读文档",
        f"- 目标原文：{report['target']['exact_quote']}",
        "",
        "## 召回结果",
        "",
        "| 策略 | fast/capped 召回 | full 召回 | 实测串行 p50 | 理论并行下界 p50 |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, label in (
        ("historical_agent_rewrite_replay", "Agent 改写复放"),
        ("original_question", "原始问题"),
        ("question_unit_fanout", "问题单元 fanout"),
    ):
        item = strategies[key]
        lines.append(
            "| "
            + " | ".join(
                [
                    label,
                    f"{item['fast_target_hits']}/{item['repeat']}",
                    f"{item['full_target_hits']}/{item['repeat']}",
                    f"{item['duration_ms']['p50']} ms",
                    f"{item['parallel_lower_bound_ms']['p50']} ms",
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            f"历史端到端目标答案召回："
            f"{report['historical_outcome']['answer_target_hits']}/"
            f"{report['historical_outcome']['repeat']}。",
            "",
            "## BGE 输入规模",
            "",
            "| 输入候选 | 输入含目标 | rerank 后全轮保留 | p50 | max | 相对 36 条 p50 |",
            "|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for item in report["reranker_benchmark"]["measurements"]:
        reduction = item.get("p50_reduction_vs_36")
        lines.append(
            "| "
            + " | ".join(
                [
                    str(item["input_count"]),
                    "是" if item["input_target_rank"] is not None else "否",
                    "是" if item["output_target_retained_all"] else "否",
                    f"{item['duration_ms']['p50']} ms",
                    f"{item['duration_ms']['max']} ms",
                    (
                        f"{float(reduction) * 100:.1f}%"
                        if reduction is not None
                        else "-"
                    ),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## 决策",
            "",
            f"- 查询策略：{report['decision']['query_strategy']['reason']}。",
            f"- BGE 缩容门禁：{report['decision']['reranker_candidate_cap']['gate']}。",
            "- embedding 相关性：原始问题在至少一次 remote_ok 的 "
            f"{original_remote['fast_target_hits']}/{original_remote['runs']} 轮命中；"
            "无 remote_ok 的 "
            f"{original_timeout['fast_target_hits']}/{original_timeout['runs']} 轮命中。",
            f"- 总体：{report['decision']['reason']}",
            "",
            "本实验只验证这一个已复现问题的目标原文召回，不证明所有 Chat 类型或所有药学问题均受益。",
            "",
        ]
    )
    return "\n".join(lines)


def run(args: argparse.Namespace) -> dict[str, Any]:
    hit_path = Path(args.hit_receipt).resolve()
    partial_path = Path(args.partial_receipt).resolve()
    hit_receipt = _read_json(hit_path)
    partial_receipt = _read_json(partial_path)
    target = extract_target_quote(hit_receipt)
    prompt = str((partial_receipt.get("scenario") or {}).get("prompt") or "").strip()
    user_id = str(partial_receipt.get("execution_user_id") or "").strip()
    run_ids = [
        str(receipt.get("run_id") or "").strip()
        for receipt in partial_receipt.get("receipts") or []
        if isinstance(receipt, dict) and receipt.get("run_id")
    ]
    if not prompt or not user_id or not run_ids:
        raise ValueError("partial_receipt_missing_prompt_user_or_runs")
    units = split_question_units(prompt, limit=3)

    print(
        f"scope: resolving for user={user_id}; historical runs={len(run_ids)}",
        flush=True,
    )
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        trace_rows = fetch_all(
            conn,
            "SELECT run_id,agent_trace_json FROM general_runs WHERE run_id = ANY(%s)",
            (run_ids,),
        )
        trace_by_run = {
            str(row.get("run_id") or ""): _json_object(row.get("agent_trace_json"))
            for row in trace_rows
        }
        missing_runs = [run_id for run_id in run_ids if run_id not in trace_by_run]
        if missing_runs:
            raise ValueError(f"historical_runs_missing:{','.join(missing_runs)}")
        planner_queries = [
            extract_planner_query(trace_by_run[run_id]) for run_id in run_ids
        ]
        scope, scope_summary = resolve_default_agent_retrieval_scope(
            conn,
            user_id=user_id,
            is_admin=True,
        )
        if scope_summary.get("mode") != MODE_ALL_READABLE_FORMAL_KB:
            raise ValueError(f"unexpected_scope_mode:{scope_summary.get('mode')}")
        if not any(scope.values()):
            raise ValueError("empty_retrieval_scope")

        repeats = max(1, int(args.retrieval_repeats))
        planner_runs: list[dict[str, Any]] = []
        original_runs: list[dict[str, Any]] = []
        fanout_runs: list[dict[str, Any]] = []
        representative: list[dict[str, Any]] = []

        print(f"retrieval: Agent rewrite replay x{repeats}", flush=True)
        for index in range(repeats):
            query = planner_queries[index % len(planner_queries)]
            item, _ = _single_query_run(
                conn,
                query=query,
                scope=scope,
                target_quote=target["exact_quote"],
            )
            planner_runs.append(item)

        print(f"retrieval: original question x{repeats}", flush=True)
        for _ in range(repeats):
            item, full = _single_query_run(
                conn,
                query=prompt,
                scope=scope,
                target_quote=target["exact_quote"],
            )
            original_runs.append(item)
            if not representative and candidate_target_rank(
                full, target["exact_quote"]
            ):
                representative = full

        print(
            f"retrieval: {len(units)}-unit fanout x{repeats} "
            f"(cap={int(args.per_unit_limit) * len(units)})",
            flush=True,
        )
        for _ in range(repeats):
            item, full_union = _fanout_run(
                conn,
                units=units,
                scope=scope,
                target_quote=target["exact_quote"],
                per_unit_limit=max(1, int(args.per_unit_limit)),
            )
            fanout_runs.append(item)
            if candidate_target_rank(full_union, target["exact_quote"]):
                representative = full_union

        if not representative:
            raise RuntimeError("no_representative_pool_contains_target")

        strategies = {
            "historical_agent_rewrite_replay": summarize_runs(planner_runs),
            "original_question": summarize_runs(original_runs),
            "question_unit_fanout": summarize_runs(fanout_runs),
        }
        historical = historical_target_recall(
            partial_receipt,
            target["exact_quote"],
        )
        query_decision = choose_query_strategy(
            original=strategies["original_question"],
            fanout=strategies["question_unit_fanout"],
            historical=historical,
        )

        if args.skip_rerank:
            reranker_benchmark = {
                "skipped": True,
                "measurements": [],
                "decision": {
                    "status": "NO_GO",
                    "candidate_cap": None,
                    "gate": "reranker benchmark skipped",
                },
            }
        else:
            print(
                f"reranker: controlled sizes on {len(representative)} candidates",
                flush=True,
            )
            reranker_benchmark = benchmark_reranker(
                query=prompt,
                candidates=representative,
                target_quote=target["exact_quote"],
                repeats=max(1, int(args.rerank_repeats)),
            )

    rerank_decision = reranker_benchmark["decision"]
    overall_status = (
        "GO"
        if query_decision["status"] == "GO" and rerank_decision["status"] == "GO"
        else "NO_GO"
    )
    reason = (
        "进入聚焦生产设计：仅替换查询输入并限制 deep rerank 候选，仍需生产测试后才能发布。"
        if overall_status == "GO"
        else "不改生产检索；当前实验尚未同时关闭召回稳定性和 BGE 延迟门禁。"
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "answer_llm_called": False,
        "inputs": {
            "hit_receipt": str(hit_path),
            "hit_receipt_sha256": _sha256(hit_path),
            "partial_receipt": str(partial_path),
            "partial_receipt_sha256": _sha256(partial_path),
            "prompt": prompt,
            "planner_queries": planner_queries,
            "question_units": units,
            "retrieval_repeats": max(1, int(args.retrieval_repeats)),
            "rerank_repeats": max(1, int(args.rerank_repeats)),
            "per_unit_limit": max(1, int(args.per_unit_limit)),
        },
        "scope_summary": scope_summary,
        "target": target,
        "historical_outcome": historical,
        "strategies": strategies,
        "reranker_benchmark": reranker_benchmark,
        "decision": {
            "overall_status": overall_status,
            "query_strategy": query_decision,
            "reranker_candidate_cap": rerank_decision,
            "reason": reason,
        },
        "limitations": [
            "single reproduced compound question",
            "target-quote recall is not full answer-quality evaluation",
            "fanout retrieval is measured sequentially; parallel_lower_bound_ms is only a theoretical lower bound",
            "reranker latency was measured on one fixed 36-candidate pool, not ten independently retrieved pools",
            "no production code or runtime flag was changed",
        ],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hit-receipt", default=str(DEFAULT_HIT_RECEIPT))
    parser.add_argument("--partial-receipt", default=str(DEFAULT_PARTIAL_RECEIPT))
    parser.add_argument("--retrieval-repeats", type=int, default=10)
    parser.add_argument("--rerank-repeats", type=int, default=3)
    parser.add_argument("--per-unit-limit", type=int, default=6)
    parser.add_argument("--output-json", default=str(DEFAULT_OUTPUT_JSON))
    parser.add_argument("--output-md", default=str(DEFAULT_OUTPUT_MD))
    parser.add_argument("--skip-rerank", action="store_true")
    parser.add_argument("--require-go", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = run(args)
    output_json = Path(args.output_json).resolve()
    output_md = Path(args.output_md).resolve()
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_md.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    output_md.write_text(render_markdown(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "overall_status": report["decision"]["overall_status"],
                "query_strategy": report["decision"]["query_strategy"],
                "reranker_candidate_cap": report["decision"][
                    "reranker_candidate_cap"
                ],
                "output_json": str(output_json),
                "output_md": str(output_md),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    if args.require_go and report["decision"]["overall_status"] != "GO":
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
