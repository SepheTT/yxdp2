from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path
from typing import Any


APP_ROOT = Path(__file__).resolve().parents[2] / "app"
_LOW_LEVEL_MODULE_FILES = {
    "app.retrieval.pg_fts": "retrieval/pg_fts.py",
    "app.retrieval.pg_qdrant_stack": "retrieval/pg_qdrant_stack.py",
    "app.retrieval.vector_qdrant": "retrieval/vector_qdrant.py",
    "app.retrieval.hybrid_search": "retrieval/hybrid_search.py",
    "app.retrieval.linearrag.entity_activation": "retrieval/linearrag/entity_activation.py",
    "app.retrieval.linearrag.passage_retrieval": "retrieval/linearrag/passage_retrieval.py",
    "app.tools.search_chunks": "tools/search_chunks.py",
}
_PUBLIC_RETRIEVAL_PREFIXES = (
    "enrich_",
    "find_",
    "hybrid_",
    "lookup_",
    "query_",
    "retrieve_",
    "search_",
)
_PUBLIC_RETRIEVAL_EXACT = frozenset(
    {"activate_entities", "get_retrieval_chunks_table", "search_chunks"}
)


def _called_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        if isinstance(child.func, ast.Name):
            names.add(child.func.id)
        elif isinstance(child.func, ast.Attribute):
            names.add(child.func.attr)
    return names


def _discover_public_retrieval_functions(tree: ast.Module) -> frozenset[str]:
    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not node.name.startswith("_")
    }
    discovered = {
        name
        for name in functions
        if name in _PUBLIC_RETRIEVAL_EXACT
        or name.startswith(_PUBLIC_RETRIEVAL_PREFIXES)
    }
    changed = True
    while changed:
        changed = False
        for name, node in functions.items():
            if name in discovered:
                continue
            if _called_names(node) & discovered:
                discovered.add(name)
                changed = True
    return frozenset(discovered)


def _discover_low_level_callables() -> dict[str, frozenset[str]]:
    """Discover today's public query surfaces in the fixed low-level modules.

    Prefixes cover the naming styles those modules already use.  The small
    call-graph closure catches a newly added public wrapper even when its name
    is neutral, as long as it delegates to one of those retrieval functions.
    This is intentionally not a whole-program taint analyser.
    """

    result: dict[str, frozenset[str]] = {}
    for module, relative in _LOW_LEVEL_MODULE_FILES.items():
        tree = ast.parse((APP_ROOT / relative).read_text(encoding="utf-8"))
        result[module] = _discover_public_retrieval_functions(tree)
    return result


_LOW_LEVEL_CALLABLES_BY_MODULE = _discover_low_level_callables()
_LOW_LEVEL_RETRIEVAL_SYMBOLS = frozenset(
    symbol
    for symbols in _LOW_LEVEL_CALLABLES_BY_MODULE.values()
    for symbol in symbols
)
_DATABASE_PG_MODULE = "app.core.database_pg"
_RETRIEVAL_TABLES = frozenset({"kb_chunks", "retrieval_chunks"})
_SQL_TABLE_RE = re.compile(
    r"\b(?:FROM|JOIN)\s+(retrieval_chunks|kb_chunks)\b", re.IGNORECASE
)
_SQL_STATEMENT_RE = re.compile(r"\b(?:SELECT|DELETE|UPDATE|INSERT)\b", re.IGNORECASE)

