#!/usr/bin/env python3
from __future__ import annotations
import evaluate_deterministic as ev  # 复用类型集与 _eval_gender，保持单一真源
import patient_db
import rule_db
from appeal_utils import (OUTPUT_DIR, RULE_DB_PATH, WORK_DIR, compact_space, load_json,
                          open_ro, parse_price_limit, runtime_path_to_local, to_float, write_json)

ALLOWED = {"strong_support", "partial_support", "insufficient_info", "risk_for_appeal",
           "needs_clinical_review", "confirmed_violation", "compliant"}
NO_EVIDENCE_OK = {"insufficient_info", "compliant"}
# 仅这些类型可独立复算，confirmed_violation 必须属于其中（design §10.2）；年龄类已降级，不在内
RECOMPUTABLE = ev.PRICE_TYPES | ev.REPEAT_FREQ_TYPES | ev.GENDER_TYPES | ev.DRUG_AGE_TYPES
DRUG_POLICY_EVIDENCE_TYPES = {"drug_rule", "policy_rule", "drug_label", "drug_instruction", "医保规则", "说明书"}


def _load_audit_result_payload():
    output_path = OUTPUT_DIR / "audit_result.json"
    work_path = WORK_DIR / "audit_result.json"
    payload = load_json(output_path, None)
    if isinstance(payload, dict):
        return payload
    work_payload = load_json(work_path, None)
    if isinstance(work_payload, dict):
        # Some agent runs incorrectly write the model result under /work. Keep the
        # canonical contract strict while recovering this common path drift.
        write_json(output_path, work_payload)
        return work_payload
    return payload


def _evidence_text_map(enc):
    """同一 evidence_id 可能对应多个 chunk（schema 只建索引非唯一），聚合拼接其文本。"""
    acc: dict[str, list[str]] = {}
    for r in enc.execute("SELECT evidence_id, chunk_text FROM evidence_chunk"):
        acc.setdefault(r["evidence_id"], []).append(r["chunk_text"] or "")
    return {eid: "".join(texts) for eid, texts in acc.items()}


def _agent_text(raw: dict, *keys: str) -> str:
    for key in keys:
        value = raw.get(key)
        if isinstance(value, list):
            text = compact_space("；".join(str(item or "") for item in value))
        else:
            text = compact_space(str(value or ""))
        if text:
            return text
    evaluation = raw.get("evaluation")
    if isinstance(evaluation, dict):
        eval_keys = list(keys)
        if "reasoning" in keys:
            eval_keys.extend(["reason", "detail"])
        for key in eval_keys:
            value = evaluation.get(key)
            if isinstance(value, list):
                text = compact_space("；".join(str(item or "") for item in value))
            else:
                text = compact_space(str(value or ""))
            if text:
                return text
    strategy = raw.get("appeal_strategy")
    if isinstance(strategy, dict):
        for key in ("suggested_argument", "argument", "possible_arguments", "next_action"):
            value = strategy.get(key)
            if isinstance(value, list):
                text = compact_space("；".join(str(item or "") for item in value))
            else:
                text = compact_space(str(value or ""))
            if text:
                return text
    return ""


def _structured_demographics_valid(ev: dict, ctx: dict) -> tuple[bool, str]:
    demographics = ctx.get("demographics") if isinstance(ctx.get("demographics"), dict) else {}
    if not demographics:
        return False, "demographics_missing"
    excerpt = compact_space(str(ev.get("excerpt") or ""))
    metadata = ev.get("metadata") if isinstance(ev.get("metadata"), dict) else {}
    age = demographics.get("age")
    gender = str(demographics.get("gender") or "").strip()
    matched = False
    if age is not None:
        age_text = str(int(age)) if isinstance(age, (int, float)) else str(age)
        if age_text and (age_text in excerpt or str(metadata.get("age") or "") == age_text):
            matched = True
    if gender and (gender in excerpt or str(metadata.get("gender") or "").strip() == gender):
        matched = True
    return (matched, "ok" if matched else "demographics_mismatch")


def _is_structured_demographics_evidence(ev: dict) -> bool:
    marker = " ".join(
        str(ev.get(key) or "")
        for key in ("evidence_type", "source", "source_table")
    )
    return "structured_patient_demographics" in marker or str(ev.get("source_table") or "") == "patient"


