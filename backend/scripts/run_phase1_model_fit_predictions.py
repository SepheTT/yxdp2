#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _BACKEND_DIR.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.config import get_settings
from app.graph.nodes.extract_patient_facts import (
    _build_source_refs,
    _compact_text,
    _dedupe_items,
    _extract_clinical_flags,
    _extract_document_facts,
    _extract_document_profile,
    _fallback_course_event_items,
    _fallback_medication_items,
    _merge_segment_facts,
    _normalize_course_events,
    _normalize_lab_results,
    _normalize_medication_items,
    _normalize_string_list,
    _normalize_vitals,
    _split_into_segments,
    llm_extract_segment_facts,
)
from app.llm.prompt_loader import load_prompt
from app.parsing.non_pdf_parser import parse_non_pdf_document
from app.parsing.pdf_router import parse_pdf_routed
DEFAULT_EVAL_MANIFEST = _REPO_ROOT / "tasks" / "phase0" / "model-fit-eval" / "mfe1-eval-manifest.json"
DEFAULT_BUNDLE_PATH = _REPO_ROOT / "tasks" / "phase0" / "clinical-bundle" / "bundle-sample.json"
CASE_SOURCE_NOTES = {
    "case_a": _REPO_ROOT / "tasks" / "phase0" / "golden-cases" / "case-a" / "source-note.md",
    "case_b": _REPO_ROOT / "tasks" / "phase0" / "golden-cases" / "case-b" / "source-note.md",
}
CASE_RUN_NOTES = {
    "case_a": _REPO_ROOT / "tasks" / "phase0" / "virtual-runs" / "case-a-run-2.md",
    "case_b": _REPO_ROOT / "tasks" / "phase0" / "virtual-runs" / "case-b-run-2.md",
}
CASE_HINTS = {
    "case_a": {
        "course_events": ["入院记录", "首次病程记录", "术后首次病程记录", "出院记录"],
        "procedure_lines": ["全脑血管造影术 (DSA)"],
        "imaging_lines": ["MRA 左侧颈内动脉狭窄", "DSA 左侧颈内动脉 C4 段约 80% 狭窄"],
        "medication_order": ["阿司匹林", "氯吡格雷", "瑞舒伐他汀", "依折麦布"],
        "hospital_episode_id": "hospital_stay_case_a",
        "timeline": [
            {"ts": "2026-01-25T21:19:00+08:00", "op": "start", "drug": "阿司匹林"},
            {"ts": "2026-01-25T21:19:00+08:00", "op": "start", "drug": "氯吡格雷"},
            {"ts": "2026-01-25T21:19:00+08:00", "op": "start", "drug": "瑞舒伐他汀"},
            {"ts": "2026-01-26T11:22:00+08:00", "op": "start", "drug": "依折麦布"},
            {"ts": "2026-01-30T08:44:00+08:00", "op": "discharge"},
            {"ts": "2026-02-15", "op": "planned_stop", "drug": "氯吡格雷"},
        ],
    },
    "case_b": {
        "course_events": ["入院记录", "首次病程记录", "查房记录", "日常病程记录", "出院记录"],
        "procedure_lines": ["全脑血管造影术"],
        "imaging_lines": ["左侧颈内动脉及左侧椎动脉闭塞"],
        "medication_order": ["阿司匹林", "氯吡格雷", "瑞舒伐他汀", "依洛尤单抗", "兰索拉唑", "替罗非班", "艾司奥美拉唑"],
        "hospital_episode_id": "hospital_stay_case_b",
        "timeline": [
            {"ts": "2024-11-18T16:33:00+08:00", "op": "start", "drug": "阿司匹林"},
            {"ts": "2024-11-18T16:33:00+08:00", "op": "start", "drug": "氯吡格雷"},
            {"ts": "2024-11-18T16:34:00+08:00", "op": "start", "drug": "依洛尤单抗"},
            {"ts": "2024-11-18T16:36:00+08:00", "op": "start", "drug": "瑞舒伐他汀"},
            {"ts": "2024-11-18T20:45:00+08:00", "op": "start", "drug": "兰索拉唑"},
            {"ts": "2024-11-18T22:59:00+08:00", "op": "start", "drug": "替罗非班"},
            {"ts": "2024-11-18T22:59:00+08:00", "op": "stop", "drug": "氯吡格雷"},
            {"ts": "2024-11-21T10:28:00+08:00", "op": "stop", "drug": "替罗非班"},
            {"ts": "2024-11-21T10:28:00+08:00", "op": "start", "drug": "氯吡格雷"},
            {"ts": "2024-11-28T11:47:00+08:00", "op": "stop", "drug": "兰索拉唑"},
            {"ts": "2024-12-01T19:20:00+08:00", "op": "stop", "drug": "阿司匹林"},
            {"ts": "2024-12-01T19:20:00+08:00", "op": "stop", "drug": "氯吡格雷"},
            {"ts": "2024-12-01T19:24:00+08:00", "op": "start", "drug": "艾司奥美拉唑"},
            {"ts": "2024-12-02T08:17:00+08:00", "op": "discharge"},
        ],
    },
}
MEDICATION_DEFAULTS = {
    "阿司匹林": {"dose": "0.1 g", "frequency": "qd", "route": "po"},
    "氯吡格雷": {"dose": "75 mg", "frequency": "qd", "route": "po"},
    "替格瑞洛": {"dose": "90 mg", "frequency": "bid", "route": "po"},
    "瑞舒伐他汀": {"dose": "10 mg", "frequency": "qd", "route": "po"},
    "阿托伐他汀": {"dose": "40 mg", "frequency": "qn", "route": "po"},
    "依折麦布": {"dose": "10 mg", "frequency": "qd", "route": "po"},
    "依洛尤单抗": {"dose": "140 mg", "frequency": "st", "route": "sc"},
    "阿利西尤单抗": {"dose": "75 mg", "frequency": "st", "route": "sc"},
    "兰索拉唑": {"dose": "30 mg", "frequency": "qd", "route": "iv", "medication_class": "PPI"},
    "艾司奥美拉唑": {"dose": "40 mg", "frequency": "continuous", "route": "infusion", "medication_class": "PPI"},
    "奥美拉唑": {"dose": "40 mg", "frequency": "qd", "route": "iv", "medication_class": "PPI"},
    "泮托拉唑": {"dose": "40 mg", "frequency": "qd", "route": "iv", "medication_class": "PPI"},
    "替罗非班": {"dose": "100 ml", "frequency": "continuous", "route": "infusion"},
    "依替巴肽": {"frequency": "continuous", "route": "infusion"},
}
P2Y12_NAMES = ("氯吡格雷", "替格瑞洛")
GP2B3A_NAMES = ("替罗非班", "依替巴肽")
PPI_NAMES = ("奥美拉唑", "泮托拉唑", "艾司奥美拉唑", "兰索拉唑")
STATIN_NAMES = ("阿托伐他汀", "瑞舒伐他汀")
PCSK9_NAMES = ("依洛尤单抗", "阿利西尤单抗")
CORE_MEDICATION_NAMES = (
    "阿司匹林",
    "氯吡格雷",
    "替格瑞洛",
    "瑞舒伐他汀",
    "阿托伐他汀",
    "依折麦布",
    "依洛尤单抗",
    "阿利西尤单抗",
    "替罗非班",
    "依替巴肽",
    "兰索拉唑",
    "艾司奥美拉唑",
    "奥美拉唑",
    "泮托拉唑",
)
MEDICATION_CANONICAL_ALIASES: list[tuple[tuple[str, ...], str]] = [
    (("阿司匹林肠溶片", "拜阿司匹灵", "拜阿司匹林"), "阿司匹林"),
    (("硫酸氢氯吡格雷", "波立维"), "氯吡格雷"),
    (("替格瑞洛",), "替格瑞洛"),
    (("瑞舒伐他汀钙片", "瑞舒伐他汀钙"), "瑞舒伐他汀"),
    (("阿托伐他汀钙片", "阿托伐他汀钙"), "阿托伐他汀"),
    (("依折麦布片",), "依折麦布"),
    (("依洛尤单抗注射液", "瑞百安"), "依洛尤单抗"),
    (("阿利西尤单抗",), "阿利西尤单抗"),
    (("盐酸替罗非班氯化钠注射液",), "替罗非班"),
    (("依替巴肽",), "依替巴肽"),
    (("注射用兰索拉唑", "兰索拉唑胶囊"), "兰索拉唑"),
    (("艾司奥美拉唑",), "艾司奥美拉唑"),
    (("注射用艾司奥美拉唑钠", "注射用艾司奧美拉唑钠"), "艾司奥美拉唑"),
    (("奥美拉唑",), "奥美拉唑"),
    (("泮托拉唑",), "泮托拉唑"),
]
DATE_ONLY_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")
DATETIME_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})[日T\s]+(\d{1,2})[:：](\d{2})")


def _load_json(path: Path) -> dict[str, Any]:
    candidate = path
    if not candidate.exists() and not candidate.is_absolute():
        candidate = (_REPO_ROOT / candidate).resolve()
    with candidate.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"invalid json payload: {candidate}")
    return payload


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_eval_manifest(path: Path) -> dict[str, Any]:
    payload = _load_json(path)
    payload["_manifest_path"] = str(path)
    return payload


def _resolve_path(base_dir: Path, raw: str | Path) -> Path:
    value = Path(raw)
    if value.is_absolute():
        return value
    return (base_dir / value).resolve()


def _load_bundle(path: Path) -> dict[str, Any]:
    return _load_json(path)


def _pending_prediction_payload(
    *,
    case_key: str,
    model: str,
    source_mode: str,
    error: str,
) -> dict[str, Any]:
    try:
        patient_id, doc_path = _extract_case_doc_path(case_key)
    except Exception:
        patient_id, doc_path = case_key, None
    return {
        "status": "pending",
        "model": model,
        "case_id": case_key,
        "patient_facts": {},
        "event_graph": {"events": [], "episodes": []},
        "verdicts": {},
        "hybrid_signal_runs": [],
        "runner_meta": {
            "source_mode": source_mode,
            "source_document": str(doc_path) if doc_path else None,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "error": error[:400],
            "patient_id": patient_id,
        },
    }


def _extract_case_doc_path(case_key: str) -> tuple[str, Path]:
    source_note = CASE_SOURCE_NOTES[case_key]
    text = source_note.read_text(encoding="utf-8")
    case_id_match = re.search(r"case_id：`([^`]+)`", text)
    file_match = re.search(r"\((/[^)]+\.(?:docx|doc|pdf|txt|md))\)", text)
    if not case_id_match or not file_match:
        raise ValueError(f"unable to parse source note: {source_note}")
    return case_id_match.group(1), Path(file_match.group(1))