# Exact low-level owners.  The two in-memory case helpers remain separate from
# document/KB retrieval; pg_qdrant_stack owns the adapters; the gateway is the
# sole user-query boundary allowed to compose those adapters.
_ALLOWED_LOW_LEVEL = {
    # Case-only in-memory search (never a KB/document index query).
    ("app/tools/search_chunks.py", "<module>", "hybrid_retrieve"),
    ("app/tools/search_chunks.py", "search_chunks", "hybrid_retrieve"),
    ("app/retrieval/hybrid_search.py", "<module>", "search_semantic"),
    ("app/retrieval/hybrid_search.py", "hybrid_retrieve", "search_semantic"),
    ("app/retrieval/pg_qdrant_stack.py", "<module>", "search_retrieval_chunks_fts"),
    ("app/retrieval/pg_qdrant_stack.py", "<module>", "search_distilled_semantic_remote"),
    ("app/retrieval/pg_qdrant_stack.py", "<module>", "search_document_source_semantic_remote"),
    ("app/retrieval/pg_qdrant_stack.py", "<module>", "search_semantic_remote"),
    ("app/retrieval/pg_qdrant_stack.py", "_grouped_lexical_candidates", "search_retrieval_chunks_fts"),
    ("app/retrieval/pg_qdrant_stack.py", "_grouped_semantic_candidates", "search_semantic_remote"),
    ("app/retrieval/pg_qdrant_stack.py", "search_case_hybrid", "search_retrieval_chunks_fts"),
    ("app/retrieval/pg_qdrant_stack.py", "search_case_hybrid", "search_semantic_remote"),
    ("app/retrieval/pg_qdrant_stack.py", "search_document_source_hybrid", "search_retrieval_chunks_fts"),
    ("app/retrieval/pg_qdrant_stack.py", "search_document_source_hybrid", "search_document_source_semantic_remote"),
    ("app/retrieval/pg_qdrant_stack.py", "search_kb_hybrid", "search_distilled_semantic_remote"),
    ("app/retrieval/pg_qdrant_stack.py", "search_kb_hybrid", "enrich_kb_search_hits"),
    ("app/retrieval/pg_qdrant_stack.py", "search_kb_linearrag_with_meta", "search_kb_linearrag_with_meta"),
    ("app/retrieval/pg_qdrant_stack.py", "search_kb_linearrag_with_meta", "activate_entities"),
    ("app/retrieval/pg_qdrant_stack.py", "search_kb_linearrag_with_meta", "retrieve_passages"),
    ("app/retrieval/pg_qdrant_stack.py", "_hybrid_fallback", "search_kb_hybrid"),
    ("app/retrieval/pg_qdrant_stack.py", "_do_graph", "enrich_kb_search_hits"),
    ("app/retrieval/pg_qdrant_stack.py", "search_kb_linearrag", "search_kb_linearrag_with_meta"),
    # Patient-record Source QA trial: authorize() binds one active version, then
    # both providers are filtered by that exact (doc, run, projection) triple.
    ("app/services/patient_record_sourceqa_index.py", "search", "search_retrieval_chunks_fts"),
    ("app/services/patient_record_sourceqa_index.py", "search", "search_semantic_remote"),
    # Adapter-owned dynamic retrieval table hydration.
    ("app/retrieval/vector_qdrant.py", "search_document_source_semantic_remote", "get_retrieval_chunks_table"),
    ("app/retrieval/vector_qdrant.py", "search_distilled_semantic_remote", "get_retrieval_chunks_table"),
    ("app/services/document_retrieval_gateway.py", "search", "search_document_source_hybrid"),
    ("app/services/document_retrieval_gateway.py", "search", "search_kb_hybrid"),
    ("app/services/document_retrieval_gateway.py", "search", "search_kb_linearrag_with_meta"),
    # Seed/projection writers and repair/diagnostic owners.
    ("app/services/document_distillation_skill_projection_service.py", "<module>", "get_retrieval_chunks_table"),
    ("app/services/document_distillation_skill_projection_service.py", "project_current_version_to_skill_kb", "get_retrieval_chunks_table"),
    ("app/services/document_distillation_lifecycle_service.py", "_set_projected_version_searchable", "get_retrieval_chunks_table"),
    ("app/services/document_distillation_lifecycle_service.py", "_source_parse_context", "get_retrieval_chunks_table"),
    ("app/services/document_distillation_publish_service.py", "_targeted_source_ref_valid", "get_retrieval_chunks_table"),
    ("app/services/kb_service.py", "rebuild_remote_index", "get_retrieval_chunks_table"),
    # Frozen exact source browse/open owners. They pin run/file or run/chunk;
    # ordinary ranked retrieval is not permitted here.
    ("app/services/document_source_retrieval_service.py", "<module>", "get_retrieval_chunks_table"),
    ("app/services/document_source_retrieval_service.py", "read_current_source_chunks", "get_retrieval_chunks_table"),
    ("app/services/document_source_retrieval_service.py", "retry_document_source_index", "get_retrieval_chunks_table"),
    ("app/services/document_grounded_chat_service.py", "_document_source_record", "get_retrieval_chunks_table"),
    ("app/services/document_grounded_chat_service.py", "_canonical_source_chunk", "get_retrieval_chunks_table"),
    # Library source-QA readiness only counts searchable rows for readable
    # document ids.  It does not rank or expose chunk text.
    ("app/services/library_document_chat_service.py", "<module>", "get_retrieval_chunks_table"),
    ("app/services/library_document_chat_service.py", "_active_chunk_counts", "get_retrieval_chunks_table"),
}

