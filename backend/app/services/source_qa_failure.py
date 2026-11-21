"""Host-owned failure presentation; never changes answer acceptance rules."""
import re


def failure_notice(error, state, *, partitioned=False):
    code = str(error or "")
    lower = code.lower()
    reasons = set(re.findall(r'[a-z][a-z0-9_]+', lower))
    stage = state.get("stage", "retrieving")
    step = {"queued": "等待后台处理", "retrieving": "检索", "supplementing": "检索",
            "reading": "阅读资料", "generating": "写答案", "verifying": "核验引用"}.get(stage, "处理资料")
    if "source_qa_cancelled" in lower and "expired" not in lower:
        kind, message = "cancelled", "本次资料问答已取消。"
    elif 'medication_generation_scope_mismatch' in lower:
        kind, message = 'reading_consistency', '读取的用药整理与这份病历对不上，本次没有作答。请重新提问；若仍失败，请联系管理员。'
    elif any(value in lower for value in ('patient_record_content_changed_retry','patient_record_index_structure_changed')):
        kind, message = 'reading_consistency', '病历刚刚更新，本次读取已停止。请重新提问。'
    elif 'patient_record_initial_delivery_target_exceeded' in lower:
        kind, message = 'capacity', '本次病历的用药条目较多，资料目录已超出单次问答容量。请直接问具体药名，比如“头孢呋辛用了几天？”'
    elif 'prefetch_time_cap' in reasons:
        kind, message = 'timeout', '准备这次问题所需的资料用时过长，本次未能完成回答。请缩小提问范围；用药问题请直接问具体药名，比如“头孢呋辛用了几天？”'
    elif 'prefetch_response_cap' in reasons:
        kind, message = 'capacity', '这次需要读取的资料较多，已达到单次问答的读取次数上限。请缩小提问范围；用药问题请直接问具体药名，比如“头孢呋辛用了几天？”'
    elif 'prefetch_storage_cap' in reasons:
        kind, message = 'capacity', '这次准备的资料内容较多，已超过单次问答的读取容量。请缩小提问范围；用药问题请直接问具体药名，比如“头孢呋辛用了几天？”'
    elif 'source_qa_lookup_entry_limit' in reasons:
        kind, message = 'lookup', '这次需要补充核对的条目过多，本次未能完成回答。请直接问具体药名，比如“头孢呋辛用了几天？”'
    elif 'source_qa_lookup_entry_not_in_index' in reasons:
        kind, message = 'lookup', '系统请求读取的条目与本次资料索引对不上，未能继续查找。请重试；若仍失败，请联系管理员。'
    elif reasons & {'source_qa_lookup_shape', 'source_qa_lookup_not_text'}:
        kind, message = 'lookup', '系统生成的补充查找请求格式不正确，未能继续读取资料。请重试；若仍失败，请联系管理员。'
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
    elif (partitioned and reasons & {"source_qa_parts_shape", "source_qa_part_shape", "limited_explanation_json_duplicate_key",
                                     "source_qa_part_unknown_or_duplicate", "source_qa_part_selection_invalid",
                                     "source_qa_part_publication_mismatch", "table_result_delivery_incomplete",
                                     "table_result_empty_requires_normal_answer", "table_result_footnote_binding_missing",
                                     "table_result_candidate_capacity_exceeded"}) or any(value in lower for value in ("citation", "source_changed", "source_unavailable",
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
