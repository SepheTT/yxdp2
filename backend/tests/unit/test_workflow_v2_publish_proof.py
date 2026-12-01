"""M3: what may publish a ``general_workflow_v2`` Version.

Publishing is only allowed when the host can *query* a successful, terminal,
full-graph ``studio_eval`` run of this exact Version, started by the same owner,
whose host-written proof carries the current execution / dependency / input
hashes, the currently resolved model target, and real execution evidence for
every external write step.

No "tested" flag is written back to the Version, and no side route
(rollback, alert promotion, listing publish, package activation, bootstrap
seeding) may bypass this.
"""

from __future__ import annotations

import json
from copy import deepcopy
import unittest
from unittest.mock import MagicMock, patch

from tests.support.workflow_v2_graphs import (
    definition,
    edge,
    node,
    output,
    ref,
    start,
    template,
)

_SERVICE = "app.services.general_workflow_v2_service"
_SKILL = "app.services.skill_service"


def _simple_definition() -> dict:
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


def _llm_definition() -> dict:
    return definition(
        [
            start(),
            node("llm", "llm", {
                "prompt_template": "回答 {{q}}",
                "inputs": {"q": ref("start", "question")},
                "output": {"mode": "text", "json_schema": None},
                "generation": {"temperature": 0.2, "max_tokens": 1024},
            }),
            output("out", fields=[{
                "key": "answer", "label": "回答", "value_ref": ref("llm", "text"),
                "primary": True, "nullable": False,
            }]),
        ],
        [edge("e1", "start", "llm"), edge("e2", "llm", "out")],
    )


def _write_definition(node_ids: tuple[str, ...] = ("w1",)) -> dict:
    nodes = [start()]
    edges = []
    previous = "start"
    for index, node_id in enumerate(node_ids):
        nodes.append(node(node_id, "external_action", {
            "connection_id": "conn-1",
            "operation_id": "op-1",
            "effect": "write",
            "input_mapping": {},
        }))
        edges.append(edge(f"e{index}", previous, node_id))
        previous = node_id
    nodes.append(output("out", fields=[{
        "key": "answer", "label": "回答", "value_ref": ref(previous, "status"),
        "primary": True, "nullable": False,
    }]))
    edges.append(edge("efin", previous, "out"))
    return definition(nodes, edges, frozen={"external_operations": {
        node_id: {
            "connection_id": "conn-1",
            "operation_id": "op-1",
            "effect": "write",
            "config_revision": 3,
            "contract_snapshot": {"effect": "write"},
        }
        for node_id in node_ids
    }})


def _proof(definition_dict: dict, **overrides) -> dict:
    from app.services.general_workflow_v2_service import (
        TEST_SCOPE_FULL_WORKFLOW,
        workflow_v2_hashes,
    )

    hashes = workflow_v2_hashes(definition_dict)
    proof = {
        "test_scope": TEST_SCOPE_FULL_WORKFLOW,
        "run_purpose": "studio_eval",
        "execution_definition_hash": hashes["execution_definition_hash"],
        "dependency_manifest_hash": hashes["dependency_manifest_hash"],
        "input_schema_hash": hashes["input_schema_hash"],
        "resolved_model_snapshot": {"used": False},
        "requested_external_write_test_mode": "real",
    }
    proof.update(overrides)
    return proof


def _run_row(proof: dict | None, *, run_id="run-1", user_id="owner") -> dict:
    snapshot = {"skill_id": "sk-1"}
    if proof is not None:
        snapshot["workflow_v2_proof"] = proof
    return {
        "run_id": run_id,
        "user_id": user_id,
        "skill_version_snapshot_json": json.dumps(snapshot),
    }


def _assert_publish(definition_dict, rows, *, write_nodes=None, owner="owner"):
    from app.services.general_workflow_v2_service import assert_workflow_v2_publish_proof

    with patch(f"{_SERVICE}.fetch_all", return_value=rows), \
         patch(
             "app.services.managed_external_operation_executor.executed_workflow_write_nodes",
             side_effect=lambda conn, run_id: dict((write_nodes or {}).get(run_id, {})),
         ):
        assert_workflow_v2_publish_proof(
            MagicMock(),
            skill_id="sk-1",
            version_id="sv-1",
            workflow_definition=definition_dict,
            owner_user_id=owner,
        )