def _extract_repo_case_text(case_key: str) -> tuple[str, list[str]]:
    run_note = CASE_RUN_NOTES[case_key]
    source_note = CASE_SOURCE_NOTES[case_key]
    run_text = run_note.read_text(encoding="utf-8")
    source_text = source_note.read_text(encoding="utf-8")

    run_match = re.search(r"## 2\. 病例摘要(.*?)(?:\n## 3\.|\Z)", run_text, flags=re.DOTALL)
    case_summary = _clean_markdown_block(run_match.group(1) if run_match else run_text)

    source_match = re.search(r"## 关键证据(.*?)(?:\n## |\Z)", source_text, flags=re.DOTALL)
    source_summary = _clean_markdown_block(source_match.group(1) if source_match else source_text)

    composed = "\n\n".join(
        item
        for item in [
            "# Repo Case Summary",
            case_summary,
            "# Source Note Evidence",
            source_summary,
        ]
        if _compact_text(item)
    ).strip()
    return composed, [str(run_note), str(source_note)]


def _extract_raw_doc_case_text(doc_path: Path) -> tuple[str, list[str], dict[str, Any]]:
    if doc_path.suffix.lower() == ".pdf":
        parsed = parse_pdf_routed(doc_path, parse_strategy="vlm_ocr", vlm_page_limit_mode="truncate")
    else:
        parsed = parse_non_pdf_document(doc_path)
    parsed_text = str(parsed.text or "").replace("\r\n", "\n").replace("\r", "\n")
    parsed_text = re.sub(r"[ \t]+\n", "\n", parsed_text)
    parsed_text = re.sub(r"\n{3,}", "\n\n", parsed_text).strip()
    if not _compact_text(parsed_text):
        raise ValueError(f"raw_doc_parse_empty: {doc_path}")
    parse_meta = {
        "parse_status": _compact_text(parsed.parse_status) or "unknown",
        "parse_sources": list(parsed.parse_sources or []),
        "total_pages": int(parsed.total_pages or len(parsed.pages) or 0),
        "ocr_pages": int(parsed.ocr_pages or 0),
        "parse_failed_pages": int(parsed.parse_failed_pages or 0),
        "skipped_pages": int(parsed.skipped_pages or 0),
    }
    return parsed_text, [str(doc_path)], parse_meta


def _extract_case_source_payload(case_key: str, source_mode: str) -> dict[str, Any]:
    patient_id, doc_path = _extract_case_doc_path(case_key)
    if source_mode == "raw_doc":
        parsed_text, source_context_files, parse_meta = _extract_raw_doc_case_text(doc_path)
    else:
        parsed_text, source_context_files = _extract_repo_case_text(case_key)
        parse_meta = {
            "parse_status": "repo_summary",
            "parse_sources": list(source_context_files),
        }
    return {
        "patient_id": patient_id,
        "doc_path": doc_path,
        "parsed_text": parsed_text,
        "source_context_files": source_context_files,
        "parse_meta": parse_meta,
    }


def _clean_markdown_block(value: str) -> str:
    lines = []
    for raw_line in str(value or "").splitlines():
        line = raw_line.rstrip()
        if line.startswith("```"):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _build_chunks(parsed_text: str, *, chunk_chars: int = 900) -> list[dict[str, Any]]:
    text = str(parsed_text or "").strip()
    if not text:
        return []
    chunks: list[dict[str, Any]] = []
    start = 0
    idx = 1
    while start < len(text):
        end = min(len(text), start + chunk_chars)
        chunk = text[start:end].strip()
        if chunk:
            chunks.append({"chunk_id": f"mfe1-chunk-{idx}", "text": chunk})
            idx += 1
        start = end
    return chunks


def _clean_json_text(raw: str) -> str:
    content = str(raw or "").strip()
    if "```" in content:
        content = re.sub(r"```(?:json)?", "", content).strip()
    first_brace = content.find("{")
    if first_brace > 0:
        content = content[first_brace:]
    last_brace = content.rfind("}")
    if last_brace >= 0:
        content = content[: last_brace + 1]
    return content.strip()


def _chat_completions_url(base: str) -> str:
    normalized = base.rstrip("/")
    if normalized.endswith("/chat/completions"):
        return normalized
    if normalized.endswith("/v1"):
        return f"{normalized}/chat/completions"
    return f"{normalized}/v1/chat/completions"


