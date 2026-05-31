#!/usr/bin/env python3
from __future__ import annotations
import sqlite3
import patient_db
import text_source
from appeal_utils import (DEFAULT_REGION, WORK_DIR, NOTICE_NAME_RE, display_path, ensure_dirs,
                          find_enc_sqlite, list_input_files, load_json, open_ro, read_text, write_json)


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


def _looks_like_notice_text(text: str) -> bool:
    return any(token in str(text or "") for token in NOTICE_CONTENT_TOKENS)


def _is_work_path(path) -> bool:
    try:
        path.resolve(strict=False).relative_to(WORK_DIR.resolve(strict=False))
        return True
    except ValueError:
        return False


def _notice_present() -> bool:
    user_notice = WORK_DIR / "notice_from_user.txt"
    notice_meta = load_json(WORK_DIR / "notice_from_user.meta.json", {})
    if (
        user_notice.exists()
        and isinstance(notice_meta, dict)
        and notice_meta.get("notice_present") is True
        and notice_meta.get("source") == "explicit_input_text"
    ):
        return True
    if user_notice.exists() and _looks_like_notice_text(read_text(user_notice, max_chars=40000)):
        return True
    for p in list_input_files():
        if p == user_notice:
            continue
        if _is_work_path(p):
            if p.suffix.lower() in {".txt", ".md"} and _looks_like_notice_text(read_text(p, max_chars=40000)):
                return True
            continue
        if p.suffix.lower() in {".txt", ".md"} and NOTICE_NAME_RE.search(p.name):
            return True
        if p.suffix.lower() in {".txt", ".md"} and _looks_like_notice_text(read_text(p, max_chars=40000)):
            return True
    return False


def _validate_enc(enc) -> tuple[object, str | None]:
    """返回 (conn, error_code)。不可读/损坏/缺表 → (None, code)。"""
    try:
        conn = open_ro(enc)
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError:
        return None, "enc_db_unreadable"
    # 下游会读 patient（get_demographics）与 evidence_chunk（证据绑定），缺表则提前 clean error
    if not {"encounter", "fee_item", "patient", "evidence_chunk"} <= names:
        return None, "enc_db_schema_unexpected"
    return conn, None


def main() -> int:
    ensure_dirs()
    enc = find_enc_sqlite()
    if enc is None:
        case = text_source.find_case_text()
        if case is None:
            write_json(WORK_DIR / "audit_context.json", {"source_kind": "none", "error_code": "no_clinical_source"})
            return 2
        notice = _notice_present()
        ctx = {
            "source_kind": "text",
            "capabilities": {"rule_match": False, "deterministic_eval": False},
            "case_text_path": str(case),
            "region": DEFAULT_REGION,
            "notice_present": notice,
            "mode": "appeal_text" if notice else "text_only_no_notice",
        }
        write_json(WORK_DIR / "audit_context.json", ctx)
        print(f"wrote {WORK_DIR / 'audit_context.json'} source=text mode={ctx['mode']}")
        return 0 if notice else 2
    conn, err = _validate_enc(enc)
    if err:
        write_json(WORK_DIR / "audit_context.json", {"source_kind": "invalid", "error_code": err, "enc_db_path": display_path(enc)})
        return 2
    encounter = patient_db.get_encounter(conn)
    notice = _notice_present()
    ctx = {
        "source_kind": "structured",
        "capabilities": {"rule_match": True, "deterministic_eval": True},
        "enc_db_path": display_path(enc),
        "encounter_id": encounter.get("encounter_id"),
        "encounter_type": encounter.get("encounter_type"),
        "demographics": patient_db.get_demographics(conn),
        "region": DEFAULT_REGION,
        "notice_present": notice,
        "mode": "comprehensive" if notice else "self_audit",
    }
    write_json(WORK_DIR / "audit_context.json", ctx)
    print(f"wrote {WORK_DIR / 'audit_context.json'} source=structured mode={ctx['mode']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
