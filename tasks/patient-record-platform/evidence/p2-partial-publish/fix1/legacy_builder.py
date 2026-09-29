# Frozen HEAD oracle: backend/app/services/document_source_limited_explanation_service.py
def build_limited_explanation_result(
    *,
    context: dict[str, Any],
    candidate: dict[str, Any],
    review: Any,
    selected_candidates: list[dict[str, Any]],
    candidate_count: int,
    reading_trace: dict[str, Any],
    review_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    workset_evidence = (
        review_context.get("evidence")
        if isinstance(review_context, dict)
        and review_context.get("schema_version") == WORKSET_REVIEW_CONTEXT_SCHEMA_VERSION
        else None
    )
    workset_refs = {
        str(item.get("unit_ref") or "")
        for item in (workset_evidence or {}).get("units") or []
        if isinstance(item, dict) and str(item.get("unit_ref") or "")
    }
    checked_review = (
        validate_isolated_review_response(review_context, review)
        if isinstance(review_context, dict)
        and isinstance(review_context.get("review_execution"), dict)
        else _validated_review(
            candidate,
            review,
            review_schema_version=(
                WORKSET_REVIEW_SCHEMA_VERSION
                if workset_evidence is not None
                else REVIEW_SCHEMA_VERSION
            ),
            workset_refs=(workset_refs if workset_evidence is not None else None),
        )
    )
    if workset_evidence is not None:
        checked_review = {
            **{
                key: value
                for key, value in checked_review.items()
                if key != "review_hash"
            },
            "review_context_hash": str(review_context.get("review_context_hash") or ""),
        }
        checked_review["review_hash"] = _object_hash(checked_review)
    if not review_allows_publication(checked_review):
        raise ValueError("limited_explanation_not_supported")
    by_ref = {
        str(unit.get("candidate_id") or ""): unit
        for unit in selected_candidates
        if isinstance(unit, dict)
    }
    cited_refs = list(candidate.get("cited_unit_refs") or [])
    if set(by_ref) != set(cited_refs):
        raise ValueError("limited_explanation_sources_invalid")
    excerpts = [_validate_full_unit(context, by_ref[ref]) for ref in cited_refs]
    statuses = {item["source_ref"]: item.pop("evidence_recognition") for item in excerpts if "evidence_recognition" in item}
    documents = [_document_identity(item) for item in controlled_scope_documents(context)]
    multi = len(documents) > 1
    medical = _is_medical_context(context)
    structured_medical = _is_structured_medical_context(context)
    expected_evidence_hash = (
        str(review_context.get("evidence_hash") or "")
        if workset_evidence is not None
        else _object_hash({
            **({"document": documents[0]} if not multi else {"documents": documents}),
            "units": [
                {
                    "unit_ref": ref,
                    "source_ref": excerpt["source_ref"],
                    "page_no": excerpt["page_no"],
                    "locator": excerpt["locator"],
                    "text": excerpt["text"],
                    "content_hash": excerpt["content_hash"],
                }
                for ref, excerpt in zip(cited_refs, excerpts)
            ],
        })
    )
    if (
        checked_review.get("reviewer_kind") == "isolated_same_route_semantic_review"
        and checked_review.get("evidence_hash") != expected_evidence_hash
    ):
        raise ValueError("limited_explanation_review_evidence_mismatch")
    if isinstance(review_context, dict) and "json_review" in review_context:
        from app.services.document_source_relation_guard import require_source_choices
        require_source_choices(candidate, excerpts)
    source_ref_by_unit = {
        ref: excerpt["source_ref"] for ref, excerpt in zip(cited_refs, excerpts)
    }
    public_segments = [
        {
            "segment_id": segment["segment_id"],
            "text": segment["text"],
            "evidence_source_refs": [
                source_ref_by_unit[ref] for ref in review_row["evidence_unit_refs"]
            ],
        }
        for segment, review_row in zip(candidate["segments"], checked_review["segment_reviews"])
    ]
    # The reviewer may select a sufficient subset of each segment's citations.
    # Publish only that support, never candidate-only or diagnostic refs. Keep
    # the frozen candidate and full evidence hash above unchanged for audit.
    published_refs = {
        ref for row in checked_review["segment_reviews"] for ref in row["evidence_unit_refs"]
    }
    excerpts = [excerpt for ref, excerpt in zip(cited_refs, excerpts) if ref in published_refs]
    statuses = {excerpt["source_ref"]: statuses[excerpt["source_ref"]]
                for excerpt in excerpts if excerpt["source_ref"] in statuses}
    body = "资料解释\n\n" + "\n\n".join(segment["text"] for segment in public_segments)
    body += _notice_body(_host_notice(candidate), checked_review.get("answer_support", "unknown"))
    body += (
        "\n\n固定状态：仅完成当前问题下的资料支持复核；"
        "未判断医学安全性或患者适用性。"
    )
    document = None if multi else documents[0]
    isolated_review = (
        checked_review.get("reviewer_kind") == "isolated_same_route_semantic_review"
    )
    payload = {
        "schema_version": (
            STRUCTURED_MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION
            if structured_medical and multi
            else STRUCTURED_MEDICAL_PUBLICATION_SCHEMA_VERSION
            if structured_medical
            else MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION
            if medical and multi
            else MEDICAL_PUBLICATION_SCHEMA_VERSION
            if medical
            else WORKSET_MULTI_PUBLICATION_SCHEMA_VERSION
            if multi and workset_evidence is not None
            else WORKSET_PUBLICATION_SCHEMA_VERSION
            if workset_evidence is not None
            else MULTI_PUBLICATION_SCHEMA_VERSION
            if multi
            else PUBLICATION_SCHEMA_VERSION
            if isolated_review
            else LEGACY_PUBLICATION_SCHEMA_VERSION
        ),
        "template_version": (
            STRUCTURED_MEDICAL_TEMPLATE_VERSION
            if structured_medical
            else MEDICAL_TEMPLATE_VERSION
            if medical
            else MULTI_TEMPLATE_VERSION
            if multi
            else TEMPLATE_VERSION
            if isolated_review
            else LEGACY_TEMPLATE_VERSION
        ),
        "mode": MODE,
        "status": STATUS_PUBLISHED,
        "body_markdown": body,
        "rendered_body_hash": _text_hash(body),
        **({"documents": documents} if multi else {"document": document}),
        **({"host_status_binding": copy.deepcopy(_host_status_binding(candidate))} if candidate.get("host_status_binding") else {}),
        **({"host_notice": copy.deepcopy(_host_notice(candidate))} if candidate.get("host_notice") else {}),
        "segments": public_segments,
        "excerpts": excerpts,
        "sources": _source_rows(document, excerpts),
        "review": checked_review,
        "medical_support": "not_evaluated",
        "answer_completeness": "limited_source_scope_reviewed",
        "patient_applicability": "not_evaluated",
    }
    publication = {**payload, "publication_hash": _object_hash(payload)}
    publication = extend_publication(publication, statuses)
    return _result(
        publication=publication,
        retrieval_status="complete",
        failure_kind=None,
        candidate_count=max(int(candidate_count), len(excerpts)),
        selected_count=len(excerpts),
        reading_trace=reading_trace,
    )