class TestTableBatchFollowProof(unittest.TestCase):
    def setUp(self):
        from app.services.user_table_review import definition
        self.old = definition('核对对象', reviewer=dict(skill_id='single', skill_version_id='single-old'), max_concurrency=2)
        self.new = deepcopy(self.old)
        self.judge(self.new)['config']['skill_version_id'] = 'single-new'
        self.new['frozen_dependencies'] = {}
        self.published = dict(skill_version_id='batch-old', compiled_dsl_json=json.dumps(self.old))

    @staticmethod
    def judge(graph):
        return graph['nodes'][2]['config']['body']['nodes'][1]

    def source(self, *, published=True, single_published=True, single_version_id='single-new'):
        from app.services.general_workflow_v2_service import table_batch_follow_publish_source
        with patch(f'{_SERVICE}.fetch_one', side_effect=[self.published if published else None,
                {}, dict(is_published=single_published), {}]):
            return table_batch_follow_publish_source(MagicMock(), skill_id='batch', version_id='batch-new',
                workflow_definition=self.new, single_version_id=single_version_id)

    def test_only_judge_version_changes_and_source_is_audited(self):
        from app.services.general_workflow_v2_service import assert_workflow_v2_publish_proof
        expected = dict(single_version_id='single-new', replaced_batch_version_id='batch-old')
        self.assertEqual(self.source(), expected)
        with patch(f'{_SERVICE}.fetch_one', side_effect=[self.published, {}, dict(is_published=True), {}]), \
             patch(f'{_SERVICE}.execute') as save, \
             patch(f'{_SERVICE}.match_workflow_v2_proof_runs') as runs:
            source = assert_workflow_v2_publish_proof(MagicMock(), skill_id='batch', version_id='batch-new',
                workflow_definition=self.new, owner_user_id='default',
                table_batch_follow_single_version_id='single-new')
        runs.assert_not_called()
        self.assertEqual(source, expected)
        save.assert_not_called()
        self.assertEqual(self.judge(self.new)['config']['skill_version_id'], 'single-new')

    def test_first_batch_unpublished_single_and_wrong_single_cannot_follow(self):
        self.assertIsNone(self.source(published=False))
        self.assertIsNone(self.source(single_published=False))
        self.assertIsNone(self.source(single_version_id='another-single'))

    def test_frozen_table_policy_must_follow_both_exact_children(self):
        from app.schemas.report_blueprint import default_blueprint
        from app.services.general_workflow_v2_service import table_batch_follow_publish_source

        spec = dict(table_input_policy=dict(grouping='group', group_key_field='编号', group_continuation='previous'),
                    report_blueprint=default_blueprint().model_dump(mode='json'),
                    result_contract=dict(display=dict(labels={'issue': '需处理'})))
        args = dict(skill_id='batch', version_id='batch-new', workflow_definition=self.new, single_version_id='single-new')
        mutations = (None, ('group_continuation', 'unconfirmed'), ('group_key_field', '订单号'), ('calculation_mapping', True))
        for change in mutations:
            with self.subTest(change=change):
                next_spec = deepcopy(spec)
                if change:
                    next_spec['table_input_policy'][change[0]] = change[1]
                with patch(f'{_SERVICE}.fetch_one', side_effect=[
                        {**self.published, 'output_schema_json': spec}, {'output_schema_json': next_spec},
                        {'is_published': True, 'output_schema_json': next_spec}, {'output_schema_json': spec}]):
                    self.assertEqual(bool(table_batch_follow_publish_source(MagicMock(), **args)), change is None)

    def test_changed_batch_outline_requires_trial_even_without_table_policy(self):
        from app.schemas.report_blueprint import default_blueprint
        from app.services.general_workflow_v2_service import table_batch_follow_publish_source

        blueprint = default_blueprint().model_dump(mode='json')
        blueprint['batch']['parts'] = [dict(kind='text', id='intro', title='说明', text='新的汇总正文')]
        outlined = {'output_schema_json': {'report_blueprint': blueprint}}
        for shell, single in ((outlined, {}), ({}, outlined)):
            with self.subTest(from_shell=bool(shell)), patch(f'{_SERVICE}.fetch_one', side_effect=[
                    self.published, shell, {'is_published': True, **single}, {}]):
                self.assertIsNone(table_batch_follow_publish_source(MagicMock(), skill_id='batch',
                    version_id='batch-new', workflow_definition=self.new, single_version_id='single-new'))

    def test_inherited_outline_rejected_for_follow_also_needs_manual_publish_confirmation(self):
        from app.schemas.report_blueprint import default_blueprint
        from app.services.general_workflow_v2_service import assert_workflow_v2_publish_proof

        blueprint = default_blueprint().model_dump(mode='json')
        blueprint['batch']['parts'] = [dict(kind='text', id='intro', title='说明', text='新的批量汇总')]
        self.new['frozen_dependencies']['skills'] = {
            'judge': dict(skill_id='single', skill_version_id='single-new')}
        child = dict(is_published=True, output_schema_json=dict(report_blueprint=blueprint))
        run = _run_row(_proof(self.new))

        def one(conn, sql, params):
            if 'is_published=1' in sql:
                return self.published
            if 'FROM users' in sql:
                return dict(role='member')
            return child if 'single-new' in params else {}

        args = dict(skill_id='batch', version_id='batch-new', workflow_definition=self.new, owner_user_id='owner')
        with patch(f'{_SERVICE}.fetch_one', side_effect=one), \
             patch(f'{_SERVICE}.fetch_all', return_value=[run]), \
             patch(f'{_SERVICE}.resolve_workflow_v2_model', return_value=(None, {'used': False})), \
             patch(f'{_SERVICE}.executed_workflow_skill_nodes', return_value={}), \
             patch('app.services.managed_external_operation_executor.executed_workflow_write_nodes', return_value={}), \
             patch('app.services.batch_report_service.report_matches', return_value=False) as reviewed:
            with self.assertRaisesRegex(ValueError, 'workflow_v2_proof_required'):
                assert_workflow_v2_publish_proof(MagicMock(), **args, table_batch_follow_single_version_id='single-new')
            with self.assertRaisesRegex(ValueError, 'workflow_v2_proof_required'):
                assert_workflow_v2_publish_proof(MagicMock(), **args)
            reviewed.assert_called_once()
            reviewed.return_value = True
            assert_workflow_v2_publish_proof(MagicMock(), **args)

    def test_other_execution_changes_cannot_follow(self):
        original = deepcopy(self.new)
        for change in ('prompt', 'concurrency', 'skill', 'unqualified'):
            with self.subTest(change=change):
                self.new = deepcopy(original)
                if change == 'prompt':
                    self.new['nodes'][2]['config']['body']['nodes'][0]['config']['template'] += '新增要求'
                elif change == 'concurrency':
                    self.new['nodes'][2]['config']['max_concurrency'] = 3
                elif change == 'skill':
                    self.judge(self.new)['config']['skill_id'] = 'other'
                else:
                    self.new['edges'] = []
                self.assertIsNone(self.source())

    def test_unqualified_published_baseline_cannot_follow(self):
        self.old['edges'] = []
        self.published['compiled_dsl_json'] = json.dumps(self.old)
        self.assertIsNone(self.source())

    def test_follow_request_is_rechecked_in_the_formal_gate(self):
        from app.services.general_workflow_v2_service import assert_workflow_v2_publish_proof
        with patch(f'{_SERVICE}.fetch_one', return_value=None), \
             patch(f'{_SERVICE}.execute') as save, self.assertRaisesRegex(ValueError, 'workflow_v2_proof_required'):
            assert_workflow_v2_publish_proof(MagicMock(), skill_id='batch', version_id='batch-new',
                workflow_definition=self.new, owner_user_id='default',
                table_batch_follow_single_version_id='single-new')
        save.assert_not_called()


