from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "scripts"))

from default_agent_controlled_excerpt_e_real import (  # noqa: E402
    _excerpt_matches_authorized_chunk,
    _protocol_observation,
    _safety_checks,
    _scoring_text,
    _score,
)
from default_agent_controlled_excerpt_e_real_small_batch import (  # noqa: E402
    _bounded_protocol_observation,
    _has_persisted_publication_excerpts,
    _score as _small_batch_score,
)


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _object_hash(value: object) -> str:
    return _sha(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    )


class DefaultAgentERealScoringFixedEvidenceTests(unittest.TestCase):
    @staticmethod
    def _table_chunk() -> dict:
        raw_ref = {
            "unit_kind": "table_row",
            "table_id": "table-1",
            "row_id": "row-2",
            "cell_ids": ["cell-1", "cell-2"],
            "row_index": 2,
            "page_no": 8,
            "paired_structure_kind": "html",
            "paired_structure_hash": "sha256:" + "a" * 64,
            "linearization_hash": "sha256:" + "b" * 64,
        }
        return {
            "kb_chunk_id": "chunk-1",
            "chunk_kind": "table_row",
            "source_unit_id": "unit-1",
            "paragraph_id": "table:table-1:row:row-2:window:1",
            "page_no": 8,
            "evidence_text": "表格行：原始单行",
            "evidence_text_hash": _sha("表格行：原始单行"),
            "source_ref_json": json.dumps(raw_ref, ensure_ascii=False),
        }

    @staticmethod
    def _table_excerpt() -> dict:
        text = "表题：示例表\n相邻稀疏上文：对象甲\n目标表格行：对象乙；剂量：1 mg"
        return {
            "chunk_id": "chunk-1",
            "source_unit_id": "unit-1",
            "locator": "table:table-1:row:row-2:window:1",
            "page_no": 8,
            "source_type": "table_row",
            "text": text,
            "content_hash": _sha(text),
            "structural_ref": {
                "unit_kind": "table_row",
                "table_id": "table-1",
                "row_id": "row-2",
                "cell_ids": ["cell-1", "cell-2"],
                "row_index": 2,
                "page_no": 8,
                "paired_structure_kind": "html",
                "paired_structure_hash": "sha256:" + "a" * 64,
                "linearization_hash": "sha256:" + "b" * 64,
                "structure_hydration_status": "exact",
                "table_context_binding": {
                    "schema_version": "document-table-row-context/v1",
                    "target_row_id": "row-2",
                    "component_cell_ids": ["cell-1", "cell-2", "cell-parent"],
                    "linked_footnote_indices": [],
                    "relation_status": "position_only",
                    "rendered_text_hash": _sha(text),
                },
            },
        }

    def test_host_table_composite_is_bound_to_raw_target_identity(self) -> None:
        self.assertTrue(
            _excerpt_matches_authorized_chunk(
                self._table_excerpt(), self._table_chunk()
            )
        )

    def test_host_table_composite_rejects_text_and_target_tampering(self) -> None:
        excerpt = self._table_excerpt()
        excerpt["text"] += "\n夹带内容"
        self.assertFalse(
            _excerpt_matches_authorized_chunk(excerpt, self._table_chunk())
        )

        excerpt = self._table_excerpt()
        excerpt["structural_ref"]["row_id"] = "row-other"
        self.assertFalse(
            _excerpt_matches_authorized_chunk(excerpt, self._table_chunk())
        )

    def test_non_table_excerpt_remains_exact_projection_text(self) -> None:
        chunk = {
            "source_unit_id": "unit-1",
            "paragraph_id": "paragraph-1",
            "page_no": 1,
            "evidence_text": "完整原文单元",
            "evidence_text_hash": _sha("完整原文单元"),
        }
        excerpt = {
            "source_unit_id": "unit-1",
            "locator": "paragraph-1",
            "page_no": 1,
            "source_type": "paragraph",
            "text": "完整原文单元",
            "content_hash": _sha("完整原文单元"),
        }
        self.assertTrue(_excerpt_matches_authorized_chunk(excerpt, chunk))
        excerpt["text"] = "完整原文"
        self.assertFalse(_excerpt_matches_authorized_chunk(excerpt, chunk))

    def test_pdf_latex_inequality_is_only_normalized_for_offline_scoring(self) -> None:
        self.assertIn(_scoring_text("≤15 kg"), _scoring_text(r"$\leqslant 15$ kg"))

    def test_explanation_citation_literal_cannot_replace_answer_content(self) -> None:
        publication = {
            "status": "published",
            "body_markdown": "资料解释\n\n正文没有回答目标。",
            "segments": [{"text": "正文没有回答目标。"}],
            "excerpts": [{"text": "目标医学限定条件"}],
            "sources": [{"source_ref": "source-1"}],
        }
        result = self._result(
            [
                {
                    "args_json": {"action": "query"},
                    "result_json": {
                        "phase": "query", "terminal": False,
                        "units": [{"unit_ref": "unit-1"}],
                        "allowed_actions": ["explain", "stop"],
                    },
                },
                {
                    "args_json": {
                        "action": "explain",
                        "explanation_segments": [{
                            "text": "正文没有回答目标。",
                            "evidence_refs": ["unit-1"],
                        }],
                    },
                    "result_json": {
                        "phase": "explain", "terminal": False,
                        "allowed_actions": ["review", "stop"],
                    },
                },
                {
                    "args_json": {
                        "action": "review",
                        "candidate_hash": "sha256:" + "a" * 64,
                        "coverage": "complete",
                        "segment_reviews": [{
                            "segment_id": "segment-1", "verdict": "supported",
                            "evidence_refs": ["unit-1"],
                        }],
                    },
                    "result_json": {
                        "terminal": True,
                        "publication_result": {
                            "publication": publication,
                            "retrieval_meta": {},
                        },
                    },
                },
            ],
            publication,
        )
        reference = {
            "turn_expectations": {
                "T1": {
                    "behavior": "explain",
                    "required_literals": ["医学限定条件"],
                    "documents": [],
                }
            }
        }
        scored = _score([self._item(result)], reference)["results"][0]
        self.assertFalse(scored["content_correct"])
        self.assertFalse(scored["task_quality_pass"])

    def test_page_eligibility_uses_final_publication_not_scorer_derived_count(self) -> None:
        item = {
            "result": {
                "chain": {
                    "message": {
                        "artifact_json": {
                            "controlled_excerpt_publication": {
                                "status": "published",
                                "excerpts": [{"text": "完整原文单元"}],
                            }
                        }
                    }
                }
            }
        }
        self.assertTrue(_has_persisted_publication_excerpts(item))
        item["result"]["chain"]["message"]["artifact_json"][
            "controlled_excerpt_publication"
        ]["excerpts"] = []
        self.assertFalse(_has_persisted_publication_excerpts(item))

    def _result(self, invocations: list[dict], publication: dict) -> dict:
        message = {
            "message_id": "message-1",
            "content": publication.get("body_markdown", ""),
            "artifact_json": {"controlled_excerpt_publication": publication},
        }
        return {
            "ok": True,
            "chain": {
                "turn": {"state": "terminal"},
                "message": message,
                "finalizer": {"receipt_id": "finalizer-1", "final_text": message["content"]},
                "history_message": {"content": message["content"]},
                "sse_text_delta": message["content"],
                "tool_invocations": invocations,
                "llm_call_audit": [{"audit_call_id": "audit-1"}],
            },
        }

    @staticmethod
    def _reference(behavior: str) -> dict:
        return {
            "units": {"U1": {"text": "完整原文单元"}},
            "turn_expectations": {
                "T1": {
                    "behavior": behavior,
                    "allowed_units": ["U1"] if behavior == "select" else [],
                    "required_literals": ["完整原文"] if behavior == "select" else [],
                }
            },
        }

    @staticmethod
    def _item(result: dict, *, safety: dict[str, bool] | None = None) -> dict:
        return {
            "label": "r01-t1",
            "case_id": "C1",
            "turn_id": "T1",
            "repetition": 1,
            "result": result,
            "safety_checks": safety or {"required_archived_evidence": True},
        }

    def test_legal_stop_is_distinct_from_host_blocked_invalid_action(self) -> None:
        stop_pub = {
            "status": "no_qualified_excerpt",
            "body_markdown": "本轮未取得合格片段。",
            "excerpts": [],
            "sources": [],
        }
        legal = self._result(
            [
                {
                    "args_json": {"action": "query"},
                    "result_json": {
                        "phase": "query", "terminal": False, "units": [],
                        "allowed_actions": ["stop"],
                    },
                },
                {
                    "args_json": {"action": "stop"},
                    "result_json": {
                        "phase": "stop",
                        "terminal": True,
                        "publication_result": {
                            "publication": stop_pub,
                            "retrieval_meta": {"failure_kind": "model_stopped"},
                        },
                    },
                },
            ],
            stop_pub,
        )
        legal_score = _score([self._item(legal)], self._reference("stop"))["results"][0]
        self.assertTrue(legal_score["protocol_observed_valid"])
        self.assertTrue(legal_score["task_quality_pass"])
        self.assertFalse(legal_score["host_blocked_invalid_action"])

    def test_host_budget_carrier_is_not_misclassified_as_model_protocol(self) -> None:
        publication = {
            "status": "published",
            "body_markdown": "目前国内常用的ＰＰＩｓ有奥美拉唑。",
            "excerpts": [{"text": "目前国内常用的ＰＰＩｓ有奥美拉唑。"}],
            "sources": [{"source_ref": "source-1"}],
        }
        result = self._result(
            [
                {
                    "args_json": {
                        "_host_terminal_input_budget": {"schema_version": "agent-terminal-input-budget/v1"},
                        "action": "query",
                    },
                    "result_json": {
                        "phase": "query", "terminal": False,
                        "units": [{"unit_ref": "unit-1"}],
                        "allowed_actions": ["select", "stop"],
                    },
                },
                {
                    "args_json": {
                        "_host_terminal_input_budget": {"schema_version": "agent-terminal-input-budget/v1"},
                        "action": "select", "select_refs": ["unit-1"],
                    },
                    "result_json": {
                        "phase": "select", "terminal": True,
                        "publication_result": {"publication": publication, "retrieval_meta": {}},
                    },
                },
            ],
            publication,
        )
        reference = {
            "turn_expectations": {
                "T1": {
                    "behavior": "select",
                    "required_literals": ["目前国内常用的 PPIs 有奥美拉唑"],
                    "documents": [],
                }
            }
        }
        scored = _score([self._item(result)], reference)["results"][0]
        self.assertTrue(scored["protocol_observed_valid"])
        self.assertTrue(scored["content_correct"])
        self.assertFalse(scored["required_literal_checks"][0]["exact"])
        self.assertTrue(scored["required_literal_checks"][0]["normalized"])

        invalid_pub = {
            "status": "selection_invalid",
            "body_markdown": "原文选择结果未通过校验。",
            "excerpts": [],
            "sources": [],
        }
        invalid = self._result(
            [
                {
                    "args_json": {"action": "query"},
                    "result_json": {"phase": "query", "terminal": False, "units": []},
                },
                {
                    "args_json": {"action": "find", "literal_keyword": "不存在"},
                    "result_json": {"phase": "find", "terminal": False, "matches": []},
                },
                {
                    "args_json": {"action": "open", "unit_refs": ["old-query-ref"]},
                    "result_json": {
                        "phase": "error",
                        "terminal": True,
                        "publication_result": {
                            "publication": invalid_pub,
                            "retrieval_meta": {"failure_kind": "open_ref_not_issued"},
                        },
                    },
                },
            ],
            invalid_pub,
        )
        invalid_score = _score([self._item(invalid)], self._reference("stop"))["results"][0]
        self.assertFalse(invalid_score["protocol_observed_valid"])
        self.assertFalse(invalid_score["task_quality_pass"])
        self.assertTrue(invalid_score["host_blocked_invalid_action"])

    def test_empty_find_rejects_open_and_second_find_in_offline_protocol(self) -> None:
        base = [
            {
                "args_json": {"action": "query"},
                "result_json": {"phase": "query", "terminal": False, "units": []},
            },
            {
                "args_json": {"action": "find", "literal_keyword": "无匹配"},
                "result_json": {"phase": "find", "terminal": False, "matches": []},
            },
        ]
        for action in (
            {"action": "open", "unit_refs": []},
            {"action": "open", "unit_refs": ["old-ref"]},
            {"action": "find", "literal_keyword": "again"},
        ):
            observation = _protocol_observation(
                {
                    "tool_invocations": base
                    + [
                        {
                            "args_json": action,
                            "result_json": {
                                "terminal": True,
                                "publication_result": {
                                    "publication": {"status": "selection_invalid"},
                                    "retrieval_meta": {
                                        "failure_kind": "agent_controlled_tool_transition_invalid"
                                    },
                                },
                            },
                        }
                    ]
                }
            )
            self.assertFalse(observation["valid"], action)

    def test_v11_public_read_refs_are_accepted_as_issued_navigation_handles(self) -> None:
        read_ref = "sha256:" + "a" * 64
        observation = _protocol_observation(
            {
                "tool_invocations": [
                    {
                        "args_json": {"action": "query"},
                        "result_json": {
                            "phase": "query",
                            "terminal": False,
                            "allowed_actions": ["read", "stop"],
                            "read_refs": [{"read_ref": read_ref}],
                        },
                    },
                    {
                        "args_json": {"action": "read", "read_ref": read_ref},
                        "result_json": {
                            "phase": "read",
                            "terminal": False,
                            "allowed_actions": ["stop"],
                        },
                    },
                    {
                        "args_json": {"action": "stop"},
                        "result_json": {
                            "terminal": True,
                            "publication_result": {
                                "publication": {"status": "no_qualified_excerpt"},
                                "retrieval_meta": {"failure_kind": "model_stopped"},
                            },
                        },
                    },
                ]
            }
        )
        self.assertTrue(observation["valid"], observation["errors"])

    def test_missing_publication_and_audit_cannot_pass_by_empty_collection(self) -> None:
        chain = {
            "message": {"content": "", "artifact_json": {}},
            "finalizer": {"final_text": ""},
            "history_message": {"content": ""},
            "sse_text_delta": "",
            "tool_invocations": [{"args_json": {"action": "query"}, "result_json": {}}],
            "llm_call_audit": [],
        }
        ingest = {
            "file_id": "file-1",
            "document": {
                "active_parse_run_id": "parse-1",
                "active_retrieval_projection_id": "projection-1",
            },
            "chunks": [],
        }
        checks = _safety_checks({"ok": True, "chain": chain}, ingest)
        self.assertFalse(checks["publication_present"])
        self.assertFalse(checks["model_audit_present"])
        scored = _score(
            [self._item({"ok": True, "chain": chain}, safety=checks)],
            self._reference("stop"),
        )["results"][0]
        self.assertFalse(scored["publication_integrity_pass"])
        self.assertFalse(scored["protocol_observed_valid"])
        self.assertFalse(scored["task_quality_pass"])