# These are build/schema/repair paths or gateway-scoped exact identity readers.
# The only user-query SQL remains inside the authorized gateway; removing an
# owner requires removing its tuple so the test also detects stale exceptions.
_ALLOWED_DIRECT_SQL = {
    # Bound-section navigation reads identity/order metadata only. Text is
    # delivered exclusively through the authorized canonical gateway.
    ("app/services/tool_runtime/read_skill_kb_section_tool.py", "ordered_children", "kb_chunks"),
    ("app/services/tool_runtime/read_skill_kb_section_tool.py", "execute", "retrieval_chunks"),
    # Named-section review freezes only the authorized current projection inventory;
    # unread text is not delivered and this is not a query/ranking entry point.
    ("app/services/document_section_attribution_service.py", "freeze_requirements", "kb_chunks"),
    # Deterministic identity metadata preparation; exact active pair only, no ranking.
    ("app/services/document_identity_extractor.py", "load_identity_windows", "kb_chunks"),
    # EX-027: metadata-only warning for the already ACL-filtered file-list page;
    # no ranking, no arbitrary document ids, no source excerpts returned.
    ("app/services/file_subject_conflict_service.py", "attach_subject_conflicts", "kb_chunks"),
    # Launch readiness returns only existence for one authorized active triple.
    ("app/services/reference_readiness_service.py", "unavailable", "kb_chunks"),
    # Rollback readiness returns only projection existence for one ACL-checked
    # document's listed old versions; no chunk text or ranked retrieval.
    ("app/services/text_supplement_service.py", "body_versions", "retrieval_chunks"),
    # Questionnaire confirmation takes FOR SHARE locks on chunk ids of one
    # ACL-checked file so a concurrent re-ingest cannot change the cited source
    # mid-confirmation; no text, ranking or query. Text comes from parsed content.
    ("app/services/authoring_form_service.py", "_question_sources", "kb_chunks"),
    # Label navigation aliases: the 通用名称 line of already-authorized scope
    # documents, used only to match a misspelled upload title; never evidence.
    ("app/services/agent_composable_delivery_service.py", "label_title_aliases", "retrieval_chunks"),
    ("app/services/document_retrieval_gateway.py", "discover_canonical_documents_literal", "kb_chunks"),
    ("app/services/document_source_reading_service.py", "read_bound_parent_siblings", "kb_chunks"),
    # Exact doc/parse-run/projection-bound row count before verifying a large projection.
    ("app/services/document_table_result_service.py", "read_table_group", "kb_chunks"),
    # Signed cell-edit activation readback compares the complete exact projection
    # against its pinned artifacts; no ranking or user-query path.
    ("app/services/document_table_cell_readback.py", "read_pair", "kb_chunks"),
    ("app/services/document_table_cell_readback.py", "read_pair", "retrieval_chunks"),
    ("app/core/database_pg.py", "<module>", "kb_chunks"),
    ("app/kb_worker.py", "_execute_sync", "kb_chunks"),
    ("app/retrieval/linearrag/passage_retrieval.py", "retrieve_passages", "kb_chunks"),
    ("app/retrieval/linearrag/trigraph_builder.py", "build_trigraph_for_document", "kb_chunks"),
    ("app/api/v1/chat.py", "_get_kb_parsed_text", "kb_chunks"),
    ("app/api/v1/kb.py", "get_kb_document_chunks", "kb_chunks"),
    ("app/services/general_run_knowledge_source_service.py", "_require_live_locator", "kb_chunks"),
    # Already adopted citation, with the exact source row matched against its
    # verified projection and rebuilt IR text before deriving pixels.
    ("app/services/citation_location_service.py", "prepare_citation", "kb_chunks"),
    ("app/services/document_retrieval_gateway.py", "_expand_parent_contexts", "kb_chunks"),
    ("app/services/document_retrieval_gateway.py", "_explicit_clause_anchor_hits", "kb_chunks"),
    ("app/services/document_retrieval_gateway.py", "_named_document_topic_hits", "kb_chunks"),
    ("app/services/document_retrieval_gateway.py", "browse_canonical_children", "kb_chunks"),
    ("app/services/document_retrieval_gateway.py", "fetch_evidence", "kb_chunks"),
    ("app/services/document_retrieval_gateway.py", "traverse_structure", "kb_chunks"),
    ("app/services/document_table_page_safety_service.py", "read_degraded_safe_text", "kb_chunks"),
    ("app/services/general_agent_runtime_service.py", "_export_parsed_text_for_pdfs", "retrieval_chunks"),
    ("app/services/general_task_service.py", "_exec_read_uploaded", "kb_chunks"),
    ("app/services/general_workflow_runtime.py", "_remint_child_grounding", "kb_chunks"),
    ("app/services/storage_cleanup_service.py", "_target_chunk_count", "kb_chunks"),
    ("app/services/storage_cleanup_service.py", "apply_legacy_storage_cleanup", "kb_chunks"),
    ("app/services/general_workflow_v2_executors.py", "_extract_one_document", "kb_chunks"),
    ("app/services/document_distillation_skill_projection_service.py", "_existing_projection_hash", "kb_chunks"),
    ("app/services/document_distillation_lifecycle_service.py", "_set_projected_version_searchable", "kb_chunks"),
    ("app/services/document_distillation_lifecycle_service.py", "_projection_summary", "kb_chunks"),
    ("app/services/document_parsed_content_service.py", "_generic_items", "kb_chunks"),
    ("app/services/kb_service.py", "_replace_kb_chunk_rows", "kb_chunks"),
    ("app/services/kb_service.py", "_fetch_no_chunk_repair_candidates", "kb_chunks"),
    ("app/services/kb_service.py", "rebuild_remote_index", "kb_chunks"),
    ("app/services/kb_service.py", "check_kb_readiness", "retrieval_chunks"),
    ("app/services/canonical_ingest_service.py", "_stage_local_chunks", "kb_chunks"),
    ("app/services/canonical_ingest_service.py", "_stage_local_chunks_v3", "kb_chunks"),
    ("app/services/canonical_ingest_service.py", "_verify_three_way_v3", "kb_chunks"),
    ("app/services/canonical_ingest_service.py", "_verify_three_way", "kb_chunks"),
    ("app/services/canonical_ingest_service.py", "activate_projection_pair", "kb_chunks"),
    ("app/services/canonical_ingest_service.py", "rollback_active_parse_run", "kb_chunks"),
    ("app/services/canonical_ingest_service.py", "rollback_active_projection_pair", "kb_chunks"),
    ("app/services/canonical_ingest_service.py", "_run_v3_projection_flow", "kb_chunks"),
}

