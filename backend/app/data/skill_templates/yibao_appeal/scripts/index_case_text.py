#!/usr/bin/env python3
from __future__ import annotations

import re

from appeal_utils import WORK_DIR, load_json, read_text, runtime_path_to_local, write_json


def split_chunks(text: str) -> list[dict]:
    chunks: list[dict] = []
    page = 1
    paragraph_id = 0
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        page_match = re.search(r"(?:PAGE|Page|第)\s*(\d+)\s*(?:页)?", line)
        if page_match:
            try:
                page = int(page_match.group(1))
            except ValueError:
                pass
        paragraph_id += 1
        chunks.append(
            {
                "chunk_id": f"C{paragraph_id:05d}",
                "page": page,
                "line_no": line_no,
                "location": f"PAGE {page}, line {line_no}",
                "text": line[:1200],
            }
        )
    return chunks


def main() -> int:
    manifest = load_json(WORK_DIR / "appeal_input_manifest.json", {})
    case_path = str(manifest.get("selected_case_text_path") or "").strip()
    if not case_path:
        write_json(WORK_DIR / "case_text_index.json", {"chunks": [], "error": "case_text_missing"})
        return 2
    local = runtime_path_to_local(case_path)
    if local.suffix.lower() == ".pdf":
        write_json(WORK_DIR / "case_text_index.json", {"chunks": [], "error": "pdf_text_not_available", "case_path": case_path})
        return 2
    text = read_text(local)
    chunks = split_chunks(text)
    write_json(WORK_DIR / "case_text_index.json", {"case_path": case_path, "chunk_count": len(chunks), "chunks": chunks})
    print(f"wrote {WORK_DIR / 'case_text_index.json'}")
    return 0 if chunks else 2


if __name__ == "__main__":
    raise SystemExit(main())