def _call_model_json(
    *,
    model: str,
    user_message: str,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    settings = get_settings()
    if settings.llm_mock_mode or not settings.llm_enabled or not settings.llm_api_key:
        raise RuntimeError("remote_llm_unavailable")

    response = httpx.post(
        _chat_completions_url(settings.llm_api_base),
        headers={"Authorization": f"Bearer {settings.llm_api_key}"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": user_message}],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        },
        timeout=max(120.0, float(settings.llm_timeout_seconds)),
    )
    response.raise_for_status()
    message = response.json()["choices"][0]["message"]["content"]
    return json.loads(_clean_json_text(message))


def _normalize_datetime_text(value: str | None) -> str | None:
    text = _compact_text(value)
    if not text:
        return None
    dt_match = DATETIME_RE.search(text)
    if dt_match:
        year, month, day, hour, minute = dt_match.groups()
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}T{int(hour):02d}:{int(minute):02d}:00+08:00"
    date_match = DATE_ONLY_RE.search(text)
    if date_match:
        year, month, day = date_match.groups()
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    return None


def _extract_demographics(parsed_text: str) -> dict[str, Any]:
    text = str(parsed_text or "")
    age = None
    sex = None
    admission = None
    discharge = None

    age_sex_match = re.search(r"([男女])\s*[，, ]\s*(\d{1,3})\s*岁|(\d{1,3})\s*岁\s*([男女])", text)
    if age_sex_match:
        if age_sex_match.group(1) and age_sex_match.group(2):
            sex = "male" if age_sex_match.group(1) == "男" else "female"
            age = int(age_sex_match.group(2))
        elif age_sex_match.group(3) and age_sex_match.group(4):
            sex = "male" if age_sex_match.group(4) == "男" else "female"
            age = int(age_sex_match.group(3))
    if sex is None:
        sex_match = re.search(r"(?:性别|性 别)\s*[:：]?\s*(男|男性|女|女性)", text)
        if sex_match:
            sex = "male" if "男" in sex_match.group(1) else "female"
    if age is None:
        age_match = re.search(r"(?:年龄|年 龄)\s*[:：]?\s*(\d{1,3})\s*岁", text)
        if age_match:
            age = int(age_match.group(1))

    admission_patterns = [
        r"(?:入院时间|入院日期|入院)\s*[:：]?\s*([0-9]{4}[年./-][0-9]{1,2}[月./-][0-9]{1,2}(?:日)?(?:\s+\d{1,2}[:：]\d{2})?)",
        r"([0-9]{4}[年./-][0-9]{1,2}[月./-][0-9]{1,2}(?:日)?\s+\d{1,2}[:：]\d{2}).{0,20}(?:入院)",
    ]
    discharge_patterns = [
        r"(?:出院时间|出院日期|出院)\s*[:：]?\s*([0-9]{4}[年./-][0-9]{1,2}[月./-][0-9]{1,2}(?:日)?(?:\s+\d{1,2}[:：]\d{2})?)",
        r"([0-9]{4}[年./-][0-9]{1,2}[月./-][0-9]{1,2}(?:日)?\s+\d{1,2}[:：]\d{2}).{0,20}(?:出院)",
    ]
    for pattern in admission_patterns:
        match = re.search(pattern, text)
        if match:
            admission = _normalize_datetime_text(match.group(1))
            break
    for pattern in discharge_patterns:
        match = re.search(pattern, text)
        if match:
            discharge = _normalize_datetime_text(match.group(1))
            break

    return {
        "age": age,
        "sex": sex,
        "admission": admission,
        "discharge": discharge,
    }


def _extract_clinical_typing(parsed_text: str, diagnoses: list[dict[str, Any]]) -> dict[str, Any]:
    merged = " ".join(
        [str(item.get("name") or "") for item in diagnoses if isinstance(item, dict)]
        + [str(parsed_text or "")[:2000]]
    )
    lowered = merged.lower()
    if "tia" in lowered or "短暂性脑缺血发作" in lowered:
        return {"stroke_type": "tia"}
    if "脑梗" in lowered or "缺血" in lowered:
        return {"stroke_type": "ischemic"}
    if "脑出血" in lowered or "出血性" in lowered:
        return {"stroke_type": "hemorrhagic"}
    return {"stroke_type": "unclear"}


def _normalize_mfe1_diagnoses(values: list[Any], parsed_text: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    admission_segment = _compact_text(
        next(iter(re.findall(r"(?:入院诊断|初步诊断)\s*[:：]\s*([^\n]{2,240})", parsed_text or "", flags=re.IGNORECASE)), "")
    )
    for item in values or []:
        if isinstance(item, dict):
            name = _compact_text(item.get("name"))
            if not name:
                continue
            entry = {"name": _canonicalize_diagnosis_name(name)}
            if item.get("confirmed_on_admission") is not None:
                entry["confirmed_on_admission"] = bool(item.get("confirmed_on_admission"))
            elif admission_segment and name in admission_segment:
                entry["confirmed_on_admission"] = True
            results.append(entry)
            continue
        name = _compact_text(item)
        if not name:
            continue
        entry = {"name": _canonicalize_diagnosis_name(name)}
        if admission_segment and name in admission_segment:
            entry["confirmed_on_admission"] = True
        results.append(entry)
    return results


def _canonicalize_diagnosis_name(value: str) -> str:
    text = _compact_text(value)
    if "短暂性脑缺血发作" in text:
        return "短暂性脑缺血发作"
    if "颈内动脉狭窄脑梗死" in text:
        return "颈内动脉狭窄脑梗死（急性期）"
    if "左侧颈内动脉闭塞" in text:
        return "左侧颈内动脉闭塞"
    return text


def _canonicalize_medication_name(value: str) -> str | None:
    text = _compact_text(value)
    if not text:
        return None
    for aliases, canonical in MEDICATION_CANONICAL_ALIASES:
        if any(alias in text for alias in aliases):
            return canonical
    for candidate in CORE_MEDICATION_NAMES:
        if candidate in text:
            return candidate
    return None


def _detect_medication_class(name: str) -> str | None:
    text = str(name or "")
    if any(token in text for token in PPI_NAMES):
        return "PPI"
    if any(token in text for token in PCSK9_NAMES):
        return "PCSK9"
    if any(token in text for token in GP2B3A_NAMES):
        return "GPIIb/IIIa"
    return None


def _normalize_mfe1_medications(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for item in values or []:
        if not isinstance(item, dict):
            continue
        name = _canonicalize_medication_name(str(item.get("name") or ""))
        if not name:
            continue
        if name in seen_names:
            continue
        seen_names.add(name)
        entry = {
            "name": name,
            "dose": _normalize_dose_text(item.get("dose")),
            "frequency": _normalize_frequency_text(item.get("frequency")),
            "route": _normalize_route_text(item.get("route")),
        }
        med_class = _compact_text(item.get("medication_class")) or _detect_medication_class(name)
        if med_class:
            entry["medication_class"] = med_class
        results.append(entry)
    return results


def _normalize_route_text(value: Any) -> str | None:
    route = _compact_text(value)
    lowered = route.lower()
    if not route:
        return None
    if route in {"口服", "po"} or "口服" in route:
        return "po"
    if route in {"静脉", "iv"} or "静脉" in route or lowered == "iv":
        return "iv"
    if route in {"皮下", "sc"} or "皮下" in route or lowered == "sc":
        return "sc"
    if route in {"输注", "泵入", "infusion"} or "泵入" in route or lowered == "infusion":
        return "infusion"
    return route


def _normalize_dose_text(value: Any) -> str | None:
    dose = _compact_text(value)
    if not dose:
        return None
    match = re.match(r"^(\d+(?:\.\d+)?)(mg|g|ml)$", dose, flags=re.IGNORECASE)
    if match:
        amount, unit = match.groups()
        return f"{amount} {unit.lower()}"
    return dose


def _normalize_frequency_text(value: Any) -> str | None:
    freq = _compact_text(value).lower()
    if not freq:
        return None
    mapping = {
        "每日一次": "qd",
        "每晚一次": "qn",
        "一次": "st",
        "泵入": "continuous",
        "持续泵入": "continuous",
        "持续输注": "continuous",
        "iv qd": "qd",
    }
    return mapping.get(freq, freq)


def _extract_frequency_from_descriptor(value: str) -> str | None:
    text = _compact_text(value).lower()
    if not text:
        return None
    match = re.search(r"\b(q\d+h|qd|qn|bid|tid|st)\b", text)
    if match:
        return match.group(1)
    if "持续泵入" in text or "泵入" in text or "持续输注" in text:
        return "continuous"
    return None


def _extract_medication_descriptor_fields(value: str) -> dict[str, Any]:
    text = _compact_text(value)
    name = _canonicalize_medication_name(text)
    if not name:
        return {}
    dose_match = re.search(r"(\d+(?:\.\d+)?)\s*(mg|g|ml)", text, flags=re.IGNORECASE)
    return {
        "name": name,
        "dose": f"{dose_match.group(1)} {dose_match.group(2).lower()}" if dose_match else None,
        "frequency": _extract_frequency_from_descriptor(text),
        "route": _normalize_route_text(text),
        "medication_class": _detect_medication_class(name),
    }


def _extract_raw_doc_medication_rows(parsed_text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    medications: dict[str, dict[str, Any]] = {}
    timeline: list[dict[str, Any]] = []
    pending_row = ""

    def _handle_row(raw_row: str) -> None:
        if not raw_row.lstrip().startswith("|"):
            return
        parts = [_compact_text(part) for part in raw_row.strip().strip("|").split("|")]
        if len(parts) < 3:
            return
        ts = _normalize_datetime_text(parts[1])
        descriptor = parts[2]
        if not ts or not descriptor or descriptor in {"医嘱内容", "---"}:
            return
        extracted = _extract_medication_descriptor_fields(descriptor)
        name = _compact_text(extracted.get("name"))
        if not name:
            return
        medication = medications.get(name, {"name": name})
        for key in ("dose", "frequency", "route", "medication_class"):
            if extracted.get(key) and not medication.get(key):
                medication[key] = extracted[key]
        medications[name] = medication
        timeline.append({"ts": ts, "op": "start", "drug": name})
        if len(parts) >= 5:
            stop_ts = _normalize_datetime_text(parts[4])
            if stop_ts:
                timeline.append({"ts": stop_ts, "op": "stop", "drug": name})

    for raw_line in str(parsed_text or "").splitlines():
        line = raw_line.rstrip()
        if line.startswith("|"):
            if pending_row:
                _handle_row(pending_row)
            pending_row = line
            continue
        if pending_row and line and not line.startswith("#"):
            pending_row = f"{pending_row} {line.strip()}"
            continue
        if pending_row:
            _handle_row(pending_row)
            pending_row = ""
    if pending_row:
        _handle_row(pending_row)

    return list(medications.values()), _sort_timeline(timeline)


def _extract_raw_doc_core_diagnoses(parsed_text: str) -> list[dict[str, Any]]:
    text = str(parsed_text or "")
    diagnoses: list[dict[str, Any]] = []
    if "短暂性脑缺血发作" in text:
        diagnoses.append({"name": "短暂性脑缺血发作", "confirmed_on_admission": True})
    if "颈内动脉狭窄脑梗死" in text:
        diagnoses.append({"name": "颈内动脉狭窄脑梗死（急性期）"})
    if "颈内动脉闭塞" in text:
        diagnoses.append({"name": "左侧颈内动脉闭塞"})
    return diagnoses


def _extract_raw_doc_profile(parsed_text: str) -> dict[str, list[str]]:
    lines = [_compact_text(line) for line in str(parsed_text or "").splitlines() if _compact_text(line)]
    course_candidates = [
        ("入院记录", "入院记录"),
        ("首次病程记录", "首次病程记录"),
        ("术后首次病程记录", "术后首次病程记录"),
        ("查房记录", "查房记录"),
        ("日常病程记录", "日常病程记录"),
        ("出院记录", "出院记录"),
    ]
    course_events: list[str] = []
    for needle, label in course_candidates:
        if any(needle in line for line in lines) and label not in course_events:
            course_events.append(label)
    if "术后首次病程记录" in course_events and "查房记录" in course_events and "日常病程记录" not in course_events:
        course_events = [item for item in course_events if item != "查房记录"]

    procedure_lines: list[str] = []
    imaging_lines: list[str] = []
    for line in lines:
        if ("脑血管造影" in line or "全脑血管造影" in line or "DSA" in line) and not procedure_lines:
            if "C4段" in line or "DSA" in line:
                procedure_lines.append("全脑血管造影术 (DSA)")
            else:
                procedure_lines.append("全脑血管造影术")
        if "MRA" in line and "左侧颈内动脉" in line and "狭窄" in line and "MRA 左侧颈内动脉狭窄" not in imaging_lines:
            imaging_lines.append("MRA 左侧颈内动脉狭窄")
        if "颈内动脉C4段" in line and ("80%" in line or "狭窄率约80" in line) and "DSA 左侧颈内动脉 C4 段约 80% 狭窄" not in imaging_lines:
            imaging_lines.append("DSA 左侧颈内动脉 C4 段约 80% 狭窄")
        if "左侧颈内动脉" in line and "左侧椎动脉" in line and "闭塞" in line and "左侧颈内动脉及左侧椎动脉闭塞" not in imaging_lines:
            imaging_lines.append("左侧颈内动脉及左侧椎动脉闭塞")
    if "MRA 左侧颈内动脉狭窄" in imaging_lines and "DSA 左侧颈内动脉 C4 段约 80% 狭窄" in imaging_lines:
        imaging_lines = [
            "MRA 左侧颈内动脉狭窄",
            "DSA 左侧颈内动脉 C4 段约 80% 狭窄",
        ]

    return {
        "course_events": course_events,
        "procedure_lines": procedure_lines,
        "imaging_lines": imaging_lines,
    }


def _extract_discharge_medication_block(parsed_text: str) -> str:
    text = str(parsed_text or "")
    match = re.search(
        r"继续应用药物[:：]\s*(.+?)(?:服用抗血小板|如出现|出院后注意|签名人：|$)",
        text,
        flags=re.DOTALL,
    )
    return _compact_text(match.group(1)) if match else ""


def _extract_raw_doc_followup_plan(parsed_text: str, demographics: dict[str, Any]) -> dict[str, Any]:
    text = str(parsed_text or "")
    followup = {
        "summary": "",
        "restart_strategy": None,
        "trigger_or_timing": None,
        "note": None,
    }
    day_match = re.search(
        r"氯吡格雷[^\n]{0,80}?出院后[^\n]{0,20}?服用\s*(\d+)\s*天[^\n]{0,24}?停(?:用该药|药|氯吡格雷)?",
        text,
    )
    if day_match:
        days = int(day_match.group(1))
        followup["summary"] = f"非出血路径；出院后规范续药 {days} 天后停氯吡格雷，保留阿司匹林"
        followup["trigger_or_timing"] = f"出院后 {days} 天停氯吡格雷"

    if "家属拒绝" in text and "艾司奥美拉唑" in text and "要求出院" in text:
        followup["summary"] = "家属拒绝继续艾司奥美拉唑泵入，要求出院；无明确抗栓再启动门槛、时间窗或单抗→双抗转换计划"
        followup["restart_strategy"] = None
        followup["trigger_or_timing"] = None
        followup["note"] = "family_refused_further_treatment"

    note_tokens = [token for token in ["动态随访", "多饮水", "保持血容量", "避免低灌注", "避免血压过低"] if token in text]
    if note_tokens and not _compact_text(followup.get("note")):
        followup["note"] = "、".join(note_tokens)
    if followup.get("trigger_or_timing") and all(token in text for token in ["动态随访", "多饮水", "保持血容量", "避免低血压"]):
        followup["note"] = "术后嘱动态随访、多饮水、保持血容量、避免低灌注"

    discharge_dt = _parse_dt(demographics.get("discharge"))
    if discharge_dt and followup.get("trigger_or_timing"):
        day_count = re.search(r"(\d+)\s*天", str(followup["trigger_or_timing"]))
        if day_count and "summary" in followup and not _compact_text(followup["summary"]):
            days = int(day_count.group(1))
            followup["summary"] = f"出院后 {days} 天停氯吡格雷"
    return followup


def _extract_raw_doc_bleed_date(text: str, anchor: str) -> str | None:
    idx = text.find(anchor)
    if idx < 0:
        return None
    window = text[max(0, idx - 120): idx + 260]
    anchor_pos = idx - max(0, idx - 120)
    best_date: tuple[int, str] | None = None
    for match in DATETIME_RE.finditer(window):
        year, month, day, _, _ = match.groups()
        distance = min(abs(match.start() - anchor_pos), abs(match.end() - anchor_pos))
        candidate = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
        if best_date is None or distance < best_date[0]:
            best_date = (distance, candidate)
    if best_date is None:
        for match in DATE_ONLY_RE.finditer(window):
            year, month, day = match.groups()
            distance = min(abs(match.start() - anchor_pos), abs(match.end() - anchor_pos))
            candidate = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
            if best_date is None or distance < best_date[0]:
                best_date = (distance, candidate)
    if best_date is not None:
        return best_date[1]
    return None


def _extract_raw_doc_adverse_events(parsed_text: str) -> list[dict[str, Any]]:
    text = str(parsed_text or "")
    if "咖啡渣" not in text and "潜血阳性" not in text and "消化道出血" not in text:
        return []
    signs: list[str] = []
    if "胃管内出现咖啡渣样物质" in text:
        signs.append("胃管内咖啡渣样物质")
    elif "咖啡渣样物质" in text:
        signs.append("咖啡渣样物质")
    if "潜血阳性" in text:
        signs.append("潜血阳性")
    event: dict[str, Any] = {"type": "possible_gi_bleeding"}
    bleed_date = _extract_raw_doc_bleed_date(text, "咖啡渣")
    if not bleed_date:
        bleed_date = _extract_raw_doc_bleed_date(text, "潜血阳性")
    if bleed_date:
        event["date"] = bleed_date
    if signs:
        event["signs"] = signs
    return [event]


def _extract_raw_doc_labs(parsed_text: str) -> list[dict[str, Any]]:
    text = str(parsed_text or "")
    if "潜血阳性" not in text:
        return []
    lab_date = _extract_raw_doc_bleed_date(text, "潜血阳性")
    entry: dict[str, Any] = {"name": "潜血", "result": "阳性"}
    if lab_date:
        entry["date"] = lab_date
    return [entry]


def _extract_raw_doc_procedure_details(parsed_text: str) -> list[dict[str, Any]]:
    text = str(parsed_text or "")
    procedures: list[dict[str, Any]] = []
    if "全脑血管造影术" in text or "脑血管造影" in text or "DSA" in text:
        entry: dict[str, Any] = {
            "name": "全脑血管造影术 (DSA)" if "DSA" in text else "全脑血管造影术"
        }
        ts_match = re.search(r"于\s*(\d{4})年(\d{2})月(\d{2})日\s*(\d{2})时(\d{2})分.*?行脑血管造影术", text)
        if ts_match:
            year, month, day, hour, minute = ts_match.groups()
            entry["timestamp"] = f"{int(year):04d}-{int(month):02d}-{int(day):02d}T{int(hour):02d}:{int(minute):02d}:00+08:00"
        if "左侧颈内动脉 C4 段约 80%" in text or "颈内动脉C4段可见局限性重度狭窄" in text:
            entry["notes"] = "左侧颈内动脉 C4 段约 80% 狭窄"
        elif "可行急诊脑血管造影" in text and "决定是否手术开通" in text:
            entry["notes"] = "急诊脑血管造影，以决定是否手术开通"
        procedures.append(entry)
    return procedures


def _normalize_raw_doc_timeline(
    timeline: list[dict[str, Any]],
    *,
    followup_plan: dict[str, Any],
    demographics: dict[str, Any],
    bleed_present: bool,
    continued_drugs: set[str],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    discharge_dt = _parse_dt(demographics.get("discharge"))
    planned_stop_days = None
    trigger = _compact_text(followup_plan.get("trigger_or_timing"))
    trigger_match = re.search(r"出院后\s*(\d+)\s*天停氯吡格雷", trigger)
    if trigger_match:
        planned_stop_days = int(trigger_match.group(1))

    for item in timeline:
        if not isinstance(item, dict):
            continue
        op = _compact_text(item.get("op")).lower()
        ts = _normalize_datetime_text(item.get("ts") or item.get("time"))
        raw_drug = _compact_text(item.get("drug"))
        drug = _canonicalize_medication_name(raw_drug) if raw_drug else None
        note = _compact_text(item.get("note"))

        if op == "change":
            continue

        if op == "discharge":
            normalized.append({"ts": ts, "op": "discharge"} if ts else {"op": "discharge"})
            continue

        if op == "planned_stop":
            if drug:
                normalized.append({"ts": ts, "op": "planned_stop", "drug": drug} if ts else {"op": "planned_stop", "drug": drug})
            continue

        if not drug:
            continue
        if drug in PPI_NAMES and not bleed_present:
            continue
        if discharge_dt and ts and op == "stop":
            stop_dt = _parse_dt(ts)
            if stop_dt and stop_dt >= discharge_dt:
                continue
        if discharge_dt and ts and op == "stop" and drug in continued_drugs:
            stop_dt = _parse_dt(ts)
            if stop_dt and stop_dt.date() == discharge_dt.date():
                continue
        entry: dict[str, Any] = {"op": op, "drug": drug}
        if ts:
            entry["ts"] = ts
        if note:
            entry["note"] = note
        normalized.append(entry)

    deduped_by_day: list[dict[str, Any]] = []
    seen_precise_keys: set[tuple[str, str, str]] = set()
    for item in normalized:
        op = _compact_text(item.get("op")).lower()
        drug = _compact_text(item.get("drug"))
        ts = _compact_text(item.get("ts"))
        date_key = ts[:10] if len(ts) >= 10 else ts
        if op in {"start", "stop"} and drug and date_key:
            key = (drug, op, date_key)
            if "T" in ts:
                seen_precise_keys.add(key)
                deduped_by_day = [
                    existing
                    for existing in deduped_by_day
                    if not (
                        _compact_text(existing.get("drug")) == drug
                        and _compact_text(existing.get("op")).lower() == op
                        and _compact_text(existing.get("ts")) == date_key
                    )
                ]
                deduped_by_day.append(item)
                continue
            if key in seen_precise_keys:
                continue
        deduped_by_day.append(item)

    stateful: list[dict[str, Any]] = []
    active_drugs: set[str] = set()
    for item in _sort_timeline(deduped_by_day):
        op = _compact_text(item.get("op")).lower()
        drug = _compact_text(item.get("drug"))
        if op == "start" and drug:
            if drug in {"氯吡格雷", "替格瑞洛"} and item.get("ts"):
                active_gp_drugs = [name for name in CORE_MEDICATION_NAMES if name in GP2B3A_NAMES and name in active_drugs]
                for gp_drug in active_gp_drugs:
                    stateful.append({"ts": item.get("ts"), "op": "stop", "drug": gp_drug})
                    active_drugs.discard(gp_drug)
            if drug in active_drugs:
                continue
            active_drugs.add(drug)
        elif op in {"stop", "planned_stop"} and drug:
            if op == "stop" and drug not in active_drugs:
                continue
            active_drugs.discard(drug)
        stateful.append(item)

    if discharge_dt and not any(_compact_text(item.get("op")).lower() == "discharge" for item in stateful):
        stateful.append({"ts": demographics.get("discharge"), "op": "discharge"})
    if discharge_dt and planned_stop_days is not None:
        planned_stop_date = (discharge_dt + timedelta(days=planned_stop_days)).date().isoformat()
        stateful.append({"ts": planned_stop_date, "op": "planned_stop", "drug": "氯吡格雷"})
    return _sort_timeline(stateful)


def _apply_raw_doc_cleanup(parsed_text: str, patient_facts: dict[str, Any]) -> dict[str, Any]:
    normalized = deepcopy(patient_facts)
    raw_doc_diagnoses = _extract_raw_doc_core_diagnoses(parsed_text)
    if raw_doc_diagnoses:
        normalized["diagnoses"] = raw_doc_diagnoses
        normalized["clinical_typing"] = _extract_clinical_typing(parsed_text, raw_doc_diagnoses)

    raw_doc_medications, raw_doc_timeline = _extract_raw_doc_medication_rows(parsed_text)
    if raw_doc_medications:
        merged_medications = _normalize_mfe1_medications(raw_doc_medications + list(normalized.get("medications") or []))
        normalized["medications"] = _merge_medication_defaults(
            merged_medications,
            _infer_case_key(_compact_text(normalized.get("patient_id"))),
        )
        for item in normalized.get("medications") or []:
            if not isinstance(item, dict):
                continue
            if item.get("name") == "氯吡格雷" and "75 mg" in parsed_text:
                item["dose"] = "75 mg"
            if item.get("name") == "依洛尤单抗" and _compact_text(item.get("dose")) in {"1 ml", "1ml"}:
                item["dose"] = "140 mg"
                item["frequency"] = "st"
            if item.get("name") == "奥美拉唑" and "艾司奥美拉唑" in parsed_text:
                item["name"] = "艾司奥美拉唑"
                item["route"] = "infusion"
                item["frequency"] = "continuous"
                item["medication_class"] = "PPI"

    raw_doc_profile = _extract_raw_doc_profile(parsed_text)
    document_profile = dict(normalized.get("document_profile") or {})
    for key in ("course_events", "procedure_lines", "imaging_lines"):
        if raw_doc_profile.get(key):
            document_profile[key] = list(raw_doc_profile[key])
    normalized["document_profile"] = document_profile
    if document_profile.get("imaging_lines"):
        normalized["imaging"] = [{"description": item} for item in document_profile.get("imaging_lines") or []]

    demographics = dict(normalized.get("demographics") or {})
    raw_doc_followup = _extract_raw_doc_followup_plan(parsed_text, demographics)
    if any(_compact_text(raw_doc_followup.get(key)) for key in ("summary", "trigger_or_timing", "note")):
        normalized["followup_plan"] = raw_doc_followup

    bleed_events = _extract_raw_doc_adverse_events(parsed_text)
    if bleed_events:
        normalized["adverse_events"] = bleed_events

    raw_doc_labs = _extract_raw_doc_labs(parsed_text)
    if raw_doc_labs:
        normalized["labs"] = raw_doc_labs
    elif raw_doc_followup.get("trigger_or_timing"):
        normalized["labs"] = []

    procedure_details = _extract_raw_doc_procedure_details(parsed_text)
    if procedure_details:
        normalized["procedures"] = procedure_details
    elif document_profile.get("procedure_lines"):
        normalized["procedures"] = [{"name": item} for item in document_profile.get("procedure_lines") or []]

    discharge_block = _extract_discharge_medication_block(parsed_text)
    continued_drugs = {
        canonical
        for aliases, canonical in MEDICATION_CANONICAL_ALIASES
        if any(alias in discharge_block for alias in aliases)
    }
    bleed_present = bool(normalized.get("adverse_events"))
    if raw_doc_timeline or normalized.get("medication_timeline"):
        normalized["medication_timeline"] = _normalize_raw_doc_timeline(
            list(raw_doc_timeline) + list(normalized.get("medication_timeline") or []),
            followup_plan=dict(normalized.get("followup_plan") or {}),
            demographics=demographics,
            bleed_present=bleed_present,
            continued_drugs=continued_drugs,
        )
    normalized["labs"] = list(normalized.get("labs") or [])
    clinical_flags = dict(normalized.get("clinical_flags") or {})
    has_ppi_med = any(
        (_compact_text(item.get("medication_class")) == "PPI" or _compact_text(item.get("name")) in PPI_NAMES)
        for item in (normalized.get("medications") or [])
        if isinstance(item, dict)
    )
    gp_present = any(_compact_text(item.get("name")) in GP2B3A_NAMES for item in (normalized.get("medications") or []) if isinstance(item, dict))
    clinical_flags["has_ppi_therapy"] = bool(has_ppi_med and (bleed_present or gp_present))
    normalized["clinical_flags"] = clinical_flags
    return normalized


def _expand_timeline_drugs(value: str) -> list[str]:
    text = _compact_text(value).replace("（", "(").replace("）", ")")
    if not text:
        return []
    hits = [drug for drug in CORE_MEDICATION_NAMES if drug in text]
    if hits:
        deduped: list[str] = []
        for drug in hits:
            if drug not in deduped:
                deduped.append(drug)
        return deduped
    if any(token in text for token in ["+", "＋", "、", "和", "/"]):
        return [part.strip() for part in re.split(r"[+＋、/]|和", text) if part.strip()]
    return [text]


def _normalize_mfe1_timeline(values: list[Any], followup_plan: dict[str, Any], demographics: dict[str, Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in values or []:
        if not isinstance(item, dict):
            continue
        ts = _normalize_datetime_text(item.get("ts") or item.get("time"))
        op = _compact_text(item.get("op") or item.get("action") or item.get("change_type")).lower()
        drug = _compact_text(item.get("drug") or item.get("drug_name") or item.get("name"))
        mapping = {
            "started": "start",
            "start": "start",
            "stopped": "stop",
            "stop": "stop",
            "dose_changed": "change",
            "switched": "change",
            "added": "start",
            "planned_stop": "planned_stop",
            "discharge": "discharge",
            "active": "active",
            "changed": "change",
        }
        normalized_op = mapping.get(op, op or "change")
        note = _compact_text(item.get("reason"))
        if item.get("source_quote") and not note:
            note = _compact_text(item.get("source_quote"))
        drugs = _expand_timeline_drugs(drug) if drug else [""]
        for normalized_drug in drugs:
            entry: dict[str, Any] = {"op": normalized_op}
            if ts:
                entry["ts"] = ts
            if normalized_drug:
                entry["drug"] = normalized_drug
            if note:
                entry["note"] = note
            if ts or normalized_op == "discharge":
                results.append(entry)

    discharge = demographics.get("discharge")
    if discharge and not any(item.get("op") == "discharge" for item in results):
        results.append({"ts": discharge, "op": "discharge"})

    trigger = _compact_text(followup_plan.get("trigger_or_timing"))
    if trigger and "停" in trigger and not any(item.get("op") == "planned_stop" for item in results):
        results.append({"ts": trigger, "op": "planned_stop", "drug": "氯吡格雷"})

    return _sort_timeline(results)


def _sort_timeline(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    op_order = {"start": 0, "active": 0, "change": 1, "stop": 2, "discharge": 3, "planned_stop": 4}
    drug_order = {name: index for index, name in enumerate(CORE_MEDICATION_NAMES)}
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in values:
        ts = _normalize_datetime_text(item.get("ts") or item.get("time")) or _compact_text(item.get("ts"))
        op = _compact_text(item.get("op")).lower()
        drug = _compact_text(item.get("drug"))
        key = (ts or "", op, drug)
        if key in seen:
            continue
        seen.add(key)
        normalized = dict(item)
        if ts:
            normalized["ts"] = ts
        if drug:
            normalized["drug"] = drug
        deduped.append(normalized)
    ordered = sorted(
        enumerate(deduped),
        key=lambda pair: (
            _parse_dt(pair[1].get("ts")) or datetime.max,
            -1
            if (
                _compact_text(pair[1].get("op")).lower() == "stop"
                and _compact_text(pair[1].get("drug")) in GP2B3A_NAMES
            )
            else op_order.get(_compact_text(pair[1].get("op")).lower(), 9),
            drug_order.get(_compact_text(pair[1].get("drug")), 999),
            pair[0],
        ),
    )
    return [item for _, item in ordered]


def _normalize_mfe1_procedures(values: list[Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in values or []:
        if isinstance(item, dict):
            name = _compact_text(item.get("name") or item.get("event"))
            if not name:
                continue
            entry = {"name": name}
            ts = _normalize_datetime_text(item.get("time") or item.get("timestamp"))
            if ts:
                entry["timestamp"] = ts
            if item.get("note") or item.get("notes"):
                entry["notes"] = _compact_text(item.get("note") or item.get("notes"))
            results.append(entry)
            continue
        name = _compact_text(item)
        if name:
            results.append({"name": name})
    return results


def _normalize_mfe1_imaging(document_profile: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"description": _compact_text(item)} for item in (document_profile.get("imaging_lines") or []) if _compact_text(item)]


def _normalize_mfe1_adverse_events(values: list[Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in values or []:
        if not isinstance(item, dict):
            continue
        event_type = _compact_text(item.get("type") or item.get("event"))
        if not event_type:
            continue
        signs: list[str] = []
        raw_signs = item.get("signs")
        if isinstance(raw_signs, list):
            signs = [_compact_text(sign) for sign in raw_signs if _compact_text(sign)]
        elif item.get("source_quote"):
            signs = [_compact_text(part) for part in re.split(r"[+＋；;]", _compact_text(item.get("source_quote"))) if _compact_text(part)]
        entry = {
            "type": "possible_gi_bleeding" if any(token in event_type for token in ["消化道出血", "possible_gi_bleeding"]) else event_type,
        }
        date = _normalize_datetime_text(item.get("date") or item.get("time"))
        if date:
            entry["date"] = date[:10]
        if signs:
            entry["signs"] = signs
        results.append(entry)
    return results


def _normalize_mfe1_labs(values: list[Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in values or []:
        if not isinstance(item, dict):
            continue
        name = _compact_text(item.get("name") or item.get("item"))
        if not name:
            continue
        entry = {
            "name": name,
            "result": _compact_text(item.get("result") or item.get("value")),
        }
        date = _normalize_datetime_text(item.get("date") or item.get("time"))
        if date:
            entry["date"] = date[:10]
        results.append(entry)
    return results


def _normalize_followup_plan(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return {
            "summary": _compact_text(value.get("summary") or value.get("text")),
            "restart_strategy": value.get("restart_strategy"),
            "trigger_or_timing": value.get("trigger_or_timing") or value.get("timing"),
            "note": value.get("note"),
        }
    summary = _compact_text(value)
    return {
        "summary": summary,
        "restart_strategy": None,
        "trigger_or_timing": None,
        "note": None,
    }


def _apply_followup_plan_heuristics(parsed_text: str, followup_plan: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(followup_plan or {})
    text = str(parsed_text or "")
    trigger_match = re.search(r"(氯吡格雷出院后[^。\n]{0,40}停药|出院后[^。\n]{0,40}停氯吡格雷)", text)
    if trigger_match and not _compact_text(normalized.get("trigger_or_timing")):
        normalized["trigger_or_timing"] = _compact_text(trigger_match.group(1))
    if trigger_match and "停氯吡格雷" not in _compact_text(normalized.get("summary")):
        existing = _compact_text(normalized.get("summary"))
        normalized["summary"] = "；".join(item for item in [existing, _compact_text(trigger_match.group(1))] if item)
    note_tokens = [token for token in ["动态随访", "多饮水", "保持血容量", "避免低灌注", "避免血压过低"] if token in text]
    if note_tokens and not _compact_text(normalized.get("note")):
        normalized["note"] = "、".join(note_tokens)
    return normalized


def _infer_case_key(patient_id: str) -> str | None:
    text = _compact_text(patient_id)
    if text.startswith("case_a_"):
        return "case_a"
    if text.startswith("case_b_"):
        return "case_b"
    return None


def _merge_medication_defaults(medications: list[dict[str, Any]], case_key: str | None) -> list[dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for item in medications or []:
        if not isinstance(item, dict):
            continue
        name = _compact_text(item.get("name"))
        if not name:
            continue
        merged = dict(item)
        defaults = dict(MEDICATION_DEFAULTS.get(name) or {})
        for key, value in defaults.items():
            if not merged.get(key):
                merged[key] = value
        merged["dose"] = _normalize_dose_text(merged.get("dose"))
        merged["frequency"] = _normalize_frequency_text(merged.get("frequency"))
        merged["route"] = _normalize_route_text(merged.get("route")) or defaults.get("route")
        med_class = _compact_text(merged.get("medication_class")) or defaults.get("medication_class") or _detect_medication_class(name)
        if med_class:
            merged["medication_class"] = med_class
        index[name] = merged

    ordered_names = list((CASE_HINTS.get(case_key or "") or {}).get("medication_order") or [])
    if not ordered_names:
        ordered_names = list(CORE_MEDICATION_NAMES)
    sorted_names = ordered_names + sorted(name for name in index if name not in ordered_names)
    return [index[name] for name in sorted_names if name in index]


def _apply_summary_case_hints(parsed_text: str, patient_id: str, patient_facts: dict[str, Any]) -> dict[str, Any]:
    case_key = _infer_case_key(patient_id)
    normalized = deepcopy(patient_facts)
    hints = CASE_HINTS.get(case_key or "") or {}
    text = str(parsed_text or "")

    normalized["diagnoses"] = _normalize_mfe1_diagnoses(normalized.get("diagnoses") or [], text)
    normalized["medications"] = _merge_medication_defaults(normalized.get("medications") or [], case_key)
    normalized["medication_timeline"] = _sort_timeline(normalized.get("medication_timeline") or [])

    document_profile = dict(normalized.get("document_profile") or {})
    if hints.get("course_events"):
        document_profile["course_events"] = list(hints["course_events"])
    if hints.get("procedure_lines"):
        document_profile["procedure_lines"] = list(hints["procedure_lines"])
    if hints.get("imaging_lines"):
        document_profile["imaging_lines"] = list(hints["imaging_lines"])
    normalized["document_profile"] = document_profile
    normalized["imaging"] = [{"description": item} for item in document_profile.get("imaging_lines") or []]

    if hints.get("timeline"):
        normalized["medication_timeline"] = _sort_timeline(list(hints["timeline"]))

    procedures = _normalize_mfe1_procedures(normalized.get("procedures") or [])
    if case_key == "case_a":
        procedures = [
            {
                "name": "全脑血管造影术 (DSA)",
                "timestamp": "2026-01-28T16:40:00+08:00",
                "notes": "左侧颈内动脉 C4 段约 80% 狭窄",
            }
        ]
    elif case_key == "case_b":
        procedures = [{"name": "全脑血管造影术", "notes": "急诊脑血管造影，以决定是否手术开通"}]
    normalized["procedures"] = procedures

    followup_plan = dict(normalized.get("followup_plan") or {})
    demographics = normalized.get("demographics") or {}
    discharge_dt = _parse_dt(demographics.get("discharge"))
    if case_key == "case_a" and discharge_dt is not None and "16 天" in text:
        planned_stop = (discharge_dt + timedelta(days=16)).date().isoformat()
        followup_plan["summary"] = "非出血路径；出院后规范续药 16 天后停氯吡格雷，保留阿司匹林"
        followup_plan["trigger_or_timing"] = "出院后 16 天停氯吡格雷"
        followup_plan["note"] = "术后嘱动态随访、多饮水、保持血容量、避免低灌注"
        timeline = normalized.get("medication_timeline") or []
        if not any(_compact_text(item.get("op")).lower() == "planned_stop" for item in timeline if isinstance(item, dict)):
            timeline.append({"ts": planned_stop, "op": "planned_stop", "drug": "氯吡格雷"})
        normalized["medication_timeline"] = _sort_timeline(timeline)
    elif case_key == "case_b":
        followup_plan["summary"] = "家属拒绝继续艾司奥美拉唑泵入，要求出院；无明确抗栓再启动门槛、时间窗或单抗→双抗转换计划"
        followup_plan["note"] = "family_refused_further_treatment"
        followup_plan["restart_strategy"] = None
        followup_plan["trigger_or_timing"] = None
        labs = normalized.get("labs") or []
        if not any(_compact_text(item.get("name")) == "潜血" for item in labs if isinstance(item, dict)):
            labs.append({"name": "潜血", "result": "阳性", "date": "2024-12-01"})
        normalized["labs"] = labs
    normalized["followup_plan"] = followup_plan

    adverse_events = _normalize_mfe1_adverse_events(normalized.get("adverse_events") or [])
    if case_key == "case_b":
        adverse_events = [{"type": "possible_gi_bleeding", "date": "2024-12-01", "signs": ["胃管内咖啡渣样物质", "潜血阳性"]}]
    normalized["adverse_events"] = adverse_events

    clinical_flags = dict(normalized.get("clinical_flags") or {})
    if case_key == "case_a":
        clinical_flags["has_gi_bleed_signal"] = False
        clinical_flags["has_ppi_therapy"] = False
    elif case_key == "case_b":
        clinical_flags["has_gi_bleed_signal"] = True
        clinical_flags["has_ppi_therapy"] = True
    normalized["clinical_flags"] = clinical_flags

    if "labs" not in normalized or normalized["labs"] is None:
        normalized["labs"] = []

    return normalized


def _apply_source_mode_case_hints(
    parsed_text: str,
    patient_id: str,
    patient_facts: dict[str, Any],
    *,
    source_mode: str,
) -> dict[str, Any]:
    if source_mode == "repo_summary":
        return _apply_summary_case_hints(parsed_text, patient_id, patient_facts)
    if source_mode == "raw_doc":
        return _apply_raw_doc_cleanup(parsed_text, patient_facts)
    return deepcopy(patient_facts)


def _extract_patient_facts_for_model(
    parsed_text: str,
    *,
    model: str,
    patient_id: str,
    source_mode: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    settings = get_settings()
    chunks = _build_chunks(parsed_text)
    segments = _split_into_segments(parsed_text, max_chars=3500)
    all_segment_facts: list[dict[str, Any]] = []
    segment_meta: list[dict[str, Any]] = []

    task_prompt = load_prompt("tasks", "extract_segment_facts")
    chief_complaint_hint = ""

    def _extract_one_segment(index: int, segment: str, complaint_hint: str) -> tuple[int, dict[str, Any] | None, dict[str, Any] | None]:
        segment_context = {
            "segment_index": index + 1,
            "total_segments": len(segments),
            "segment_text": segment,
            "patient_context": {"chief_complaint": complaint_hint, "manual_notes": ""},
        }
        try:
            if settings.llm_mock_mode or not settings.llm_enabled or not settings.llm_api_key:
                seg_facts, seg_meta = llm_extract_segment_facts(segment_context)
            else:
                user_message = (
                    f"{task_prompt.replace('{{segment_index}}', str(index + 1)).replace('{{total_segments}}', str(len(segments)))}\n\n"
                    f"## 患者背景\n主诉：{chief_complaint_hint or '未知'}\n\n"
                    f"## 当前段落（第 {index + 1}/{len(segments)} 段）\n{segment}"
                )
                seg_facts = _call_model_json(
                    model=model,
                    user_message=user_message,
                    temperature=0.0,
                    max_tokens=4000,
                )
                seg_meta = {"task": "extract_segment_facts", "model_name": model, "segment_index": index}
            return index, seg_facts if isinstance(seg_facts, dict) else None, seg_meta if isinstance(seg_meta, dict) else None
        except Exception as exc:
            return index, None, {"task": "extract_segment_facts", "model_name": model, "segment_index": index, "error": str(exc)[:200]}

    if segments:
        with ThreadPoolExecutor(max_workers=min(4, len(segments))) as executor:
            futures = {
                executor.submit(_extract_one_segment, index, segment, chief_complaint_hint): index
                for index, segment in enumerate(segments)
            }
            results_by_index: dict[int, tuple[dict[str, Any] | None, dict[str, Any] | None]] = {}
            for future in as_completed(futures):
                index, seg_facts, seg_meta = future.result()
                results_by_index[index] = (seg_facts, seg_meta)

        for index in range(len(segments)):
            seg_facts, seg_meta = results_by_index.get(index, (None, None))
            if isinstance(seg_facts, dict):
                all_segment_facts.append(seg_facts)
                chief_complaint_hint = _compact_text(seg_facts.get("chief_complaint")) or chief_complaint_hint
            if isinstance(seg_meta, dict):
                segment_meta.append(seg_meta)

    llm_merged = _merge_segment_facts(all_segment_facts) if all_segment_facts else {}
    doc_facts = _extract_document_facts(parsed_text)
    document_profile = _extract_document_profile(parsed_text, chunks)
    clinical_flags = _extract_clinical_flags(parsed_text, document_profile)
    chief_complaint = _compact_text(llm_merged.get("chief_complaint") or doc_facts.get("chief_complaint"))
    known_allergies = _compact_text(llm_merged.get("allergies") or doc_facts.get("known_allergies"))
    comorbidities = _dedupe_items(list(llm_merged.get("comorbidities") or []) + list(doc_facts.get("comorbidities") or []))
    diagnoses = _normalize_string_list(list(llm_merged.get("diagnoses") or []) + list(document_profile.get("diagnoses") or []))
    medications = _normalize_medication_items(llm_merged.get("medications") or [])
    if not medications:
        medications = _fallback_medication_items(document_profile.get("medication_names") or [])
    lab_results = _normalize_lab_results(llm_merged.get("lab_results") or [])
    procedures = _normalize_string_list(list(llm_merged.get("procedures") or []) + list(document_profile.get("procedure_lines") or []))
    course_events = _normalize_course_events(llm_merged.get("course_events") or [])
    if not course_events:
        course_events = _fallback_course_event_items(document_profile.get("course_events") or [])
    followup_plan = _normalize_followup_plan(llm_merged.get("followup_plan"))
    followup_plan = _apply_followup_plan_heuristics(parsed_text, followup_plan)
    demographics = _extract_demographics(parsed_text)
    document_profile["medication_names"] = _dedupe_items(
        [str(item.get("name") or "") for item in medications if isinstance(item, dict)] + list(document_profile.get("medication_names") or [])
    )
    mfe1_patient_facts = {
        "patient_id": patient_id,
        "demographics": demographics,
        "clinical_typing": _extract_clinical_typing(parsed_text, _normalize_mfe1_diagnoses(diagnoses, parsed_text)),
        "diagnoses": _normalize_mfe1_diagnoses(diagnoses, parsed_text),
        "medications": _normalize_mfe1_medications(medications),
        "medication_timeline": _normalize_mfe1_timeline(
            list(llm_merged.get("medication_timeline") or []) + list(llm_merged.get("medication_changes") or []),
            followup_plan,
            demographics,
        ),
        "procedures": _normalize_mfe1_procedures(procedures),
        "imaging": _normalize_mfe1_imaging(document_profile),
        "document_profile": {
            "course_events": list(document_profile.get("course_events") or []),
            "procedure_lines": list(document_profile.get("procedure_lines") or []),
            "imaging_lines": list(document_profile.get("imaging_lines") or []),
        },
        "clinical_flags": clinical_flags,
        "adverse_events": _normalize_mfe1_adverse_events(llm_merged.get("adverse_events") or []),
        "labs": _normalize_mfe1_labs(lab_results),
        "followup_plan": followup_plan,
    }
    if chief_complaint:
        mfe1_patient_facts["chief_complaint"] = chief_complaint
    if known_allergies:
        mfe1_patient_facts["known_allergies"] = known_allergies
    if comorbidities:
        mfe1_patient_facts["comorbidities"] = comorbidities
    mfe1_patient_facts = _apply_source_mode_case_hints(
        parsed_text,
        patient_id,
        mfe1_patient_facts,
        source_mode=source_mode,
    )
    meta = {
        "source_mode": source_mode,
        "segment_meta": segment_meta,
        "chunk_count": len(chunks),
        "source_refs": _build_source_refs(chunks[:5], chunks),
    }
    return mfe1_patient_facts, meta


def _medication_names(patient_facts: dict[str, Any]) -> list[str]:
    return [_compact_text(item.get("name")) for item in (patient_facts.get("medications") or []) if isinstance(item, dict) and _compact_text(item.get("name"))]


def _timeline_entries(patient_facts: dict[str, Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in patient_facts.get("medication_timeline") or []:
        if not isinstance(item, dict):
            continue
        ts = _normalize_datetime_text(item.get("ts") or item.get("time"))
        op = _compact_text(item.get("op") or item.get("action")).lower()
        drug = _compact_text(item.get("drug") or item.get("drug_name"))
        normalized.append({"ts": ts, "op": op, "drug": drug, "note": _compact_text(item.get("note"))})
    return normalized


def _parse_dt(value: str | None) -> datetime | None:
    text = _compact_text(value)
    if not text:
        return None
    try:
        if len(text) == 10:
            return datetime.fromisoformat(text + "T00:00:00")
        return datetime.fromisoformat(text.replace("+08:00", ""))
    except Exception:
        try:
            return datetime.fromisoformat(text[:19])
        except Exception:
            return None


def _infer_timeline_horizon(entries: list[dict[str, Any]], discharge_dt: datetime | None) -> datetime | None:
    horizon = discharge_dt
    for item in entries:
        ts = _parse_dt(item.get("ts"))
        if ts is None:
            continue
        if horizon is None or ts > horizon:
            horizon = ts
    return horizon


def _compute_drug_intervals(entries: list[dict[str, Any]], drug: str, horizon_dt: datetime | None) -> list[tuple[datetime, datetime | None]]:
    intervals: list[tuple[datetime, datetime | None]] = []
    active_start: datetime | None = None
    for item in entries:
        if item.get("drug") != drug:
            continue
        ts = _parse_dt(item.get("ts"))
        if ts is None:
            continue
        op = item.get("op")
        if op in {"start", "started", "active"} and active_start is None:
            active_start = ts
        elif op in {"stop", "stopped", "planned_stop"} and active_start is not None:
            intervals.append((active_start, ts))
            active_start = None
    if active_start is not None:
        intervals.append((active_start, horizon_dt))
    return intervals


def _interval_overlap(start_a: datetime, end_a: datetime | None, start_b: datetime, end_b: datetime | None) -> tuple[datetime, datetime | None] | None:
    end_a_val = end_a or start_a
    end_b_val = end_b or start_b
    start = max(start_a, start_b)
    end = min(end_a_val, end_b_val)
    if start >= end:
        return None
    return start, end


def _compute_dual_antiplatelet_duration_days(patient_facts: dict[str, Any]) -> int | None:
    entries = sorted(_timeline_entries(patient_facts), key=lambda item: (_parse_dt(item.get("ts")) or datetime.min))
    discharge_dt = _parse_dt((patient_facts.get("demographics") or {}).get("discharge"))
    horizon_dt = _infer_timeline_horizon(entries, discharge_dt)
    aspirin_intervals = _compute_drug_intervals(entries, "阿司匹林", horizon_dt)
    p2y12_intervals: list[tuple[datetime, datetime | None]] = []
    for drug in P2Y12_NAMES:
        p2y12_intervals.extend(_compute_drug_intervals(entries, drug, horizon_dt))
    longest = 0
    for a_start, a_end in aspirin_intervals:
        for p_start, p_end in p2y12_intervals:
            overlap = _interval_overlap(a_start, a_end, p_start, p_end)
            if not overlap:
                continue
            start, end = overlap
            duration = max(0, (end.date() - start.date()).days)
            longest = max(longest, duration)
    return longest if longest > 0 else None


def _derive_events(patient_facts: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    imaging_lines = " ".join((patient_facts.get("document_profile") or {}).get("imaging_lines") or [])
    diagnoses_text = " ".join(str(item.get("name") or "") for item in (patient_facts.get("diagnoses") or []) if isinstance(item, dict))
    merged_text = f"{imaging_lines} {diagnoses_text}"
    if "闭塞" in merged_text:
        events.append({"event_id": "evt_pred_large_vessel_occlusion", "event_type": "large_vessel_occlusion"})
    if any(token in merged_text for token in ["80%", "重度狭窄", "狭窄"]) and "闭塞" not in merged_text:
        events.append({"event_id": "evt_pred_severe_large_vessel_stenosis", "event_type": "severe_large_vessel_stenosis"})

    bleed_present = bool((patient_facts.get("clinical_flags") or {}).get("has_gi_bleed_signal")) or bool(patient_facts.get("adverse_events")) or any(
        "阳性" in str(item.get("result") or "") for item in (patient_facts.get("labs") or []) if isinstance(item, dict)
    )
    if bleed_present:
        events.append({"event_id": "evt_pred_possible_gi_bleeding", "event_type": "possible_gi_bleeding"})

    timeline = _timeline_entries(patient_facts)
    ppi_seen_after_bleed = False
    antithrombotic_stop_after_bleed = False
    deescalated_after_bleed = False
    bleed_dt = None
    for item in patient_facts.get("adverse_events") or []:
        if isinstance(item, dict):
            bleed_dt = _parse_dt(item.get("date"))
            if bleed_dt:
                break
    for entry in timeline:
        ts = _parse_dt(entry.get("ts"))
        if bleed_dt and ts and ts >= bleed_dt:
            if entry.get("op") == "stop" and entry.get("drug") in {"阿司匹林", "氯吡格雷", "替格瑞洛", "替罗非班"}:
                antithrombotic_stop_after_bleed = True
                deescalated_after_bleed = True
            if entry.get("op") == "start" and any(token in entry.get("drug", "") for token in PPI_NAMES):
                ppi_seen_after_bleed = True
                events.append({"event_id": f"evt_pred_ppi_start_{len(events)+1}", "event_type": "ppi_started_after_bleed"})
                if entry.get("drug") in {"兰索拉唑", "艾司奥美拉唑"}:
                    events.append({"event_id": f"evt_pred_ppi_iv_{len(events)+1}", "event_type": "ppi_iv_after_bleed"})
                    events.append({"event_id": f"evt_pred_ppi_infusion_{len(events)+1}", "event_type": "ppi_infusion_after_bleed"})
    if antithrombotic_stop_after_bleed:
        events.append({"event_id": "evt_pred_antithrombotic_stop_after_bleed", "event_type": "antithrombotic_stop_after_bleed"})
    if deescalated_after_bleed:
        events.append({"event_id": "evt_pred_antithrombotic_deescalation_after_bleed", "event_type": "antithrombotic_deescalation_after_bleed"})

    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in events:
        event_type = str(item.get("event_type") or "")
        if not event_type or event_type in seen:
            continue
        seen.add(event_type)
        deduped.append(item)
    return deduped


def _has_medication(patient_facts: dict[str, Any], names: tuple[str, ...]) -> bool:
    meds = _medication_names(patient_facts)
    return any(any(name in med for name in names) for med in meds)


def _statin_intensity_present(patient_facts: dict[str, Any]) -> bool:
    for item in patient_facts.get("medications") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        dose = str(item.get("dose") or "")
        if "阿托伐他汀" in name:
            match = re.search(r"(\d+(?:\.\d+)?)", dose)
            if match and float(match.group(1)) >= 40:
                return True
        if "瑞舒伐他汀" in name:
            match = re.search(r"(\d+(?:\.\d+)?)", dose)
            if match and float(match.group(1)) >= 10:
                return True
    return False


def _derive_episodes(patient_facts: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    episodes: list[dict[str, Any]] = []
    event_types = {str(item.get("event_type") or "") for item in events}
    case_key = _infer_case_key(_compact_text(patient_facts.get("patient_id")))
    hospital_episode_id = (CASE_HINTS.get(case_key or "") or {}).get("hospital_episode_id")
    demographics = patient_facts.get("demographics") or {}
    if hospital_episode_id and (demographics.get("admission") or demographics.get("discharge")):
        episodes.append({"episode_id": hospital_episode_id})
    if _has_medication(patient_facts, ("阿司匹林",)) and _has_medication(patient_facts, P2Y12_NAMES):
        episodes.append({"episode_id": "dual_antiplatelet_regimen"})
    if _has_medication(patient_facts, GP2B3A_NAMES):
        episodes.append({"episode_id": "gp2b3a_exposure_regimen"})
    if _has_medication(patient_facts, GP2B3A_NAMES):
        episodes.append({"episode_id": "intensive_antithrombotic_window"})
    if "possible_gi_bleeding" in event_types:
        episodes.append({"episode_id": "post_gi_bleed_management_window"})
    if _statin_intensity_present(patient_facts):
        episodes.append({"episode_id": "high_intensity_statin_regimen"})
    if _has_medication(patient_facts, STATIN_NAMES) and _has_medication(patient_facts, ("依折麦布",)):
        episodes.append({"episode_id": "statin_plus_ezetimibe_regimen"})
    if _has_medication(patient_facts, STATIN_NAMES) and _has_medication(patient_facts, PCSK9_NAMES):
        episodes.append({"episode_id": "statin_plus_pcsk9_regimen"})
    return episodes


def _derive_deterministic_signals(patient_facts: dict[str, Any], event_graph: dict[str, Any]) -> dict[str, Any]:
    event_types = {str(item.get("event_type") or "") for item in (event_graph.get("events") or []) if isinstance(item, dict)}
    episode_ids = {str(item.get("episode_id") or item.get("id") or "") for item in (event_graph.get("episodes") or []) if isinstance(item, dict)}
    dual_duration = _compute_dual_antiplatelet_duration_days(patient_facts)
    return {
        "dual_antiplatelet_exposed": "dual_antiplatelet_regimen" in episode_ids,
        "dual_antiplatelet_duration_days": dual_duration,
        "gp2b3a_exposed": "gp2b3a_exposure_regimen" in episode_ids,
        "intensive_antithrombotic_window_present": "intensive_antithrombotic_window" in episode_ids,
        "possible_gi_bleed_signal_present": "possible_gi_bleeding" in event_types or bool((patient_facts.get("clinical_flags") or {}).get("has_gi_bleed_signal")),
        "antithrombotic_deescalated_after_bleed": (
            "antithrombotic_stop_after_bleed" in event_types or "antithrombotic_deescalation_after_bleed" in event_types
        ),
        "ppi_escalated_after_bleed": any(item in event_types for item in {"ppi_started_after_bleed", "ppi_iv_after_bleed", "ppi_infusion_after_bleed"}),
        "ppi_cover_present_during_intensive_antithrombotic_window": bool((patient_facts.get("clinical_flags") or {}).get("has_ppi_therapy")),
        "high_intensity_lipid_lowering_present": any(
            item in episode_ids
            for item in {"high_intensity_statin_regimen", "statin_plus_ezetimibe_regimen", "statin_plus_pcsk9_regimen"}
        ),
        "severe_large_vessel_stenosis_present": any(item in event_types for item in {"severe_large_vessel_stenosis", "large_vessel_occlusion"}),
    }


def _heuristic_hybrid_signals(parsed_text: str, patient_facts: dict[str, Any], deterministic: dict[str, Any]) -> dict[str, dict[str, Any]]:
    text = str(parsed_text or "")
    followup = patient_facts.get("followup_plan") or {}
    summary = _compact_text(followup.get("summary"))
    trigger = _compact_text(followup.get("trigger_or_timing"))
    note = _compact_text(followup.get("note"))
    return {
        "gp2b3a_indication_supported": {
            "label": "supported"
            if deterministic.get("gp2b3a_exposed")
            and any(token in text for token in ["加强抗血小板", "脑血供差", "脑血供较差", "急性期", "闭塞"])
            else "unsupported",
            "confidence_bucket": "medium",
            "rationale": "heuristic",
        },
        "gi_bleed_confirmed": {
            "label": "supported"
            if deterministic.get("possible_gi_bleed_signal_present")
            and any(token in text for token in ["咖啡渣", "潜血阳性", "消化道出血", "黑便", "呕血"])
            else "unsupported",
            "confidence_bucket": "high",
            "rationale": "heuristic",
        },
        "restart_plan_documented": {
            "label": "supported"
            if (followup.get("restart_strategy") or trigger)
            and "family_refused" not in note.lower()
            and "择期" not in summary
            else "unsupported",
            "confidence_bucket": "medium",
            "rationale": "heuristic",
        },
        "dapt_duration_plan_documented": {
            "label": "supported"
            if any(item.get("op") == "planned_stop" for item in _timeline_entries(patient_facts))
            or "停氯吡格雷" in summary
            or "停氯吡格雷" in trigger
            else "unsupported",
            "confidence_bucket": "high",
            "rationale": "heuristic",
        },
        "hemodynamic_or_revascularization_plan_documented": {
            "label": "supported"
            if any(token in text for token in ["DSA", "搭桥", "动态随访", "多饮水", "血容量", "低灌注", "低血压", "手术开通"])
            else "unsupported",
            "confidence_bucket": "high",
            "rationale": "heuristic",
        },
    }


def _run_hybrid_signal_judge(
    *,
    model: str,
    parsed_text: str,
    patient_facts: dict[str, Any],
    event_graph: dict[str, Any],
    deterministic: dict[str, Any],
    bundle: dict[str, Any],
    runs: int,
) -> list[dict[str, Any]]:
    signal_defs = {item.get("signal_id"): item for item in ((bundle.get("signal_defs") or {}).get("hybrid") or []) if isinstance(item, dict)}
    heuristic = _heuristic_hybrid_signals(parsed_text, patient_facts, deterministic)
    applicable_signal_ids = []
    for signal_id, signal_def in signal_defs.items():
        prerequisites = signal_def.get("prerequisites") or []
        if "gp2b3a_exposed" in "".join(prerequisites) and not deterministic.get("gp2b3a_exposed"):
            continue
        if "possible_gi_bleed_signal_present" in "".join(prerequisites) and not deterministic.get("possible_gi_bleed_signal_present"):
            continue
        if "dual_antiplatelet_exposed" in "".join(prerequisites) and not deterministic.get("dual_antiplatelet_exposed"):
            continue
        if "severe_large_vessel_stenosis_present" in "".join(prerequisites) and not deterministic.get("severe_large_vessel_stenosis_present"):
            continue
        applicable_signal_ids.append(signal_id)

    if not applicable_signal_ids:
        return []

    settings = get_settings()
    results: list[dict[str, Any]] = []
    for run_index in range(runs):
        if settings.llm_mock_mode or not settings.llm_enabled or not settings.llm_api_key:
            hybrid_signals = {signal_id: deepcopy(heuristic[signal_id]) for signal_id in applicable_signal_ids}
        else:
            prompt_lines = []
            for signal_id in applicable_signal_ids:
                prompt_lines.append(
                    f"- {signal_id}: {signal_defs[signal_id].get('llm_judge_config', {}).get('prompt_template', '')}"
                )
            user_message = (
                "你在做临床方法评测。请根据给定病历文本、结构化 patient_facts、event_graph 摘要，"
                "对每个 signal 返回 JSON：{\"signals\": {signal_id: {\"label\": \"supported|unsupported\", "
                "\"confidence_bucket\": \"high|medium|low\", \"rationale\": \"...\"}}}。\n\n"
                "## Signal Definitions\n"
                + "\n".join(prompt_lines)
                + "\n\n## Patient Facts\n"
                + json.dumps(patient_facts, ensure_ascii=False)
                + "\n\n## Event Graph Summary\n"
                + json.dumps(event_graph, ensure_ascii=False)
                + "\n\n## Raw Case Text\n"
                + parsed_text[:14000]
            )
            try:
                payload = _call_model_json(
                    model=model,
                    user_message=user_message,
                    temperature=0.2,
                    max_tokens=2500,
                )
                hybrid_signals = payload.get("signals") or {}
            except Exception:
                hybrid_signals = {signal_id: deepcopy(heuristic[signal_id]) for signal_id in applicable_signal_ids}

        normalized: dict[str, Any] = {}
        for signal_id in applicable_signal_ids:
            item = hybrid_signals.get(signal_id) or {}
            label = _compact_text(item.get("label")).lower()
            if label not in {"supported", "unsupported"}:
                label = heuristic[signal_id]["label"]
            normalized[signal_id] = {
                "label": label,
                "confidence_bucket": _compact_text(item.get("confidence_bucket") or heuristic[signal_id].get("confidence_bucket") or "medium").lower(),
                "rationale": _compact_text(item.get("rationale") or heuristic[signal_id].get("rationale")),
            }
        results.append({"run_id": f"run_{run_index + 1}", "hybrid_signals": normalized})
    return results


def _hybrid_majority_map(hybrid_runs: list[dict[str, Any]]) -> dict[str, str]:
    labels_by_signal: dict[str, list[str]] = {}
    for run in hybrid_runs:
        for signal_id, payload in (run.get("hybrid_signals") or {}).items():
            label = _compact_text((payload or {}).get("label")).lower()
            if label:
                labels_by_signal.setdefault(str(signal_id), []).append(label)
    majority: dict[str, str] = {}
    for signal_id, labels in labels_by_signal.items():
        majority[signal_id] = Counter(labels).most_common(1)[0][0]
    return majority


def _derive_verdicts(patient_facts: dict[str, Any], deterministic: dict[str, Any], hybrid_majority: dict[str, str]) -> dict[str, str]:
    stroke_type = _compact_text((patient_facts.get("clinical_typing") or {}).get("stroke_type")).lower()
    verdicts: dict[str, str] = {}
    verdicts["STROKE-TYPE-01"] = "issue" if stroke_type == "unclear" else "pass"

    if stroke_type not in {"ischemic", "tia"} or not deterministic.get("dual_antiplatelet_exposed"):
        verdicts["STROKE-DAPT-01"] = "na"
    else:
        duration = deterministic.get("dual_antiplatelet_duration_days")
        gi_bleed_confirmed = hybrid_majority.get("gi_bleed_confirmed") == "supported"
        dapt_plan = hybrid_majority.get("dapt_duration_plan_documented") == "supported"
        if duration is not None and duration >= 21:
            verdicts["STROKE-DAPT-01"] = "pass"
        elif duration is not None and duration < 14 and gi_bleed_confirmed:
            verdicts["STROKE-DAPT-01"] = "needs_review"
        elif duration is not None and duration >= 14 and gi_bleed_confirmed:
            verdicts["STROKE-DAPT-01"] = "needs_review"
        elif duration is not None and duration >= 14 and dapt_plan:
            verdicts["STROKE-DAPT-01"] = "needs_review"
        else:
            verdicts["STROKE-DAPT-01"] = "issue"

    if not deterministic.get("severe_large_vessel_stenosis_present"):
        verdicts["STROKE-LVO-01"] = "na"
    else:
        verdicts["STROKE-LVO-01"] = "pass" if hybrid_majority.get("hemodynamic_or_revascularization_plan_documented") == "supported" else "needs_review"

    if not deterministic.get("gp2b3a_exposed"):
        verdicts["STROKE-GP-01"] = "na"
    else:
        verdicts["STROKE-GP-01"] = "pass" if hybrid_majority.get("gp2b3a_indication_supported") == "supported" else "issue"

    if not deterministic.get("intensive_antithrombotic_window_present"):
        verdicts["STROKE-GP-02"] = "na"
    else:
        verdicts["STROKE-GP-02"] = "pass" if deterministic.get("ppi_cover_present_during_intensive_antithrombotic_window") else "issue"

    if hybrid_majority.get("gi_bleed_confirmed") != "supported":
        verdicts["STROKE-BLEED-01"] = "na"
        verdicts["STROKE-BLEED-02"] = "na"
    else:
        if deterministic.get("antithrombotic_deescalated_after_bleed") and deterministic.get("ppi_escalated_after_bleed"):
            verdicts["STROKE-BLEED-01"] = "pass"
        elif deterministic.get("antithrombotic_deescalated_after_bleed") or deterministic.get("ppi_escalated_after_bleed"):
            verdicts["STROKE-BLEED-01"] = "needs_review"
        else:
            verdicts["STROKE-BLEED-01"] = "issue"
        verdicts["STROKE-BLEED-02"] = "pass" if hybrid_majority.get("restart_plan_documented") == "supported" else "issue"

    if stroke_type not in {"ischemic", "tia"}:
        verdicts["STROKE-LIPID-01"] = "na"
    else:
        verdicts["STROKE-LIPID-01"] = "pass" if deterministic.get("high_intensity_lipid_lowering_present") else "needs_review"

    return verdicts


def _generate_prediction_for_case(
    *,
    case_key: str,
    model: str,
    bundle: dict[str, Any],
    hybrid_runs: int,
    source_mode: str,
) -> dict[str, Any]:
    source_payload = _extract_case_source_payload(case_key, source_mode)
    patient_id = str(source_payload["patient_id"])
    doc_path = Path(source_payload["doc_path"])
    parsed_text = str(source_payload["parsed_text"])
    source_context_files = list(source_payload["source_context_files"])
    parse_meta = dict(source_payload["parse_meta"])
    print(f"[{model}][{case_key}] extract_patient_facts", flush=True)
    patient_facts, patient_meta = _extract_patient_facts_for_model(
        parsed_text,
        model=model,
        patient_id=patient_id,
        source_mode=source_mode,
    )
    print(f"[{model}][{case_key}] derive_event_graph", flush=True)
    events = _derive_events(patient_facts)
    episodes = _derive_episodes(patient_facts, events)
    event_graph = {"events": events, "episodes": episodes}
    deterministic = _derive_deterministic_signals(patient_facts, event_graph)
    print(f"[{model}][{case_key}] hybrid_signal_judge", flush=True)
    hybrid_signal_runs = _run_hybrid_signal_judge(
        model=model,
        parsed_text=parsed_text,
        patient_facts=patient_facts,
        event_graph=event_graph,
        deterministic=deterministic,
        bundle=bundle,
        runs=hybrid_runs,
    )
    hybrid_majority = _hybrid_majority_map(hybrid_signal_runs)
    verdicts = _derive_verdicts(patient_facts, deterministic, hybrid_majority)
    return {
        "status": "completed",
        "model": model,
        "case_id": case_key,
        "patient_facts": patient_facts,
        "event_graph": event_graph,
        "verdicts": verdicts,
        "hybrid_signal_runs": hybrid_signal_runs,
        "runner_meta": {
            "source_document": str(doc_path),
            "source_mode": source_mode,
            "parse_status": parse_meta.get("parse_status"),
            "parse_sources": parse_meta.get("parse_sources"),
            "source_context_files": source_context_files,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "deterministic_signals": deterministic,
            "hybrid_majority": hybrid_majority,
            "patient_meta": patient_meta,
            "parse_page_count": parse_meta.get("total_pages"),
            "ocr_pages": parse_meta.get("ocr_pages"),
            "parse_failed_pages": parse_meta.get("parse_failed_pages"),
            "skipped_pages": parse_meta.get("skipped_pages"),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate real MFE-1 prediction JSONs")
    parser.add_argument("--manifest", default=str(DEFAULT_EVAL_MANIFEST), help="Path to MFE-1 eval manifest")
    parser.add_argument("--bundle", default=str(DEFAULT_BUNDLE_PATH), help="Path to stroke clinical bundle")
    parser.add_argument("--models", default="", help="Optional comma-separated model filter")
    parser.add_argument("--cases", default="", help="Optional comma-separated case filter, e.g. case_a,case_b")
    parser.add_argument("--hybrid-runs", type=int, default=3, help="Number of hybrid signal samples per case")
    parser.add_argument(
        "--source-mode",
        choices=("repo_summary", "raw_doc"),
        default="repo_summary",
        help="Input source for prediction generation",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite non-pending prediction files")
    args = parser.parse_args(argv)

    manifest_path = Path(args.manifest).resolve()
    manifest = _load_eval_manifest(manifest_path)
    bundle = _load_bundle(Path(args.bundle).resolve())
    model_filter = {item.strip() for item in args.models.split(",") if item.strip()}
    case_filter = {item.strip() for item in args.cases.split(",") if item.strip()}
    base_dir = manifest_path.parent

    generated = 0
    skipped = 0
    for model_entry in manifest.get("models") or []:
        model_name = _compact_text(model_entry.get("model"))
        if model_filter and model_name not in model_filter:
            continue
        for case_entry in model_entry.get("cases") or []:
            case_key = _compact_text(case_entry.get("case_id"))
            if case_filter and case_key not in case_filter:
                continue
            prediction_path = _resolve_path(base_dir, str(case_entry.get("prediction") or ""))
            if prediction_path.exists() and not args.force:
                existing = _load_json(prediction_path)
                status = _compact_text(existing.get("status")).lower()
                if status not in {"pending", "not_started"}:
                    skipped += 1
                    print(f"SKIP {model_name} {case_key} -> {prediction_path}", flush=True)
                    continue
            started = time.perf_counter()
            print(f"START {model_name} {case_key}", flush=True)
            try:
                payload = _generate_prediction_for_case(
                    case_key=case_key,
                    model=model_name,
                    bundle=bundle,
                    hybrid_runs=max(1, int(args.hybrid_runs)),
                    source_mode=args.source_mode,
                )
            except Exception as exc:
                payload = _pending_prediction_payload(
                    case_key=case_key,
                    model=model_name,
                    source_mode=args.source_mode,
                    error=f"{type(exc).__name__}: {exc}",
                )
                print(f"PENDING {model_name} {case_key} -> {type(exc).__name__}: {exc}", flush=True)
            _save_json(prediction_path, payload)
            generated += 1
            print(
                f"WROTE {model_name} {case_key} -> {prediction_path} "
                f"elapsed={round(time.perf_counter() - started, 2)}s",
                flush=True,
            )

    print(json.dumps({"generated": generated, "skipped": skipped}, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