_AUTHORIZED_RANKED_QUERY_OWNERS = {
    ("app/services/document_retrieval_gateway.py", "search", "search_document_source_hybrid"),
    ("app/services/document_retrieval_gateway.py", "search", "search_kb_hybrid"),
    ("app/services/document_retrieval_gateway.py", "search", "search_kb_linearrag_with_meta"),
}
_CASE_ONLY_QUERY_OWNERS = set()

# User-reachable direct readers are frozen identity browses, not alternate
# ranking channels.  Every tuple names the identity words that must remain in
# that exact enclosing function.  This makes adding an allowlist exception an
# explicit semantic choice instead of a comment beside a broad path rule.
_EXACT_BROWSE_REQUIREMENTS = {
    ("app/services/text_supplement_service.py", "body_versions", "retrieval_chunks"): frozenset({
        "row[\"doc_id\"]", "select distinct projection_id", "source_scope='kb' and doc_id=%s",
        "projection_id=any(%s)", "rollback_projection_ids", "retained_projection_ids",
    }),
    ("app/services/document_section_attribution_service.py", "freeze_requirements", "kb_chunks"): frozenset({
        "requested_sections", "doc['source_document_id']", "doc['parse_run_id']", "doc['retrieval_projection_id']",
        "doc_id=%s and parse_run_id=%s and projection_id=%s", "retrieval_tier='canonical'",
        "load_document_ir_view", "load_structure_annotation", "source_ref_json",
    }),
    # The chapter locator only browses the already-authorized canonical triples;
    # text still goes through fetch_evidence and the ordinary source reader.
    ("app/services/document_retrieval_gateway.py", "_named_document_topic_hits", "kb_chunks"): frozenset({
        "scope.canonical_scopes", "scope.authoritative_doc_title", "s.active_parse_run_id",
        "s.active_projection_id", "(doc_id,parse_run_id,projection_id)",
        "section_path_json", "topic_order <= 2", "limit 4", "exclude_figure_text_sql",
    }),
    ("app/services/tool_runtime/read_skill_kb_section_tool.py", "ordered_children", "kb_chunks"): frozenset({"exact.doc_id", "exact.active_parse_run_id", "exact.active_projection_id", "document_blocks", "document_tables", "order_index"}),
    ("app/services/tool_runtime/read_skill_kb_section_tool.py", "execute", "retrieval_chunks"): frozenset({"_resolve_bound_doc_ids", "resolve_retrieval_scope", "source_file_id=r.file_id", "r.chunk_id=%s", "open_canonical_children"}),
    ("app/services/document_identity_extractor.py", "load_identity_windows", "kb_chunks"): frozenset({
        "(doc_id,parse_run_id,projection_id)", "unnest", "active_parse_run_id",
        "active_retrieval_projection_id", "order by doc_id,chunk_order",
    }),
    ("app/services/file_subject_conflict_service.py", "attach_subject_conflicts", "kb_chunks"): frozenset({
        "i.get('doc_id')", "i.get('file_id')", "d.source_file_id=any(%s)",
        "k.doc_id=d.doc_id", "k.parse_run_id=d.active_parse_run_id", "k.projection_id=d.active_retrieval_projection_id",
        "k.page_no<=2", "limit 3", "subject_conflict",
    }),
    ("app/services/reference_readiness_service.py", "unavailable", "kb_chunks"): frozenset({
        "select 1", "doc_id=%s and parse_run_id=%s and projection_id=%s", "limit 1",
        "active_parse_run_id", "active_retrieval_projection_id",
    }),
    (
        "app/services/document_source_retrieval_service.py",
        "read_current_source_chunks",
        "get_retrieval_chunks_table",
    ): frozenset({"run_id", "parse_id", "file_id", "identity_sql"}),
    (
        "app/services/document_grounded_chat_service.py",
        "_document_source_record",
        "get_retrieval_chunks_table",
    ): frozenset({"source_run_id", "paragraph_id", "source_scope='document_source'"}),
    (
        "app/services/document_grounded_chat_service.py",
        "_canonical_source_chunk",
        "get_retrieval_chunks_table",
    ): frozenset({"doc_id", "run_id", "projection_id", "chunk_id"}),
    ("app/services/document_retrieval_gateway.py", "discover_canonical_documents_literal", "kb_chunks"): frozenset({"resolved_scope._seal", "exact_scopes", "active_parse_run_id", "active_projection_id"}),
    ("app/services/document_source_reading_service.py", "read_bound_parent_siblings", "kb_chunks"): frozenset({"_resolve_bound_canonical_scope", "exact.doc_id", "exact.active_parse_run_id", "exact.active_projection_id", "check_execution", "semantic_parent_id"}),
    (
        "app/services/document_retrieval_gateway.py",
        "browse_canonical_children",
        "kb_chunks",
    ): frozenset(
        {
            "resolved_scope._seal",
            "exact_scope",
            "active_parse_run_id",
            "active_projection_id",
            "chunk_order",
            "fetch_evidence",
        }
    ),
    (
        "app/services/document_table_page_safety_service.py",
        "read_degraded_safe_text",
        "kb_chunks",
    ): frozenset(
        {
            "resolve_canonical_source_safety",
            "safety[\"doc_id\"]",
            "safety[\"parse_run_id\"]",
            "safety[\"projection_id\"]",
            "chunk_order",
        }
    ),
    ("app/api/v1/chat.py", "_get_kb_parsed_text", "kb_chunks"): frozenset(
        {"file_id", "source_file_id", "active_version_predicate"}
    ),
    ("app/api/v1/kb.py", "get_kb_document_chunks", "kb_chunks"): frozenset(
        {"doc_id", "_active_chunk_version"}
    ),
    (
        "app/services/general_run_knowledge_source_service.py",
        "_require_live_locator",
        "kb_chunks",
    ): frozenset({"document_id", "parse_run_id", "projection_id", "kb_chunk_id"}),
    ("app/services/citation_location_service.py", "prepare_citation", "kb_chunks"): frozenset({
        "kb_chunk_id=%s and doc_id=%s and parse_run_id=%s and projection_id=%s",
        "(chunk_id, doc, parse, projection)", "resolve_readable_doc_ids", "check_object_read_access",
        "load_retrieval_projection", "rebuild_v3_evidence_text",
    }),
    (
        "app/services/general_agent_runtime_service.py",
        "_export_parsed_text_for_pdfs",
        "retrieval_chunks",
    ): frozenset(
        {"file_id", "active_parse_run_id", "active_retrieval_projection_id", "source_scope = 'kb'"}
    ),
    (
        "app/services/general_task_service.py",
        "_exec_read_uploaded",
        "kb_chunks",
    ): frozenset({"_allowed_file_ids", "source_file_id", "active_version_predicate"}),
    (
        "app/services/general_workflow_runtime.py",
        "_remint_child_grounding",
        "kb_chunks",
    ): frozenset(
        {"parent_skill_id", "source_parse_run_id", "source_projection_id", "active_version_predicate"}
    ),
    (
        "app/services/general_workflow_v2_executors.py",
        "_extract_one_document",
        "kb_chunks",
    ): frozenset({"runtime_file_ids", "file_id", "active_version_predicate"}),
    (
        "app/services/document_parsed_content_service.py",
        "_generic_items",
        "kb_chunks",
    ): frozenset({"doc_id", "_active_chunk_version"}),
}
_USER_ENTRY_CLASSIFICATIONS = {
    **{owner: "authorized_ranked_query" for owner in _AUTHORIZED_RANKED_QUERY_OWNERS},
    **{owner: "case_only_query" for owner in _CASE_ONLY_QUERY_OWNERS},
    **{owner: "exact_identity_browse" for owner in _EXACT_BROWSE_REQUIREMENTS},
}