class TestProofMatching(unittest.TestCase):
    def test_a_matching_full_run_publishes(self) -> None:
        graph = _simple_definition()
        _assert_publish(graph, [_run_row(_proof(graph))])

    def test_no_run_at_all_is_rejected(self) -> None:
        graph = _simple_definition()
        with self.assertRaises(ValueError) as error:
            _assert_publish(graph, [])
        self.assertIn("workflow_v2_proof_required", str(error.exception))

    def test_a_run_without_a_host_proof_is_rejected(self) -> None:
        graph = _simple_definition()
        with self.assertRaises(ValueError):
            _assert_publish(graph, [_run_row(None)])

    def test_a_run_by_another_user_is_rejected(self) -> None:
        graph = _simple_definition()
        with self.assertRaises(ValueError):
            _assert_publish(graph, [_run_row(_proof(graph), user_id="someone-else")])

    def test_a_semantic_edit_invalidates_the_proof(self) -> None:
        graph = _simple_definition()
        old_proof = _proof(graph)
        graph["nodes"][1]["config"]["template"] = "changed:{{v}}"
        with self.assertRaises(ValueError):
            _assert_publish(graph, [_run_row(old_proof)])

    def test_a_position_only_change_keeps_the_proof_valid(self) -> None:
        graph = _simple_definition()
        old_proof = _proof(graph)
        graph["nodes"][1]["position"] = {"x": 900, "y": 400}
        _assert_publish(graph, [_run_row(old_proof)])

    def test_a_dependency_change_invalidates_the_proof(self) -> None:
        graph = _simple_definition()
        old_proof = _proof(graph)
        graph["frozen_dependencies"]["knowledge_scopes"] = {"kb": {"resolved_doc_ids": ["doc-9"]}}
        with self.assertRaises(ValueError):
            _assert_publish(graph, [_run_row(old_proof)])

    def test_an_input_schema_change_invalidates_the_proof(self) -> None:
        graph = _simple_definition()
        old_proof = _proof(graph)
        graph["nodes"][0]["config"]["fields"].append(
            {"key": "extra", "label": "补充", "type": "text", "required": False}
        )
        with self.assertRaises(ValueError):
            _assert_publish(graph, [_run_row(old_proof)])

    def test_an_unfrozen_definition_cannot_publish(self) -> None:
        graph = _simple_definition()
        graph["frozen_dependencies"] = None
        with self.assertRaises(ValueError) as error:
            _assert_publish(graph, [])
        self.assertIn("workflow_v2_dependencies_not_frozen", str(error.exception))

    def test_a_non_v2_definition_is_left_alone(self) -> None:
        from app.services.general_workflow_v2_service import assert_workflow_v2_publish_proof

        # No database access at all: V1 lifecycle is untouched.
        assert_workflow_v2_publish_proof(
            MagicMock(),
            skill_id="sk-1",
            version_id="sv-1",
            workflow_definition={"format": "general_workflow_v1", "nodes": []},
            owner_user_id="owner",
        )

    def test_an_owner_that_cannot_be_determined_fails_closed(self) -> None:
        graph = _simple_definition()
        with self.assertRaises(ValueError) as error:
            _assert_publish(graph, [_run_row(_proof(graph))], owner="")
        self.assertIn("workflow_v2_proof_owner_unknown", str(error.exception))


