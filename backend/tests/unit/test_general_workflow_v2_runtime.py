"""M3: the ``general_workflow_v2`` Coordinator and the twelve executors.

Covers the frozen execution protocol: every node type really executes, the DAG
takes branches and merges them, single-level iteration keeps order and bounds,
retries follow the whitelist, external writes are single-shot with
non-colliding invocation keys, and cancel / budget / checkpoint / stale-run all
behave as the freeze requires.

It also asserts the *thread* discipline the contract depends on: only the
Coordinator's own thread may write events, checkpoints or the run snapshot.
"""

from __future__ import annotations

import json
import threading
import time
import unittest
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from tests.support.workflow_v2_graphs import (
    definition,
    document_reader,
    edge,
    item_ref,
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
_EXECUTORS = "app.services.general_workflow_v2_executors"
_EXTERNAL = "app.services.managed_external_operation_executor"
_V2 = "app.services.general_workflow_v2_service"


def _search_payload(*hits: dict) -> str:
    return json.dumps({"results": list(hits)}, ensure_ascii=False)


def _hit(doc_id="doc-1", title="指南", chunk="c-1", text="推荐 A 方案", ref_id="sr-1") -> dict:
    return {
        "doc_id": doc_id,
        "doc_title": title,
        "source_chunk_id": chunk,
        "content": text,
        "page_no": 3,
        "source_ref": ref_id,
    }


@contextmanager
def _kb(payload: str | None = None, *, available: bool = True):
    executors = {}
    if available:
        executors["search_skill_kb"] = MagicMock(return_value=payload or _search_payload(_hit()))
    with patch(f"{_TASK}._build_skill_runtime_tools", return_value=([], executors, [])) as builder:
        yield builder


@contextmanager
def _llm(*responses: str):
    values = list(responses) or ["高风险"]

    def answer(*args, **kwargs):
        return values.pop(0) if len(values) > 1 else values[0]

    with patch(f"{_TASK}._call_llm_raw", side_effect=answer) as call:
        yield call


@contextmanager
def _child_skill(result: dict | None = None):
    child = result or {"run_id": "child-1", "status": "success", "output": "子结果", "artifacts": []}
    with patch(
        "app.services.general_workflow_service._accessible_frozen_child",
        return_value={"skill_id": "sk-child", "skill_version_id": "sv-child", "input_schema_json": "{}"},
    ), patch("app.services.skill_run_service.validate_inputs", return_value=[]), \
         patch("app.services.skill_run_service._build_input_text", return_value="child input"), \
         patch(f"{_TASK}.run_skill_sync", return_value=child) as run_child, \
         patch(
             "app.services.general_workflow_runtime._remint_child_grounding",
             return_value=set(),
         ):
        yield run_child


@contextmanager
def _external(result=None, *, effect="read"):
    from app.services.managed_external_operation_executor import ExternalOperationResult

    value = result or ExternalOperationResult(
        status="success",
        connection_id="conn-1",
        operation_id="op-1",
        effect=effect,
        data={"ticket_no": "T-1"},
    )
    with patch(
        f"{_V2}.resolve_external_operation",
        return_value={
            "connection_id": "conn-1",
            "connection_display_name": "工单系统",
            "operation_id": "op-1",
            "operation_display_name": "创建工单",
            "effect": effect,
            "config_revision": 3,
            "contract_snapshot": {"effect": effect},
        },
    ), patch(f"{_EXTERNAL}.execute_external_operation", return_value=value) as sender:
        yield sender


def _external_manifest(node_id="ext", effect="read"):
    return {node_id: {
        "connection_id": "conn-1",
        "operation_id": "op-1",
        "effect": effect,
        "config_revision": 3,
        "contract_snapshot": {"effect": effect},
    }}


def _text_file(file_id: str, name: str, body: str) -> dict:
    return {"doc": None, "inline": body, "chunks": []}


class TestTwelveNodeHappyPath(unittest.TestCase):
    """One run that really executes every one of the twelve node types."""

    def _graph(self) -> dict:
        return definition(
            [
                start("start", [
                    {"key": "question", "label": "问题", "type": "text", "required": True},
                    {"key": "files", "label": "文件", "type": "list<file>", "required": True},
                ]),
                node("doc", "document_extract", {"file_ref": ref("start", "files"), "input_mode": "list"}),
                node("list", "list_operator", {
                    "list_ref": ref("doc", "items"),
                    "slice": {"offset": 0, "limit": 50},
                }),
                node("iter", "iteration", {
                    "items_ref": ref("list", "items"),
                    "max_concurrency": 2,
                    "body": {
                        "nodes": [template("body_tpl", "摘要：{{t}}", {"t": item_ref("item", ["text"])})],
                        "edges": [],
                        "output_ref": ref("body_tpl", "text"),
                    },
                }),
                node("kb", "knowledge_retrieval", {
                    "query_ref": ref("start", "question"),
                    "scope_refs": [{"kind": "document", "id": "doc-1"}],
                }),
                llm_node("llm", prompt="根据 {{ctx}} 判断", inputs={"ctx": ref("kb", "text")}),
                node("cond", "condition", {
                    "left_ref": ref("llm", "text"),
                    "cases": [{"case_id": "high", "label": "高风险", "operator": "contains", "right": "高"}],
                    "else_label": "其他",
                }),
                node("ext", "external_action", {
                    "connection_id": "conn-1",
                    "operation_id": "op-1",
                    "effect": "read",
                    "input_mapping": {},
                }),
                template("tpl", "低风险：{{v}}", {"v": ref("llm", "text")}),
                node("merge", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "high", "value_ref": ref("ext", "status")},
                        {"key": "low", "value_ref": ref("tpl", "text")},
                    ],
                }),
                node("skill", "skill", {"skill_id": "sk-child", "input_mapping": {}}),
                output("out", fields=[
                    {"key": "answer", "label": "回答", "value_ref": ref("skill", "text"), "primary": True, "nullable": False},
                    {"key": "batch", "label": "逐项", "value_ref": ref("iter", "items"), "primary": False, "nullable": False},
                ]),
            ],
            [
                edge("e1", "start", "doc"),
                edge("e2", "doc", "list"),
                edge("e3", "list", "iter"),
                edge("e4", "iter", "kb"),
                edge("e5", "kb", "llm"),
                edge("e6", "llm", "cond"),
                edge("e7", "cond", "ext", "case:high"),
                edge("e8", "cond", "tpl", "else"),
                edge("e9", "ext", "merge"),
                edge("e10", "tpl", "merge"),
                edge("e11", "merge", "skill"),
                edge("e12", "skill", "out"),
            ],
            frozen={
                "skills": {"skill": {"skill_id": "sk-child", "skill_version_id": "sv-child"}},
                "knowledge_scopes": {"kb": {"resolved_doc_ids": ["doc-1"]}},
                "model_routes": {"llm": {"task_name": "general_task"}},
                "external_operations": _external_manifest(),
            },
        )

    @contextmanager
    def _stubbed(self):
        files = {
            "f1": _text_file("f1", "a.txt", "第一份正文"),
            "f2": _text_file("f2", "b.txt", "第二份正文"),
        }
        with document_reader(files), _kb(), _llm("高风险"), _child_skill(), _external():
            yield

    def _run(self, harness):
        return run(
            harness,
            self._graph(),
            runtime_file_ids=["f1", "f2"],
            runtime_files=[
                {"file_id": "f1", "original_name": "a.txt"},
                {"file_id": "f2", "original_name": "b.txt"},
            ],
            workflow_inputs={"question": "指南怎么说", "files": ["f1", "f2"]},
        )

    def test_every_node_type_executes(self) -> None:
        with workflow_v2_harness() as harness, self._stubbed():
            result = self._run(harness)
            statuses = harness["record"].node_statuses()

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["output"], "子结果")
        self.assertEqual(result["output_object"]["batch"], ["摘要：第一份正文", "摘要：第二份正文"])
        for node_id in ("start", "doc", "list", "iter", "kb", "llm", "cond", "ext", "merge", "skill", "out"):
            self.assertEqual(statuses.get(node_id), "success", node_id)
        # The branch the condition did not take is "not executed", never failed.
        self.assertEqual(statuses.get("tpl"), "skipped")

    def test_retrieval_text_60001_keeps_hit_and_records_one_omitted_character(self):
        with workflow_v2_harness() as harness,self._stubbed(),_kb(_search_payload(_hit(text='字'*60000+'尾'))):
            self._run(harness)
            checkpoint=harness['record'].last_checkpoint
        step=next(s for s in checkpoint['nodes'] if s['node_id']=='kb')
        self.assertEqual(step['text_delivery']['original_chars'],60001)
        self.assertEqual(step['text_delivery']['delivered_chars'],60000)
        self.assertEqual(step['text_delivery']['hits_retained'],1)
        entry,=step['limit_hits']
        self.assertEqual(entry['unfinished'][0]['remaining'],1)
        self.assertEqual(entry['unfinished'][0]['scope_ref']['output'],'text')

    def test_checkpoint_carries_hashes_dependency_snapshot_and_step_detail(self) -> None:
        with workflow_v2_harness() as harness, self._stubbed():
            self._run(harness)
            checkpoint = harness["record"].last_checkpoint
            snapshot_writes = harness["record"].snapshot_writes

        self.assertTrue(checkpoint["execution_definition_hash"])
        self.assertTrue(checkpoint["dependency_manifest_hash"])
        self.assertEqual(
            checkpoint["dependency_snapshot"]["knowledge_scopes"]["kb"]["doc_ids"], ["doc-1"]
        )
        entries = {str(item["node_id"]): item for item in checkpoint["nodes"]}
        # Reopening the run must show real step detail, not only counts.
        self.assertTrue(entries["kb"]["candidate_hits"])
        self.assertIn("source_ref", entries["kb"]["candidate_hits"][0])
        self.assertIn("outputs_summary", entries["llm"])
        self.assertEqual(entries["cond"]["matched_case"], "high")
        self.assertEqual(entries["skill"]["child_run_id"], "child-1")
        self.assertIn("operation_record", entries["ext"])
        # The proof is written into the run snapshot, never onto the Version.
        self.assertEqual(len(snapshot_writes), 1)
        proof = snapshot_writes[0]["workflow_v2_proof"]
        self.assertEqual(proof["execution_definition_hash"], checkpoint["execution_definition_hash"])
        self.assertEqual(proof["external_connection_config_revisions"], {"conn-1": 3})
        self.assertEqual(proof["test_scope"], "full_workflow")

    def test_only_the_coordinator_thread_writes_events_and_checkpoints(self) -> None:
        with workflow_v2_harness() as harness, self._stubbed():
            self._run(harness)
            threads = harness["witness"].threads
        self.assertEqual(threads, {threading.get_ident()})


