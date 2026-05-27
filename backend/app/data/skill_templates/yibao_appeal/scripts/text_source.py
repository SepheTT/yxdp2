#!/usr/bin/env python3
from __future__ import annotations
from appeal_utils import INPUT_DIR, NOTICE_NAME_RE, WORK_DIR, read_text, write_json

_MED_KW = ("入院记录", "现病史", "既往史", "医嘱", "诊断", "检查", "出院", "病程", "主诉")


def find_case_text():
    if not INPUT_DIR.exists():
        return None
    for p in sorted(INPUT_DIR.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in {".txt", ".md"} or NOTICE_NAME_RE.search(p.name):
            continue
        if any(k in read_text(p, max_chars=2000) for k in _MED_KW):
            return p
    return None


def build_index(text: str) -> list[dict]:
    chunks: list[dict] = []
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        chunks.append({"evidence_id": f"TXT-{len(chunks)+1:04d}", "location": f"line {i}", "text": line[:1000]})
    return chunks


def search(index: list[dict], keywords: list[str], limit: int = 20) -> list[dict]:
    out, seen = [], set()
    for kw in [k for k in keywords if k]:
        for c in index:
            if kw in c["text"] and c["evidence_id"] not in seen:
                seen.add(c["evidence_id"]); out.append(c)
                if len(out) >= limit:
                    return out
    return out


def main() -> int:
    case = find_case_text()
    if case is None:
        write_json(WORK_DIR / "text_index.json", {"chunks": [], "error_code": "no_case_text"})
        return 2
    idx = build_index(read_text(case))
    write_json(WORK_DIR / "text_index.json", {"case_path": str(case), "chunks": idx})
    print(f"wrote {WORK_DIR / 'text_index.json'} chunks={len(idx)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
