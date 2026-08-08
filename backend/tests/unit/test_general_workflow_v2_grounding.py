"""M3: what a ``general_workflow_v2`` run is allowed to show as a source.

The frozen contract keeps three things apart:

* retrieval *candidates* — everything search really served;
* *adopted* sources — what a step explicitly said it used;
* *control* lineage — what a condition actually decided on, which follows only
  the branch that was really taken.

A plain LLM answer with no citation is fine.  A fabricated or malformed
citation is not: it fails rather than being quietly dropped.
"""

from __future__ import annotations

import json
import re
import unittest
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from tests.support.workflow_v2_graphs import (
    definition,
    edge,
    llm_node,
    node,
    output,
    ref,
    run,
    start,
    template,
    workflow_v2_harness,
)

_TASK = "app.services.general_task_service"

# ``src<n>-<registry token>`` — the host-minted opaque ref shape.
_SOURCE_REF_RE = r"src\d+-[a-z0-9]+"


def _payload(*hits: dict) -> str:
    return json.dumps({"results": list(hits)}, ensure_ascii=False)


def _hit(*, doc_id="doc-1", title="指南", chunk="c-1", text="推荐 A 方案", ref_id="sr-1") -> dict:
    return {
        "doc_id": doc_id,
        "doc_title": title,
        "source_chunk_id": chunk,
        "content": text,
        "page_no": 7,
        "source_ref": ref_id,
    }


@contextmanager
def _minting_kb(hits_by_doc: dict[str, list[dict]], *, minted: list[str] | None = None):
    """A search tool that mints real receipts, like the production one does."""

    def build_tools(conn, skill_id, **kwargs):
        registry = kwargs["receipt_registry"]
        doc_ids = kwargs["runtime_options"]["kb_scope"]["doc_ids"]

        def search(args, _run_id=None):
            results = []
            for doc_id in doc_ids:
                for hit in hits_by_doc.get(doc_id, []):
                    receipt = registry.mint(
                        document_id=hit["doc_id"],
                        document_name=hit["doc_title"],
                        usage="citation",
                        runtime_owner="workflow",
                        locator_kind="chunk",
                        chunk_id=hit["source_chunk_id"],
                        page_no=hit.get("page_no"),
                        excerpt=hit.get("content"),
                    )
                    results.append({**hit, "source_ref": receipt.source_ref})
                    if minted is not None:
                        minted.append(receipt.source_ref)
            return _payload(*results)

        return [], {"search_skill_kb": search}, []

    with patch(f"{_TASK}._build_skill_runtime_tools", side_effect=build_tools) as builder:
        yield builder


def _kb_node(node_id: str, doc_id: str) -> dict:
    return node(node_id, "knowledge_retrieval", {
        "query_ref": ref("start", "question"),
        "scope_refs": [{"kind": "document", "id": doc_id}],
    })


