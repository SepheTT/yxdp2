#!/usr/bin/env python
"""KB 表格接线端到端验证 —— 真实 OCR，零写入。

覆盖范围
--------
真实 PDF → 真实 OCR adapter → structured_content → 表格投影 → 合并顺序
→ 本地落库（事务内执行后回滚）→ 外部索引 payload 的 chunk_id 一致性。

**不覆盖**：真正的远端写入（PG retrieval_chunks / Qdrant）与检索召回。
那两步会污染现网索引，需单独授权。

为什么不走 arq 队列
-------------------
本机在跑的 kb_worker 加载的是主工作区的旧代码。走队列测不到改动，
因此这里直接调用 worktree 的函数，路径与 worker 内部完全一致。

零写入保证
----------
  * `_replace_kb_chunk_rows` 在事务里执行后 rollback，kb_chunks 不变
  * `skip_remote_index=True`，不触碰 retrieval_chunks / Qdrant
  * 外部 payload 只构造、不发送

副作用
------
会对目标 PDF 跑一次真实 OCR：27 页按每批 24 页拆分，若 adapter 后端是
mineru_api 则文档上传至云端 mineru.net，产生多个远端任务并消耗额度。

用法
----
    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
    set -a; . ./.env; . ./backend/.env; set +a
    PYTHONPYCACHEPREFIX=/tmp/pycache \
      PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-kb-table/backend \
      backend/.venv/bin/python tasks/kb-table-wiring-e2e-verify-2026-07-29.py --yes
"""
from __future__ import annotations

import argparse
import sys

DOC_ID = "60353adb-e199-43e2-9b97-098c35a63364"