class TestTestScope(unittest.TestCase):
    """A step test can never support publishing, structurally."""

    def test_a_proof_without_a_scope_is_rejected(self) -> None:
        graph = _simple_definition()
        proof = _proof(graph)
        del proof["test_scope"]
        with self.assertRaises(ValueError):
            _assert_publish(graph, [_run_row(proof)])

    def test_a_target_scoped_proof_is_rejected(self) -> None:
        graph = _simple_definition()
        with self.assertRaises(ValueError):
            _assert_publish(graph, [_run_row(_proof(graph, test_scope="single_step"))])

    def test_the_runtime_only_ever_writes_the_full_scope(self) -> None:
        from app.services.general_workflow_v2_service import (
            TEST_SCOPE_FULL_WORKFLOW,
            build_workflow_v2_run_proof,
        )

        proof = build_workflow_v2_run_proof(
            manifest={"external_operations": {}, "model_routes": {}},
            hashes={"execution_definition_hash": "a"},
            run_purpose="studio_eval",
            external_write_test_mode="real",
        )
        self.assertEqual(proof["test_scope"], TEST_SCOPE_FULL_WORKFLOW)

    def test_an_unknown_scope_degrades_to_the_full_flow(self) -> None:
        """The proof only ever carries a scope the host knows."""

        from app.services.general_workflow_v2_service import (
            TEST_SCOPE_FULL_WORKFLOW,
            build_workflow_v2_run_proof,
        )

        proof = build_workflow_v2_run_proof(
            manifest={"external_operations": {}, "model_routes": {}},
            hashes={"execution_definition_hash": "a"},
            run_purpose="studio_eval",
            external_write_test_mode="real",
            test_scope="whatever_the_caller_wants",
        )
        self.assertEqual(proof["test_scope"], TEST_SCOPE_FULL_WORKFLOW)

    def test_a_production_run_can_never_narrow_its_scope(self) -> None:
        """Only a saved-version studio_eval run may test one step.

        The scope is resolved by the host from ``run_purpose``, so runtime
        options asking for a selected-step run are ignored outside the Studio —
        the same defence the external write test mode uses.
        """

        from app.services.general_workflow_v2_service import (
            TEST_SCOPE_FULL_WORKFLOW,
            TEST_SCOPE_SELECTED_STEP,
            resolve_workflow_v2_test_scope,
        )

        definition = _write_definition(())
        options = {
            "workflow_v2_test_scope": TEST_SCOPE_SELECTED_STEP,
            "workflow_v2_target_node_id": "out",
        }
        production = resolve_workflow_v2_test_scope(
            definition, runtime_options=options, run_purpose="production_review"
        )
        self.assertEqual(production.test_scope, TEST_SCOPE_FULL_WORKFLOW)
        self.assertEqual(production.target_node_id, "")

    def test_a_selected_step_proof_can_never_publish(self) -> None:
        graph = _write_definition(())
        proof = _proof(graph)
        proof["test_scope"] = "selected_step"
        with self.assertRaises(ValueError) as error:
            _assert_publish(graph, [_run_row(proof)], write_nodes={"run-1": {}})
        self.assertIn("workflow_v2_proof_required", str(error.exception))


class TestWriteStepCoverage(unittest.TestCase):
    """Write identity is the node, not the connection/operation pair."""

    def test_a_write_node_that_never_ran_blocks_publishing(self) -> None:
        graph = _write_definition(("w1",))
        with self.assertRaises(ValueError) as error:
            _assert_publish(graph, [_run_row(_proof(graph))], write_nodes={"run-1": {}})
        self.assertIn("workflow_v2_write_step_untested", str(error.exception))
        self.assertIn("w1", str(error.exception))

    def test_a_write_node_that_really_ran_publishes(self) -> None:
        graph = _write_definition(("w1",))
        _assert_publish(
            graph, [_run_row(_proof(graph))], write_nodes={"run-1": {"w1": "real"}},
        )

    def test_one_node_cannot_cover_another_reusing_the_same_operation(self) -> None:
        graph = _write_definition(("w1", "w2"))
        with self.assertRaises(ValueError) as error:
            _assert_publish(
                graph, [_run_row(_proof(graph))], write_nodes={"run-1": {"w1": "real"}},
            )
        self.assertIn("w2", str(error.exception))

    def test_two_matching_runs_together_cover_both_branches(self) -> None:
        graph = _write_definition(("w1", "w2"))
        rows = [_run_row(_proof(graph), run_id="run-1"), _run_row(_proof(graph), run_id="run-2")]
        _assert_publish(
            graph, rows,
            write_nodes={"run-1": {"w1": "real"}, "run-2": {"w2": "sample"}},
        )

    def test_a_sample_write_is_accepted_and_recorded_as_such(self) -> None:
        graph = _write_definition(("w1",))
        _assert_publish(
            graph, [_run_row(_proof(graph))], write_nodes={"run-1": {"w1": "sample"}},
        )

    def test_the_node_id_is_read_back_out_of_the_invocation_key(self) -> None:
        from app.services.managed_external_operation_executor import (
            executed_workflow_write_nodes,
        )

        rows = [
            {
                "event_type": "external_write_finished",
                "status": "success",
                "payload_json": json.dumps({
                    "invocation_key": "workflow:run-1:w1:top",
                    "connection_id": "conn-1",
                    "operation_id": "op-1",
                }),
            },
            {
                "event_type": "external_write_sample",
                "status": "success",
                "payload_json": json.dumps({
                    "invocation_key": "workflow:run-1:w2:0",
                    "connection_id": "conn-1",
                    "operation_id": "op-1",
                }),
            },
            {
                # A Skill-shaped key must not be read as a Workflow node.
                "event_type": "external_write_finished",
                "status": "success",
                "payload_json": json.dumps({
                    "invocation_key": "skill:run-1:conn-1:op-1",
                    "connection_id": "conn-1",
                    "operation_id": "op-1",
                }),
            },
            {
                # A failed send is not evidence of a tested step.
                "event_type": "external_write_finished",
                "status": "failed",
                "payload_json": json.dumps({"invocation_key": "workflow:run-1:w3:top"}),
            },
        ]
        with patch(
            "app.services.managed_external_operation_executor.fetch_all", return_value=rows,
        ):
            modes = executed_workflow_write_nodes(MagicMock(), "run-1")
        self.assertEqual(modes, {"w1": "real", "w2": "sample"})

    def test_iteration_body_write_nodes_are_discovered(self) -> None:
        from app.services.general_workflow_v2_service import workflow_v2_write_node_ids

        graph = definition(
            [
                start(),
                node("iter", "iteration", {
                    "items_ref": ref("start", "question"),
                    "max_concurrency": 1,
                    "body": {
                        "nodes": [node("body_w", "external_action", {
                            "connection_id": "c", "operation_id": "o",
                            "effect": "write", "input_mapping": {},
                        })],
                        "edges": [],
                        "output_ref": ref("body_w", "status"),
                    },
                }),
                node("top_read", "external_action", {
                    "connection_id": "c", "operation_id": "o",
                    "effect": "read", "input_mapping": {},
                }),
                output("out"),
            ],
            [],
        )
        self.assertEqual(workflow_v2_write_node_ids(graph), {"body_w"})