class TestAdoptedVersusCandidateSources(unittest.TestCase):
    """Scenario A: retrieval → LLM → output."""

    def _graph(self) -> dict:
        return definition(
            [
                start(),
                _kb_node("kb", "doc-1"),
                llm_node("llm", prompt="根据 {{ctx}} 回答", inputs={"ctx": ref("kb", "text")}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("llm", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "kb"), edge("e2", "kb", "llm"), edge("e3", "llm", "out")],
            frozen={"knowledge_scopes": {"kb": {"resolved_doc_ids": ["doc-1"]}}},
        )

    def _hits(self) -> dict[str, list[dict]]:
        return {"doc-1": [
            _hit(chunk="c-1", text="推荐 A 方案"),
            _hit(chunk="c-2", text="备选 B 方案"),
            _hit(chunk="c-3", text="不相关内容"),
        ]}

    def test_only_the_adopted_hits_are_displayed(self) -> None:
        captured: dict = {}

        def answer(system, user, **kwargs):
            # The host catalog lists every candidate; the model adopts two.
            refs = sorted(set(re.findall(_SOURCE_REF_RE, user)))
            captured["candidates"] = refs
            return json.dumps({"text": "结论", "used_source_refs": refs[:2]}, ensure_ascii=False)

        with workflow_v2_harness() as harness, _minting_kb(self._hits()), \
             patch(f"{_TASK}._call_llm_raw", side_effect=answer):
            result = run(harness, self._graph())
            checkpoint = harness["record"].last_checkpoint

        self.assertEqual(len(captured["candidates"]), 3)
        shown = [item["source_ref"] for item in result["knowledge_grounding"]["sources"]]
        self.assertEqual(sorted(shown), sorted(captured["candidates"][:2]))
        # The unadopted candidate stays visible in the step detail only.
        kb_entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "kb")
        self.assertEqual(len(kb_entry["candidate_hits"]), 3)
        llm_entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "llm")
        self.assertEqual(llm_entry["used_source_ref_count"], 2)

    def test_a_plain_answer_without_any_citation_is_not_blocked(self) -> None:
        with workflow_v2_harness() as harness, _minting_kb(self._hits()), \
             patch(f"{_TASK}._call_llm_raw", return_value="这是普通的补充说明"):
            result = run(harness, self._graph())
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["output"], "这是普通的补充说明")
        # No pseudo-citation is invented for an answer that cited nothing.
        self.assertNotIn("knowledge_grounding", result)

    def test_an_explicitly_declared_empty_citation_list_shows_no_sources(self) -> None:
        with workflow_v2_harness() as harness, _minting_kb(self._hits()), \
             patch(
                 f"{_TASK}._call_llm_raw",
                 return_value=json.dumps({"text": "结论", "used_source_refs": []}),
             ):
            result = run(harness, self._graph())
        self.assertEqual(result["output"], "结论")
        self.assertNotIn("knowledge_grounding", result)

    def test_a_fabricated_source_ref_is_a_stable_failure(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, _minting_kb(self._hits()), \
             patch(
                 f"{_TASK}._call_llm_raw",
                 return_value=json.dumps({"text": "结论", "used_source_refs": ["kbref_99_deadbeef"]}),
             ):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._graph())
        self.assertEqual(error.exception.code, "workflow_llm_source_ref_invalid")

    def test_a_malformed_citation_declaration_is_a_stable_failure(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, _minting_kb(self._hits()), \
             patch(
                 f"{_TASK}._call_llm_raw",
                 return_value=json.dumps({"text": "结论", "used_source_refs": "sr-1"}),
             ):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._graph())
        self.assertEqual(error.exception.code, "workflow_llm_source_ref_invalid")

    def test_a_ref_from_another_retrieval_step_cannot_be_claimed(self) -> None:
        """Only refs this node was actually handed may be adopted."""

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        graph = definition(
            [
                start(),
                _kb_node("kb1", "doc-1"),
                _kb_node("kb2", "doc-2"),
                # The LLM only receives kb1's text, so kb2's refs are foreign.
                llm_node("llm", prompt="根据 {{ctx}} 回答", inputs={"ctx": ref("kb1", "text")}),
                node("merge", "merge", {
                    "mode": "wait_all",
                    "inputs": [
                        {"key": "a", "value_ref": ref("llm", "text")},
                        {"key": "b", "value_ref": ref("kb2", "text")},
                    ],
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("merge", "values"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "kb1"),
                edge("e2", "kb1", "kb2"),
                edge("e3", "kb2", "llm"),
                edge("e4", "llm", "merge"),
                edge("e5", "kb2", "merge"),
                edge("e6", "merge", "out"),
            ],
            frozen={"knowledge_scopes": {
                "kb1": {"resolved_doc_ids": ["doc-1"]},
                "kb2": {"resolved_doc_ids": ["doc-2"]},
            }},
        )
        hits = {
            "doc-1": [_hit(doc_id="doc-1", chunk="c-1")],
            "doc-2": [_hit(doc_id="doc-2", title="另一份", chunk="c-9")],
        }
        minted: list[str] = []

        def answer(system, user, **kwargs):
            mine = set(re.findall(_SOURCE_REF_RE, user))
            # A ref that resolves in this run's registry but was minted for a
            # retrieval step this node never received.
            foreign = next(item for item in minted if item not in mine)
            return json.dumps({"text": "结论", "used_source_refs": [foreign]})

        with workflow_v2_harness() as harness, _minting_kb(hits, minted=minted), \
             patch(f"{_TASK}._call_llm_raw", side_effect=answer):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, graph)
        self.assertEqual(error.exception.code, "workflow_llm_source_ref_invalid")


class TestControlLineage(unittest.TestCase):
    """A condition's evidence follows only the branch that was taken."""

    def _graph(self) -> dict:
        return definition(
            [
                start(),
                _kb_node("kb", "doc-1"),
                llm_node("llm", prompt="根据 {{ctx}} 判断", inputs={"ctx": ref("kb", "text")}),
                node("cond", "condition", {
                    "left_ref": ref("llm", "text"),
                    "cases": [{"case_id": "high", "label": "高", "operator": "contains", "right": "高"}],
                    "else_label": "其他",
                }),
                # Both branches produce a fixed business action with no data
                # reference back to the knowledge that justified the branch.
                template("high_action", "启动高风险流程（{{v}}）", {"v": ref("start", "question")}),
                template("low_action", "维持常规流程（{{v}}）", {"v": ref("start", "question")}),
                node("merge", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "high", "value_ref": ref("high_action", "text")},
                        {"key": "low", "value_ref": ref("low_action", "text")},
                    ],
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("merge", "value"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "kb"),
                edge("e2", "kb", "llm"),
                edge("e3", "llm", "cond"),
                edge("e4", "cond", "high_action", "case:high"),
                edge("e5", "cond", "low_action", "else"),
                edge("e6", "high_action", "merge"),
                edge("e7", "low_action", "merge"),
                edge("e8", "merge", "out"),
            ],
            frozen={"knowledge_scopes": {"kb": {"resolved_doc_ids": ["doc-1"]}}},
        )

    def _adopting_llm(self, verdict: str):
        def answer(system, user, **kwargs):
            refs = sorted(set(re.findall(_SOURCE_REF_RE, user)))
            return json.dumps({"text": verdict, "used_source_refs": refs[:1]})

        return patch(f"{_TASK}._call_llm_raw", side_effect=answer)

    def test_knowledge_behind_the_decision_is_still_shown_on_a_constant_branch(self) -> None:
        hits = {"doc-1": [_hit(chunk="c-1", text="高风险人群应立即处理")]}
        with workflow_v2_harness() as harness, _minting_kb(hits), self._adopting_llm("高风险"):
            result = run(harness, self._graph())
        self.assertEqual(result["output"], "启动高风险流程（指南怎么说）")
        # The author never mapped the knowledge into the branch, yet the source
        # the decision really rested on is still displayed.
        self.assertEqual(len(result["knowledge_grounding"]["sources"]), 1)
        self.assertEqual(result["knowledge_grounding"]["sources"][0]["document_name"], "指南")

    def test_a_condition_with_no_legal_ref_never_invents_one(self) -> None:
        hits = {"doc-1": [_hit(chunk="c-1")]}
        with workflow_v2_harness() as harness, _minting_kb(hits), \
             patch(f"{_TASK}._call_llm_raw", return_value="高风险"):
            result = run(harness, self._graph())
        self.assertEqual(result["output"], "启动高风险流程（指南怎么说）")
        self.assertNotIn("knowledge_grounding", result)

    def test_the_branch_that_was_not_taken_leaks_nothing(self) -> None:
        hits = {"doc-1": [_hit(chunk="c-1", text="低风险人群定期随访")]}
        with workflow_v2_harness() as harness, _minting_kb(hits), self._adopting_llm("低风险"):
            result = run(harness, self._graph())
            statuses = harness["record"].node_statuses()
        self.assertEqual(result["output"], "维持常规流程（指南怎么说）")
        self.assertEqual(statuses["high_action"], "skipped")
        # Exactly one source, and it belongs to the path that really ran.
        self.assertEqual(len(result["knowledge_grounding"]["sources"]), 1)