def _is_structured_table_evidence(ev: dict) -> bool:
    source = str(ev.get("source") or "").strip()
    source_table = str(ev.get("source_table") or "").strip()
    return source == "structured" and bool(source_table)


def _reconciliation_evidence_valid(
    ev: dict,
    point_checks: list[dict],
    *,
    reconciliation_ref: str | None = None,
) -> tuple[bool, str]:
    marker = " ".join(str(ev.get(key) or "") for key in ("evidence_type", "source", "binding", "location"))
    evidence_id = str(ev.get("evidence_id") or "").strip()
    proof_like = (
        "reconciliation" in marker
        or str(ev.get("binding") or "") == "check_id"
        or str(ev.get("evidence_type") or "") in {"db_query", "fee_item"}
        or evidence_id.startswith(("EV-REC-", "REC-"))
        or bool(reconciliation_ref)
    )
    if not proof_like:
        return False, "not_reconciliation_evidence"
    excerpt = compact_space(str(ev.get("excerpt") or ""))
    if not excerpt:
        return False, "excerpt_missing"
    for check in point_checks:
        check_id = str(check.get("check_id") or "").strip()
        if reconciliation_ref and check_id and reconciliation_ref != check_id:
            continue
        if not reconciliation_ref and "reconciliation" in marker and evidence_id and check_id and evidence_id != check_id and check_id not in marker:
            continue
        if not reconciliation_ref and "reconciliation" in marker and not evidence_id and check_id and check_id not in marker:
            continue
        texts = [
            compact_space(str(check.get("db_proof") or "")),
            compact_space(str(check.get("detail") or "")),
        ]
        for source_ev in check.get("source_evidence") or []:
            if isinstance(source_ev, dict):
                texts.append(compact_space(str(source_ev.get("excerpt") or source_ev.get("chunk_text") or source_ev.get("text") or "")))
        if any(text and (excerpt in text or text in excerpt) for text in texts):
            return True, "ok"
    return False, "check_not_found_or_excerpt_mismatch"


def _appeal_support_status(raw: dict) -> str:
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
    appeal_conclusion = str(raw.get("appeal_conclusion") or raw.get("appeal_result") or raw.get("conclusion") or "")
    if appeal_conclusion:
        if any(token in appeal_conclusion for token in ("申诉成立", "支持申诉", "认定错误", "应予撤销")):
            return "strong_support"
        if "部分" in appeal_conclusion:
            return "partial_support"
        if any(token in appeal_conclusion for token in ("风险", "不建议", "不成立")):
            return "risk_for_appeal"
        if any(token in appeal_conclusion for token in ("信息不足", "无法判断", "待补充")):
            return "insufficient_info"
    return str(
        raw.get("support_status")
        or raw.get("verdict")
        or evaluation.get("support_status")
        or evaluation.get("status")
        or ""
    )


def _is_drug_age_notice(point: dict | None, item: dict | None = None) -> bool:
    point = point or {}
    item = item or {}
    text = " ".join(
        str(value or "")
        for value in (
            point.get("alleged_violation_type"),
            point.get("raw_text"),
            point.get("notice_text"),
            item.get("alleged_item"),
            item.get("reasoning"),
            item.get("appeal_reason"),
        )
    )
    return (
        any(token in text for token in ("药品儿童禁用", "药品年龄禁忌", "儿童禁用的药品", "未成年人禁用"))
        or ("儿童" in text and "禁用" in text and "药" in text)
    )


def _has_policy_or_label_basis(item: dict, evidence: list[dict], point_checks: list[dict]) -> bool:
    policy_basis = item.get("policy_basis") if isinstance(item.get("policy_basis"), dict) else {}
    if str(policy_basis.get("rule_id") or "").strip() or str(policy_basis.get("basis") or "").strip():
        return True
    for check in point_checks:
        if (
            str(check.get("check_type") or "") == "rule_applicability"
            and str(check.get("rule_id") or "").strip()
            and str(check.get("evaluation_status") or "") in {"confirmed", "compliant", "needs_review", "needs_clinical_review"}
        ):
            return True
        for source_ev in check.get("source_evidence") or []:
            if isinstance(source_ev, dict) and _evidence_is_policy_or_label(source_ev):
                return True
    return any(_evidence_is_policy_or_label(ev_item) for ev_item in evidence if isinstance(ev_item, dict))


