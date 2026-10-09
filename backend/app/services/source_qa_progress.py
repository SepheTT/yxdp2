"""Display-only execution events; never source evidence or model input.

New turns persist these alongside existing execution checkpoints. Old turns
project only recorded facts, with no invented step timestamps or audit backfill.
"""
from datetime import datetime, timezone


def retrieval_notice(meta):
    if not (meta.get("ranking_degraded") or meta.get("retrieval_status") == "degraded"):
        return None
    if meta.get("lexical_deadline_exceeded"):
        return {"origin": "host", "kind": "ranking_degraded", "reason": "full_text_timeout",
            "text": "全文检索超时，本次找到的资料可能不完整。"}
    if meta.get("retrieval_status") != "degraded" and meta.get("reranker_skipped_reason") in {"not_ready", "deadline_exhausted", "busy", "unavailable", "reranker_unavailable"}:
        return {"origin": "host", "kind": "ranking_degraded", "reason": "ranking_unavailable",
            "text": "资料排序暂时不可用，已使用基础排序。"}
    return {"origin": "host", "kind": "ranking_degraded", "reason": "other",
        "text": "部分检索未完成，本次结果可能不完整。"}


def append_event(state, label, *, detail="", elapsed_ms=None, terminal=None):
    events = state.setdefault("progress_events", [])
    payload = {"mode": "source_qa"}
    if elapsed_ms is not None:
        payload["elapsed_ms"] = round(max(0, elapsed_ms))
    event = {"seq": len(events) + 1, "event_type": "source_qa_progress",
        "status": terminal or "running", "label": label, "detail": detail,
        "created_at": datetime.now(timezone.utc).isoformat(), "payload": payload}
    events.append(event)


def source_summary(units):
    # No raw source text, private paths, hashes, prompts or model reasoning.
    descriptions = []
    for unit in units:
        title = unit.get("doc_title") or unit.get("title") or "已授权资料"
        page = unit.get("page_no") or unit.get("page")
        location = f"第{page}页" if page is not None else unit.get("locator") or ""
        description = str(title) + (" · " + str(location) if location else "")
        if description not in descriptions:
            descriptions.append(description)
    return "；".join(descriptions)


def events_for_state(state, *, terminal=False):
    if state.get("progress_events"):
        return state["progress_events"]
    if not terminal and not state.get("stage"):
        return []  # Accepted/queued: no synthetic sequence before worker claim.
    # Compatibility for old results: read their durable trace, never rewrite it.
    events = []
    def add(label, detail="", status="running"):
        events.append({"seq": len(events)+1, "event_type": "source_qa_progress",
            "status": status, "label": label, "detail": detail,
            "payload": {"mode": "source_qa", "historical_summary": True}})
    if state.get("traces") or state.get("attempts"):
        add("历史执行摘要", "该请求未记录逐步时间；以下仅展示已保存的执行事实。")
    for index, trace in enumerate(state.get("traces", [])):
        if trace.get("retrieval"):
            add("检索资料" if index == 0 else "补充检索", "已保存检索结果")
            notice = retrieval_notice(trace["retrieval"])
            if notice:
                add(notice["text"])
        for read in trace.get("reads", []):
            add("读取资料", "已保存读取回执" + ("；结构范围尚未完整" if read.get("complete") is False else ""))
        if trace.get("lookup_not_executed"):
            add("未执行补查", "剩余读取条件不足，或同一查询已经执行。")
    if state.get("sources"):
        add("已读取来源", source_summary(state["sources"].values()))
    for i, attempt in enumerate(state.get("attempts", [])):
        seconds = attempt.get("elapsed_seconds")
        add(f"生成调用 {i+1}", f"耗时 {seconds:.2f} 秒" if isinstance(seconds, (float,int)) else "已记录模型调用")
    if terminal:
        status = state.get("result", {}).get("status", "failed")
        add({"success":"回答已生成", "cancelled":"已取消"}.get(status, "本次未完成"),
            "资料问答未执行独立模型核查。", status)
    else:
        add({"retrieving":"检索资料中", "supplementing":"补充读取中", "generating":"生成回答中"}.get(state.get("stage"), "等待处理"))
    return events