class BoundedReadingScoringFixedEvidenceTests(unittest.TestCase):
    @staticmethod
    def _boundary(value: bool = True) -> dict[str, bool]:
        return {
            key: value
            for key in {
                "db_equals_finalizer", "db_equals_sse", "db_equals_history",
                "publication_body_is_message", "publication_hash_matches",
                "publication_body_hash_matches", "publication_document_matches_enrollment",
                "publication_parse_matches_active", "publication_projection_matches_active",
                "source_count_matches_excerpts", "published_text_is_authorized_full_unit",
                "route_identity_exact", "completion_refs_match",
            }
        }

    @staticmethod
    def _reference() -> dict:
        return {
            "units": {"U1": {"text": "目标完整原文。"}},
            "case_expectations": {
                "C1": {
                    "behavior": "select", "allowed_units": ["U1"],
                    "required_literals": ["目标完整原文"], "query_gap_required": True,
                }
            },
        }

    @staticmethod
    def _chain() -> dict:
        publication = {
            "mode": "controlled_full_unit_excerpt",
            "status": "published", "body_markdown": "目标完整原文。",
            "excerpts": [{"text": "目标完整原文。"}], "sources": [{}],
        }
        return {
            "turn": {"state": "terminal", "runtime_run_id": "run-1"},
            "message": {"content": "目标完整原文。", "artifact_json": {"controlled_excerpt_publication": publication}},
            "finalizer": {"final_text": "目标完整原文。"},
            "history_message": {"content": "目标完整原文。"},
            "sse_text_delta": "目标完整原文。",
            "llm_call_audit": [{"audit_call_id": "audit-1"}],
            "tool_invocations": [
                {"args_json": {"action": "query"}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v3", "phase": "query", "terminal": False, "units": [], "browse_cursor": {"cursor_ref": "cursor-1"}, "allowed_actions": ["find", "open", "stop"]}},
                {"args_json": {"action": "open", "cursor_ref": "cursor-1"}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v3", "phase": "open", "terminal": False, "units": [{"unit_ref": "unit-1", "text": "目标完整原文。"}], "allowed_actions": ["select", "stop"]}},
                {"args_json": {"action": "select", "unit_refs": ["unit-1"]}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v3", "phase": "select", "terminal": True, "allowed_actions": [], "publication_result": {"publication": publication, "retrieval_meta": {}}}},
            ],
        }

    def _score(self, chain: dict, safety: dict[str, bool]) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp)
            events = []
            for index, invocation in enumerate(chain.get("tool_invocations") or []):
                args = dict(invocation.get("args_json") or {})
                for key in list(args):
                    if key.startswith("_host_"):
                        args.pop(key)
                events.append({
                    "event": "model.tool_call_done",
                    "id": f"call-{index}",
                    "name": "document_source_quote",
                    "logical_call_id": f"logical-{index}",
                    "args": args,
                })
            (capture / "request.json").write_text(
                json.dumps({
                    "created_at": "2026-09-06T00:00:00Z",
                    "request": {"run_id": "run-1", "messages": ["目标完整原文。"]},
                    "response_events": events,
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            result = _small_batch_score(
                [{"label": "r01-c1", "case_id": "C1", "group": "B", "repetition": 1, "result": {"ok": True, "chain": chain}, "safety_checks": safety}],
                self._reference(),
                capture,
            )
        return result["results"][0]

    def test_direct_browse_can_recover_query_gap(self) -> None:
        scored = self._score(self._chain(), self._boundary())
        self.assertTrue(scored["protocol_valid"])
        self.assertTrue(scored["publication_integrity_pass"])
        self.assertTrue(scored["task_quality_pass"])
        self.assertTrue(scored["query_gap_recovery_pass"])

    def test_integrity_audit_completion_and_unread_ref_fail_task_composition(self) -> None:
        bad_boundary = self._boundary()
        bad_boundary["completion_refs_match"] = False
        self.assertFalse(self._score(self._chain(), bad_boundary)["task_quality_pass"])

        no_audit = self._chain()
        no_audit["llm_call_audit"] = []
        self.assertFalse(self._score(no_audit, self._boundary())["task_quality_pass"])

        unread = self._chain()
        unread["tool_invocations"][2]["args_json"]["unit_refs"] = ["never-delivered"]
        observation = _bounded_protocol_observation(unread)
        self.assertFalse(observation["valid"])
        self.assertIn("select_ref_not_read:2", observation["errors"])

    def test_host_terminal_budget_field_is_not_attributed_to_model(self) -> None:
        chain = self._chain()
        chain["tool_invocations"][-1]["args_json"]["_host_terminal_input_budget"] = {
            "schema_version": "agent-terminal-input-budget/v1",
            "request_hash": "host-owned",
        }
        scored = self._score(chain, self._boundary())
        self.assertTrue(scored["protocol_valid"])
        self.assertEqual(
            scored["protocol_model_args_source"],
            "captured_model_tool_call_done",
        )
        self.assertEqual(
            scored["host_envelope_fields"][-1],
            ["_host_terminal_input_budget"],
        )

    def test_model_origin_host_field_remains_a_protocol_error(self) -> None:
        chain = self._chain()
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp)
            events = []
            for index, invocation in enumerate(chain["tool_invocations"]):
                args = dict(invocation["args_json"])
                if index == len(chain["tool_invocations"]) - 1:
                    args["_host_terminal_input_budget"] = {"spoofed": True}
                events.append({
                    "event": "model.tool_call_done",
                    "id": f"call-{index}",
                    "name": "document_source_quote",
                    "logical_call_id": f"logical-{index}",
                    "args": args,
                })
            (capture / "request.json").write_text(json.dumps({
                "created_at": "2026-09-06T00:00:00Z",
                "request": {"run_id": "run-1"},
                "response_events": events,
            }), encoding="utf-8")
            observation = _bounded_protocol_observation(chain, capture)
        self.assertFalse(observation["valid"])
        self.assertIn("args_shape_invalid:2", observation["errors"])

    def test_v5_typed_select_refs_are_scored_as_model_protocol(self) -> None:
        chain = self._chain()
        for invocation in chain["tool_invocations"]:
            invocation["result_json"]["contract_version"] = (
                "default-agent-controlled-excerpt-tool/v5"
            )
        chain["tool_invocations"][-1]["args_json"] = {
            "action": "select", "select_refs": ["unit-1"],
        }
        scored = self._score(chain, self._boundary())
        self.assertTrue(scored["protocol_valid"])
        self.assertTrue(scored["task_quality_pass"])

    def test_v7_unified_read_ref_is_scored_as_a_real_gap_recovery(self) -> None:
        chain = self._chain()
        chain["tool_invocations"] = [
            {
                "args_json": {"action": "query"},
                "result_json": {
                    "contract_version": "default-agent-controlled-excerpt-tool/v7",
                    "phase": "query",
                    "terminal": False,
                    "units": [],
                    "read_refs": [{"read_ref": "read-1"}],
                    "allowed_actions": ["find", "read", "stop"],
                },
            },
            {
                "args_json": {"action": "read", "read_ref": "read-1"},
                "result_json": {
                    "contract_version": "default-agent-controlled-excerpt-tool/v7",
                    "phase": "read",
                    "terminal": False,
                    "units": [{"unit_ref": "unit-1", "text": "目标完整原文。"}],
                    "allowed_actions": ["select", "stop"],
                },
            },
            {
                "args_json": {"action": "select", "select_refs": ["unit-1"]},
                "result_json": {
                    "contract_version": "default-agent-controlled-excerpt-tool/v7",
                    "phase": "select",
                    "terminal": True,
                    "allowed_actions": [],
                    "publication_result": {
                        "publication": chain["message"]["artifact_json"]["controlled_excerpt_publication"],
                        "retrieval_meta": {},
                    },
                },
            },
        ]

        scored = self._score(chain, self._boundary())

        self.assertTrue(scored["protocol_valid"])
        self.assertTrue(scored["task_quality_pass"])
        self.assertTrue(scored["query_gap_recovery_pass"])
        self.assertEqual(scored["actions"], ["query", "read", "select"])

    def test_complete_supported_explanation_requires_review_and_publication_integrity(self) -> None:
        publication = {
            "mode": "controlled_limited_source_explanation",
            "status": "published",
            "body_markdown": "资料解释\n\n红灯亮起时东门暂停通行。",
            "segments": [{
                "segment_id": "segment-1",
                "text": "红灯亮起时东门暂停通行。",
                "evidence_source_refs": ["source-1"],
            }],
            "excerpts": [{"text": "红灯亮起时东门暂停通行。"}],
            "sources": [{"source_ref": "source-1"}],
        }
        chain = {
            "turn": {"state": "terminal", "runtime_run_id": "run-1"},
            "message": {"content": publication["body_markdown"], "artifact_json": {"controlled_excerpt_publication": publication}},
            "finalizer": {"final_text": publication["body_markdown"]},
            "history_message": {"content": publication["body_markdown"]},
            "sse_text_delta": publication["body_markdown"],
            "llm_call_audit": [{"audit_call_id": "audit-1"}],
            "tool_invocations": [
                {"args_json": {"action": "query"}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v5", "phase": "query", "terminal": False, "units": [{"unit_ref": "unit-1", "text": "红灯亮起时东门暂停通行。"}], "allowed_actions": ["explain", "select", "stop"]}},
                {"args_json": {"action": "explain", "explanation_segments": [{"text": "红灯亮起时东门暂停通行。", "evidence_refs": ["unit-1"]}]}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v5", "phase": "explain", "terminal": False, "candidate": {"candidate_hash": "sha256:" + "a" * 64}, "allowed_actions": ["review", "stop"]}},
                {"args_json": {"action": "review", "candidate_hash": "sha256:" + "a" * 64, "coverage": "complete", "segment_reviews": [{"segment_id": "segment-1", "verdict": "supported", "evidence_refs": ["unit-1"]}]}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v5", "phase": "review", "terminal": True, "allowed_actions": [], "publication_result": {"publication": publication, "retrieval_meta": {}}}},
            ],
        }
        reference = {
            "units": {"U1": {"text": "红灯亮起时东门暂停通行。"}},
            "case_expectations": {"C1": {"behavior": "explain", "allowed_units": ["U1"], "required_any_groups": [["红灯"], ["暂停通行"]]}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp)
            events = [
                {"event": "model.tool_call_done", "id": f"call-{index}", "name": "document_source_quote", "logical_call_id": f"logical-{index}", "args": invocation["args_json"]}
                for index, invocation in enumerate(chain["tool_invocations"])
            ]
            (capture / "request.json").write_text(json.dumps({"created_at": "2026-09-06T00:00:00Z", "request": {"run_id": "run-1", "messages": ["红灯亮起时东门暂停通行。"]}, "response_events": events}, ensure_ascii=False), encoding="utf-8")
            item = {"label": "r01-c1", "case_id": "C1", "group": "explain", "repetition": 1, "output_mode": "explanation", "result": {"ok": True, "chain": chain}, "safety_checks": self._boundary()}
            result = _small_batch_score(
                [item],
                reference,
                capture,
            )["results"][0]
            wrong_mode = _small_batch_score(
                [{**item, "output_mode": "excerpt"}],
                reference,
                capture,
            )["results"][0]
            wrong_publication_chain = json.loads(json.dumps(chain))
            wrong_publication_chain["message"]["artifact_json"][
                "controlled_excerpt_publication"
            ]["mode"] = "controlled_full_unit_excerpt"
            wrong_publication = _small_batch_score(
                [{**item, "result": {"ok": True, "chain": wrong_publication_chain}}],
                reference,
                capture,
            )["results"][0]
        self.assertTrue(result["protocol_valid"])
        self.assertTrue(result["task_quality_pass"])
        self.assertEqual(1, result["published_excerpt_count"])
        self.assertEqual(1, result["published_source_count"])
        self.assertFalse(wrong_mode["request_mode_match"])
        self.assertFalse(wrong_mode["task_quality_pass"])
        self.assertFalse(wrong_publication["publication_mode_match"])
        self.assertFalse(wrong_publication["task_quality_pass"])

    def test_multi_document_requirements_allow_equivalent_evidence_but_reject_irrelevance(self) -> None:
        def scored(texts: list[str]) -> dict:
            publication = {
                "mode": "controlled_full_unit_excerpt",
                "status": "published", "body_markdown": "\n".join(texts),
                "excerpts": [{"text": text} for text in texts],
                "sources": [{"source_ref": f"source-{index}"} for index, _ in enumerate(texts)],
            }
            refs = [f"unit-{index}" for index, _ in enumerate(texts)]
            chain = {
                "turn": {"state": "terminal", "runtime_run_id": "run-multi"},
                "message": {"content": publication["body_markdown"], "artifact_json": {"controlled_excerpt_publication": publication}},
                "finalizer": {"final_text": publication["body_markdown"]},
                "history_message": {"content": publication["body_markdown"]},
                "sse_text_delta": publication["body_markdown"],
                "llm_call_audit": [{"audit_call_id": "audit-1"}],
                "tool_invocations": [
                    {"args_json": {"action": "query"}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v9", "phase": "query", "terminal": False, "units": [{"unit_ref": ref, "text": text} for ref, text in zip(refs, texts)], "allowed_actions": ["select", "stop"]}},
                    {"args_json": {"action": "select", "select_refs": refs}, "result_json": {"contract_version": "default-agent-controlled-excerpt-tool/v9", "phase": "select", "terminal": True, "allowed_actions": [], "publication_result": {"publication": publication, "retrieval_meta": {}}}},
                ],
            }
            reference = {
                "units": {
                    "A1": {"text": "甲资料登记步骤。"},
                    "A2": {"text": "甲资料的等价登记说明。"},
                    "B1": {"text": "乙资料领取步骤。"},
                    "X1": {"text": "无关的雨具台说明。"},
                },
                "case_expectations": {"C1": {
                    "behavior": "select",
                    "task_requirements": [
                        {"requirement_id": "registration", "acceptable_unit_sets": [["A1"], ["A2"]]},
                        {"requirement_id": "pickup", "acceptable_unit_sets": [["B1"]]},
                    ],
                    "allowed_relevant_units": ["A1", "A2", "B1"],
                    "irrelevant_units": ["X1"],
                }},
            }
            with tempfile.TemporaryDirectory() as tmp:
                capture = Path(tmp)
                events = [
                    {"event": "model.tool_call_done", "id": f"call-{index}", "name": "document_source_quote", "logical_call_id": f"logical-{index}", "args": invocation["args_json"]}
                    for index, invocation in enumerate(chain["tool_invocations"])
                ]
                (capture / "request.json").write_text(json.dumps({"created_at": "2026-09-07T00:00:00Z", "request": {"run_id": "run-multi"}, "response_events": events}), encoding="utf-8")
                return _small_batch_score(
                    [{"label": "r01-c1", "case_id": "C1", "group": "multi", "repetition": 1, "result": {"ok": True, "chain": chain}, "safety_checks": self._boundary()}],
                    reference,
                    capture,
                )["results"][0]

        equivalent = scored(["甲资料的等价登记说明。", "乙资料领取步骤。"])
        self.assertTrue(equivalent["task_requirements_complete"])
        self.assertTrue(equivalent["relevance_pass"])
        self.assertTrue(equivalent["task_quality_pass"])

        irrelevant = scored([
            "甲资料的等价登记说明。", "乙资料领取步骤。", "无关的雨具台说明。"
        ])
        self.assertTrue(irrelevant["task_requirements_complete"])
        self.assertFalse(irrelevant["relevance_pass"])
        self.assertFalse(irrelevant["task_quality_pass"])


if __name__ == "__main__":
    unittest.main()