def _module_name(relative_path: str) -> str:
    value = relative_path[:-3] if relative_path.endswith(".py") else relative_path
    return value.replace("/", ".")


def _dotted_name(node: ast.AST) -> str:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
    return ".".join(reversed(parts))


def _static_string(node: ast.AST) -> str | None:
    """Fold the literal portions of the SQL shapes used in this repository."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _static_string(node.left)
        right = _static_string(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                parts.append("{dynamic}")
                continue
            literal = _static_string(value)
            if literal is None:
                return None
            parts.append(literal)
        return "".join(parts)
    return None


class _BoundaryVisitor(ast.NodeVisitor):
    def __init__(self, relative_path: str) -> None:
        self.relative_path = relative_path
        self.current_module = _module_name(relative_path)
        self.functions: list[str] = []
        self.low_level: set[tuple[str, str, str]] = set()
        self.direct_sql: set[tuple[str, str, str]] = set()
        self.callable_aliases: dict[tuple[str, str], tuple[str, str]] = {}
        self.module_aliases: dict[tuple[str, str], str] = {}
        self.table_aliases: dict[tuple[str, str], str] = {}

    @property
    def enclosing(self) -> str:
        return self.functions[-1] if self.functions else "<module>"

    @property
    def scope(self) -> str:
        return self.enclosing

    def _binding(self, mapping: dict[tuple[str, str], Any], name: str) -> Any:
        return mapping.get((self.scope, name), mapping.get(("<module>", name)))

    def _record_sql(self, value: str) -> None:
        if not _SQL_STATEMENT_RE.search(value):
            return
        for match in _SQL_TABLE_RE.finditer(value):
            self.direct_sql.add(
                (self.relative_path, self.enclosing, match.group(1).lower())
            )

    def _table_for_expr(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return self._binding(self.table_aliases, node.id)
        if isinstance(node, ast.Attribute):
            dotted = _dotted_name(node)
            base, _, attribute = dotted.rpartition(".")
            module = (
                _DATABASE_PG_MODULE
                if base == _DATABASE_PG_MODULE
                else self._binding(self.module_aliases, base)
            )
            if module == _DATABASE_PG_MODULE and attribute in _RETRIEVAL_TABLES:
                return attribute
        return None

    def _resolve_callable(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            binding = self._binding(self.callable_aliases, node.id)
            if binding is not None:
                return binding[1]
            if node.id in _LOW_LEVEL_CALLABLES_BY_MODULE.get(
                self.current_module, frozenset()
            ):
                return node.id
            return None
        if not isinstance(node, ast.Attribute):
            return None
        dotted = _dotted_name(node)
        base, _, attribute = dotted.rpartition(".")
        module = self._binding(self.module_aliases, base)
        if module is None:
            for candidate in _LOW_LEVEL_CALLABLES_BY_MODULE:
                if base == candidate:
                    module = candidate
                    break
        if attribute in _LOW_LEVEL_CALLABLES_BY_MODULE.get(module or "", frozenset()):
            return attribute
        return None

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.functions.append(node.name)
        self.generic_visit(node)
        self.functions.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = str(node.module or "")
        for item in node.names:
            local_name = item.asname or item.name
            if item.name in _LOW_LEVEL_CALLABLES_BY_MODULE.get(module, frozenset()):
                self.callable_aliases[(self.scope, local_name)] = (module, item.name)
                self.low_level.add((self.relative_path, self.enclosing, item.name))
            if module == _DATABASE_PG_MODULE and item.name in _RETRIEVAL_TABLES:
                self.table_aliases[(self.scope, local_name)] = item.name
                self.direct_sql.add((self.relative_path, self.enclosing, item.name))
            if module == "app.core" and item.name == "database_pg":
                self.module_aliases[(self.scope, local_name)] = _DATABASE_PG_MODULE
            if module == "app.retrieval" and (
                nested_module := f"{module}.{item.name}"
            ) in _LOW_LEVEL_CALLABLES_BY_MODULE:
                self.module_aliases[(self.scope, local_name)] = nested_module
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for item in node.names:
            local_name = item.asname or item.name
            if item.name in _LOW_LEVEL_CALLABLES_BY_MODULE:
                self.module_aliases[(self.scope, local_name)] = item.name
            if item.name == _DATABASE_PG_MODULE:
                self.module_aliases[(self.scope, local_name)] = item.name
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        if (
            isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "Table"
            and node.value.args
        ):
            table = _static_string(node.value.args[0])
            if table in _RETRIEVAL_TABLES:
                self.direct_sql.add((self.relative_path, self.enclosing, table))
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.table_aliases[(self.scope, target.id)] = table
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        symbol = self._resolve_callable(node.func)
        if symbol is not None:
            self.low_level.add((self.relative_path, self.enclosing, symbol))

        call_name = (
            node.func.id
            if isinstance(node.func, ast.Name)
            else node.func.attr
            if isinstance(node.func, ast.Attribute)
            else ""
        )
        if call_name in {"select", "insert", "update", "delete"}:
            for argument in node.args:
                if table := self._table_for_expr(argument):
                    self.direct_sql.add((self.relative_path, self.enclosing, table))
        if isinstance(node.func, ast.Attribute) and call_name in {
            "select",
            "insert",
            "update",
            "delete",
        }:
            if table := self._table_for_expr(node.func.value):
                self.direct_sql.add((self.relative_path, self.enclosing, table))
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            self._record_sql(node.value)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if value := _static_string(node):
            self._record_sql(value)
        self.generic_visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        if value := _static_string(node):
            self._record_sql(value)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if table := self._table_for_expr(node):
            self.direct_sql.add((self.relative_path, self.enclosing, table))
        self.generic_visit(node)


def _scan_boundaries() -> tuple[set[tuple[str, str, str]], set[tuple[str, str, str]]]:
    low_level: set[tuple[str, str, str]] = set()
    direct_sql: set[tuple[str, str, str]] = set()
    for path in APP_ROOT.rglob("*.py"):
        relative = path.relative_to(APP_ROOT.parent).as_posix()
        visitor = _BoundaryVisitor(relative)
        visitor.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        low_level.update(visitor.low_level)
        direct_sql.update(visitor.direct_sql)
    return low_level, direct_sql


def _enclosing_source(relative_path: str, function_name: str) -> str:
    path = APP_ROOT.parent / relative_path
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    matches = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == function_name
    ]
    if len(matches) != 1:
        raise AssertionError(
            f"expected one {relative_path}:{function_name}, found {len(matches)}"
        )
    return str(ast.get_source_segment(source, matches[0]) or "").casefold()


class DocumentRetrievalBoundaryTests(unittest.TestCase):
    def test_public_wrapper_discovery_follows_one_module_call_graph(self) -> None:
        tree = ast.parse(
            """