def _rule(t: str) -> None:
    print(f"\n{'=' * 70}\n{t}\n{'=' * 70}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc-id", default=DOC_ID)
    ap.add_argument("--yes", action="store_true", help="真正执行（会调用 OCR）")
    args = ap.parse_args()

    import app.services.kb_service as kb

    _rule("0. 代码来源（必须是 worktree，否则测的是旧代码）")
    print(f"  kb_service : {kb.__file__}")
    import app.kb_worker as kw

    print(f"  kb_worker  : {kw.__file__}")
    if "yxdp2-kb-table" not in kb.__file__:
        print("  [中止] 加载到的不是 worktree 代码，PYTHONPATH 没设对。")
        return 3
    if not hasattr(kb, "_build_table_chunks"):
        print("  [中止] 该版本没有表格投影，改动未生效。")
        return 3

    from app.core.database import fetch_all, fetch_one, get_conn
    from app.core.storage import require_local_path

    with get_conn() as conn:
        row = fetch_one(
            conn,
            """SELECT d.doc_id, d.doc_title, d.parse_strategy, d.visibility_scope,
                      d.owner_user_id, d.source_file_id,
                      COALESCE(d.version_label,'uploaded') AS doc_version,
                      f.storage_backend, f.storage_key, f.stored_path, f.folder_id,
                      f.file_sha256
                 FROM kb_documents d JOIN files f ON f.file_id = d.source_file_id
                WHERE d.doc_id = %s""",
            (args.doc_id,),
        )
        if not row:
            print(f"doc_id 不存在: {args.doc_id}")
            return 2
        before = fetch_one(
            conn, "SELECT count(*) AS n FROM kb_chunks WHERE doc_id=%s", (args.doc_id,)
        )["n"]

    _rule("1. 目标与基线")
    print(f"  文档     : {row['doc_title']}")
    print(f"  strategy : {row['parse_strategy']}   sha256={'有' if row.get('file_sha256') else '缺'}")
    print(f"  现有 chunks: {before}")

    if not args.yes:
        print("\n  加 --yes 才会真正执行（会跑一次 27 页真实 OCR，文档外传）。")
        return 10

    _rule("2. 真实解析（走 KB 生产入口）")
    from app.parsing.kb_pdf_parser import parse_kb_document

    parsed = parse_kb_document(
        require_local_path(row),
        parse_strategy=row["parse_strategy"],
        trace_context={"doc_id": args.doc_id, "owner_user_id": row.get("owner_user_id")},
    )
    sc = (parsed.metadata or {}).get("structured_content") or {}
    print(f"  parse_status={parsed.parse_status}  pages={parsed.total_pages} ocr={parsed.ocr_pages}")
    print(f"  structured_content 表数 = {sc.get('table_count')}")
    if parsed.parse_status != "success":
        print("  [失败] 解析未成功，无法继续。")
        return 4

    _rule("3. 表格投影 + 合并（本次改动的核心）")
    chunks = kb._build_document_chunks(
        args.doc_id,
        parsed,
        file_sha256=str(row.get("file_sha256") or ""),
        parse_strategy=row["parse_strategy"],
        source_title=str(row.get("doc_title") or ""),
        file_id=str(row.get("source_file_id") or ""),
    )
    tbl = [c for c in chunks if str(c.get("paragraph_id") or "").startswith("table:")]
    body = [c for c in chunks if not str(c.get("paragraph_id") or "").startswith("table:")]
    print(f"  总 chunk={len(chunks)}   正文={len(body)}   表格行={len(tbl)}")
    print(f"  正文数与改动前基线({before}) {'一致' if len(body) == before else '不一致 ←注意'}")

    leaked = [k for c in chunks for k in ("_table_order", "_row_index") if k in c]
    print(f"  临时排序键泄漏 = {len(leaked)}（应为 0）")

    tables_seen = {str(c["paragraph_id"]).split(":")[1] for c in tbl}
    print(f"  投影出的表数 = {len(tables_seen)}  (sidecar 报告 {sc.get('table_count')})")
    status = {}
    for c in tbl:
        first = str(c["text"]).splitlines()[0]
        status[first] = status.get(first, 0) + 1
    for k, v in sorted(status.items()):
        print(f"    {k}  × {v} 行")

    print("\n  样例（前 3 条表格行）:")
    for c in tbl[:3]:
        print("    " + str(c["text"]).replace("\n", " | ")[:150])

    _rule("4. 合并顺序")
    seq = [
        ("T" if str(c.get("paragraph_id") or "").startswith("table:") else "b", c.get("page_no"))
        for c in chunks
    ]
    compact, last = [], None
    for kind, page in seq:
        token = f"{kind}{page}"
        if token != last:
            compact.append(token)
            last = token
    print("  b=正文 T=表格行，按出现顺序（同页连续折叠）:")
    print("   ", " ".join(compact))
    pages_ok = True
    for idx, (kind, page) in enumerate(seq):
        if kind != "T" or page is None:
            continue
        prev_body = [p for k, p in seq[:idx] if k == "b" and isinstance(p, int)]
        if prev_body and prev_body[-1] > page:
            pages_ok = False
    print(f"  表格行未被放到更后页的正文之前 = {pages_ok}")

    _rule("5. 本地落库（事务内执行后回滚，kb_chunks 不变）")
    with get_conn() as conn:
        try:
            kb._replace_kb_chunk_rows(
                conn,
                doc_id=args.doc_id,
                doc_title=row["doc_title"],
                doc_version=row["doc_version"],
                chunks=chunks,
                visibility_scope=row.get("visibility_scope") or "user",
                owner_user_id=row.get("owner_user_id"),
                file_id=row.get("source_file_id"),
                folder_id=row.get("folder_id"),
                skip_remote_index=True,
            )
            written = fetch_all(
                conn,
                """SELECT kb_chunk_id, chunk_order, page_no, paragraph_id
                     FROM kb_chunks WHERE doc_id=%s ORDER BY chunk_order""",
                (args.doc_id,),
            )
            orders = [r["chunk_order"] for r in written]
            ids = [r["kb_chunk_id"] for r in written]
            print(f"  事务内写入 {len(written)} 行")
            print(f"  chunk_order 连续 0..n-1 = {orders == list(range(len(orders)))}")
            print(f"  kb_chunk_id 唯一 = {len(set(ids)) == len(ids)}")
            tbl_rows = [r for r in written if str(r["paragraph_id"]).startswith("table:")]
            print(f"  落库的表格行 = {len(tbl_rows)}")
            groups: dict[str, list[int]] = {}
            for r in tbl_rows:
                groups.setdefault(str(r["paragraph_id"]).split(":")[1], []).append(r["chunk_order"])
            contiguous = all(
                v == list(range(min(v), min(v) + len(v))) for v in groups.values()
            )
            print(f"  同表行在 chunk_order 上连续 = {contiguous}")
        finally:
            conn.rollback()

    with get_conn() as conn:
        after = fetch_one(
            conn, "SELECT count(*) AS n FROM kb_chunks WHERE doc_id=%s", (args.doc_id,)
        )["n"]
    print(f"  回滚后 kb_chunks = {after}（基线 {before}）{'  ✓ 无污染' if after == before else '  ✗ 有残留'}")

    _rule("6. 外部索引 payload 的 chunk_id 一致性（只构造，不发送）")
    payload = kw._build_external_payload(
        args.doc_id, row["doc_title"], row["doc_version"], chunks,
        row.get("visibility_scope") or "user", row.get("owner_user_id"),
        row.get("source_file_id"), row.get("folder_id"),
    )
    local_ids = {str(c.get("chunk_id")) for c in chunks if str(c.get("text") or "")}
    remote_ids = {p["chunk_id"] for p in payload}
    print(f"  本地非空 chunk = {len(local_ids)}   payload = {len(remote_ids)}")
    print(f"  ID 集合相等 = {local_ids == remote_ids}")
    if local_ids != remote_ids:
        print(f"    仅本地: {sorted(local_ids - remote_ids)[:3]}")
        print(f"    仅远端: {sorted(remote_ids - local_ids)[:3]}")
    ordinal = [p["chunk_id"] for p in payload if "::kb::" in p["chunk_id"]]
    print(f"  仍用 ordinal 回退的 = {len(ordinal)}（表格行应为 0）")

    _rule("7. 判定")
    checks = {
        "structured_content 有表": bool(sc.get("table_count")),
        "投影产出表格行": bool(tbl),
        "正文数与基线一致": len(body) == before,
        "临时键无泄漏": not leaked,
        "chunk_order 连续": orders == list(range(len(orders))),
        "kb_chunk_id 唯一": len(set(ids)) == len(ids),
        "同表行连续": contiguous,
        "顺序未越页": pages_ok,
        "本地/远端 ID 一致": local_ids == remote_ids,
        "无库污染": after == before,
    }
    for name, ok in checks.items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    failed = [k for k, v in checks.items() if not v]
    print(f"\n  {'全部通过' if not failed else '未通过: ' + ', '.join(failed)}")
    return 0 if not failed else 5


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        print(f"\n异常: {type(exc).__name__}: {exc}", file=sys.stderr)
        return_code = 1
        sys.exit(return_code)