class TestWaitAllFieldLevelSources(unittest.TestCase):
    """Picking one merged field must not drag in the other branch's sources."""

    def _graph(self, output_value: dict, *, extra_fields: list | None = None) -> dict:
        fields = [{
            "key": "answer", "label": "回答", "value_ref": output_value,
            "primary": True, "nullable": False,
        }]
        fields.extend(extra_fields or [])
        return definition(
            [
                start(),
                _kb_node("kb_a", "doc-a"),
                _kb_node("kb_b", "doc-b"),
                node("merge", "merge", {
                    "mode": "wait_all",
                    "inputs": [
                        {"key": "a", "value_ref": ref("kb_a", "text")},
                        {"key": "b", "value_ref": ref("kb_b", "text")},
                    ],
                }),
                output("out", fields=fields),
            ],
            [
                edge("e1", "start", "kb_a"),
                edge("e2", "start", "kb_b"),
                edge("e3", "kb_a", "merge"),
                edge("e4", "kb_b", "merge"),
                edge("e5", "merge", "out"),
            ],
            frozen={"knowledge_scopes": {
                "kb_a": {"resolved_doc_ids": ["doc-a"]},
                "kb_b": {"resolved_doc_ids": ["doc-b"]},
            }},
        )

    def _hits(self) -> dict[str, list[dict]]:
        return {
            "doc-a": [_hit(doc_id="doc-a", title="A 指南", chunk="a-1", text="A 内容")],
            "doc-b": [_hit(doc_id="doc-b", title="B 指南", chunk="b-1", text="B 内容")],
        }

    def test_selecting_one_field_keeps_only_that_branch_source(self) -> None:
        graph = self._graph(ref("merge", "values", ["a"]))
        with workflow_v2_harness() as harness, _minting_kb(self._hits()):
            result = run(harness, graph)
        names = [item["document_name"] for item in result["knowledge_grounding"]["sources"]]
        self.assertEqual(names, ["A 指南"])

    def test_selecting_the_whole_object_keeps_both_branch_sources(self) -> None:
        graph = self._graph(ref("merge", "values"))
        with workflow_v2_harness() as harness, _minting_kb(self._hits()):
            result = run(harness, graph)
        names = sorted(item["document_name"] for item in result["knowledge_grounding"]["sources"])
        self.assertEqual(names, ["A 指南", "B 指南"])

    def test_a_template_over_both_fields_keeps_both_sources(self) -> None:
        graph = definition(
            [
                start(),
                _kb_node("kb_a", "doc-a"),
                _kb_node("kb_b", "doc-b"),
                node("merge", "merge", {
                    "mode": "wait_all",
                    "inputs": [
                        {"key": "a", "value_ref": ref("kb_a", "text")},
                        {"key": "b", "value_ref": ref("kb_b", "text")},
                    ],
                }),
                template("tpl", "{{a}} / {{b}}", {
                    "a": ref("merge", "values", ["a"]),
                    "b": ref("merge", "values", ["b"]),
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("tpl", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "kb_a"),
                edge("e2", "start", "kb_b"),
                edge("e3", "kb_a", "merge"),
                edge("e4", "kb_b", "merge"),
                edge("e5", "merge", "tpl"),
                edge("e6", "tpl", "out"),
            ],
            frozen={"knowledge_scopes": {
                "kb_a": {"resolved_doc_ids": ["doc-a"]},
                "kb_b": {"resolved_doc_ids": ["doc-b"]},
            }},
        )
        with workflow_v2_harness() as harness, _minting_kb(self._hits()):
            result = run(harness, graph)
        names = sorted(item["document_name"] for item in result["knowledge_grounding"]["sources"])
        self.assertEqual(names, ["A 指南", "B 指南"])


class TestListPropagation(unittest.TestCase):
    def test_filtering_a_hit_list_drops_its_sources(self) -> None:
        graph = definition(
            [
                start(),
                _kb_node("kb", "doc-1"),
                node("list", "list_operator", {
                    "list_ref": ref("kb", "hits"),
                    "filter": {"path": ["doc_title"], "operator": "equals", "value": "保留"},
                }),
                template("tpl", "首条：{{v}}", {"v": ref("list", "first", ["excerpt"])}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("tpl", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "kb"),
                edge("e2", "kb", "list"),
                edge("e3", "list", "tpl"),
                edge("e4", "tpl", "out"),
            ],
            frozen={"knowledge_scopes": {"kb": {"resolved_doc_ids": ["doc-1"]}}},
        )
        hits = {"doc-1": [
            _hit(chunk="c-1", title="保留", text="保留内容"),
            _hit(chunk="c-2", title="丢弃", text="丢弃内容"),
        ]}
        with workflow_v2_harness() as harness, _minting_kb(hits):
            result = run(harness, graph)
        names = [item["document_name"] for item in result["knowledge_grounding"]["sources"]]
        # Only the retained item's source survives the filter.
        self.assertEqual(names, ["保留"])


class TestChildSkillSourceRemint(unittest.TestCase):
    """A child run's sources are re-minted by the parent, never trusted raw."""

    def _graph(self) -> dict:
        return definition(
            [
                start(),
                node("skill", "skill", {"skill_id": "sk-child", "input_mapping": {}}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("skill", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "skill"), edge("e2", "skill", "out")],
            frozen={"skills": {"skill": {"skill_id": "sk-child", "skill_version_id": "sv-child"}}},
        )

    @contextmanager
    def _child(self, *, remint):
        with patch(
            "app.services.general_workflow_service._accessible_frozen_child",
            return_value={"skill_id": "sk-child", "skill_version_id": "sv-child", "input_schema_json": "{}"},
        ), patch("app.services.skill_run_service.validate_inputs", return_value=[]), \
             patch("app.services.skill_run_service._build_input_text", return_value="in"), \
             patch(
                 f"{_TASK}.run_skill_sync",
                 return_value={"run_id": "child-1", "status": "success", "output": "子结果", "artifacts": []},
             ) as child_run, \
             patch("app.services.general_workflow_runtime._remint_child_grounding", **remint):
            yield child_run

    def test_only_reminted_refs_are_displayed(self) -> None:
        def remint(conn, *, registry, **kwargs):
            receipt = registry.mint(
                document_id="doc-child",
                document_name="子技能资料",
                usage="deterministic",
                runtime_owner="workflow",
                locator_kind="reference_file",
            )
            return {receipt.source_ref}

        with workflow_v2_harness() as harness, self._child(remint={"side_effect": remint}):
            result = run(harness, self._graph())
        self.assertEqual(result["output"], "子结果")
        self.assertEqual(
            [item["document_name"] for item in result["knowledge_grounding"]["sources"]],
            ["子技能资料"],
        )

    def test_a_child_whose_grounding_cannot_be_verified_fails_the_step(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, \
             self._child(remint={"side_effect": ValueError("workflow_child_grounding_mismatch")}):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._graph())
        self.assertEqual(error.exception.code, "workflow_skill_source_invalid")

    def test_the_parent_passes_its_write_test_mode_to_the_child(self) -> None:
        with workflow_v2_harness() as harness, self._child(remint={"return_value": set()}) as child_run:
            run(
                harness,
                self._graph(),
                run_purpose="studio_eval",
                runtime_options={"external_write_test_mode": "sample"},
            )
        options = child_run.call_args.kwargs["options_override"]
        self.assertEqual(options["external_write_test_mode"], "sample")
        self.assertEqual(options["workflow_parent_run_id"], "run-1")

    def test_a_production_run_hands_the_child_the_real_mode(self) -> None:
        with workflow_v2_harness() as harness, self._child(remint={"return_value": set()}) as child_run:
            run(
                harness,
                self._graph(),
                run_purpose="production_review",
                runtime_options={"external_write_test_mode": "sample"},
            )
        self.assertEqual(
            child_run.call_args.kwargs["options_override"]["external_write_test_mode"], "real",
        )

    def test_a_write_capable_child_is_scheduled_as_a_write(self) -> None:
        from app.services.general_workflow_v2_runtime import _effective_side_effect

        node_def = node("skill", "skill", {"skill_id": "sk-child", "input_mapping": {}})
        read_only = {"skills": {"skill": {"external_write_capable": False}}}
        writing = {"skills": {"skill": {"external_write_capable": True}}}
        self.assertEqual(_effective_side_effect(node_def, read_only), "read")
        self.assertEqual(_effective_side_effect(node_def, writing), "write")

    def test_a_write_capable_child_is_refused_rather_than_scheduled(self) -> None:
        """M3 cannot bound an uninterruptible child that may write.

        The scheduler still *classifies* such a step as a write (see
        ``test_a_write_capable_child_is_scheduled_as_a_write``), but the executor
        refuses it, so no child Run is created and no external write can happen
        outside the bounded shared executor.
        """

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        graph = definition(
            [
                start(),
                node("s1", "skill", {"skill_id": "sk-child", "input_mapping": {}}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("s1", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "s1"), edge("e2", "s1", "out")],
            frozen={"skills": {
                "s1": {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "external_write_capable": True,
                },
            }},
        )
        with workflow_v2_harness() as harness, self._child(remint={"return_value": set()}) as child_run:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, graph)
        self.assertEqual(error.exception.code, "workflow_skill_unavailable")
        child_run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