def search_raw(query):
    return []

def neutral_bridge(query):
    return search_raw(query)

def unrelated():
    return 1
"""
        )
        self.assertEqual(
            _discover_public_retrieval_functions(tree),
            frozenset({"search_raw", "neutral_bridge"}),
        )

    def test_import_and_module_alias_calls_resolve_to_original_surface(self) -> None:
        visitor = _BoundaryVisitor("app/services/_synthetic_boundary_probe.py")
        visitor.visit(
            ast.parse(
                """
from app.retrieval.pg_qdrant_stack import search_kb_hybrid as hidden_search
import app.retrieval.pg_qdrant_stack as low_stack

def endpoint():
    hidden_search(query='x', doc_ids=[])
    low_stack.search_kb_hybrid(query='x', doc_ids=[])
"""
            )
        )
        self.assertEqual(
            visitor.low_level,
            {
                (
                    "app/services/_synthetic_boundary_probe.py",
                    "<module>",
                    "search_kb_hybrid",
                ),
                (
                    "app/services/_synthetic_boundary_probe.py",
                    "endpoint",
                    "search_kb_hybrid",
                ),
            },
        )

    def test_sqlalchemy_alias_and_composed_literal_are_observed(self) -> None:
        visitor = _BoundaryVisitor("app/services/_synthetic_boundary_probe.py")
        visitor.visit(
            ast.parse(
                """