def _evidence_is_policy_or_label(ev_item: dict) -> bool:
    marker = " ".join(
        str(ev_item.get(key) or "")
        for key in ("evidence_type", "source", "source_table", "location")
    )
    if any(token in marker for token in DRUG_POLICY_EVIDENCE_TYPES):
        return True
    excerpt = compact_space(str(ev_item.get("excerpt") or ""))
    return bool(excerpt) and any(token in excerpt for token in ("说明书", "禁用", "禁忌", "医保药品目录", "限制用药规则"))


def _rule_row(conn_rule, rule_id):
    row = conn_rule.execute(
        "SELECT id, medical_item_code, violation_type, rule_content, basis "
        "FROM medical_item_rule WHERE id = ? AND status = 1", (str(rule_id),)
    ).fetchone()
    if row:
        return dict(row)
    try:
        drug_row = conn_rule.execute(
            "SELECT id, drug_code AS medical_item_code, violation_type, rule_content, basis "
            "FROM drug_rule WHERE id = ? AND CAST(status AS TEXT) = '1'", (str(rule_id),)
        ).fetchone()
    except Exception:
        drug_row = None
    return dict(drug_row) if drug_row else None


def _recompute(enc, conn_rule, region, f, rule_row, gender):
    """返回 (ok, msg)。必须用 finding 声明的精确 rule_row（非按 violation_type 取第一条）。"""
    vt, mi = f.get("violation_type"), f.get("mi_code")
    if rule_row.get("medical_item_code") != mi or rule_row.get("violation_type") != vt:
        return False, "rule_mismatch"  # 声明的 rule_id 与项目/违规类型不一致
    if vt in ev.PRICE_TYPES:
        # fail-closed：与 evaluate 同口径——仅显式"限价N元"，且同 (mi_code,vt) 阈值唯一才可 confirmed
        price_rules = [r for r in rule_db.applicable_rules(conn_rule, mi, region) if r["violation_type"] == vt]
        limits = {parse_price_limit(r.get("rule_content")) for r in price_rules}
        if None in limits or len(limits) != 1:
            return False, "ambiguous_or_implicit_limit"
        limit = limits.pop()
        over = patient_db.over_limit_lines(enc, mi, limit)
        if not over:
            return False, "no_over_limit_line"
        obs = to_float(f.get("observed"))
        return (obs == over[0]["unit_price"] and to_float(f.get("threshold")) == limit), "price"
    if vt in ev.REPEAT_FREQ_TYPES:
        if 2 in rule_db.surcharge_types(conn_rule, mi):
            return False, "surcharge_present_needs_review"
        counts = patient_db.daily_count(enc, mi)
        peak = max(counts.values() or [0])
        ok = peak > 1 and to_float(f.get("observed")) == peak and to_float(f.get("threshold")) == 1
        return ok, "repeat"
    if vt in ev.GENDER_TYPES:
        return ev._eval_gender(rule_row, gender)[0] == "confirmed", "gender"
    if vt in ev.DRUG_AGE_TYPES:
        age = None
        try:
            row = enc.execute("SELECT age FROM patient LIMIT 1").fetchone()
            age = row["age"] if row else None
        except Exception:
            age = None
        return ev._eval_drug_age(rule_row, age)[0] == "confirmed", "drug_age"
    return False, "not_recomputable"


