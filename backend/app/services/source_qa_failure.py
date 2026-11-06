"""Host-owned failure presentation; never changes answer acceptance rules."""


def failure_notice(error, state):
    code = str(error or "")
    lower = code.lower()
    stage = state.get("stage", "retrieving")
    step = {"queued": "等待后台处理", "retrieving": "检索", "supplementing": "检索",
            "reading": "阅读资料", "generating": "写答案", "verifying": "核验引用"}.get(stage, "处理资料")
    if "source_qa_cancelled" in lower and "expired" not in lower:
        kind, message = "cancelled", "本次资料问答已取消。"
    elif 'patient_record_initial_delivery_target_exceeded' in lower:
        kind, message = 'capacity', '本次用药条目较多，改为编号索引后仍超出读取容量。请按具体药名或药类拆开提问。'
    elif any(value in lower for value in ("timeout", "deadline", "expired", "time_cap")):
        kind = "timeout"
        message = (f"模型服务当前较慢，本次在规定时间内没有完成。停在{step}这一步。"
                   "请稍后重试，或把问题拆成几次问。")
        if "queue_expired" in lower:
            message = "后台任务等待时间过长，本次还没有开始检索资料。请稍后重试。"
    elif stage in {"retrieving", "supplementing", "reading"} and any(value in lower for value in (
            "query_candidate_changed", "query_candidate_missing", "query_selected_unit_",
            "open_source_unit_invalid", "reading_group_member_changed", "reading_group_seed_changed",
            "reading_group_changed_after_delivery")):
        kind = "reading_consistency"
        message = "读取资料时发现资料索引需要更新，本次没有作答。请联系管理员更新资料索引后再试。"
    elif any(value in lower for value in ("citation", "source_changed", "source_unavailable",
            "source_qa_answer_", "source_qa_table_", "source_qa_completeness_invalid",
            "source_qa_object_required", "source_qa_invalid_json", "jsondecodeerror",
            "source_qa_evidence", "query_candidate_changed", "query_candidate_missing",
            "query_selected_unit_", "reading_group_changed_after_delivery", "commit_source_unit_",
            "核验明确否决", "核验未通过")):
        kind = "verification"
        message = "回答或引用未通过核验，本次没有发布答案。请稍后重试，或缩小资料范围、把问题拆开再问。"
    else:
        kind = "background"
        message = f"后台任务出现异常，本次资料问答没有完成。停在{step}这一步。请稍后重试；若持续失败，请联系管理员。"
    return {"kind": kind, "stage": stage, "message": message}