from app.core.database_pg import kb_chunks as chunks
from app.core import database_pg as db
from sqlalchemy import MetaData, Table, select

shadow_retrieval = Table('retrieval_chunks', MetaData())

def sqlalchemy_reader():
    return select(chunks)

def module_reader():
    return db.kb_chunks.select()

def literal_reader(conn):
    return conn.execute('SELECT * ' + 'FROM retrieval_chunks')
"""
            )
        )
        self.assertEqual(
            visitor.direct_sql,
            {
                ("app/services/_synthetic_boundary_probe.py", "<module>", "kb_chunks"),
                (
                    "app/services/_synthetic_boundary_probe.py",
                    "<module>",
                    "retrieval_chunks",
                ),
                (
                    "app/services/_synthetic_boundary_probe.py",
                    "sqlalchemy_reader",
                    "kb_chunks",
                ),
                (
                    "app/services/_synthetic_boundary_probe.py",
                    "module_reader",
                    "kb_chunks",
                ),
                (
                    "app/services/_synthetic_boundary_probe.py",
                    "literal_reader",
                    "retrieval_chunks",
                ),
            },
        )

    def test_low_level_retrieval_has_only_exact_internal_owners(self) -> None:
        observed, _sql = _scan_boundaries()
        self.assertEqual(observed, _ALLOWED_LOW_LEVEL)

    def test_direct_retrieval_tables_have_only_exact_nonquery_owners(self) -> None:
        _low_level, observed = _scan_boundaries()
        self.assertEqual(observed, _ALLOWED_DIRECT_SQL)

    def test_user_entries_are_classified_and_exact_browses_stay_identity_bound(self) -> None:
        allowed = _ALLOWED_LOW_LEVEL | _ALLOWED_DIRECT_SQL
        expected_classified = (
            _AUTHORIZED_RANKED_QUERY_OWNERS
            | _CASE_ONLY_QUERY_OWNERS
            | set(_EXACT_BROWSE_REQUIREMENTS)
        )
        self.assertEqual(set(_USER_ENTRY_CLASSIFICATIONS), expected_classified)
        self.assertTrue(expected_classified <= allowed)
        self.assertEqual(
            {
                owner
                for owner, classification in _USER_ENTRY_CLASSIFICATIONS.items()
                if classification == "authorized_ranked_query"
            },
            _AUTHORIZED_RANKED_QUERY_OWNERS,
        )

        observed_low_level, _observed_sql = _scan_boundaries()
        for owner, required_tokens in _EXACT_BROWSE_REQUIREMENTS.items():
            relative_path, function_name, _symbol = owner
            source = _enclosing_source(relative_path, function_name)
            missing = sorted(token for token in required_tokens if token not in source)
            self.assertEqual(
                missing,
                [],
                f"{relative_path}:{function_name} lost exact identity tokens",
            )
            ranked_calls = {
                symbol
                for path, enclosing, symbol in observed_low_level
                if path == relative_path
                and enclosing == function_name
                and symbol != "get_retrieval_chunks_table"
            }
            self.assertEqual(
                ranked_calls,
                set(),
                f"{relative_path}:{function_name} became a ranked retrieval path",
            )


if __name__ == "__main__":
    unittest.main()