def _validate_appeal_items(
    payload,
    ev_text,
    errors,
    low_conf_pids=None,
    notice_pids=None,
    ctx=None,
    recon_by_point=None,
    notice_by_point=None,
):
    """校验 appeal_items（申诉点）：support_status 合法性、evidence 绑定、low_confidence gate。
    ev_text 可以是 evidence_chunk 文本表（结构化），也可以是 text_index 文本表（文本源）。
    notice_pids 非空时还校验：申诉点 point_id 必须属于通知争议点；且每个通知点须被 ≥1 申诉覆盖。
    """
    if low_conf_pids is None:
        low_conf_pids = set()
    ctx = ctx or {}
    recon_by_point = recon_by_point or {}
    notice_by_point = notice_by_point or {}
    APPEAL_NO_EVIDENCE_OK = {"insufficient_info"}
    covered: set = set()
    for idx, a in enumerate(payload.get("appeal_items") or []):
        aid = str(a.get("point_id") or f"appeal_{idx}")
        pid = a.get("point_id")
        support = _appeal_support_status(a)
        evidence = a.get("evidence") if isinstance(a.get("evidence"), list) else []
        if support not in {"strong_support", "partial_support", "insufficient_info", "risk_for_appeal"}:
            errors.append({"code": "appeal_support_status_invalid", "point_id": aid, "value": support})
        point_checks = recon_by_point.get(pid, [])
        has_recon_proof = any(
            c.get("source_evidence_ids")
            or c.get("source_evidence")
            or c.get("absence_checked")
            or c.get("db_proof")
            for c in point_checks
        )
        if support not in APPEAL_NO_EVIDENCE_OK and not evidence and not has_recon_proof:
            errors.append({"code": "appeal_evidence_required", "point_id": aid})
        if support not in APPEAL_NO_EVIDENCE_OK:
            has_reasoning = bool(_agent_text(a, "reasoning", "description", "verdict_rationale", "assessment", "appeal_argument", "appeal_reason"))
            has_recon_detail = any(compact_space(str(c.get("detail") or "")) for c in point_checks)
            if not has_reasoning and not has_recon_detail:
                errors.append({"code": "appeal_reasoning_required", "point_id": aid})
        if support in {"strong_support", "partial_support"} and not _agent_text(
            a,
            "suggested_argument",
            "appeal_argument",
            "verdict_rationale",
            "appeal_reason",
        ):
            errors.append({"code": "appeal_suggested_argument_required", "point_id": aid})
        if support in {"strong_support", "partial_support", "risk_for_appeal"} and _is_drug_age_notice(notice_by_point.get(pid), a):
            if not _has_policy_or_label_basis(a, evidence, point_checks):
                code = "drug_age_risk_requires_policy_evidence" if support == "risk_for_appeal" else "drug_age_requires_policy_evidence"
                errors.append({"code": code, "point_id": aid, "support_status": support})
        if pid in low_conf_pids and support in {"strong_support", "partial_support"}:
            errors.append({"code": "appeal_on_low_confidence_point", "point_id": aid, "support_status": support})
        # 申诉点必须是通知里真实存在的争议点（避免凭空捏造 point_id）
        if notice_pids is not None and pid not in notice_pids:
            errors.append({"code": "appeal_point_unknown", "point_id": aid})
        covered.add(pid)
        for j, ev in enumerate(evidence):
            eid = str((ev or {}).get("evidence_id") or "")
            ex = compact_space(str((ev or {}).get("excerpt") or ""))
            if isinstance(ev, dict) and _is_structured_demographics_evidence(ev):
                ok, reason = _structured_demographics_valid(ev, ctx)
                if not ok:
                    errors.append({"code": "structured_demographics_evidence_invalid", "point_id": aid, "index": j, "reason": reason})
                continue
            if isinstance(ev, dict) and _is_structured_table_evidence(ev):
                if not ex:
                    errors.append({"code": "structured_table_evidence_excerpt_missing", "point_id": aid, "index": j})
                continue
            if isinstance(ev, dict):
                ok, reason = _reconciliation_evidence_valid(
                    ev,
                    point_checks,
                    reconciliation_ref=str(a.get("reconciliation_ref") or "").strip() or None,
                )
                if ok:
                    continue
                if reason != "not_reconciliation_evidence":
                    errors.append({"code": "reconciliation_evidence_invalid", "point_id": aid, "index": j, "reason": reason})
                    continue
            if eid not in ev_text:
                errors.append({"code": "evidence_id_not_found", "point_id": aid, "index": j, "evidence_id": eid})
            elif not ex or ex not in compact_space(ev_text[eid]):
                errors.append({"code": "excerpt_not_in_bound_evidence", "point_id": aid, "index": j})
    # 覆盖度：每个通知争议点都必须被至少一条申诉覆盖（insufficient_info 可，缺失不可）
    if notice_pids:
        for pid in notice_pids:
            if pid not in covered:
                errors.append({"code": "appeal_point_uncovered", "point_id": pid})