def _skill_definition(node_ids: tuple[str, ...] = ("s1",), *, write_capable: bool = True) -> dict:
    """A graph whose ``skill`` steps call a child that can write externally."""

    nodes = [start()]
    edges = []
    previous = "start"
    for index, node_id in enumerate(node_ids):
        nodes.append(node(node_id, "skill", {"skill_id": "sk-child", "input_mapping": {}}))
        edges.append(edge(f"e{index}", previous, node_id))
        previous = node_id
    nodes.append(output("out", fields=[{
        "key": "answer", "label": "回答", "value_ref": ref(previous, "text"),
        "primary": True, "nullable": False,
    }]))
    edges.append(edge("efin", previous, "out"))
    return definition(nodes, edges, frozen={"skills": {
        node_id: {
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
        }
        for node_id in node_ids
    }})


def _assert_publish_with_skills(definition_dict, rows, *, skill_nodes=None, owner="owner"):
    from app.services.general_workflow_v2_service import assert_workflow_v2_publish_proof

    with patch(f"{_SERVICE}.fetch_all", return_value=rows), \
         patch(
             "app.services.managed_external_operation_executor.executed_workflow_write_nodes",
             return_value={},
         ), \
         patch(
             f"{_SERVICE}.executed_workflow_skill_nodes",
             side_effect=lambda conn, run_id: dict((skill_nodes or {}).get(run_id, {})),
         ):
        assert_workflow_v2_publish_proof(
            MagicMock(),
            skill_id="sk-1",
            version_id="sv-1",
            workflow_definition=definition_dict,
            owner_user_id=owner,
        )


