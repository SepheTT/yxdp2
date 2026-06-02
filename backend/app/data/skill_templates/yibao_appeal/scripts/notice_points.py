#!/usr/bin/env python3
from __future__ import annotations
import re
import patient_db
import rule_db
from appeal_utils import (NOTICE_NAME_RE, RULE_DB_PATH, WORK_DIR, list_input_files, load_json,
                          open_ro, read_text, runtime_path_to_local, split_sentences, write_json)


NOTICE_CONTENT_TOKENS = (
    "违规",
    "违规描述",
    "违规类型",
    "扣款",
    "拒付",
    "不予支付",
    "限定支付",
    "支付范围",
    "超出",
    "折价",
    "同切口",
    "同台",
)


def _notice_score(path, text: str) -> int:
    score = 0
    try:
        is_work_path = path.resolve(strict=False).is_relative_to(WORK_DIR.resolve(strict=False))
    except AttributeError:
        try:
            path.resolve(strict=False).relative_to(WORK_DIR.resolve(strict=False))
            is_work_path = True
        except ValueError:
            is_work_path = False
    if not is_work_path and NOTICE_NAME_RE.search(path.name):
        score += 30
    score += sum(10 for token in NOTICE_CONTENT_TOKENS if token in str(text or ""))
    return score


def find_notice_text() -> str | None:
    """通知正文：选择最像违规通知的文本，避免把泛化任务指令误当通知。"""
    candidates: list[tuple[int, str]] = []
    p = WORK_DIR / "notice_from_user.txt"
    if p.exists():
        text = read_text(p)
        meta = load_json(WORK_DIR / "notice_from_user.meta.json", {})
        if (
            isinstance(meta, dict)
            and meta.get("source") == "explicit_input_text"
            and meta.get("notice_present") is True
        ):
            score = 100
        else:
            score = _notice_score(p, text)
        if score > 0:
            candidates.append((score + 5, text))
    for f in list_input_files():
        if f.suffix.lower() not in {".txt", ".md"}:
            continue
        text = read_text(f)
        score = _notice_score(f, text)
        if score > 0:
            candidates.append((score, text))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


_VT_KEYWORDS = [
    ("药品限适应症", "药品限适应症"), ("限适应症", "药品限适应症"),
    ("限定支付范围", "药品限适应症"), ("限定支付", "药品限适应症"),
    ("重复", "一天内重复收费"), ("超频次", "一天内重复收费"), ("频次", "一天内重复收费"),
    ("过度检查", "过度检查"),
    ("超标准", "医疗服务项目限定单价收费"), ("限价", "医疗服务项目限定单价收费"), ("单价", "医疗服务项目限定单价收费"),
    ("性别", "医疗服务项目限性别使用"),
    ("儿童", "医疗服务项目限儿童使用"), ("年龄", "医疗服务项目限儿童使用"),
]
_DRUG_INDICATION_VT = "药品限适应症"
_DRUG_CHILD_FORBIDDEN_VT = "药品儿童禁用"
_DRUG_AGE_VTS = {_DRUG_CHILD_FORBIDDEN_VT, "药品年龄禁忌"}
_DRUG_ORDER_VTS = {_DRUG_INDICATION_VT, *_DRUG_AGE_VTS}
_VT_ALIASES = {
    _DRUG_INDICATION_VT: {_DRUG_INDICATION_VT, "超适应症用药"},
    _DRUG_CHILD_FORBIDDEN_VT: {_DRUG_CHILD_FORBIDDEN_VT, "药品年龄禁忌", "儿童禁用药品", "禁忌用药"},
}
_CODE_RE = re.compile(r"编码[：:]?\s*([A-Za-z0-9][A-Za-z0-9\-]{1,30})")
_COUNT_RE = re.compile(r"(\d+)\s*次")
_COUNT_LIMIT_RE = re.compile(r"(?:上限|限定|不超过|最多|限(?:制)?(?:为|定)?)\D{0,6}(\d+)\s*次")
_COUNT_LIMIT_FREQUENCY_CONTEXT_RE = re.compile(r"(?:上限|限定|不超过|最多|限(?:制)?(?:为|定)?)\D{0,6}(\d+)(?=\D{0,12}(?:频次|次数|开具|超出限定频次))")
_DATE_RE = re.compile(r"(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})")
_NAME_RE = re.compile(r"^[0-9.、\s]*([一-鿿A-Za-z0-9]+?)(?:（|\(|编码|无|单价|于|属|，|,|。|$)")
_BRACKET_RE = re.compile(r"[【\[\u3016]([^【】\[\]\u3016\u3017]+)[】\]\u3017]")
_SAME_INCISION_VT = "same_incision_discount"
_MULTI_ITEM_RELATION_TOKENS = ("与", "和", "+", "＋", "属同类型项目", "同类型项目", "重复使用")