def main() -> int:
    # (1) 先读 payload + ctx + source_kind（任何 db 打开之前）
    payload = _load_audit_result_payload()
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    if not isinstance(payload, dict):
        write_json(WORK_DIR / "validation.json", {"valid": False, "errors": [{"code": "result_not_json"}]})
        return 1
    # source_kind / mode 以 ctx 为权威（payload.mode 由模型控制，不可信）
    source_kind = ctx.get("source_kind")
    ctx_mode = ctx.get("mode")
    errors: list[dict] = []

    # payload 若自带 mode 且与权威 ctx_mode 不一致 → 直接报错（防模型篡改 mode 绕过门禁）
    payload_mode = payload.get("mode")
    if payload_mode is not None and payload_mode != ctx_mode:
        errors.append({"code": "mode_mismatch", "payload_mode": payload_mode, "ctx_mode": ctx_mode})

    if source_kind == "text":
        # ---- 文本源（appeal_text）：不开 enc/rule db ----
        # ev_text 取自 text_index（合成 TXT-*），findings 允许为空（mode=appeal_text），reconciliation 恒空
        ev_text = {c["evidence_id"]: c["text"]
                   for c in load_json(WORK_DIR / "text_index.json", {}).get("chunks", [])}
        # 文本源无结构化自查、无编码级对账：模型若塞入 findings/reconciliation 即越权（会被报告渲染），拒绝
        if (payload.get("findings") or []) or (payload.get("reconciliation") or []):
            errors.append({"code": "unauthorized_section_in_text_mode"})
        # 仅做：appeal_items 证据绑定 + support_status 校验（含 low_confidence gate + 争议点存在/覆盖，与 comprehensive 一致）
        points = load_json(WORK_DIR / "notice_points.json", {}).get("points", [])
        # Defensive: text source must be appeal_text mode; any other mode is a misconfiguration.
        if ctx_mode != "appeal_text":
            errors.append({"code": "text_source_requires_appeal_text", "ctx_mode": ctx_mode})
        # Fail-closed: if notice is present but 0 points parsed, the notice is unparseable → block.
        if ctx_mode == "appeal_text" and ctx.get("notice_present") and not points:
            errors.append({"code": "notice_unparsed"})
        low_conf_pids = {p.get("point_id") for p in points if p.get("parse_status") == "low_confidence"}
        notice_pids = {p.get("point_id") for p in points} if points else None
        notice_by_point = {p.get("point_id"): p for p in points if p.get("point_id")}
        _validate_appeal_items(
            payload,
            ev_text,
            errors,
            low_conf_pids,
            notice_pids,
            ctx=ctx,
            recon_by_point={},
            notice_by_point=notice_by_point,
        )
        result = {"valid": not errors, "errors": errors, "mode": ctx_mode}
        write_json(WORK_DIR / "validation.json", result)
        print(f"wrote {WORK_DIR / 'validation.json'} valid={result['valid']}")
        return 0 if result["valid"] else 1

    # ---- 结构化源（self_audit / comprehensive）：现状行为 ----
    enc_db_path = ctx.get("enc_db_path")
    if not enc_db_path:
        errors.append({"code": "enc_db_path_missing"})
        result = {"valid": False, "errors": errors}
        write_json(WORK_DIR / "validation.json", result)
        print(f"wrote {WORK_DIR / 'validation.json'} valid={result['valid']}")
        return 1
    enc = open_ro(runtime_path_to_local(enc_db_path))
    conn_rule = open_ro(RULE_DB_PATH)
    region = ctx.get("region")
    gender = (ctx.get("demographics") or {}).get("gender")
    ev_text = _evidence_text_map(enc)
    recon_raw = load_json(WORK_DIR / "reconciliation.json", {}).get("checks", [])
    recon_index = {(c.get("point_id"), c.get("check_id")): c for c in recon_raw}
    recon_by_point: dict = {}
    for c in recon_raw:
        recon_by_point.setdefault(c.get("point_id"), []).append(c)

    findings = payload.get("findings") if isinstance(payload.get("findings"), list) else []
    appeal_items = payload.get("appeal_items") if isinstance(payload.get("appeal_items"), list) else []
    if not findings and not appeal_items and ctx_mode != "appeal_text":
        errors.append({"code": "findings_missing"})
    for idx, f in enumerate(findings):
        fid = str(f.get("item_id") or f"index_{idx}")
        support = str(f.get("support_status") or f.get("status") or "")
        if support not in ALLOWED:
            errors.append({"code": "support_status_invalid", "item_id": fid, "value": support})
        evidence = f.get("evidence") if isinstance(f.get("evidence"), list) else []
        if support not in NO_EVIDENCE_OK and not evidence:
            errors.append({"code": "evidence_required", "item_id": fid})
        for j, ev_item in enumerate(evidence):
            eid = str((ev_item or {}).get("evidence_id") or "")
            excerpt = compact_space(str((ev_item or {}).get("excerpt") or ""))
            if isinstance(ev_item, dict):
                ok, reason = _reconciliation_evidence_valid(
                    ev_item,
                    recon_by_point.get(f.get("point_id"), []),
                    reconciliation_ref=str(f.get("reconciliation_ref") or "").strip() or None,
                )
                if ok:
                    continue
                if reason != "not_reconciliation_evidence":
                    errors.append({"code": "reconciliation_evidence_invalid", "item_id": fid, "index": j, "reason": reason})
                    continue
            if eid not in ev_text:
                errors.append({"code": "evidence_id_not_found", "item_id": fid, "index": j, "evidence_id": eid})
            elif not excerpt:
                errors.append({"code": "excerpt_missing", "item_id": fid, "index": j})
            elif excerpt not in compact_space(ev_text[eid]):
                errors.append({"code": "excerpt_not_in_bound_evidence", "item_id": fid, "index": j,
                               "excerpt": str(ev_item.get("excerpt"))[:120]})
        if support == "confirmed_violation":
            vt = str(f.get("violation_type") or "")
            rule_id = str(f.get("rule_id") or "")
            rule_row = _rule_row(conn_rule, rule_id) if rule_id else None
            if vt not in RECOMPUTABLE:
                errors.append({"code": "confirmed_not_recomputable", "item_id": fid, "violation_type": vt})
            elif not rule_id:
                errors.append({"code": "rule_id_required", "item_id": fid})
            elif rule_row is None:
                errors.append({"code": "rule_id_not_found", "item_id": fid, "rule_id": rule_id})
            else:
                if f.get("basis") and compact_space(str(f.get("basis"))) not in compact_space(str(rule_row.get("basis") or "")):
                    errors.append({"code": "basis_mismatch", "item_id": fid, "rule_id": rule_id})
                ok, why = _recompute(enc, conn_rule, region, f, rule_row, gender)
                if not ok:
                    errors.append({"code": "numeric_claim_mismatch", "item_id": fid, "reason": why})

    # ---- Phase 2: 通知解析 fail-closed gate ----
    # comprehensive 模式下，通知解析必须产出可用争议点；否则 block（不静默出报告）。
    points = load_json(WORK_DIR / "notice_points.json", {}).get("points", [])
    low_conf_pids = {p.get("point_id") for p in points if p.get("parse_status") == "low_confidence"}
    notice_by_point = {p.get("point_id"): p for p in points if p.get("point_id")}
    if ctx_mode == "comprehensive" and not points:
        errors.append({"code": "notice_unparsed"})  # 0 个争议点 → block，必须人工

    # ---- Phase 2: 申诉 + 对账校验 ----
    notice_pids = {p.get("point_id") for p in points} if points else None
    _validate_appeal_items(
        payload,
        ev_text,
        errors,
        low_conf_pids,
        notice_pids,
        ctx=ctx,
        recon_by_point=recon_by_point,
        notice_by_point=notice_by_point,
    )

    for idx, r in enumerate(payload.get("reconciliation") or []):
        key = (r.get("point_id"), r.get("check_id"))
        auth = recon_index.get(key)
        if auth is None or auth.get("status") == "invalid" or not auth.get("discrepancy"):
            errors.append({"code": "reconciliation_ref_not_found", "point_id": r.get("point_id"), "check_id": r.get("check_id")})
        elif not auth.get("source_evidence_ids") and not auth.get("absence_checked") and not auth.get("db_proof"):
            # 反驳须有取证：实物证据 / 缺失证明（existence not_found 的 absence-proof）/ DB 重算证明（rule_applicability 的 db_proof）
            errors.append({"code": "reconciliation_evidence_missing", "check_id": r.get("check_id")})

    result = {"valid": not errors, "errors": errors}
    write_json(WORK_DIR / "validation.json", result)
    print(f"wrote {WORK_DIR / 'validation.json'} valid={result['valid']}")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