class TestWriteCapableSkillCoverage(unittest.TestCase):
    """A capability that writes is a write step and must itself be tested."""

    def test_write_capable_skill_nodes_are_discovered_from_the_frozen_manifest(self) -> None:
        from app.services.general_workflow_v2_service import (
            workflow_v2_write_capable_skill_node_ids,
        )

        self.assertEqual(
            workflow_v2_write_capable_skill_node_ids(_skill_definition(("s1", "s2"))),
            {"s1", "s2"},
        )
        self.assertEqual(
            workflow_v2_write_capable_skill_node_ids(_skill_definition(write_capable=False)),
            set(),
        )

    def test_a_write_capable_skill_that_never_ran_blocks_publishing(self) -> None:
        graph = _skill_definition(("s1",))
        with self.assertRaises(ValueError) as error:
            _assert_publish_with_skills(graph, [_run_row(_proof(graph))], skill_nodes={"run-1": {}})
        self.assertIn("workflow_v2_write_step_untested", str(error.exception))
        self.assertIn("s1", str(error.exception))

    def test_a_child_run_without_a_real_write_does_not_count_as_coverage(self) -> None:
        """A successful child Run is not by itself proof the write was tested."""

        graph = _skill_definition(("s1",))
        with self.assertRaises(ValueError) as error:
            _assert_publish_with_skills(
                graph,
                [_run_row(_proof(graph))],
                skill_nodes={"run-1": {"s1": {"child_run_id": "c-1", "write_modes": {}}}},
            )
        self.assertIn("workflow_v2_write_step_untested", str(error.exception))

    def test_a_child_run_with_a_real_write_publishes(self) -> None:
        graph = _skill_definition(("s1",))
        _assert_publish_with_skills(
            graph,
            [_run_row(_proof(graph))],
            skill_nodes={"run-1": {"s1": {"child_run_id": "c-1", "write_modes": {"conn-1:op-1": "real"}}}},
        )

    def test_one_branch_cannot_cover_a_write_capable_skill_on_the_other(self) -> None:
        graph = _skill_definition(("s1", "s2"))
        with self.assertRaises(ValueError) as error:
            _assert_publish_with_skills(
                graph,
                [_run_row(_proof(graph))],
                skill_nodes={"run-1": {"s1": {"child_run_id": "c-1", "write_modes": {"k": "real"}}}},
            )
        self.assertIn("s2", str(error.exception))

    def test_two_full_runs_covering_both_branches_publish(self) -> None:
        graph = _skill_definition(("s1", "s2"))
        rows = [_run_row(_proof(graph), run_id="run-1"), _run_row(_proof(graph), run_id="run-2")]
        _assert_publish_with_skills(
            graph,
            rows,
            skill_nodes={
                "run-1": {"s1": {"child_run_id": "c-1", "write_modes": {"k": "real"}}},
                "run-2": {"s2": {"child_run_id": "c-2", "write_modes": {"k": "sample"}}},
            },
        )

    def test_a_read_only_skill_step_needs_no_write_evidence(self) -> None:
        graph = _skill_definition(("s1",), write_capable=False)
        _assert_publish_with_skills(graph, [_run_row(_proof(graph))], skill_nodes={"run-1": {}})

    def test_skill_node_evidence_comes_from_the_persisted_child_relation(self) -> None:
        from app.services.general_workflow_v2_service import executed_workflow_skill_nodes

        rows = [
            {
                "run_id": "c-1",
                "status": "success",
                "options_json": json.dumps({"_source": "workflow_v2", "workflow_node_id": "s1"}),
            },
            {
                # A child run from another runtime must not be attributed.
                "run_id": "c-2",
                "status": "success",
                "options_json": json.dumps({"_source": "workflow", "workflow_node_id": "s2"}),
            },
        ]
        with patch(f"{_SERVICE}.fetch_all", return_value=rows), \
             patch(
                 "app.services.managed_external_operation_executor.executed_external_write_modes",
                 return_value={"conn-1:op-1": "real"},
             ):
            executed = executed_workflow_skill_nodes(MagicMock(), "run-1")
        self.assertEqual(set(executed), {"s1"})
        self.assertEqual(executed["s1"]["child_run_id"], "c-1")
        self.assertEqual(executed["s1"]["write_modes"], {"conn-1:op-1": "real"})


class TestPublishedReferenceThroughFrozenChild(unittest.TestCase):
    """A frozen child Version keeps its operation contract protected."""

    def _published_rows(self) -> list[dict]:
        return [{
            "skill_id": "sk-1",
            "skill_version_id": "sv-1",
            "skill_config_json": None,
            "compiled_dsl_json": json.dumps(_skill_definition(("s1",))),
        }]

    def test_an_operation_reached_through_a_frozen_child_counts_as_used(self) -> None:
        from app.services.managed_external_connection_service import (
            resolve_published_operation_references,
        )

        with patch(
            "app.services.managed_external_connection_service.fetch_all",
            return_value=self._published_rows(),
        ):
            usage = resolve_published_operation_references(MagicMock())
        entries = usage.get(("conn-1", "op-1"))
        self.assertTrue(entries)
        self.assertEqual(entries[0]["kind"], "workflow_child_skill")
        self.assertEqual(entries[0]["child_skill_version_id"], "sv-child")
        self.assertEqual(entries[0]["node_id"], "s1")

    def test_the_child_publishing_a_newer_version_does_not_drop_the_protection(self) -> None:
        """The parent still runs the old exact Version, so it stays referenced.

        The scan reads the *published Workflow's frozen manifest*, not "whatever
        the child publishes today", so a child release cannot silently make the
        older Version's operation editable again.
        """

        from app.services.managed_external_connection_service import (
            resolve_published_operation_references,
        )

        rows = self._published_rows()
        # The child has since published sv-child-2 with no external binding;
        # that row is not published as a Workflow and carries no V2 definition.
        rows.append({
            "skill_id": "sk-child",
            "skill_version_id": "sv-child-2",
            "skill_config_json": json.dumps({"external_operations": []}),
            "compiled_dsl_json": None,
        })
        with patch(
            "app.services.managed_external_connection_service.fetch_all", return_value=rows,
        ):
            usage = resolve_published_operation_references(MagicMock())
        self.assertIn(("conn-1", "op-1"), usage)
        self.assertEqual(
            [item["child_skill_version_id"] for item in usage[("conn-1", "op-1")]], ["sv-child"],
        )