def _infer_vt(text: str) -> str | None:
    if _is_same_incision_discount(text):
        return _SAME_INCISION_VT
    if _is_drug_child_forbidden_notice(text):
        return _DRUG_CHILD_FORBIDDEN_VT
    for kw, vt in _VT_KEYWORDS:
        if kw in text:
            return vt
    return None


def _is_same_incision_discount(text: str) -> bool:
    return (
        any(k in text for k in ("同切口", "同台"))
        and any(k in text for k in ("折价", "手术", "上浮"))
    )


def _is_drug_indication_notice(text: str) -> bool:
    return any(k in str(text or "") for k in ("药品限适应症", "限适应症", "限定支付范围", "超出医保限定", "支付范围"))


def _is_drug_child_forbidden_notice(text: str) -> bool:
    raw = str(text or "")
    return (
        "儿童禁用的药品" in raw
        or ("儿童" in raw and "禁用" in raw and any(token in raw for token in ("药品", "处方", "开具")))
        or ("未成年人" in raw and "禁用" in raw and any(token in raw for token in ("药品", "处方", "开具")))
    )


def _extract_drug_indication_item(text: str) -> str | None:
    cleaned = re.sub(r"《[^》]+》", "", str(text or ""))
    patterns = [
        r"(?:^|[，,；;。\n])\s*([一-鿿A-Za-z0-9（）()·\-]{2,80}?)(?:限[ⅠⅡⅢIVX一二三四0-9].{0,30})",
        r"涉及[：:]?\s*([一-鿿A-Za-z0-9（）()·\-]{2,80})",
        r"药品[：:]?\s*([一-鿿A-Za-z0-9（）()·\-]{2,80})",
    ]
    for pattern in patterns:
        m = re.search(pattern, cleaned)
        if not m:
            continue
        name = m.group(1).strip(" ，,；;。:：")
        name = re.sub(r"^(根据|现开具的|开具的|本次|患者)", "", name).strip(" ，,；;。:：")
        if name and name not in {"药品", "医保", "违规描述", "违规类型说明"}:
            return name
    return None


def _extract_drug_policy_limit(text: str, item: str | None) -> str | None:
    if not item:
        return None
    m = re.search(re.escape(item) + r"(?P<limit>限[^。；;\n]+)", str(text or ""))
    if m:
        return m.group("limit").strip()
    return None


def _clean_item_name(value: str | None) -> str | None:
    name = str(value or "").strip(" \t\r\n，,；;。:：、/[]【】〖〗")
    if not name:
        return None
    name = re.sub(r"^(诊疗项目|药品|项目|处方中存在儿童禁用的药品)", "", name).strip(" ，,；;。:：")
    if "/" in name:
        parts = [p.strip(" ，,；;。:：") for p in name.split("/") if p.strip(" ，,；;。:：")]
        if parts:
            name = parts[0]
    return name or None


def _extract_notice_item(text: str, vt: str | None, fallback_match) -> str | None:
    raw = str(text or "")
    brackets = [_clean_item_name(item) for item in _BRACKET_RE.findall(raw)]
    brackets = [item for item in brackets if item]
    if brackets:
        if vt == "一天内重复收费" and _extract_related_items(raw, vt):
            return " + ".join(dict.fromkeys(brackets))
        return brackets[0]

    patterns = []
    if vt in {"医疗服务项目限儿童使用", _DRUG_CHILD_FORBIDDEN_VT}:
        patterns.extend(
            [
                r"儿童禁用的药品\s*([一-鿿A-Za-z0-9（）()·\-_/]+)",
                r"未成年人禁用的药品\s*([一-鿿A-Za-z0-9（）()·\-_/]+)",
                r"存在儿童禁用的药品\s*([一-鿿A-Za-z0-9（）()·\-_/]+)",
                r"开具了\s*[0-9~～\-至岁月日\s]*使用的\s*([^，,；;。]+)",
                r"开具了\s*([^，,；;。]+)",
            ]
        )
    if vt == "一天内重复收费":
        patterns.extend(
            [
                r"诊疗项目\s*([^，,；;。]+?)\s*实际开具",
                r"项目\s*([^，,；;。]+?)\s*实际开具",
            ]
        )
    for pattern in patterns:
        m = re.search(pattern, raw)
        if m:
            item = _clean_item_name(m.group(1))
            if item:
                return item

    return _clean_item_name(fallback_match.group(1)) if fallback_match else None


