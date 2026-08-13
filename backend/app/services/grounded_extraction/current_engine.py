from __future__ import annotations

import re

from app.services.grounded_extraction.schemas import ExtractionCandidate, SourceUnit


_MEDICATION = re.compile(
    r"(?P<span>(?:(?P<route>口服|静脉滴注|静滴|静脉注射|皮下注射|肌内注射|外用)\s*)?"
    r"(?P<name>[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9·\-]{1,30})\s*"
    r"(?P<dose>\d+(?:\.\d+)?\s*(?:mg|g|μg|ug|ml|mL|IU|U|片|粒|袋|支))"
    r"(?:\s*[,，;；]?\s*(?P<frequency>每日\s*\d+\s*次|每日一次|每日两次|每\s*\d+\s*小时一次|"
    r"bid|tid|qd|q\d+h))?)",
    re.IGNORECASE,
)
_LAB = re.compile(
    r"(?P<span>(?P<item>血?肌酐|Scr|Cr|eGFR|CrCl|ALT|AST|INR|APTT|血钾|血钠|血糖|"
    r"白细胞|WBC|CRP|PCT|血红蛋白|Hb|血小板|PLT)\s*[:：]?\s*"
    r"(?P<value>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zμµ%/^+\-.0-9]+(?:/[A-Za-z]+)?))",
    re.IGNORECASE,
)
_DIAGNOSIS = re.compile(
    r"(?P<span>(?:诊断为|入院诊断[:：]?|出院诊断[:：]?)\s*"
    r"(?P<name>[\u4e00-\u9fffA-Za-z0-9·\-]{2,40}))"
)


def extract_current_candidates(unit: SourceUnit) -> list[ExtractionCandidate]:
    candidates: list[ExtractionCandidate] = []
    for match in _MEDICATION.finditer(unit.text):
        attrs = {
            key: value.strip()
            for key in ("name", "dose", "frequency", "route")
            if (value := str(match.groupdict().get(key) or "").strip())
        }
        candidates.append(
            ExtractionCandidate(
                fact_type="medication",
                extraction_text=match.group("span"),
                attributes=attrs,
                alignment_status="match_exact",
                char_start=match.start("span"),
                char_end=match.end("span"),
            )
        )
    for match in _LAB.finditer(unit.text):
        candidates.append(
            ExtractionCandidate(
                fact_type="lab",
                extraction_text=match.group("span"),
                attributes={
                    "item": match.group("item"),
                    "value": match.group("value"),
                    "unit": match.group("unit"),
                },
                alignment_status="match_exact",
                char_start=match.start("span"),
                char_end=match.end("span"),
            )
        )
    for match in _DIAGNOSIS.finditer(unit.text):
        candidates.append(
            ExtractionCandidate(
                fact_type="diagnosis",
                extraction_text=match.group("span"),
                attributes={"name": match.group("name")},
                alignment_status="match_exact",
                char_start=match.start("span"),
                char_end=match.end("span"),
            )
        )
    return candidates