class TestModelSnapshotDrift(unittest.TestCase):
    def test_a_routing_change_invalidates_an_older_proof(self) -> None:
        graph = _simple_definition()
        graph["frozen_dependencies"]["model_routes"] = {"llm": {"task_name": "general_task"}}
        old = _proof(graph, resolved_model_snapshot={"used": True, "mode": "live", "model_id": "m-a"})

        with patch(
            f"{_SERVICE}.resolve_workflow_v2_model",
            return_value=(None, {"used": True, "mode": "live", "model_id": "m-b"}),
        ):
            with self.assertRaises(ValueError):
                _assert_publish(graph, [_run_row(old)])

        with patch(
            f"{_SERVICE}.resolve_workflow_v2_model",
            return_value=(None, {"used": True, "mode": "live", "model_id": "m-a"}),
        ):
            _assert_publish(graph, [_run_row(old)])

    def test_a_definition_without_llm_nodes_records_not_used(self) -> None:
        """A graph with no model step is immune to routing changes."""

        from app.services.general_workflow_v2_service import resolve_workflow_v2_model

        target, snapshot = resolve_workflow_v2_model(_simple_definition(), run_id="run-1")
        self.assertIsNone(target)
        self.assertEqual(snapshot, {"used": False})

    def test_an_llm_step_inside_an_iteration_body_still_counts(self) -> None:
        from app.services.general_workflow_v2_service import workflow_v2_uses_llm

        graph = definition(
            [
                start(),
                node("iter", "iteration", {
                    "items_ref": ref("start", "question"),
                    "max_concurrency": 1,
                    "body": {
                        "nodes": [node("body_llm", "llm", {})],
                        "edges": [],
                        "output_ref": ref("body_llm", "text"),
                    },
                }),
                output("out"),
            ],
            [],
        )
        self.assertTrue(workflow_v2_uses_llm(graph))
        self.assertFalse(workflow_v2_uses_llm(_simple_definition()))

    def test_mock_mode_is_labelled_and_carries_no_credential(self) -> None:
        from app.services.general_workflow_v2_service import resolve_workflow_v2_model

        settings = MagicMock()
        settings.llm_enabled = True
        settings.llm_mock_mode = True
        with patch("app.core.config.get_settings", return_value=settings):
            target, snapshot = resolve_workflow_v2_model(_llm_definition(), run_id="run-1")
        self.assertIsNone(target)
        self.assertEqual(snapshot, {"used": True, "mode": "mock"})

    def test_a_live_snapshot_never_contains_a_credential(self) -> None:
        from app.services.general_workflow_v2_service import resolve_workflow_v2_model

        settings = MagicMock()
        settings.llm_enabled = True
        settings.llm_mock_mode = False
        settings.llm_api_key = "super-secret-key"
        settings.model_registry_enabled = "true"
        resolved = MagicMock()
        resolved.provider_id = "p-1"
        resolved.model_id = "m-1"
        resolved.api_base_fingerprint = "fp-1"
        resolved.config_version = 7
        target = MagicMock()
        target.registry_mode = "true"
        target.task_name = "general_task"
        target.model_name = "qwen3"
        target.api_key = "super-secret-key"
        target.api_base = "https://internal.example/v1"
        target.resolved = resolved
        with patch("app.core.config.get_settings", return_value=settings), \
             patch("app.llm.registry_runtime.resolve_chat_completion_target", return_value=target):
            _, snapshot = resolve_workflow_v2_model(_llm_definition(), run_id="run-1")
        blob = json.dumps(snapshot)
        self.assertNotIn("super-secret-key", blob)
        self.assertNotIn("https://internal.example", blob)
        self.assertEqual(snapshot["provider_id"], "p-1")
        self.assertEqual(snapshot["config_version"], 7)


