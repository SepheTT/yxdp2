from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any


INPUT_DIR = Path(os.environ.get("APPEAL_INPUT_DIR", "/input"))
WORK_DIR = Path(os.environ.get("APPEAL_WORK_DIR", "/work"))
OUTPUT_DIR = Path(os.environ.get("APPEAL_OUTPUT_DIR", "/output"))

TEXT_EXTENSIONS = {".txt", ".md", ".json", ".csv", ".tsv"}
NOTICE_NAME_RE = re.compile(r"(违规|医保|通知|扣款|拒付|申诉|notice|violation|appeal)", re.I)
POLICY_NAME_RE = re.compile(r"(医保目录|限定支付|支付范围|政策|规则|目录|policy|rule)", re.I)


def ensure_dirs() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def read_text(path: str | Path, *, max_chars: int | None = None) -> str:
    target = Path(path)
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            text = target.read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = target.read_text(encoding="utf-8", errors="replace")
    if max_chars is not None:
        return text[:max_chars]
    return text


def write_json(path: str | Path, data: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_json(path: str | Path, default: Any) -> Any:
    target = Path(path)
    if not target.exists():
        return default
    try:
        return json.loads(read_text(target))
    except Exception:
        return default


def list_input_files() -> list[Path]:
    files: list[Path] = []
    for root in (INPUT_DIR, WORK_DIR):
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and not any(part.startswith(".") for part in path.parts):
                files.append(path)
    return files


def display_path(path: str | Path) -> str:
    target = Path(path)
    for root in (INPUT_DIR, WORK_DIR, OUTPUT_DIR):
        try:
            rel = target.resolve(strict=False).relative_to(root.resolve(strict=False))
            prefix = "/input" if root == INPUT_DIR else "/work" if root == WORK_DIR else "/output"
            return f"{prefix}/{rel.as_posix()}"
        except ValueError:
            continue
    return str(target)


def runtime_path_to_local(path: str | Path) -> Path:
    raw = str(path)
    if raw.startswith("/input/"):
        return INPUT_DIR / raw.removeprefix("/input/")
    if raw.startswith("/work/"):
        return WORK_DIR / raw.removeprefix("/work/")
    if raw.startswith("/output/"):
        return OUTPUT_DIR / raw.removeprefix("/output/")
    return Path(raw)


def compact_space(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。；;.!?？])\s*|\n+", text)
    return [part.strip() for part in parts if part.strip()]


def extract_keywords(*texts: str, limit: int = 24) -> list[str]:
    stop = {
        "医保", "通知", "违规", "认定", "存在", "患者", "使用", "项目", "药品",
        "检查", "治疗", "费用", "依据", "不符合", "不合理", "申诉",
    }
    found: list[str] = []
    seen: set[str] = set()
    for text in texts:
        for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9][\u4e00-\u9fffA-Za-z0-9+()（）\-]{1,24}", text or ""):
            token = token.strip("，。；;:：、,. ")
            if len(token) < 2 or token in stop or token in seen:
                continue
            seen.add(token)
            found.append(token)
            if len(found) >= limit:
                return found
    return found


def source_texts_from_manifest() -> list[tuple[str, str]]:
    manifest = load_json(WORK_DIR / "appeal_input_manifest.json", {})
    paths: list[str] = []
    for key in ("selected_notice_path", "selected_case_text_path"):
        value = str(manifest.get(key) or "").strip()
        if value:
            paths.append(value)
    for item in manifest.get("policy_candidates") or []:
        value = str(item.get("path") if isinstance(item, dict) else item).strip()
        if value:
            paths.append(value)

    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for runtime_path in paths:
        if runtime_path in seen:
            continue
        seen.add(runtime_path)
        local = runtime_path_to_local(runtime_path)
        if local.exists() and local.is_file():
            result.append((runtime_path, read_text(local)))
    return result


def _default_rule_db() -> Path:
    for c in (Path("/input/rule_export.db"), Path(__file__).resolve().parent.parent / "references" / "rule_export.db"):
        if c.exists():
            return c
    return Path("/input/rule_export.db")
RULE_DB_PATH = Path(os.environ.get("APPEAL_RULE_DB", str(_default_rule_db())))
DEFAULT_REGION = os.environ.get("APPEAL_REGION", "371500")
NATIONAL_REGION = "000000"

_PRICE_RE = re.compile(r"限价[：:]\s*([0-9]+(?:\.[0-9]+)?)\s*元")


def parse_price_limit(text):
    if not text:
        return None
    m = _PRICE_RE.search(str(text))
    return float(m.group(1)) if m else None


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def open_ro(path):
    conn = sqlite3.connect(f"file:{Path(path)}?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def find_enc_sqlite():
    if not INPUT_DIR.exists():
        return None
    preferred = sorted(INPUT_DIR.rglob("ENC-*.sqlite"))
    if preferred:
        return preferred[0]
    candidates = []
    for path in sorted(INPUT_DIR.rglob("*.sqlite")):
        if path.name == "rule_export.db" or path.name.startswith("rule_export."):
            continue
        candidates.append(path)
    return candidates[0] if candidates else None