def _extract_related_items(text: str, vt: str | None) -> list[str]:
    """Extract non-surgical multi-item relationships from a notice sentence.

    Same-incision surgery keeps its existing parser; this helper covers ordinary
    repeated/same-type project notices such as "会阴护理/会阴护理 与 一级护理/一级护理".
    """
    raw = str(text or "")
    if vt != "一天内重复收费":
        return []
    if not any(token in raw for token in _MULTI_ITEM_RELATION_TOKENS):
        return []
    brackets = [_clean_item_name(item) for item in _BRACKET_RE.findall(raw)]
    out: list[str] = []
    seen: set[str] = set()
    for item in brackets:
        if not item or item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out if len(out) >= 2 else []


def _drug_indication_point(text: str, point_id: str) -> dict | None:
    if not _is_drug_indication_notice(text):
        return None
    item = _extract_drug_indication_item(text)
    if not item:
        return None
    return {
        "point_id": point_id,
        "raw_text": str(text or "").strip(),
        "alleged_item": item,
        "alleged_code": None,
        "alleged_count": None,
        "alleged_date": _norm_date(_DATE_RE.search(str(text or ""))),
        "alleged_violation_type": _DRUG_INDICATION_VT,
        "involved_items": [],
        "policy_limit": _extract_drug_policy_limit(str(text or ""), item),
        "parse_status": "parsed",
    }


