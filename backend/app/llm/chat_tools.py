"""Chat tool definitions and executor registry.

Each tool is defined in OpenAI function-calling format and has a
corresponding executor that takes args dict → returns result string.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List

logger = logging.getLogger(__name__)

# ─── Tool Definitions (OpenAI function-calling format) ──────────────

CHAT_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": (
                "搜索知识库中的临床指南、药品说明书等文档。"
                "当用户询问药物相关问题时使用此工具获取准确信息。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索查询词，如药品名称、疾病名称、临床问题等",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回结果数量，默认 5",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_review_skills",
            "description": (
                "列出系统中已发布的药学审查技能/方法。"
                "当用户询问系统能做什么审查或有哪些技能时使用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "可选关键词筛选，如 '抗菌' '头孢' 等",
                        "default": "",
                    },
                },
            },
        },
    },
]


# ─── Tool Executors ─────────────────────────────────────────────────

def _get_indexed_kb_doc_ids() -> List[str]:
    """Get all doc_ids from kb_documents where index_status='success'."""
    from app.core.database import fetch_all, get_conn

    with get_conn() as conn:
        rows = fetch_all(
            conn,
            "SELECT doc_id FROM kb_documents WHERE index_status = 'success'",
            (),
        )
    return [r["doc_id"] for r in rows]


def execute_search_kb(args: Dict[str, Any]) -> str:
    """Execute KB hybrid search and return formatted results."""
    query = args.get("query", "")
    top_k = min(int(args.get("top_k", 5)), 10)

    if not query.strip():
        return json.dumps({"results": [], "message": "查询词为空"}, ensure_ascii=False)

    doc_ids = _get_indexed_kb_doc_ids()
    if not doc_ids:
        return json.dumps(
            {"results": [], "message": "知识库中暂无已索引文档"},
            ensure_ascii=False,
        )

    try:
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid

        hits = search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k)
    except Exception as exc:
        logger.exception("KB search failed for query=%s", query)
        return json.dumps(
            {"error": f"搜索失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )

    results = []
    for hit in hits:
        results.append({
            "doc_title": hit.get("doc_title", "未知文档"),
            "page_no": hit.get("page_no"),
            "content": (hit.get("text") or hit.get("chunk_text") or "")[:500],
            "score": round(hit.get("retrieval_score", 0), 4),
        })

    return json.dumps(
        {"query": query, "results": results, "total": len(results)},
        ensure_ascii=False,
    )


def execute_list_skills(args: Dict[str, Any]) -> str:
    """List published review skills."""
    keyword = args.get("keyword", "")

    try:
        from app.core.database import get_conn
        from app.services.skill_service import list_skills

        with get_conn() as conn:
            rows = list_skills(conn, status="published", keyword=keyword or None)
    except Exception as exc:
        logger.exception("list_skills failed")
        return json.dumps(
            {"error": f"查询技能失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )

    skills = []
    for r in rows[:20]:  # Cap at 20
        skills.append({
            "skill_name": r.get("skill_name", ""),
            "skill_code": r.get("skill_code", ""),
            "category": r.get("skill_category", ""),
            "review_type": r.get("applicable_review_type", ""),
            "profile": r.get("execution_profile", ""),
        })

    return json.dumps(
        {"skills": skills, "total": len(skills)},
        ensure_ascii=False,
    )


# ─── Registry ──────────────────────────────────────────────────────

TOOL_EXECUTORS: Dict[str, Callable[[Dict[str, Any]], str]] = {
    "search_knowledge_base": execute_search_kb,
    "list_review_skills": execute_list_skills,
}