class TestSingleWriterUnderConcurrency(unittest.TestCase):
    """A fan-out really runs concurrently, and still writes from one thread."""

    def _fanout_graph(self, width: int = 3) -> dict:
        nodes = [start()]
        edges = []
        for index in range(width):
            nodes.append(template(f"t{index}", f"{index}:{{{{v}}}}", {"v": ref("start", "question")}))
            edges.append(edge(f"in{index}", "start", f"t{index}"))
        nodes.append(node("merge", "merge", {
            "mode": "wait_all",
            "inputs": [
                {"key": f"k{index}", "value_ref": ref(f"t{index}", "text")}
                for index in range(width)
            ],
        }))
        for index in range(width):
            edges.append(edge(f"out{index}", f"t{index}", "merge"))
        nodes.append(output("out", fields=[{
            "key": "answer", "label": "回答", "value_ref": ref("merge", "values"),
            "primary": True, "nullable": False,
        }]))
        edges.append(edge("fin", "merge", "out"))
        return definition(nodes, edges)

    def test_parallel_nodes_run_on_worker_threads_but_never_write(self) -> None:
        seen_threads: set[int] = set()
        barrier = threading.Barrier(3, timeout=5)
        original = None

        from app.services import general_workflow_v2_executors as execs

        original = execs.exec_template_transform

        def instrumented(ctx, node_def, resolver):
            seen_threads.add(threading.get_ident())
            try:
                barrier.wait()
            except threading.BrokenBarrierError:  # pragma: no cover - timing guard
                pass
            return original(ctx, node_def, resolver)

        with workflow_v2_harness() as harness, \
             patch.dict(execs.NODE_EXECUTORS, {"template_transform": instrumented}):
            run(harness, self._fanout_graph())
            witness = harness["witness"].threads
        # Three template nodes really ran at the same time...
        self.assertEqual(len(seen_threads), 3)
        self.assertNotIn(threading.get_ident(), seen_threads)
        # ...and every persisted write still came from the Coordinator thread.
        self.assertEqual(witness, {threading.get_ident()})

    def test_concurrent_retrieval_mints_distinct_source_refs(self) -> None:
        """Two parallel retrieval nodes must not collide in the run registry."""

        graph = definition(
            [
                start(),
                node("kb1", "knowledge_retrieval", {
                    "query_ref": ref("start", "question"),
                    "scope_refs": [{"kind": "document", "id": "doc-1"}],
                }),
                node("kb2", "knowledge_retrieval", {
                    "query_ref": ref("start", "question"),
                    "scope_refs": [{"kind": "document", "id": "doc-2"}],
                }),
                node("merge", "merge", {
                    "mode": "wait_all",
                    "inputs": [
                        {"key": "a", "value_ref": ref("kb1", "text")},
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
                edge("e2", "start", "kb2"),
                edge("e3", "kb1", "merge"),
                edge("e4", "kb2", "merge"),
                edge("e5", "merge", "out"),
            ],
            frozen={"knowledge_scopes": {
                "kb1": {"resolved_doc_ids": ["doc-1"]},
                "kb2": {"resolved_doc_ids": ["doc-2"]},
            }},
        )
        barrier = threading.Barrier(2, timeout=5)
        minted: list[str] = []

        def build_tools(conn, skill_id, **kwargs):
            registry = kwargs["receipt_registry"]
            doc_ids = kwargs["runtime_options"]["kb_scope"]["doc_ids"]
            doc_id = doc_ids[0]

            def search(args, _run_id=None):
                try:
                    barrier.wait()
                except threading.BrokenBarrierError:  # pragma: no cover
                    pass
                receipt = registry.mint(
                    document_id=doc_id,
                    document_name=f"文档 {doc_id}",
                    usage="citation",
                    runtime_owner="workflow",
                    locator_kind="chunk",
                    chunk_id=f"chunk-{doc_id}",
                    excerpt="内容",
                )
                minted.append(receipt.source_ref)
                return _search_payload({
                    "doc_id": doc_id,
                    "doc_title": f"文档 {doc_id}",
                    "content": "内容",
                    "source_ref": receipt.source_ref,
                })

            return [], {"search_skill_kb": search}, []

        with workflow_v2_harness() as harness, \
             patch(f"{_TASK}._build_skill_runtime_tools", side_effect=build_tools):
            run(harness, graph)
        self.assertEqual(len(minted), 2)
        self.assertEqual(len(set(minted)), 2, "concurrent mints produced a duplicate source_ref")


class TestBranchingAndMerge(unittest.TestCase):
    def _condition_graph(self, mode: str = "first_active", right: str = "高") -> dict:
        return definition(
            [
                start(),
                llm_node("llm", prompt="判断 {{q}}"),
                node("cond", "condition", {
                    "left_ref": ref("llm", "text"),
                    "cases": [
                        {"case_id": "high", "label": "高", "operator": "contains", "right": right},
                        {"case_id": "mid", "label": "中", "operator": "contains", "right": "中"},
                    ],
                    "else_label": "其他",
                }),
                template("a", "A:{{v}}", {"v": ref("llm", "text")}),
                template("b", "B:{{v}}", {"v": ref("llm", "text")}),
                template("c", "C:{{v}}", {"v": ref("llm", "text")}),
                node("merge", "merge", {
                    "mode": mode,
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                        {"key": "c", "value_ref": ref("c", "text")},
                    ],
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答",
                    "value_ref": ref("merge", "value" if mode == "first_active" else "values"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "llm"),
                edge("e2", "llm", "cond"),
                edge("e3", "cond", "a", "case:high"),
                edge("e4", "cond", "b", "case:mid"),
                edge("e5", "cond", "c", "else"),
                edge("e6", "a", "merge"),
                edge("e7", "b", "merge"),
                edge("e8", "c", "merge"),
                edge("e9", "merge", "out"),
            ],
        )

    def test_second_case_wins_and_other_branches_are_not_executed(self) -> None:
        with workflow_v2_harness() as harness, _kb(), _llm("中等风险"):
            result = run(harness, self._condition_graph())
            statuses = harness["record"].node_statuses()
        self.assertEqual(result["output"], "B:中等风险")
        self.assertEqual(statuses["b"], "success")
        self.assertEqual(statuses["a"], "skipped")
        self.assertEqual(statuses["c"], "skipped")

    def test_a_skipped_branch_emits_a_stable_event(self) -> None:
        with workflow_v2_harness() as harness, _kb(), _llm("中等风险"):
            run(harness, self._condition_graph())
            events = harness["record"].events
        skipped = [
            item for item in events
            if item["event_type"] == "workflow_node_finished"
            and item["payload"].get("status") == "skipped"
        ]
        self.assertEqual({item["payload"]["node_id"] for item in skipped}, {"a", "c"})

    def test_else_branch_when_no_case_matches(self) -> None:
        with workflow_v2_harness() as harness, _kb(), _llm("无明确结论"):
            result = run(harness, self._condition_graph())
            statuses = harness["record"].node_statuses()
        self.assertEqual(result["output"], "C:无明确结论")
        self.assertEqual(statuses["c"], "success")

    def test_wait_all_merge_fails_when_a_branch_was_not_executed(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, _kb(), _llm("高风险"):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._condition_graph(mode="wait_all"))
        self.assertEqual(error.exception.code, "workflow_merge_upstream_failed")

    def test_wait_all_merges_independent_fan_out(self) -> None:
        workflow = definition(
            [
                start(),
                template("a", "A:{{v}}", {"v": ref("start", "question")}),
                template("b", "B:{{v}}", {"v": ref("start", "question")}),
                node("merge", "merge", {
                    "mode": "wait_all",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                    ],
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("merge", "values"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "a"),
                edge("e2", "start", "b"),
                edge("e3", "a", "merge"),
                edge("e4", "b", "merge"),
                edge("e5", "merge", "out"),
            ],
        )
        with workflow_v2_harness() as harness:
            result = run(harness, workflow)
        self.assertEqual(
            result["output_object"]["answer"],
            {"a": "A:指南怎么说", "b": "B:指南怎么说"},
        )


class TestIteration(unittest.TestCase):
    def _iteration_graph(self, *, concurrency: int = 2, body: list | None = None, output_ref=None) -> dict:
        body_nodes = body or [template("body_tpl", "项：{{t}}", {"t": item_ref("item", ["excerpt"])})]
        return definition(
            [
                start("start", [{"key": "question", "label": "问题", "type": "text", "required": True}]),
                node("src", "knowledge_retrieval", {
                    "query_ref": ref("start", "question"),
                    "scope_refs": [{"kind": "document", "id": "doc-1"}],
                }),
                node("list", "list_operator", {
                    # knowledge_retrieval publishes ``hits``; ``items`` is a
                    # list_operator output, so the compiler rejects that ref.
                    "list_ref": ref("src", "hits"),
                    "slice": {"offset": 0, "limit": 50},
                }),
                node("iter", "iteration", {
                    "items_ref": ref("list", "items"),
                    "max_concurrency": concurrency,
                    "body": {
                        "nodes": body_nodes,
                        "edges": [],
                        "output_ref": output_ref or ref("body_tpl", "text"),
                    },
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("iter", "items"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "src"),
                edge("e2", "src", "list"),
                edge("e3", "list", "iter"),
                edge("e4", "iter", "out"),
            ],
            frozen={"knowledge_scopes": {"src": {"resolved_doc_ids": ["doc-1"]}}},
        )

    def test_results_keep_input_order_under_concurrency(self) -> None:
        hits = [_hit(chunk=f"c-{index}", text=f"第{index}段", ref_id=f"sr-{index}") for index in range(4)]
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            result = run(harness, self._iteration_graph(concurrency=4))
        answers = result["output_object"]["answer"]
        self.assertEqual(len(answers), 4)
        # Order follows the input list, not completion time.
        for index, value in enumerate(answers):
            self.assertEqual(value, f"项：第{index}段")

    def test_more_than_fifty_items_is_rejected(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        hits = [_hit(chunk=f"c-{index}", ref_id=f"sr-{index}") for index in range(51)]
        graph = self._iteration_graph()
        # Drop the slice cap so the oversized list actually reaches iteration.
        for item in graph["nodes"]:
            if item["id"] == "list":
                item["config"] = {
                    "list_ref": ref("src", "hits"),
                    "filter": {"path": ["doc_title"], "operator": "exists"},
                }
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, graph)
        self.assertEqual(error.exception.code, "workflow_iteration_limit_exceeded")
        step=next(s for s in error.exception.workflow_trace['nodes'] if s.get('limit_hits'))
        entry,=step['limit_hits']
        self.assertEqual((entry['effective_value'],entry['attempted']),(50,51))
        self.assertEqual(entry['unfinished'][0]['remaining'],51)

    def test_one_failing_item_preserves_other_items(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        hits = [
            _hit(chunk="c-0", text="有内容", ref_id="sr-0"),
            # No page_no: the body template has no value for the second item.
            {"doc_title": "x", "source_ref": "sr-1", "content": "有内容"},
        ]
        body = [template("body_tpl", "第 {{t}} 页", {"t": item_ref("item", ["page_no"])})]
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            result = run(harness, self._iteration_graph(concurrency=1, body=body))
            checkpoint = harness["record"].last_checkpoint
        self.assertEqual(result['status'], 'success')
        self.assertEqual(next(n for n in checkpoint['nodes'] if n['node_id'] == 'iter')['item_statuses'][1]['status'], 'failed')
        self.assertEqual(result['output_object']['answer'], ['第 3 页', None])
        self.assertIn('部分对象未完成，请按逐项状态查看失败范围', result['warnings'])
        # The completed item keeps its trace entry.
        body_entries = [
            item for item in checkpoint["nodes"]
            if item.get("node_id") == "body_tpl" and item.get("status") == "success"
        ]
        self.assertEqual(len(body_entries), 1)

    def test_body_node_trace_entries_carry_the_item_index(self) -> None:
        hits = [_hit(chunk=f"c-{index}", text=f"第{index}段", ref_id=f"sr-{index}") for index in range(3)]
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            run(harness, self._iteration_graph(concurrency=1))
            checkpoint = harness["record"].last_checkpoint
        indexes = sorted(
            item["iteration_index"] for item in checkpoint["nodes"]
            if item.get("node_id") == "body_tpl"
        )
        self.assertEqual(indexes, [0, 1, 2])


class TestRetryAndBudget(unittest.TestCase):
    def _llm_graph(self, *, policy: dict) -> dict:
        return definition(
            [
                start(),
                llm_node("llm", error_policy=policy),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("llm", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "llm"), edge("e2", "llm", "out")],
        )

    def test_quota_escapes_retry_policy_and_preserves_partial_workflow_trace(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        with workflow_v2_harness() as harness, patch(f"{_TASK}._call_llm_raw",side_effect=ProviderQuotaExhausted('Arrearage',400)) as model:
            with self.assertRaises(ProviderQuotaExhausted) as raised:
                run(harness,self._llm_graph(policy={"mode":"retry_then_stop","max_attempts":3}))
        self.assertEqual(model.call_count,1)
        self.assertIsInstance(raised.exception.workflow_trace,dict)

    def test_whitelisted_llm_error_is_retried_and_attempts_are_recorded(self) -> None:
        calls = {"count": 0}

        def flaky(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] < 3:
                raise RuntimeError("provider blip")
            return "最终答案"

        with workflow_v2_harness() as harness, patch(f"{_TASK}._call_llm_raw", side_effect=flaky):
            result = run(harness, self._llm_graph(policy={"mode": "retry_then_stop", "max_attempts": 3}))
            checkpoint = harness["record"].last_checkpoint
            events = harness["record"].events
        self.assertEqual(result["output"], "最终答案")
        self.assertEqual(calls["count"], 3)
        entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "llm")
        self.assertEqual(entry["attempts"], 3)
        retries = [item for item in events if item["event_type"] == "workflow_node_retry"]
        self.assertEqual(len(retries), 2)
        self.assertEqual(retries[0]["payload"]["display_title"], "正在重试生成内容")
        self.assertEqual(retries[0]["payload"]["display_summary"], "准备进行第 2 次尝试")
        self.assertNotIn("error_message", retries[0]["payload"])

    def test_a_failed_retry_records_the_real_attempt_count(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        def always_fail(*args, **kwargs):
            raise RuntimeError("provider down")

        with workflow_v2_harness() as harness, patch(f"{_TASK}._call_llm_raw", side_effect=always_fail):
            with self.assertRaises(WorkflowV2RunError):
                run(harness, self._llm_graph(policy={"mode": "retry_then_stop", "max_attempts": 3}))
            checkpoint = harness["record"].last_checkpoint
        entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "llm")
        self.assertEqual(entry["attempts"], 3)

    def test_stop_policy_never_retries(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        calls = {"count": 0}

        def always_fail(*args, **kwargs):
            calls["count"] += 1
            raise RuntimeError("provider down")

        with workflow_v2_harness() as harness, patch(f"{_TASK}._call_llm_raw", side_effect=always_fail):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._llm_graph(policy={"mode": "stop", "max_attempts": 1}))
        self.assertEqual(error.exception.code, "workflow_llm_failed")
        self.assertEqual(calls["count"], 1)

    def test_non_whitelisted_error_is_not_retried(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        calls = {"count": 0}

        def bad_schema(*args, **kwargs):
            calls["count"] += 1
            return "不是 JSON"

        graph = definition(
            [
                start(),
                llm_node(
                    "llm",
                    mode="object",
                    json_schema={"type": "object", "properties": {"risk": {"type": "string"}}, "required": ["risk"]},
                    error_policy={"mode": "retry_then_stop", "max_attempts": 3},
                ),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("llm", "object"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "llm"), edge("e2", "llm", "out")],
        )
        with workflow_v2_harness() as harness, patch(f"{_TASK}._call_llm_raw", side_effect=bad_schema):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, graph)
        self.assertEqual(error.exception.code, "workflow_llm_output_invalid")
        self.assertEqual(calls["count"], 1)

    def test_an_internal_error_becomes_a_stable_code_with_a_partial_trace(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        def broken(ctx, node_def, resolver):
            raise KeyError("doc_id")

        from app.services import general_workflow_v2_executors as execs

        with workflow_v2_harness() as harness, \
             patch.dict(execs.NODE_EXECUTORS, {"llm": broken}):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._llm_graph(policy={"mode": "stop", "max_attempts": 1}))
            checkpoint = harness["record"].last_checkpoint
        self.assertEqual(error.exception.code, "workflow_node_failed")
        entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "llm")
        self.assertEqual(entry["error_code"], "workflow_node_failed")
        # The start step that already succeeded stays in the partial trace.
        self.assertTrue(any(item["node_id"] == "start" for item in checkpoint["nodes"]))

    def test_exhausted_run_budget_stops_the_run(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, \
             patch("app.services.general_workflow_v2_runtime.MAX_RUN_SECONDS", -1):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._llm_graph(policy={"mode": "stop", "max_attempts": 1}))
        self.assertEqual(error.exception.code, "workflow_run_budget_exceeded")

    def test_a_node_that_exceeds_its_ceiling_does_not_block_the_coordinator(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        release = threading.Event()

        def slow(ctx, node_def, resolver):
            release.wait(timeout=5)
            return None  # pragma: no cover - the Coordinator abandons this first

        from app.services import general_workflow_v2_executors as execs

        try:
            with workflow_v2_harness() as harness, \
                 patch.dict(execs.NODE_EXECUTORS, {"llm": slow}), \
                 patch.dict(
                     "app.services.general_workflow_v2_runtime.NODE_TIMEOUT_SECONDS",
                     {"llm": 0},
                 ):
                started = time.monotonic()
                with self.assertRaises(WorkflowV2RunError) as error:
                    run(harness, self._llm_graph(policy={"mode": "stop", "max_attempts": 1}))
                elapsed = time.monotonic() - started
        finally:
            release.set()
        self.assertEqual(error.exception.code, "workflow_node_timeout")
        # The Coordinator must not have waited for the abandoned worker.
        self.assertLess(elapsed, 4.0)

    def test_cancel_request_returns_the_cancelled_terminal_contract(self) -> None:
        # Let the first scheduling rounds through so the partial trace is real.
        # The probe interval is lowered so the second round really re-queries.
        with workflow_v2_harness(cancel_after=2) as harness, _llm("答案"), \
             patch(
                 "app.services.general_workflow_v2_runtime.CANCEL_PROBE_INTERVAL_SECONDS", 0.0,
             ):
            result = run(harness, self._llm_graph(policy={"mode": "stop", "max_attempts": 1}))
        # The existing run entries map a returned ``cancelled`` status onto the
        # persisted cancelled terminal state; raising would have said "failed".
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["error"], "user_stop")
        self.assertTrue(result["workflow_trace"]["nodes"])


class TestExternalWrites(unittest.TestCase):
    def _write_graph(self) -> dict:
        return definition(
            [
                start(),
                node("w1", "external_action", {
                    "connection_id": "conn-1",
                    "operation_id": "op-1",
                    "effect": "write",
                    "input_mapping": {},
                }),
                node("w2", "external_action", {
                    "connection_id": "conn-1",
                    "operation_id": "op-1",
                    "effect": "write",
                    "input_mapping": {},
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("w2", "status"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "w1"),
                edge("e2", "w1", "w2"),
                edge("e3", "w2", "out"),
            ],
            frozen={"external_operations": {
                **_external_manifest("w1", "write"),
                **_external_manifest("w2", "write"),
            }},
        )

    def test_two_write_nodes_use_distinct_invocation_keys(self) -> None:
        with workflow_v2_harness() as harness, _external(effect="write") as sender:
            run(harness, self._write_graph())
        keys = [
            call.kwargs["invocation"].invocation_key("conn-1", "op-1")
            for call in sender.call_args_list
        ]
        self.assertEqual(keys, ["workflow:run-1:w1:top", "workflow:run-1:w2:top"])

    def test_write_nodes_in_two_iterations_do_not_collide(self) -> None:
        workflow = definition(
            [
                start(),
                node("src", "knowledge_retrieval", {
                    "query_ref": ref("start", "question"),
                    "scope_refs": [{"kind": "document", "id": "doc-1"}],
                }),
                node("i1", "iteration", {
                    "items_ref": ref("src", "hits"),
                    "max_concurrency": 1,
                    "body": {
                        "nodes": [node("w1", "external_action", {
                            "connection_id": "conn-1", "operation_id": "op-1",
                            "effect": "write", "input_mapping": {},
                        })],
                        "edges": [],
                        "output_ref": ref("w1", "status"),
                    },
                }),
                node("i2", "iteration", {
                    "items_ref": ref("src", "hits"),
                    "max_concurrency": 1,
                    "body": {
                        "nodes": [node("w2", "external_action", {
                            "connection_id": "conn-1", "operation_id": "op-1",
                            "effect": "write", "input_mapping": {},
                        })],
                        "edges": [],
                        "output_ref": ref("w2", "status"),
                    },
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("i2", "items"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "src"),
                edge("e2", "src", "i1"),
                edge("e3", "i1", "i2"),
                edge("e4", "i2", "out"),
            ],
            frozen={
                "knowledge_scopes": {"src": {"resolved_doc_ids": ["doc-1"]}},
                "external_operations": {
                    **_external_manifest("w1", "write"),
                    **_external_manifest("w2", "write"),
                },
            },
        )
        hits = [_hit(chunk="c-0", ref_id="sr-0"), _hit(chunk="c-1", ref_id="sr-1")]
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)), _external(effect="write") as sender:
            run(harness, workflow)
        keys = sorted(
            call.kwargs["invocation"].invocation_key("conn-1", "op-1")
            for call in sender.call_args_list
        )
        self.assertEqual(keys, [
            "workflow:run-1:w1:0", "workflow:run-1:w1:1",
            "workflow:run-1:w2:0", "workflow:run-1:w2:1",
        ])

    def test_duplicate_write_is_reported_and_not_resent(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError
        from app.services.managed_external_operation_executor import ExternalOperationResult

        blocked = ExternalOperationResult(
            status="failed",
            connection_id="conn-1",
            operation_id="op-1",
            effect="write",
            error_code="duplicate_write_blocked",
            message="this write was already sent in this run",
        )
        with workflow_v2_harness() as harness, _external(blocked, effect="write"):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._write_graph())
            checkpoint = harness["record"].last_checkpoint
        self.assertEqual(error.exception.code, "duplicate_write_blocked")
        record = next(
            item["operation_record"] for item in checkpoint["nodes"] if item.get("operation_record")
        )
        self.assertEqual(record["error_code"], "duplicate_write_blocked")
        # Field names only: no business values ever reach the checkpoint.
        self.assertEqual(set(record) & {"request_body", "response_body"}, set())

    def test_unknown_write_result_needs_manual_confirmation(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError
        from app.services.managed_external_operation_executor import ExternalOperationResult

        unknown = ExternalOperationResult(
            status="needs_manual_confirmation",
            connection_id="conn-1",
            operation_id="op-1",
            effect="write",
            error_code="write_result_unknown",
        )
        with workflow_v2_harness() as harness, _external(unknown, effect="write") as sender:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._write_graph())
        self.assertEqual(error.exception.code, "write_result_unknown")
        # The failure stops the run: the second write node is never scheduled.
        self.assertEqual(sender.call_count, 1)

    def test_production_run_never_requests_sample_mode(self) -> None:
        with workflow_v2_harness() as harness, _external(effect="write") as sender:
            run(
                harness,
                self._write_graph(),
                run_purpose="production_review",
                runtime_options={"external_write_test_mode": "sample"},
            )
        self.assertEqual({call.kwargs["test_mode"] for call in sender.call_args_list}, {"real"})

    def test_studio_eval_may_request_a_sample_write(self) -> None:
        with workflow_v2_harness() as harness, _external(effect="write") as sender:
            run(
                harness,
                self._write_graph(),
                run_purpose="studio_eval",
                runtime_options={"external_write_test_mode": "sample"},
            )
        self.assertEqual({call.kwargs["test_mode"] for call in sender.call_args_list}, {"sample"})

    def _parallel_write_graph(self) -> dict:
        """Two write nodes that become ready in the *same* scheduling wave."""

        return definition(
            [
                start(),
                node("w1", "external_action", {
                    "connection_id": "conn-1", "operation_id": "op-1",
                    "effect": "write", "input_mapping": {},
                }),
                node("w2", "external_action", {
                    "connection_id": "conn-1", "operation_id": "op-1",
                    "effect": "write", "input_mapping": {},
                }),
                node("merge", "merge", {
                    "mode": "wait_all",
                    "inputs": [
                        {"key": "a", "value_ref": ref("w1", "status")},
                        {"key": "b", "value_ref": ref("w2", "status")},
                    ],
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("merge", "values"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "w1"),
                edge("e2", "start", "w2"),
                edge("e3", "w1", "merge"),
                edge("e4", "w2", "merge"),
                edge("e5", "merge", "out"),
            ],
            frozen={"external_operations": {
                **_external_manifest("w1", "write"),
                **_external_manifest("w2", "write"),
            }},
        )

    def test_a_failed_write_stops_the_rest_of_the_same_ready_wave(self) -> None:
        """``stop`` means the second parallel write never reaches the network."""

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError
        from app.services.managed_external_operation_executor import ExternalOperationResult

        rejected = ExternalOperationResult(
            status="failed",
            connection_id="conn-1",
            operation_id="op-1",
            effect="write",
            error_code="remote_rejected",
            message="external system returned HTTP 500",
        )
        with workflow_v2_harness() as harness, _external(rejected, effect="write") as sender:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._parallel_write_graph())
            statuses = harness["record"].node_statuses()
        self.assertEqual(error.exception.code, "remote_rejected")
        self.assertEqual(sender.call_count, 1)
        # The second write was never scheduled, so it has no terminal entry.
        self.assertEqual(statuses.get("w1"), "failed")
        self.assertNotIn("w2", statuses)

    def test_an_unknown_write_also_stops_the_same_ready_wave(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError
        from app.services.managed_external_operation_executor import ExternalOperationResult

        unknown = ExternalOperationResult(
            status="needs_manual_confirmation",
            connection_id="conn-1",
            operation_id="op-1",
            effect="write",
            error_code="write_result_unknown",
        )
        with workflow_v2_harness() as harness, _external(unknown, effect="write") as sender:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._parallel_write_graph())
        self.assertEqual(error.exception.code, "write_result_unknown")
        self.assertEqual(sender.call_count, 1)

    def test_both_parallel_writes_run_when_the_first_succeeds(self) -> None:
        with workflow_v2_harness() as harness, _external(effect="write") as sender:
            result = run(harness, self._parallel_write_graph())
        self.assertEqual(result["status"], "success")
        keys = sorted(
            call.kwargs["invocation"].invocation_key("conn-1", "op-1")
            for call in sender.call_args_list
        )
        self.assertEqual(keys, ["workflow:run-1:w1:top", "workflow:run-1:w2:top"])

    def test_write_nodes_run_on_the_coordinator_thread(self) -> None:
        """A write is never handed to a discardable future."""

        threads: list[int] = []
        from app.services import general_workflow_v2_executors as execs

        original = execs.exec_external_action

        def instrumented(ctx, node_def, resolver, **kwargs):
            threads.append(threading.get_ident())
            return original(ctx, node_def, resolver, **kwargs)

        with workflow_v2_harness() as harness, \
             patch.dict(execs.NODE_EXECUTORS, {"external_action": instrumented}), \
             _external(effect="write"):
            run(harness, self._write_graph())
        self.assertEqual(set(threads), {threading.get_ident()})


class TestWriteCapableChildSkill(unittest.TestCase):
    """A capability that can write is a write step, one level down."""

    def _graph(self, *, write_capable: bool) -> dict:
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
            frozen={"skills": {"skill": {
                "skill_id": "sk-child",
                "skill_version_id": "sv-child",
                "external_write_capable": write_capable,
                "external_bindings": [{
                    "connection_id": "conn-1",
                    "operation_id": "op-1",
                    "effect": "write" if write_capable else "read",
                    "config_revision": 3,
                    "contract_hash": "h1",
                }],
            }}},
        )

    @contextmanager
    def _child(self, *, run=None, unconfirmed=None, unconfirmed_error=None):
        def default_run(conn, **kwargs):
            return {
                "run_id": kwargs.get("run_id_override") or "child-1",
                "status": "success",
                "output": "子结果",
                "artifacts": [],
            }

        writes_patch = (
            patch(f"{_EXTERNAL}.unconfirmed_external_writes", side_effect=unconfirmed_error)
            if unconfirmed_error is not None
            else patch(f"{_EXTERNAL}.unconfirmed_external_writes", return_value=list(unconfirmed or []))
        )
        with patch(
            "app.services.general_workflow_service._accessible_frozen_child",
            return_value={"skill_id": "sk-child", "skill_version_id": "sv-child", "input_schema_json": "{}"},
        ), patch("app.services.skill_run_service.validate_inputs", return_value=[]), \
             patch("app.services.skill_run_service._build_input_text", return_value="in"), \
             patch(f"{_TASK}.run_skill_sync", side_effect=run or default_run) as child_run, \
             patch(
                 "app.services.general_workflow_runtime._remint_child_grounding", return_value=set(),
             ), \
             writes_patch:
            yield child_run

    def test_a_write_capable_child_is_refused_before_it_starts(self) -> None:
        """M3 cannot bound an uninterruptible child that may write, so it refuses.

        ``run_skill_sync`` takes no deadline and no child runtime cooperates on
        one, so the registry's Skill ceiling could not be enforced on such a
        call.  The host says so instead of pretending.
        """

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, self._child() as child_run:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._graph(write_capable=True))
            checkpoint = harness["record"].last_checkpoint
        self.assertEqual(error.exception.code, "workflow_skill_unavailable")
        self.assertIn("写入外部系统", error.exception.message)
        # Nothing was launched: no child Run row, no possible external write.
        child_run.assert_not_called()
        entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "skill")
        self.assertEqual(entry["status"], "failed")

    def test_a_read_only_child_uses_a_host_generated_run_id(self) -> None:
        with workflow_v2_harness() as harness, self._child() as child_run:
            run(harness, self._graph(write_capable=False))
        override = child_run.call_args.kwargs["run_id_override"]
        self.assertTrue(override)
        # The parent knows the child's identity before the child starts, which
        # is what makes cancellation forwarding possible at all.
        self.assertEqual(child_run.call_args.kwargs["parent_run_id"], "run-1")

    def test_a_child_that_overruns_the_skill_ceiling_is_not_reported_as_success(self) -> None:
        """The Skill node ceiling is enforced by the Coordinator, not by hope."""

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        release = threading.Event()

        def slow_child(conn, **kwargs):
            release.wait(timeout=5)
            return {
                "run_id": kwargs["run_id_override"],
                "status": "success",
                "output": "子结果",
                "artifacts": [],
            }

        try:
            with workflow_v2_harness() as harness, \
                 patch.dict(
                     "app.services.general_workflow_v2_runtime.NODE_TIMEOUT_SECONDS",
                     {"skill": 0},
                 ), \
                 self._child(run=slow_child):
                started = time.monotonic()
                with self.assertRaises(WorkflowV2RunError) as error:
                    run(harness, self._graph(write_capable=False))
                elapsed = time.monotonic() - started
        finally:
            release.set()
        self.assertEqual(error.exception.code, "workflow_node_timeout")
        # The Coordinator abandoned the node rather than waiting it out.
        self.assertLess(elapsed, 4.0)

    def test_the_parent_cancellation_reaches_the_child_run_row(self) -> None:
        cancel_event = threading.Event()
        forwarded = threading.Event()
        updates: list[tuple] = []

        def record_execute(conn, sql, params=None):
            if "cancel_requested_at" in str(sql) and "UPDATE general_runs" in str(sql):
                updates.append(params)
                forwarded.set()
            return None

        def blocking_child(conn, **kwargs):
            # The child is already running when the user cancels the parent.
            cancel_event.set()
            forwarded.wait(timeout=5)
            return {
                "run_id": kwargs["run_id_override"],
                "status": "success",
                "output": "子结果",
                "artifacts": [],
            }

        with workflow_v2_harness(cancel_event=cancel_event) as harness, \
             patch("app.services.general_workflow_v2_executors.CHILD_CANCEL_POLL_SECONDS", 0.01), \
             patch("app.core.database.execute", side_effect=record_execute), \
             self._child(run=blocking_child) as child_run:
            result = run(harness, self._graph(write_capable=False))

        child_run_id = child_run.call_args.kwargs["run_id_override"]
        self.assertTrue(updates, "the parent never forwarded its cancellation to the child")
        self.assertIn(child_run_id, [params[1] for params in updates])
        self.assertEqual(result["status"], "cancelled")
        # No forwarder thread survives the run.
        self.assertEqual(
            [item for item in threading.enumerate() if item.name.startswith("workflow-v2-child-cancel")],
            [],
        )

    def test_an_unconfirmed_child_write_is_not_reported_as_a_plain_cancellation(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        cancel_event = threading.Event()

        def child_that_may_have_written(conn, **kwargs):
            cancel_event.set()
            return {
                "run_id": kwargs["run_id_override"],
                "status": "success",
                "output": "子结果",
                "artifacts": [],
            }

        with workflow_v2_harness(cancel_event=cancel_event) as harness, \
             self._child(run=child_that_may_have_written, unconfirmed=["skill:child-1:conn-1:op-1"]):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._graph(write_capable=False))
            checkpoint = harness["record"].last_checkpoint

        self.assertEqual(error.exception.code, "write_result_unknown")
        entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "skill")
        self.assertEqual(entry["operation_record"]["status"], "needs_manual_confirmation")
        self.assertEqual(entry["operation_record"]["reason"], "unconfirmed_write")
        self.assertEqual(entry["operation_record"]["unconfirmed_write_count"], 1)

    def test_an_unreadable_child_write_log_fails_closed(self) -> None:
        """Cannot prove the write did not happen ⇒ cannot report success."""

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        with workflow_v2_harness() as harness, \
             self._child(unconfirmed_error=RuntimeError("event store unavailable")):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, self._graph(write_capable=False))
            checkpoint = harness["record"].last_checkpoint

        self.assertEqual(error.exception.code, "write_result_unknown")
        entry = next(item for item in checkpoint["nodes"] if item["node_id"] == "skill")
        record = entry["operation_record"]
        self.assertEqual(record["status"], "needs_manual_confirmation")
        self.assertEqual(record["reason"], "write_event_read_failed")
        self.assertTrue(record["child_run_id"])
        self.assertIsNone(record["unconfirmed_write_count"])

    def test_two_read_only_child_skills_still_run_concurrently(self) -> None:
        graph = definition(
            [
                start(),
                node("s1", "skill", {"skill_id": "sk-child", "input_mapping": {}}),
                node("s2", "skill", {"skill_id": "sk-child", "input_mapping": {}}),
                node("merge", "merge", {
                    "mode": "wait_all",
                    "inputs": [
                        {"key": "a", "value_ref": ref("s1", "text")},
                        {"key": "b", "value_ref": ref("s2", "text")},
                    ],
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("merge", "values"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "s1"),
                edge("e2", "start", "s2"),
                edge("e3", "s1", "merge"),
                edge("e4", "s2", "merge"),
                edge("e5", "merge", "out"),
            ],
            frozen={"skills": {
                "s1": {"skill_id": "sk-child", "skill_version_id": "sv-child", "external_write_capable": False},
                "s2": {"skill_id": "sk-child", "skill_version_id": "sv-child", "external_write_capable": False},
            }},
        )
        threads: list[int] = []
        barrier = threading.Barrier(2, timeout=5)

        def concurrent_child(conn, **kwargs):
            threads.append(threading.get_ident())
            try:
                barrier.wait()
            except threading.BrokenBarrierError:  # pragma: no cover - timing guard
                pass
            return {
                "run_id": kwargs["run_id_override"],
                "status": "success",
                "output": "子结果",
                "artifacts": [],
            }

        with workflow_v2_harness() as harness, self._child(run=concurrent_child):
            run(harness, graph)
        # Both ran off the Coordinator thread, at the same time.
        self.assertEqual(len(set(threads)), 2)
        self.assertNotIn(threading.get_ident(), threads)


class TestFrozenChildContractDrift(unittest.TestCase):
    """A published Workflow re-verifies its frozen child's external reach."""

    _SERVICE = "app.services.general_workflow_v2_service"

    def _graph(self, bindings: list[dict]) -> dict:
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
            frozen={"skills": {"skill": {
                "skill_id": "sk-child",
                "skill_version_id": "sv-child",
                "external_write_capable": any(item["effect"] == "write" for item in bindings),
                "external_bindings": bindings,
            }}},
        )

    def _binding(self, *, effect="write", revision=3, contract="h1") -> dict:
        return {
            "connection_id": "conn-1",
            "operation_id": "op-1",
            "effect": effect,
            "config_revision": revision,
            "contract_hash": contract,
        }

    def _prepare(self, graph, live_bindings):
        from app.services.general_workflow_v2_service import prepare_workflow_v2_run

        with patch(f"{self._SERVICE}.workflow_v2_enabled", return_value=True), \
             patch(f"{self._SERVICE}.child_version_row", return_value={"skill_version_id": "sv-child"}), \
             patch(f"{self._SERVICE}.child_external_binding_snapshot", return_value=live_bindings):
            return prepare_workflow_v2_run(
                MagicMock(),
                parent_skill_id="sk-1",
                workflow_definition=graph,
                user_id="u1",
                is_admin=False,
                skill_version_id="sv-1",
                version_is_published=True,
            )

    def test_an_unchanged_child_contract_runs(self) -> None:
        bindings = [self._binding()]
        _, manifest, _ = self._prepare(self._graph(bindings), [dict(bindings[0])])
        self.assertTrue(manifest["skills"]["skill"]["external_write_capable"])

    def test_a_contract_hash_change_blocks_the_published_run(self) -> None:
        from app.services.general_workflow_v2_service import WorkflowV2Error

        with self.assertRaises(WorkflowV2Error) as error:
            self._prepare(self._graph([self._binding()]), [self._binding(contract="h2")])
        self.assertEqual(error.exception.code, "workflow_skill_external_binding_drift")

    def test_a_config_revision_change_blocks_the_published_run(self) -> None:
        from app.services.general_workflow_v2_service import WorkflowV2Error

        with self.assertRaises(WorkflowV2Error) as error:
            self._prepare(self._graph([self._binding()]), [self._binding(revision=4)])
        self.assertEqual(error.exception.code, "workflow_skill_external_binding_drift")

    def test_a_newly_added_child_binding_blocks_the_published_run(self) -> None:
        from app.services.general_workflow_v2_service import WorkflowV2Error

        with self.assertRaises(WorkflowV2Error) as error:
            self._prepare(self._graph([]), [self._binding()])
        self.assertEqual(error.exception.code, "workflow_skill_external_binding_drift")

    def test_a_vanished_child_version_blocks_the_published_run(self) -> None:
        from app.services.general_workflow_v2_service import WorkflowV2Error, prepare_workflow_v2_run

        with patch(f"{self._SERVICE}.workflow_v2_enabled", return_value=True), \
             patch(f"{self._SERVICE}.child_version_row", return_value=None):
            with self.assertRaises(WorkflowV2Error) as error:
                prepare_workflow_v2_run(
                    MagicMock(),
                    parent_skill_id="sk-1",
                    workflow_definition=self._graph([self._binding()]),
                    user_id="u1",
                    is_admin=False,
                    skill_version_id="sv-1",
                    version_is_published=True,
                )
        self.assertEqual(error.exception.code, "workflow_skill_version_drift")


class TestStaleRunAndEvents(unittest.TestCase):
    def test_a_stale_run_does_not_replay_a_write(self) -> None:
        """The host guard, not the scheduler, is what stops a replay.

        A worker that died after committing ``external_write_started`` leaves the
        invocation key claimed; a new attempt for the same key must come back as
        "needs manual confirmation" rather than sending again.
        """

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError
        from app.services.managed_external_operation_executor import ExternalOperationResult

        claimed = ExternalOperationResult(
            status="needs_manual_confirmation",
            connection_id="conn-1",
            operation_id="op-1",
            effect="write",
            error_code="write_result_unknown",
        )
        graph = TestExternalWrites._write_graph(TestExternalWrites())
        with workflow_v2_harness() as harness, _external(claimed, effect="write") as sender:
            with self.assertRaises(WorkflowV2RunError):
                run(harness, graph)
        self.assertEqual(sender.call_count, 1)

    def _linear_graph(self) -> dict:
        return definition(
            [
                start(),
                template("tpl", "T:{{v}}", {"v": ref("start", "question")}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("tpl", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "tpl"), edge("e2", "tpl", "out")],
        )

    def test_every_node_emits_start_and_finish_events(self) -> None:
        with workflow_v2_harness() as harness:
            run(harness, self._linear_graph())
            events = harness["record"].events
        started = [item for item in events if item["event_type"] == "workflow_node_started"]
        finished = [item for item in events if item["event_type"] == "workflow_node_finished"]
        self.assertEqual(len(started), 3)
        self.assertEqual(len(finished), 3)
        # The event payload is a *closed* projection: it carries exactly what the
        # incremental (`after_seq`) reader needs to rebuild the step picture, and
        # nothing that would make an event a second copy of the node's data.
        # `active_ports` is what tells the reader which branch actually opened;
        # `reused` marks a step whose value was carried over instead of re-run.
        allowed = {
            "node_id", "type", "label", "status", "attempts", "duration_ms",
            "iteration_index", "matched_case", "child_run_id", "error_code",
            "effect", "test_mode", "active_ports", "reused",
            "display_title", "display_summary",
        }
        for item in finished:
            self.assertLessEqual(set(item["payload"]), allowed)
        # No node value ever travels in an event.
        for item in finished:
            self.assertNotIn("resume_outputs", item["payload"])
            self.assertNotIn("outputs_summary", item["payload"])
            self.assertTrue(item["payload"]["display_title"])
            self.assertTrue(item["payload"]["display_summary"])

    def test_a_checkpoint_is_written_after_every_terminal_node(self) -> None:
        with workflow_v2_harness() as harness:
            run(harness, self._linear_graph())
            checkpoints = harness["record"].checkpoints
        self.assertGreaterEqual(len(checkpoints), 3)
        self.assertEqual(len(checkpoints[0]["nodes"]), 1)
        self.assertEqual(len(checkpoints[-1]["nodes"]), 3)


class TestRuntimeValueSafety(unittest.TestCase):
    def test_a_reference_into_a_skipped_branch_is_not_silently_filled(self) -> None:
        """Statically legal, dynamically unreachable: the output must fail closed.

        ``merge`` is the one node type that may have several control upstreams,
        so this graph passes the compiler while only one branch can ever run.
        """

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        workflow = definition(
            [
                start(),
                llm_node("llm", prompt="判断 {{q}}"),
                node("cond", "condition", {
                    "left_ref": ref("llm", "text"),
                    "cases": [{"case_id": "high", "label": "高", "operator": "equals", "right": "高"}],
                    "else_label": "其他",
                }),
                template("a", "A:{{v}}", {"v": ref("llm", "text")}),
                template("b", "B:{{v}}", {"v": ref("llm", "text")}),
                node("merge", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                    ],
                }),
                output("out", fields=[
                    {
                        "key": "answer", "label": "回答", "value_ref": ref("merge", "value"),
                        "primary": True, "nullable": False,
                    },
                    {
                        # Deliberately references the branch that will not run.
                        "key": "high_only", "label": "高风险详情",
                        "value_ref": ref("a", "text"),
                        "primary": False, "nullable": False,
                    },
                ]),
            ],
            [
                edge("e1", "start", "llm"),
                edge("e2", "llm", "cond"),
                edge("e3", "cond", "a", "case:high"),
                edge("e4", "cond", "b", "else"),
                edge("e5", "a", "merge"),
                edge("e6", "b", "merge"),
                edge("e7", "merge", "out"),
            ],
        )
        with workflow_v2_harness() as harness, _llm("低"):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, workflow)
        self.assertEqual(error.exception.code, "workflow_output_missing")

    def test_a_nullable_output_field_tolerates_an_unreached_branch(self) -> None:
        workflow = definition(
            [
                start(),
                llm_node("llm", prompt="判断 {{q}}"),
                node("cond", "condition", {
                    "left_ref": ref("llm", "text"),
                    "cases": [{"case_id": "high", "label": "高", "operator": "equals", "right": "高"}],
                    "else_label": "其他",
                }),
                template("a", "A:{{v}}", {"v": ref("llm", "text")}),
                template("b", "B:{{v}}", {"v": ref("llm", "text")}),
                node("merge", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                    ],
                }),
                output("out", fields=[
                    {
                        "key": "answer", "label": "回答", "value_ref": ref("merge", "value"),
                        "primary": True, "nullable": False,
                    },
                    {
                        "key": "high_only", "label": "高风险详情",
                        "value_ref": ref("a", "text"),
                        "primary": False, "nullable": True,
                    },
                ]),
            ],
            [
                edge("e1", "start", "llm"),
                edge("e2", "llm", "cond"),
                edge("e3", "cond", "a", "case:high"),
                edge("e4", "cond", "b", "else"),
                edge("e5", "a", "merge"),
                edge("e6", "b", "merge"),
                edge("e7", "merge", "out"),
            ],
        )
        with workflow_v2_harness() as harness, _llm("低"):
            result = run(harness, workflow)
        self.assertEqual(result["output_object"]["answer"], "B:低")
        self.assertIsNone(result["output_object"]["high_only"])

    def test_a_path_into_a_missing_field_fails_closed(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        workflow = definition(
            [
                start(),
                llm_node(
                    "llm",
                    mode="object",
                    json_schema={"type": "object", "properties": {"risk": {"type": "string"}}, "required": ["risk"]},
                ),
                template("tpl", "T:{{v}}", {"v": ref("llm", "object", ["missing"])}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("tpl", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "llm"), edge("e2", "llm", "tpl"), edge("e3", "tpl", "out")],
        )
        with workflow_v2_harness() as harness, _llm(json.dumps({"risk": "high"})):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, workflow)
        self.assertEqual(error.exception.code, "workflow_value_ref_invalid")

    def test_required_start_input_is_enforced(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        workflow = definition([start(), output("out")], [edge("e1", "start", "out")])
        with workflow_v2_harness() as harness:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, workflow, workflow_inputs={}, input_text="")
        self.assertEqual(error.exception.code, "workflow_input_invalid")

    def test_typed_inputs_are_not_coerced_from_strings(self) -> None:
        """V2 does no implicit runtime string conversion."""

        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        workflow = definition(
            [
                start("start", [{"key": "count", "label": "数量", "type": "number", "required": True}]),
                node("cond", "condition", {
                    "left_ref": ref("start", "count"),
                    "cases": [{"case_id": "many", "label": "多", "operator": "gt", "right": 3}],
                    "else_label": "其他",
                }),
                template("a", "A", {"v": ref("start", "count")}),
                template("b", "B", {"v": ref("start", "count")}),
                node("merge", "merge", {
                    "mode": "first_active",
                    "inputs": [
                        {"key": "a", "value_ref": ref("a", "text")},
                        {"key": "b", "value_ref": ref("b", "text")},
                    ],
                }),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("merge", "value"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [
                edge("e1", "start", "cond"),
                edge("e2", "cond", "a", "case:many"),
                edge("e3", "cond", "b", "else"),
                edge("e4", "a", "merge"),
                edge("e5", "b", "merge"),
                edge("e6", "merge", "out"),
            ],
        )
        # The template only uses a literal, so declare the variable it needs.
        for item in workflow["nodes"]:
            if item["id"] in {"a", "b"}:
                item["config"]["template"] = item["config"]["template"] + ":{{v}}"

        with workflow_v2_harness() as harness:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, workflow, workflow_inputs={"count": "12"})
        self.assertEqual(error.exception.code, "workflow_input_invalid")

        with workflow_v2_harness() as harness:
            result = run(harness, workflow, workflow_inputs={"count": 12})
        self.assertEqual(result["output_object"]["answer"], "A:12")

    def test_a_file_outside_the_run_is_rejected(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        workflow = definition(
            [
                start("start", [{"key": "doc", "label": "文件", "type": "file", "required": True}]),
                node("ex", "document_extract", {"file_ref": ref("start", "doc"), "input_mode": "single"}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("ex", "text"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "ex"), edge("e2", "ex", "out")],
        )
        with workflow_v2_harness() as harness:
            with self.assertRaises(WorkflowV2RunError) as error:
                run(
                    harness,
                    workflow,
                    workflow_inputs={"doc": "f-other"},
                    runtime_file_ids=["f1"],
                    runtime_files=[{"file_id": "f1", "original_name": "a.txt"}],
                )
        self.assertEqual(error.exception.code, "workflow_input_file_unreadable")


class TestListOperator(unittest.TestCase):
    def _list_graph(self, config: dict) -> dict:
        return definition(
            [
                start(),
                node("kb", "knowledge_retrieval", {
                    "query_ref": ref("start", "question"),
                    "scope_refs": [{"kind": "document", "id": "doc-1"}],
                }),
                node("list", "list_operator", {"list_ref": ref("kb", "hits"), **config}),
                output("out", fields=[{
                    "key": "answer", "label": "回答", "value_ref": ref("list", "count"),
                    "primary": True, "nullable": False,
                }]),
            ],
            [edge("e1", "start", "kb"), edge("e2", "kb", "list"), edge("e3", "list", "out")],
            frozen={"knowledge_scopes": {"kb": {"resolved_doc_ids": ["doc-1"]}}},
        )

    def test_filter_unique_sort_and_slice_run_in_the_frozen_order(self) -> None:
        hits = [
            _hit(title="乙", chunk="c-1", text="B", ref_id="sr-1"),
            _hit(title="甲", chunk="c-2", text="A", ref_id="sr-2"),
            _hit(title="甲", chunk="c-3", text="A2", ref_id="sr-3"),
        ]
        graph = self._list_graph({
            "filter": {"path": ["doc_title"], "operator": "exists"},
            "unique_by": {"path": ["doc_title"]},
            "sort": {"path": ["doc_title"], "direction": "asc"},
            "slice": {"offset": 0, "limit": 1},
        })
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            result = run(harness, graph)
        self.assertEqual(result["output_object"]["answer"], 1)

    def test_a_missing_unique_key_is_a_stable_failure(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        hits = [_hit(chunk="c-1", ref_id="sr-1"), {"content": "无标题", "source_ref": "sr-2"}]
        graph = self._list_graph({"unique_by": {"path": ["absent"]}})
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, graph)
        self.assertEqual(error.exception.code, "workflow_list_value_missing")

    def test_a_missing_sort_key_is_a_stable_failure(self) -> None:
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        hits = [_hit(chunk="c-1", ref_id="sr-1")]
        graph = self._list_graph({"sort": {"path": ["absent"], "direction": "asc"}})
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            with self.assertRaises(WorkflowV2RunError) as error:
                run(harness, graph)
        self.assertEqual(error.exception.code, "workflow_list_value_missing")

    def test_a_filter_treats_a_missing_path_as_data(self) -> None:
        hits = [_hit(chunk="c-1", ref_id="sr-1"), {"content": "无标题", "source_ref": "sr-2"}]
        graph = self._list_graph({"filter": {"path": ["doc_title"], "operator": "exists"}})
        with workflow_v2_harness() as harness, _kb(_search_payload(*hits)):
            result = run(harness, graph)
        self.assertEqual(result["output_object"]["answer"], 1)


class TestChildSkillStructuredInputs(unittest.TestCase):
    def _graph(self, fields, mapping, *, config=None):
        return definition([
            start(fields=fields),
            node("skill", "skill", {"skill_id": "skill", "input_mapping": mapping, **(config or {})}),
            output(value=ref("skill", "text")),
        ], [edge("e1", "start", "skill"), edge("e2", "skill", "out")],
            frozen={"skills": {"skill": {"skill_id": "skill", "skill_version_id": "version"}}})

    @contextmanager
    def _child(self, version, execute=None):
        with patch("app.services.general_workflow_service._accessible_frozen_child", return_value=version), \
             patch(f"{_TASK}.run_skill_sync", side_effect=execute, return_value={
                 "run_id": "child", "status": "success", "output": "子结果", "artifacts": [],
             }) as child_run, \
             patch("app.services.general_workflow_runtime._remint_child_grounding", return_value=set()), \
             patch(f"{_EXTERNAL}.unconfirmed_external_writes", return_value=[]):
            yield child_run

    def test_direct_and_workflow_rule_inputs_facts_and_calculations_match(self):
        from app.services.decision_runtime_service import DecisionSession
        from app.services.decision_rules_lifecycle import compile_input_schema
        from app.services.general_workflow_v2_service import validate_general_workflow_v2_definition
        from tests.unit.test_decision_rules import a_facts, load
        from tests.unit.test_decision_runtime import version_at

        rules = load("a_drug_selection")
        values = {key: fact["value"] for key, fact in a_facts().items()}
        rules["inputs"] += [
            dict(id="indication", label="主要适应证", instruction="本次适应证", type="text"),
            dict(id="zero", label="比较费用", instruction="同周期", type="number"),
            dict(id="fee", label="实际费用", instruction="同周期", type="number"),
            dict(id="blank", label="留空", instruction="未填写", type="text"),
            dict(id="missing", label="未映射", instruction="未提供", type="number"),
        ]
        values.update(indication="  原发性高胆固醇血症\n（高危）  ", zero=0, fee=123.45, blank=None)
        rules["calculations"].append(dict(id="cost_total", label="费用合计", op="sum",
            terms=[dict(ref="zero", weight=1), dict(ref="fee", weight=1)]))
        fields, mapping, supplied = [], {}, {}
        for item in rules["inputs"]:
            key = "request.主要适应证" if item["id"] == "indication" else item["id"]
            item.update(source="user_field", binding=key, evidence="user_value")
            if item["id"] not in values:
                continue
            field = dict(key=item["id"], label=item["label"], required=False,
                         type={"choice": "enum", "text": "text", "number": "number", "boolean": "boolean"}[item["type"]])
            if item["type"] == "choice":
                field["options"] = [o["id"] for o in item["options"]]
            fields.append(field)
            mapping[key] = ref("start", item["id"])
            supplied[key] = values[item["id"]]

        with TemporaryDirectory() as root:
            version = version_at(root, rule=rules)
            schema = compile_input_schema(version, {})
            version["input_schema_json"] = json.dumps(schema, ensure_ascii=False)
            resolver = MagicMock()
            resolver.resolve_skill.return_value = {**version, "input_schema": schema}
            status, issues, graph = validate_general_workflow_v2_definition(
                workflow_definition=self._graph(fields, mapping), dependency_resolver=resolver,
                freeze_dependencies=True)
            self.assertEqual((status, issues), ("pass", []))
            snapshots, decisions = [], []

            def fake_run(conn, **kwargs):
                # Fake the run boundary, including its JSON snapshot; no model is called.
                snapshot = json.loads(json.dumps(dict(input_text=kwargs["input_text"],
                    general_input=kwargs.get("general_input")), ensure_ascii=False))
                snapshots.append(snapshot)
                decisions.append(DecisionSession(kwargs["version"], run_id="child",
                    run_inputs=snapshot, original_text=snapshot["input_text"]).calculate())
                return dict(run_id="child", status="success", output="子结果", artifacts=[])

            fake_run(None, version=version, input_text="直接运行", general_input=supplied)
            with workflow_v2_harness() as harness, self._child(version, fake_run):
                run(harness, graph, workflow_inputs=values)
            self.assertEqual(snapshots[1]["general_input"], snapshots[0]["general_input"])
            self.assertIs(snapshots[1]["general_input"]["black_box"], False)
            self.assertIs(type(snapshots[1]["general_input"]["zero"]), int)
            self.assertNotIn("missing", snapshots[1]["general_input"])
            self.assertEqual(decisions[1]["accepted_facts"], decisions[0]["accepted_facts"])
            self.assertEqual(decisions[1]["calculations"], decisions[0]["calculations"])
            self.assertEqual(decisions[1]["calculations"]["total"], 100)
            self.assertEqual(decisions[1]["calculations"]["cost_total"], 123.45)
            self.assertIs(decisions[1]["accepted_facts"]["black_box"]["value"], False)
            self.assertEqual(decisions[1]["accepted_facts"]["indication"]["value"], values["indication"])
            for key in ("blank", "missing"):
                self.assertEqual(decisions[1]["accepted_facts"][key]["status"], "incomplete")
            self.assertIn("black_box: false", snapshots[1]["input_text"])
            self.assertIn("zero: 0", snapshots[1]["input_text"])
            self.assertIn(values["indication"], snapshots[1]["input_text"])

    def test_required_false_and_zero_are_present_but_empty_is_rejected(self):
        from app.services.general_workflow_v2_runtime import WorkflowV2RunError

        fields = [dict(key="flag", label="是否", type="boolean", required=False),
                  dict(key="cost", label="费用", type="number", required=False)]
        version = dict(input_schema_json=json.dumps(dict(fields=[{**f, "required": True} for f in fields])))
        graph = self._graph(fields, {f["key"]: ref("start", f["key"]) for f in fields})
        with workflow_v2_harness() as harness, self._child(version) as child:
            run(harness, graph, workflow_inputs=dict(flag=False, cost=0))
            self.assertEqual(child.call_args.kwargs["general_input"], dict(flag=False, cost=0))
        for values in (dict(flag=None, cost=0), dict(flag=False, cost=None)):
            with self.subTest(values=values), workflow_v2_harness() as harness, self._child(version) as child:
                with self.assertRaises(WorkflowV2RunError) as error:
                    run(harness, graph, workflow_inputs=values)
                self.assertEqual(error.exception.code, "workflow_skill_input_invalid")
                child.assert_not_called()

    def test_json_text_is_encoded_once_in_both_inputs(self):
        value = dict(note="中文", flag=False, cost=0)
        graph = self._graph([dict(key="question", label="问题", type="text", required=True)],
            {"input": ref("llm", "object")}, config=dict(input_encoding={"input": "json_text"}))
        graph["nodes"].insert(1, llm_node("llm", mode="object", json_schema={"type": "object", "properties": {
            "note": {"type": "string"}, "flag": {"type": "boolean"}, "cost": {"type": "number"}}}))
        graph["edges"] = [edge("e1", "start", "llm"), edge("e2", "llm", "skill"), edge("e3", "skill", "out")]
        for kind in ("text", "number"):
            version = dict(input_schema_json=json.dumps(dict(fields=[dict(key="input", type=kind)])))
            with self.subTest(kind=kind), workflow_v2_harness() as harness, self._child(version) as child, \
                 _llm(json.dumps(value, ensure_ascii=False)):
                if kind == "number":
                    from app.services.general_workflow_v2_runtime import WorkflowV2RunError
                    with self.assertRaises(WorkflowV2RunError) as error:
                        run(harness, graph)
                    self.assertEqual(error.exception.code, "workflow_skill_input_invalid")
                    child.assert_not_called()
                else:
                    run(harness, graph)
                    encoded = json.dumps(value, ensure_ascii=False)
                    self.assertEqual(child.call_args.kwargs["general_input"], dict(input=encoded))
                    self.assertEqual(child.call_args.kwargs["input_text"], "input: " + encoded)

    def test_encounter_child_keeps_structured_create_child_path(self):
        record = dict(encounter_id="encounter", version_id="record-version")
        fields = [dict(key="record", label="病历", type="encounter", required=True),
                  dict(key="flag", label="是否", type="boolean", required=True)]
        version = dict(input_schema_json=json.dumps(dict(fields=fields)))
        graph = self._graph(fields, {f["key"]: ref("start", f["key"]) for f in fields})
        graph["nodes"][-1] = output(value=ref("skill", "object"))
        with workflow_v2_harness() as harness, self._child(version) as child, \
             patch("app.services.encounter_skill_run_launch.create_child", return_value={"run_id": "record-child"}) as create, \
             patch("app.services.encounter_skill_run_launch.execute_child", return_value={
                 "run_id": "record-child", "status": "success", "output": "病历结果",
             }) as execute, patch("app.services.skill_run_service.validate_inputs") as validate:
            run(harness, graph, workflow_inputs=dict(record=record, flag=False))
            self.assertEqual(create.call_args.kwargs["inputs"], dict(record=record, flag=False))
            self.assertEqual(create.call_args.kwargs["version_id"], "version")
            execute.assert_called_once_with(harness["worker_conn"], "record-child")
            validate.assert_not_called()
            child.assert_not_called()


if __name__ == "__main__":
    unittest.main()