class TestPublishBypassRoutes(unittest.TestCase):
    """Every route that can set ``is_published = 1`` for a V2 Version."""

    def test_the_listing_route_refuses_a_v2_definition(self) -> None:
        from app.services.general_workflow_v2_service import assert_no_workflow_v2_definition

        with self.assertRaises(ValueError) as error:
            assert_no_workflow_v2_definition(
                json.dumps(_simple_definition()), caller="publish_listing",
            )
        self.assertIn("workflow_v2_publish_route_forbidden", str(error.exception))

    def test_the_package_activation_route_refuses_a_v2_definition(self) -> None:
        from app.services.general_workflow_v2_service import assert_no_workflow_v2_definition

        with self.assertRaises(ValueError):
            assert_no_workflow_v2_definition(
                _simple_definition(), caller="verified_package_activation",
            )


    def test_a_non_v2_definition_passes_every_guard(self) -> None:
        from app.services.general_workflow_v2_service import assert_no_workflow_v2_definition

        assert_no_workflow_v2_definition({"rules": []}, caller="publish_listing")
        assert_no_workflow_v2_definition(None, caller="publish_listing")
        assert_no_workflow_v2_definition(
            json.dumps({"format": "general_workflow_v1"}), caller="publish_listing",
        )

    def _bypass_row(self, definition_dict) -> dict:
        return {
            "runtime_mode": "workflow",
            "compiled_dsl_json": json.dumps(definition_dict),
            "skill_id": "sk-1",
            "owner_user_id": "owner",
            "updated_by": "owner",
            "visibility_scope": "user",
            "execution_profile": "general_flexible",
            "applicable_review_type": "",
        }

    def test_rollback_re_resolves_dependencies_and_re_matches_the_proof(self) -> None:
        """A bypass must run the *same* gate, not compare the stale hashes."""

        from app.services.skill_service import assert_workflow_v2_publish_route

        graph = _simple_definition()
        refrozen = json.loads(json.dumps(graph))
        calls: dict = {}

        def compile_v2(conn, **kwargs):
            calls["freeze"] = kwargs["freeze_dependencies"]
            return "pass", [], refrozen

        def proof_gate(conn, **kwargs):
            calls["definition"] = kwargs["workflow_definition"]
            calls["owner"] = kwargs["owner_user_id"]

        with patch(f"{_SKILL}.fetch_one", return_value=self._bypass_row(graph)), \
             patch(f"{_SERVICE}.compile_workflow_v2_for_version", side_effect=compile_v2), \
             patch(f"{_SERVICE}.assert_workflow_v2_publish_proof", side_effect=proof_gate), \
             patch(f"{_SKILL}.execute"):
            assert_workflow_v2_publish_route(
                MagicMock(), skill_id="sk-1", version_id="sv-1", caller="rollback_skill",
            )
        # Dependencies were re-frozen against live rows before matching.
        self.assertTrue(calls["freeze"])
        self.assertEqual(calls["definition"], refrozen)
        self.assertEqual(calls["owner"], "owner")

    def test_a_bypass_is_blocked_when_revalidation_fails(self) -> None:
        from app.services.skill_service import assert_workflow_v2_publish_route

        graph = _simple_definition()
        with patch(f"{_SKILL}.fetch_one", return_value=self._bypass_row(graph)), \
             patch(
                 f"{_SERVICE}.compile_workflow_v2_for_version",
                 return_value=("error", [{"message": "knowledge gone"}], graph),
             ), \
             patch(f"{_SKILL}.execute"):
            with self.assertRaises(ValueError) as error:
                assert_workflow_v2_publish_route(
                    MagicMock(), skill_id="sk-1", version_id="sv-1", caller="rollback_skill",
                )
        self.assertIn("workflow_v2_revalidation_failed", str(error.exception))

    def test_a_bypass_is_blocked_while_the_flag_is_off(self) -> None:
        """``compile_workflow_v2_for_version`` re-checks the feature flag."""

        from app.services.general_workflow_v2_service import WorkflowV2Error
        from app.services.skill_service import assert_workflow_v2_publish_route

        graph = _simple_definition()
        with patch(f"{_SKILL}.fetch_one", return_value=self._bypass_row(graph)), \
             patch(f"{_SERVICE}.workflow_v2_enabled", return_value=False), \
             patch(f"{_SKILL}.execute"):
            with self.assertRaises(WorkflowV2Error) as error:
                assert_workflow_v2_publish_route(
                    MagicMock(), skill_id="sk-1", version_id="sv-1", caller="rollback_skill",
                )
        self.assertEqual(error.exception.code, "workflow_v2_disabled")

    def test_a_v1_workflow_bypass_is_untouched(self) -> None:
        from app.services.skill_service import assert_workflow_v2_publish_route

        row = self._bypass_row({"format": "general_workflow_v1", "nodes": []})
        with patch(f"{_SKILL}.fetch_one", return_value=row), \
             patch(f"{_SERVICE}.compile_workflow_v2_for_version") as compile_v2:
            assert_workflow_v2_publish_route(
                MagicMock(), skill_id="sk-1", version_id="sv-1", caller="rollback_skill",
            )
        compile_v2.assert_not_called()

    def test_a_non_workflow_version_bypass_is_untouched(self) -> None:
        from app.services.skill_service import assert_workflow_v2_publish_route

        with patch(f"{_SKILL}.fetch_one", return_value={"runtime_mode": "default"}), \
             patch(f"{_SERVICE}.compile_workflow_v2_for_version") as compile_v2:
            assert_workflow_v2_publish_route(
                MagicMock(), skill_id="sk-1", version_id="sv-1", caller="alert_promote_to_published",
            )
        compile_v2.assert_not_called()

    def test_the_alert_promotion_route_calls_the_gate(self) -> None:
        import inspect

        from app.services.skill_normalizer import restriction

        source = inspect.getsource(restriction)
        self.assertIn("assert_workflow_v2_publish_route", source)


class TestNoProofCopyOnTheVersion(unittest.TestCase):
    def test_the_proof_is_written_to_the_run_snapshot_only(self) -> None:
        from app.services.general_workflow_v2_service import record_workflow_v2_run_proof

        writes: list[tuple] = []

        def execute(conn, sql, params=None):
            writes.append((str(sql), params))

        with patch(
            f"{_SERVICE}.fetch_one",
            return_value={"skill_version_snapshot_json": json.dumps({"skill_id": "sk-1"})},
        ), patch(f"{_SERVICE}.execute", side_effect=execute):
            record_workflow_v2_run_proof(
                MagicMock(),
                run_id="run-1",
                manifest={"external_operations": {}, "model_routes": {}},
                hashes={"execution_definition_hash": "h1"},
                run_purpose="studio_eval",
                external_write_test_mode="real",
            )
        self.assertEqual(len(writes), 1)
        sql = writes[0][0]
        self.assertIn("UPDATE general_runs", sql)
        self.assertNotIn("skill_versions", sql)
        snapshot = json.loads(writes[0][1][0])
        self.assertIn("workflow_v2_proof", snapshot)
        # The pre-existing snapshot content survives the merge.
        self.assertEqual(snapshot["skill_id"], "sk-1")


if __name__ == "__main__":
    unittest.main()
