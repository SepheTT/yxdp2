"""M3: the one RAG wiring a ``general_workflow_v2`` run is allowed to use.

The frozen contract fixes the whole chain: author intent (``scope_refs``) →
canonical documents → the existing Skill-level ``binding_role=reference`` rows →
the exact frozen doc ids on the Version → the existing
``_build_skill_runtime_tools → search_skill_kb`` call with an explicit
``kb_scope.doc_ids``.

There is no Workflow knowledge table, no Workflow retriever, and no path that
lets a run reach a document outside ``exact frozen doc ids ∩ live enabled
reference bindings ∩ caller ACL``.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from tests.support.workflow_v2_graphs import (
    definition,
    edge,
    node,
    output,
    ref,
    run,
    start,
    workflow_v2_harness,
)

_TASK = "app.services.general_task_service"
_SERVICE = "app.services.general_workflow_v2_service"


def _doc_row(doc_id="doc-1", *, title="指南", indexed=True, version="v1", parse_run="parse-1") -> dict:
    return {
        "doc_id": doc_id,
        "doc_title": title,
        "version_label": version,
        "active_parse_run_id": parse_run,
        "index_status": "success" if indexed else "pending",
        "is_searchable": indexed,
    }


def _kb_graph(scope_refs: list[dict], *, frozen_docs: list[str] | None = None) -> dict:
    docs = ["doc-1"] if frozen_docs is None else list(frozen_docs)
    return definition(
        [
            start(),
            node("kb", "knowledge_retrieval", {
                "query_ref": ref("start", "question"),
                "scope_refs": scope_refs,
            }),
            output("out", fields=[{
                "key": "answer", "label": "回答", "value_ref": ref("kb", "text"),
                "primary": True, "nullable": False,
            }]),
        ],
        [edge("e1", "start", "kb"), edge("e2", "kb", "out")],
        frozen={"knowledge_scopes": {"kb": {
            "resolved_doc_ids": docs,
            "scope_refs": list(scope_refs),
            "documents": [
                {"doc_id": doc_id, "doc_title": "指南", "version_label": "v1", "active_parse_run_id": "parse-1"}
                for doc_id in docs
            ],
        }}},
    )


class TestRuntimeScopeWiring(unittest.TestCase):
    """The run must go through the existing tool builder with exact doc ids."""

    def test_search_skill_kb_receives_the_exact_frozen_doc_ids(self) -> None:
        captured: dict = {}

        def build_tools(conn, skill_id, **kwargs):
            captured["skill_id"] = skill_id
            captured["kwargs"] = kwargs
            return [], {"search_skill_kb": lambda args, _run_id=None: json.dumps({"results": []})}, []

        graph = _kb_graph([{"kind": "document", "id": "doc-1"}], frozen_docs=["doc-1", "doc-2"])
        with workflow_v2_harness() as harness, \
             patch(f"{_TASK}._build_skill_runtime_tools", side_effect=build_tools):
            run(harness, graph)

        self.assertEqual(captured["skill_id"], "sk-1")
        self.assertEqual(
            captured["kwargs"]["runtime_options"], {"kb_scope": {"doc_ids": ["doc-1", "doc-2"]}}
        )
        self.assertEqual(captured["kwargs"]["receipt_runtime_owner"], "workflow")
        self.assertEqual(captured["kwargs"]["user_id"], "u1")

    def test_the_document_chat_service_is_never_called(self) -> None:
        import app.services.general_workflow_v2_executors as execs

        source = __import__("inspect").getsource(execs)
        self.assertNotIn("document_grounded_chat_service", source)
        self.assertNotIn("DocumentGroundedAnswer", source)

    def test_a_scope_the_skill_can_no_longer_read_yields_no_tool_and_fails(self) -> None:
        """No ``search_skill_kb`` means the intersection came back empty."""

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, \
             patch(f"{_TASK}._build_skill_runtime_tools", return_value=([], {}, [])):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, _kb_graph([{"kind": "document", "id": "doc-1"}]))
        self.assertEqual(error.exception.code, "workflow_knowledge_unreadable")

    def test_an_empty_frozen_scope_fails_closed(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        graph = _kb_graph([{"kind": "document", "id": "doc-1"}], frozen_docs=[])
        with workflow_v2_harness() as harness, \
             patch(f"{_TASK}._build_skill_runtime_tools", return_value=([], {}, [])):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, graph)
        self.assertEqual(error.exception.code, "workflow_knowledge_scope_empty")

    def test_a_run_upload_never_enters_the_knowledge_scope(self) -> None:
        """Temporary run files reach ``document_extract`` only."""

        captured: dict = {}

        def build_tools(conn, skill_id, **kwargs):
            captured["kwargs"] = kwargs
            return [], {"search_skill_kb": lambda args, _run_id=None: json.dumps({"results": []})}, []

        graph = _kb_graph([{"kind": "document", "id": "doc-1"}])
        with workflow_v2_harness() as harness, \
             patch(f"{_TASK}._build_skill_runtime_tools", side_effect=build_tools):
            run(
                harness,
                graph,
                runtime_file_ids=["upload-1"],
                runtime_files=[{"file_id": "upload-1", "original_name": "case.txt"}],
            )
        self.assertEqual(
            captured["kwargs"]["runtime_options"]["kb_scope"]["doc_ids"], ["doc-1"]
        )
        self.assertNotIn("upload-1", json.dumps(captured["kwargs"]["runtime_options"]))
        # The tool builder is not given the run's uploads at all.
        self.assertIsNone(captured["kwargs"].get("runtime_files"))


class TestScopeFreezing(unittest.TestCase):
    """document / collection expansion and its anchors."""

    def _resolver(self, conn=None, **kwargs):
        from app.services.general_workflow_v2_service import DbDependencyResolver

        return DbDependencyResolver(conn or MagicMock(), user_id="u1", is_admin=False, **kwargs)

    def test_a_document_freezes_with_version_and_parse_run_anchors(self) -> None:
        resolver = self._resolver()
        with patch(f"{_SERVICE}.fetch_one", return_value=_doc_row()):
            frozen = resolver.resolve_knowledge_scope(
                node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}],
            )
        self.assertEqual(frozen["resolved_doc_ids"], ["doc-1"])
        self.assertEqual(frozen["documents"][0]["version_label"], "v1")
        self.assertEqual(frozen["documents"][0]["active_parse_run_id"], "parse-1")

    def test_a_collection_expands_to_its_canonical_documents(self) -> None:
        resolver = self._resolver()
        rows = [_doc_row("doc-1"), _doc_row("doc-2", title="第二份")]
        with patch(f"{_SERVICE}.fetch_all", return_value=rows):
            frozen = resolver.resolve_knowledge_scope(
                node_id="kb", scope_refs=[{"kind": "collection", "id": "folder-1"}],
            )
        self.assertEqual(frozen["resolved_doc_ids"], ["doc-1", "doc-2"])

    def test_a_collection_with_an_unindexed_member_is_blocked(self) -> None:
        """A partially ready collection must not silently freeze a subset."""

        from app.services.general_workflow_v2_service import DependencyUnavailable

        resolver = self._resolver()
        rows = [_doc_row("doc-1"), _doc_row("doc-2", indexed=False)]
        with patch(f"{_SERVICE}.fetch_all", return_value=rows):
            with self.assertRaises(DependencyUnavailable) as error:
                resolver.resolve_knowledge_scope(
                    node_id="kb", scope_refs=[{"kind": "collection", "id": "folder-1"}],
                )
        self.assertEqual(error.exception.code, "workflow_knowledge_not_indexed")
        self.assertIn("doc-2", error.exception.message)

    def test_an_empty_collection_is_scope_empty(self) -> None:
        from app.services.general_workflow_v2_service import DependencyUnavailable

        resolver = self._resolver()
        with patch(f"{_SERVICE}.fetch_all", return_value=[]):
            with self.assertRaises(DependencyUnavailable) as error:
                resolver.resolve_knowledge_scope(
                    node_id="kb", scope_refs=[{"kind": "collection", "id": "folder-1"}],
                )
        self.assertEqual(error.exception.code, "workflow_knowledge_scope_empty")

    def test_a_document_added_to_the_collection_later_does_not_move_a_frozen_scope(self) -> None:
        """Freezing is what pins the scope; a later member changes nothing."""

        resolver = self._resolver()
        with patch(f"{_SERVICE}.fetch_all", return_value=[_doc_row("doc-1")]):
            first = resolver.resolve_knowledge_scope(
                node_id="kb", scope_refs=[{"kind": "collection", "id": "folder-1"}],
            )
        # The frozen Version keeps ``first``; a re-freeze would see two.
        with patch(f"{_SERVICE}.fetch_all", return_value=[_doc_row("doc-1"), _doc_row("doc-2")]):
            second = resolver.resolve_knowledge_scope(
                node_id="kb", scope_refs=[{"kind": "collection", "id": "folder-1"}],
            )
        self.assertEqual(first["resolved_doc_ids"], ["doc-1"])
        self.assertEqual(second["resolved_doc_ids"], ["doc-1", "doc-2"])

    def test_an_unreadable_document_fails_closed(self) -> None:
        from app.services.general_workflow_v2_service import DependencyUnavailable

        resolver = self._resolver()
        with patch(f"{_SERVICE}.fetch_one", return_value=None):
            with self.assertRaises(DependencyUnavailable) as error:
                resolver.resolve_knowledge_scope(
                    node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}],
                )
        self.assertEqual(error.exception.code, "workflow_knowledge_unreadable")


class TestReferenceBindingFreeze(unittest.TestCase):
    """Freezing must only ever produce a scope the runtime can retrieve."""

    def _resolver(self):
        from app.services.general_workflow_v2_service import DbDependencyResolver

        return DbDependencyResolver(
            MagicMock(), user_id="u1", is_admin=False, skill_id="sk-1", ensure_bindings=True,
        )

    def test_a_missing_binding_is_created_as_an_enabled_reference(self) -> None:
        resolver = self._resolver()
        with patch(f"{_SERVICE}.fetch_one", return_value=_doc_row()), \
             patch(f"{_SERVICE}.fetch_all", return_value=[]), \
             patch("app.services.kb_service.bind_existing_doc") as binder:
            resolver.resolve_knowledge_scope(
                node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}],
            )
        binder.assert_called_once()
        self.assertEqual(binder.call_args.kwargs["binding_role"], "reference")

    def test_an_existing_enabled_reference_binding_is_reused(self) -> None:
        resolver = self._resolver()
        rows = [{"doc_id": "doc-1", "enabled": True, "binding_role": "reference"}]
        with patch(f"{_SERVICE}.fetch_one", return_value=_doc_row()), \
             patch(f"{_SERVICE}.fetch_all", return_value=rows), \
             patch("app.services.kb_service.bind_existing_doc") as binder:
            resolver.resolve_knowledge_scope(
                node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}],
            )
        binder.assert_not_called()

    def test_a_disabled_binding_blocks_the_freeze(self) -> None:
        """Otherwise Preview would freeze a scope the runtime excludes."""

        from app.services.general_workflow_v2_service import DependencyUnavailable

        resolver = self._resolver()
        rows = [{"doc_id": "doc-1", "enabled": False, "binding_role": "reference"}]
        with patch(f"{_SERVICE}.fetch_one", return_value=_doc_row()), \
             patch(f"{_SERVICE}.fetch_all", return_value=rows):
            with self.assertRaises(DependencyUnavailable) as error:
                resolver.resolve_knowledge_scope(
                    node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}],
                )
        self.assertEqual(error.exception.code, "workflow_knowledge_unreadable")
        self.assertIn("disabled", error.exception.message)

    def test_a_non_reference_binding_role_blocks_the_freeze(self) -> None:
        from app.services.general_workflow_v2_service import DependencyUnavailable

        resolver = self._resolver()
        rows = [{"doc_id": "doc-1", "enabled": True, "binding_role": "sample"}]
        with patch(f"{_SERVICE}.fetch_one", return_value=_doc_row()), \
             patch(f"{_SERVICE}.fetch_all", return_value=rows):
            with self.assertRaises(DependencyUnavailable) as error:
                resolver.resolve_knowledge_scope(
                    node_id="kb", scope_refs=[{"kind": "document", "id": "doc-1"}],
                )
        self.assertEqual(error.exception.code, "workflow_knowledge_unreadable")
        self.assertIn("sample", error.exception.message)


class TestPublishedBindingProtection(unittest.TestCase):
    """Delete, disable and role change all break a published Workflow equally."""

    def _published_version(self, doc_ids: list[str]) -> list[dict]:
        return [{
            "skill_version_id": "sv-1",
            "version_label": "v3",
            "compiled_dsl_json": json.dumps({
                "format": "general_workflow_v2",
                "schema_version": 1,
                "nodes": [],
                "edges": [],
                "frozen_dependencies": {
                    "knowledge_scopes": {"kb": {"resolved_doc_ids": doc_ids}},
                },
            }),
        }]

    def test_usage_resolver_finds_the_published_version(self) -> None:
        from app.services.general_workflow_v2_service import published_workflow_v2_doc_usage

        with patch(f"{_SERVICE}.fetch_all", return_value=self._published_version(["doc-1"])):
            usage = published_workflow_v2_doc_usage(MagicMock(), skill_id="sk-1", doc_id="doc-1")
        self.assertEqual(len(usage), 1)
        self.assertEqual(usage[0]["node_id"], "kb")

    def test_usage_resolver_ignores_an_unrelated_document(self) -> None:
        from app.services.general_workflow_v2_service import published_workflow_v2_doc_usage

        with patch(f"{_SERVICE}.fetch_all", return_value=self._published_version(["doc-1"])):
            usage = published_workflow_v2_doc_usage(MagicMock(), skill_id="sk-1", doc_id="doc-9")
        self.assertEqual(usage, [])

    def test_deleting_a_bound_document_is_blocked(self) -> None:
        from app.services.kb_service import delete_binding

        row = {"binding_id": "b1", "doc_id": "doc-1", "skill_id": "sk-1"}
        with patch("app.services.kb_service.fetch_one", return_value=row), \
             patch(
                 f"{_SERVICE}.published_workflow_v2_doc_usage",
                 return_value=[{"skill_version_id": "sv-1", "version_label": "v3", "node_id": "kb"}],
             ), \
             patch("app.services.kb_service.execute") as deleter:
            with self.assertRaises(ValueError) as error:
                delete_binding(MagicMock(), "sk-1", "b1")
        self.assertIn("binding_in_use_by_published_workflow", str(error.exception))
        self.assertIn("delete", str(error.exception))
        deleter.assert_not_called()

    def test_disabling_a_bound_document_is_blocked(self) -> None:
        """Disabling has exactly the same runtime effect as deleting."""

        from app.services.kb_service import update_binding

        row = {"binding_id": "b1", "doc_id": "doc-1", "skill_id": "sk-1", "enabled": True}
        with patch("app.services.kb_service.fetch_one", return_value=row), \
             patch(
                 f"{_SERVICE}.published_workflow_v2_doc_usage",
                 return_value=[{"skill_version_id": "sv-1", "version_label": "v3", "node_id": "kb"}],
             ), \
             patch("app.services.kb_service.execute") as updater:
            with self.assertRaises(ValueError) as error:
                update_binding(MagicMock(), "sk-1", "b1", enabled=False)
        self.assertIn("binding_in_use_by_published_workflow", str(error.exception))
        self.assertIn("disable", str(error.exception))
        updater.assert_not_called()

    def test_changing_only_the_priority_stays_allowed(self) -> None:
        from app.services.kb_service import update_binding

        row = {"binding_id": "b1", "doc_id": "doc-1", "skill_id": "sk-1", "enabled": True}
        with patch("app.services.kb_service.fetch_one", return_value=row), \
             patch(f"{_SERVICE}.published_workflow_v2_doc_usage", return_value=[]), \
             patch("app.services.kb_service.execute"), \
             patch("app.services.trigraph_orchestrator._check_graph_domain_drift"):
            result = update_binding(MagicMock(), "sk-1", "b1", priority=5)
        self.assertEqual(result["priority"], 5)

    def test_rebinding_an_existing_document_cannot_change_its_role(self) -> None:
        """``bind_existing_doc`` is the only binding creator and is unique-keyed."""

        from app.services.kb_service import bind_existing_doc

        existing = {"binding_id": "existing", "skill_id": "sk-1", "doc_id": "doc-1", "binding_role": "reference"}
        with patch("app.services.kb_service.fetch_one", return_value=existing), \
             patch("app.services.kb_service.execute") as writer:
            with self.assertRaises(ValueError) as error:
                bind_existing_doc(MagicMock(), "sk-1", "doc-1", binding_role="sample")
        self.assertIn("already_bound", str(error.exception))
        self.assertIn("ON CONFLICT (skill_id, doc_id) DO NOTHING", writer.call_args.args[1])
        self.assertEqual(existing["binding_role"], "reference")


class TestPublishedVersionRuntimeVerification(unittest.TestCase):
    """A published Version's frozen manifest is verified, not merely trusted."""

    def _definition(self, *, doc_id="doc-1", version="v1", parse_run="parse-1") -> dict:
        graph = _kb_graph([{"kind": "document", "id": doc_id}], frozen_docs=[doc_id])
        graph["frozen_dependencies"]["knowledge_scopes"]["kb"]["documents"] = [{
            "doc_id": doc_id,
            "doc_title": "指南",
            "version_label": version,
            "active_parse_run_id": parse_run,
        }]
        return graph

    def _prepare(self, definition_dict, *, live_doc):
        from app.services.general_workflow_v2_service import prepare_workflow_v2_run

        with patch(f"{_SERVICE}.workflow_v2_enabled", return_value=True), \
             patch(f"{_SERVICE}.fetch_one", return_value=live_doc):
            return prepare_workflow_v2_run(
                MagicMock(),
                parent_skill_id="sk-1",
                workflow_definition=definition_dict,
                user_id="u1",
                is_admin=False,
                skill_version_id="sv-1",
                version_is_published=True,
            )

    def test_a_matching_anchor_runs(self) -> None:
        _, manifest, _ = self._prepare(self._definition(), live_doc=_doc_row())
        self.assertEqual(manifest["knowledge_scopes"]["kb"]["resolved_doc_ids"], ["doc-1"])

    def test_a_reparsed_document_blocks_the_run(self) -> None:
        from app.services.general_workflow_v2_service import WorkflowV2Error

        with self.assertRaises(WorkflowV2Error) as error:
            self._prepare(self._definition(), live_doc=_doc_row(parse_run="parse-2"))
        self.assertEqual(error.exception.code, "workflow_knowledge_version_drift")

    def test_a_document_that_became_unreadable_blocks_the_run(self) -> None:
        from app.services.general_workflow_v2_service import WorkflowV2Error

        with self.assertRaises(WorkflowV2Error) as error:
            self._prepare(self._definition(), live_doc=None)
        self.assertEqual(error.exception.code, "workflow_knowledge_unreadable")

    def test_a_manifest_that_no_longer_matches_the_graph_blocks_the_run(self) -> None:
        from app.services.general_workflow_v2_service import WorkflowV2Error

        graph = self._definition()
        # The author changed the selection but the stale manifest stayed.
        graph["nodes"][1]["config"]["scope_refs"] = [{"kind": "document", "id": "doc-9"}]
        with self.assertRaises(WorkflowV2Error) as error:
            self._prepare(graph, live_doc=_doc_row())
        self.assertEqual(error.exception.code, "workflow_dependency_unresolved")
        self.assertIn("different knowledge scope", error.exception.message)

    def test_an_unpublished_draft_always_re_resolves_its_dependencies(self) -> None:
        """Editing a draft and leaving a stale manifest must not run the old one."""

        from app.services.general_workflow_v2_service import prepare_workflow_v2_run

        graph = self._definition()
        graph["nodes"][1]["config"]["scope_refs"] = [{"kind": "document", "id": "doc-new"}]
        with patch(f"{_SERVICE}.workflow_v2_enabled", return_value=True), \
             patch(f"{_SERVICE}.fetch_one", return_value=_doc_row("doc-new")), \
             patch(f"{_SERVICE}.fetch_all", return_value=[
                 {"doc_id": "doc-new", "enabled": True, "binding_role": "reference"},
             ]):
            _, manifest, _ = prepare_workflow_v2_run(
                MagicMock(),
                parent_skill_id="sk-1",
                workflow_definition=graph,
                user_id="u1",
                is_admin=False,
                skill_version_id="sv-1",
                version_is_published=False,
            )
        # The stale ``doc-1`` manifest was discarded and the current config won.
        self.assertEqual(manifest["knowledge_scopes"]["kb"]["resolved_doc_ids"], ["doc-new"])


if __name__ == "__main__":
    unittest.main()