def _base_surgery_name(value: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[（(]\s*上浮\s*\d+(?:\.\d+)?%\s*[）)]", "", text)
    return text.strip("，,、/ ;；")


def _extract_same_incision_items(text: str) -> list[str]:
    raw_parts: list[str] = []
    for content in _BRACKET_RE.findall(text):
        if _DATE_RE.search(content) and not any(sep in content for sep in (",", "，", "、", "/")):
            continue
        if "术" not in content and "上浮" not in content:
            continue
        raw_parts.extend(re.split(r"[/,，、;；]+", content))
    if not raw_parts:
        m = re.search(r"开具(.+?)属同切口", text)
        if m:
            raw_parts.extend(re.split(r"[/,，、;；]+", m.group(1)))
    out: list[str] = []
    seen: set[str] = set()
    for part in raw_parts:
        name = _base_surgery_name(part)
        if not name or "术" not in name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def _norm_date(m) -> str | None:
    if not m:
        return None
    y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
    return f"{y}-{mo:02d}-{d:02d}"


def _count_limit(text: str) -> int | None:
    raw = str(text or "")
    m = _COUNT_LIMIT_RE.search(raw)
    if not m and any(token in raw for token in ("频次", "次数", "开具")):
        m = _COUNT_LIMIT_FREQUENCY_CONTEXT_RE.search(raw)
    return int(m.group(1)) if m else None


def parse_points(text: str) -> list[dict]:
    points = []
    drug_point = _drug_indication_point(text, "P1")
    if drug_point:
        points.append(drug_point)
    sentences = [s for s in split_sentences(text)
                 if any(k in s for k, _ in _VT_KEYWORDS)
                 or _is_same_incision_discount(s)
                 or "不予支付" in s
                 or "扣款" in s]
    for s in sentences:
        if drug_point and _is_drug_indication_notice(s):
            continue
        code_m = _CODE_RE.search(s)
        count_m = _COUNT_RE.search(s)
        name_m = _NAME_RE.search(s)
        vt = _infer_vt(s)
        if vt == _SAME_INCISION_VT:
            involved = _extract_same_incision_items(s)
        else:
            involved = _extract_related_items(s, vt)
        alleged_item = " + ".join(involved) if involved else _extract_notice_item(s, vt, name_m)
        points.append({
            "point_id": f"P{len(points) + 1}", "raw_text": s,
            "alleged_item": alleged_item,
            "alleged_code": code_m.group(1) if code_m else None,
            "alleged_count": int(count_m.group(1)) if count_m else None,
            "policy_limit_count": _count_limit(s),
            "alleged_date": _norm_date(_DATE_RE.search(s)),
            "alleged_violation_type": vt,
            "involved_items": involved,
            "parse_status": "parsed" if vt else "low_confidence",
        })
    return points


def _match_items(point, enc) -> tuple[str, list[str], str | None]:
    code = point.get("alleged_code")
    if code:
        rows = enc.execute("SELECT DISTINCT mi_code FROM fee_item WHERE mi_code = ?", (code,)).fetchall()
        if rows:
            return "matched", [code], None
    name = point.get("alleged_item")
    if name:
        where, params = patient_db.item_name_like_sql("item_name", name)
        rows = enc.execute(
            f"SELECT DISTINCT mi_code FROM fee_item WHERE {where} AND mi_code IS NOT NULL",
            tuple(params),
        ).fetchall()
        codes = [r["mi_code"] for r in rows]
        if len(codes) == 1:
            return "matched", codes, None
        if len(codes) > 1:
            return "ambiguous", codes, f"项目名 '{name}' 命中 {len(codes)} 个收费项"
        if point.get("alleged_violation_type") in _DRUG_ORDER_VTS:
            order_rows = patient_db.order_lines_for_item_name(enc, name)
            order_codes = list(dict.fromkeys([
                str(row.get("mi_code") or "").strip()
                for row in order_rows
                if str(row.get("mi_code") or "").strip()
            ]))
            if len(order_codes) == 1:
                return "matched_order", order_codes, None
            if len(order_codes) > 1:
                return "ambiguous", order_codes, f"药品名 '{name}' 命中 {len(order_codes)} 个医嘱编码"
            if order_rows:
                return "matched_order", [], f"药品 '{name}' 存在于医嘱，但医嘱未提供医保/药品编码"
    return "not_found", [], None


def _match_involved_items(point, enc) -> tuple[str, list[str], str | None, list[dict]]:
    matches: list[dict] = []
    all_codes: list[str] = []
    seen_codes: set[str] = set()
    missing: list[str] = []
    for name in point.get("involved_items") or []:
        where, params = patient_db.item_name_like_sql("item_name", name)
        rows = enc.execute(
            f"SELECT DISTINCT mi_code FROM fee_item WHERE {where} "
            "AND mi_code IS NOT NULL AND mi_code != ''",
            tuple(params),
        ).fetchall()
        codes = [r["mi_code"] for r in rows]
        for code in codes:
            if code not in seen_codes:
                seen_codes.add(code)
                all_codes.append(code)
        status = "matched" if codes else "not_found"
        if not codes:
            missing.append(name)
        matches.append({
            "alleged_item": name,
            "match_status": status,
            "candidate_mi_codes": codes,
            "match_criteria": " OR ".join(f"item_name LIKE '%{variant}%'" for variant in patient_db.item_name_variants(name)),
        })
    if not matches:
        return "not_found", [], "多项目通知未解析出独立项目", matches
    if len(missing) == len(matches):
        return "not_found", [], f"多项目通知逐项查询均未命中收费项：{', '.join(missing)}", matches
    if missing:
        return "ambiguous", all_codes, f"多项目通知部分项目未命中收费项：{', '.join(missing)}", matches
    return "matched", all_codes, None, matches


def _match_same_incision_items(point, enc) -> tuple[str, list[str], str | None, list[dict]]:
    matches: list[dict] = []
    all_codes: list[str] = []
    seen_codes: set[str] = set()
    missing: list[str] = []
    for name in point.get("involved_items") or []:
        where, params = patient_db.item_name_like_sql("item_name", name)
        rows = enc.execute(
            f"SELECT DISTINCT mi_code FROM fee_item WHERE {where} "
            "AND mi_code IS NOT NULL AND mi_code != '' AND COALESCE(refund_flag,0)=0",
            tuple(params),
        ).fetchall()
        codes = [r["mi_code"] for r in rows]
        for code in codes:
            if code not in seen_codes:
                seen_codes.add(code)
                all_codes.append(code)
        status = "matched" if codes else "not_found"
        if not codes:
            missing.append(name)
        matches.append({"alleged_item": name, "match_status": status, "candidate_mi_codes": codes})
    if not matches:
        return "ambiguous", [], "同切口折价通知未解析出组合手术项目", matches
    if missing:
        return "not_found", all_codes, f"组合手术项目未全部命中收费项：{', '.join(missing)}", matches
    return "matched", all_codes, None, matches


def _map_rules(point, mi_code, rule, region) -> tuple[str, list[str], str | None]:
    if not mi_code:
        return "none", [], None
    vt = point.get("alleged_violation_type")
    rules = rule_db.applicable_rules(rule, mi_code, region)
    accepted_types = _VT_ALIASES.get(vt, {vt} if vt else set())
    ids = [r["id"] for r in rules if not vt or r["violation_type"] in accepted_types]
    if len(ids) == 1:
        return "unique", ids, None
    if len(ids) > 1:
        return "multiple", ids, f"{vt or '该类'} 在该项目下命中 {len(ids)} 条规则"
    return "none", [], None


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    text = find_notice_text()
    if not ctx.get("notice_present") or text is None:
        write_json(WORK_DIR / "notice_points.json", {"points": [], "skipped": "no_notice"})
        return 0
    points = parse_points(text)
    rule = open_ro(RULE_DB_PATH)
    region = ctx.get("region")

    if ctx.get("source_kind") == "structured":
        enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
        for p in points:
            if p.get("alleged_violation_type") == _SAME_INCISION_VT:
                ms, cand_codes, item_reason, item_matches = _match_same_incision_items(p, enc)
                p["match_status"], p["candidate_mi_codes"], p["item_ambiguity_reason"] = ms, cand_codes, item_reason
                p["item_matches"] = item_matches
                p["matched_mi_code"] = cand_codes[0] if len(cand_codes) == 1 else None
                p["rule_match_status"], p["candidate_rule_ids"], p["rule_ambiguity_reason"] = "none", [], None
                continue
            if p.get("involved_items"):
                ms, cand_codes, item_reason, item_matches = _match_involved_items(p, enc)
                p["match_status"], p["candidate_mi_codes"], p["item_ambiguity_reason"] = ms, cand_codes, item_reason
                p["item_matches"] = item_matches
                p["matched_mi_code"] = cand_codes[0] if len(cand_codes) == 1 else None
                p["rule_match_status"], p["candidate_rule_ids"], p["rule_ambiguity_reason"] = "none", [], None
                continue
            ms, cand_codes, item_reason = _match_items(p, enc)
            p["match_status"], p["candidate_mi_codes"], p["item_ambiguity_reason"] = ms, cand_codes, item_reason
            matched_code = cand_codes[0] if ms in {"matched", "matched_order"} and cand_codes else None
            p["matched_mi_code"] = matched_code
            rms, cand_rules, rule_reason = _map_rules(p, matched_code, rule, region)
            p["rule_match_status"], p["candidate_rule_ids"], p["rule_ambiguity_reason"] = rms, cand_rules, rule_reason
    else:  # 文本源：无结构化项目，按名称做尽力而为的规则 basis 查找
        for p in points:
            p["match_status"], p["candidate_mi_codes"], p["item_ambiguity_reason"] = "text_only", [], None
            p["matched_mi_code"] = None
            name = p.get("alleged_item")
            ids = []
            if name:
                where, params = patient_db.item_name_like_sql("medical_item_name", name)
                rows = rule.execute(
                    f"SELECT id FROM medical_item_rule WHERE {where} AND status=1 LIMIT 5",
                    tuple(params),
                ).fetchall()
                ids = [r[0] for r in rows]
            p["rule_match_status"] = "multiple" if len(ids) > 1 else ("unique" if ids else "none")
            p["candidate_rule_ids"] = ids
            p["rule_ambiguity_reason"] = f"名称匹配 {len(ids)} 条规则" if len(ids) > 1 else None

    write_json(WORK_DIR / "notice_points.json", {"points": points})
    print(f"wrote {WORK_DIR / 'notice_points.json'} points={len(points)} source={ctx.get('source_kind')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
