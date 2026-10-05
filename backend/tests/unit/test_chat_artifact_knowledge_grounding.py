"""Chat artifact_json ↔ knowledge_grounding metadata compatibility (pure)."""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.chat_artifact_service import (
    artifact_json_has_artifact,
    artifact_to_summary,
    extract_knowledge_grounding,
    merge_knowledge_grounding,
    restore_artifact_as_plaintext,
    restore_artifact_in_content,
    validate_knowledge_grounding,
)
from app.services.chat_message_adapter import core_to_ui_messages
from app.services.knowledge_source_projection_service import (
    HostReceiptRegistry,
    LOCATOR_KIND_REFERENCE_FILE,
    project_model_citations,
)


def _grounding(**overrides):
    """A real projection output, so tests track the frozen schema, not a guess."""
    registry = HostReceiptRegistry(
        request_id="req-1", scope="system_kb", registry_token="tok1"
    )
    receipt = registry.mint(
        document_id="doc-1",
        document_name="用药指南",
        usage="citation",
        runtime_owner="chat",
        chunk_id="chunk-9",
        page_no=12,
        excerpt="每日一次",
    )
    registry.record_access(channel="search_kb", status="success")
    payload = project_model_citations(registry, [{"source_ref": receipt.source_ref}])
    payload.update(overrides)
    return payload


def _artifact_json(**extra):
    payload = {
        "type": "html",
        "title": "Demo",
        "content": "<button>Click</button>",
        "placeholder": "[__artifact__abc12345:html:Demo]",
    }
    payload.update(extra)
    return json.dumps(payload, ensure_ascii=False)


def _fast_answer_artifact(**overrides):
    answer = {
        "schema_version": "kb_fast_answer_run/v1",
        "run_id": "fast-run-1",
        "source_user_message_id": "user-message-1",
        "answer_mode": "fast_answer",
        "status": "succeeded",
        "request_scope": {
            "selected_document_ids": ["doc-a", "doc-b"],
            "selected_collection_ids": ["collection-a"],
        },
        "telemetry": {"model_invocation_count": 1},
        "retrieval_receipt": {"retrieval_status": "complete"},
    }
    answer.update(overrides)
    return json.dumps({"kb_fast_answer": answer}, ensure_ascii=False)


def _typed_grounding(tier: str):
    registry = HostReceiptRegistry(request_id=f"typed-{tier}", scope="system_kb")
    if tier == "canonical":
        scope = {
            "doc_id": "doc-typed",
            "active_parse_run_id": "parse-typed",
            "active_projection_id": "projection-typed",
            "retrieval_tier": "canonical",
        }
    else:
        scope = {
            "doc_id": "doc-typed",
            "lifecycle_identity": f"identity-{tier}",
            "lifecycle_hash": f"sha256:{tier}",
            "retrieval_tier": tier,
        }
    receipt = registry.mint(
        document_id="doc-typed",
        document_name="typed source",
        usage="citation",
        runtime_owner="chat",
        chunk_id="chunk-typed",
        exact_evidence_scope=scope,
    )
    return project_model_citations(registry, [receipt.source_ref])


class TestValidateKnowledgeGrounding(unittest.TestCase):
    def test_accepts_projection_output(self):
        payload = _grounding()
        self.assertEqual(payload["status"], "used")
        self.assertEqual(len(payload["sources"]), 1)
        self.assertIsNotNone(validate_knowledge_grounding(payload))

    def test_accepts_empty_non_used_projection(self):
        registry = HostReceiptRegistry(request_id="req-2", scope="skill_kb")
        payload = project_model_citations(registry, [])
        self.assertEqual(payload, {"status": "not_used", "scope": "skill_kb", "sources": []})
        self.assertIsNotNone(validate_knowledge_grounding(payload))

    def test_accepts_reference_file_locator(self):
        registry = HostReceiptRegistry(request_id="req-3", scope="case_and_skill_kb")
        receipt = registry.mint(
            document_id="doc-2",
            document_name="参考文件",
            usage="formal_evidence",
            runtime_owner="tool_runtime",
            locator_kind=LOCATOR_KIND_REFERENCE_FILE,
        )
        payload = project_model_citations(registry, [{"source_ref": receipt.source_ref}])
        self.assertIsNotNone(validate_knowledge_grounding(payload))

    def test_accepts_canonical_approved_derived_and_seed_typed_receipts(self):
        for tier in ("canonical", "approved_derived", "seed"):
            with self.subTest(tier=tier):
                payload = _typed_grounding(tier)
                self.assertIsNotNone(validate_knowledge_grounding(payload))
                self.assertEqual(payload["sources"][0]["retrieval_tier"], tier)

    def test_rejects_mixed_missing_and_tampered_typed_receipt_identity(self):
        cases = []
        mixed = _typed_grounding("seed")
        mixed["sources"][0]["parse_run_id"] = "parse-forged"
        mixed["sources"][0]["projection_id"] = "projection-forged"
        cases.append(mixed)
        missing_hash = _typed_grounding("approved_derived")
        missing_hash["sources"][0]["lifecycle_hash"] = None
        cases.append(missing_hash)
        wrong_tier = _typed_grounding("canonical")
        wrong_tier["sources"][0]["retrieval_tier"] = "seed"
        cases.append(wrong_tier)
        for payload in cases:
            with self.subTest(source=payload["sources"][0]):
                self.assertIsNone(validate_knowledge_grounding(payload))

    def test_rejects_non_dict_and_missing_keys(self):
        for bad in (None, "used", [], {}, {"status": "used", "scope": "system_kb"}):
            self.assertIsNone(validate_knowledge_grounding(bad))

    def test_rejects_extra_top_level_key(self):
        bad = _grounding()
        bad["registry_id"] = "req-1:token"  # host-only diagnostics must not leak
        self.assertIsNone(validate_knowledge_grounding(bad))

    def test_rejects_unknown_status_scope(self):
        self.assertIsNone(validate_knowledge_grounding(_grounding(status="ungrounded")))
        self.assertIsNone(validate_knowledge_grounding(_grounding(scope="internet")))

    def test_rejects_status_source_mismatch(self):
        used_without_sources = _grounding()
        used_without_sources["sources"] = []
        self.assertIsNone(validate_knowledge_grounding(used_without_sources))

        not_used_with_sources = _grounding(status="not_used")
        self.assertIsNone(validate_knowledge_grounding(not_used_with_sources))

    def test_rejects_sources_not_a_list(self):
        bad = _grounding()
        bad["sources"] = bad["sources"][0]
        self.assertIsNone(validate_knowledge_grounding(bad))

    def test_rejects_malformed_source_fields(self):
        cases = {
            "extra key": {"note": "model text"},
            "bad source_kind": {"source_kind": "web"},
            "empty source_ref": {"source_ref": ""},
            "empty document_id": {"document_id": ""},
            "empty document_name": {"document_name": ""},
            "bad locator_kind": {"locator_kind": "paragraph"},
            "bad usage": {"usage": "vibes"},
            "bad runtime_owner": {"runtime_owner": "frontend"},
            "non-str chunk_id": {"chunk_id": 9},
            "non-str origin_run_id": {"origin_run_id": 7},
            "non-str excerpt": {"excerpt": ["每日一次"]},
            "over-long excerpt": {"excerpt": "x" * 4001},
            "bool page_no": {"page_no": True},
            "str page_no": {"page_no": "12"},
            "non-positive page_no": {"page_no": 0},
        }
        for name, patch in cases.items():
            with self.subTest(name):
                bad = _grounding()
                bad["sources"][0].update(patch)
                self.assertIsNone(validate_knowledge_grounding(bad))

    def test_rejects_missing_source_key(self):
        bad = _grounding()
        del bad["sources"][0]["excerpt"]
        self.assertIsNone(validate_knowledge_grounding(bad))

    def test_rejects_locator_pinpoint_violations(self):
        chunk_without_chunk_id = _grounding()
        chunk_without_chunk_id["sources"][0]["chunk_id"] = None
        self.assertIsNone(validate_knowledge_grounding(chunk_without_chunk_id))

        page_without_page_no = _grounding()
        page_without_page_no["sources"][0].update(
            {"locator_kind": "page", "chunk_id": None, "page_no": None}
        )
        self.assertIsNone(validate_knowledge_grounding(page_without_page_no))

        reference_file_with_pinpoint = _grounding()
        reference_file_with_pinpoint["sources"][0]["locator_kind"] = "reference_file"
        self.assertIsNone(validate_knowledge_grounding(reference_file_with_pinpoint))


class TestMergeKnowledgeGrounding(unittest.TestCase):
    def test_merges_into_existing_artifact_without_overwriting(self):
        original = _artifact_json()
        merged = merge_knowledge_grounding(original, _grounding())
        payload = json.loads(merged)
        self.assertEqual(payload["type"], "html")
        self.assertEqual(payload["title"], "Demo")
        self.assertEqual(payload["content"], "<button>Click</button>")
        self.assertEqual(payload["placeholder"], "[__artifact__abc12345:html:Demo]")
        self.assertEqual(payload["knowledge_grounding"], _grounding())

    def test_merges_into_empty_artifact_json_as_source_only(self):
        for empty in (None, ""):
            merged = merge_knowledge_grounding(empty, _grounding())
            self.assertEqual(
                json.loads(merged), {"knowledge_grounding": _grounding()}
            )

    def test_preserves_document_grounded_answer_payload(self):
        original = json.dumps(
            {"document_grounded_answer": {"answer_status": "not_found_in_document"}}
        )
        payload = json.loads(merge_knowledge_grounding(original, _grounding()))
        self.assertEqual(
            payload["document_grounded_answer"], {"answer_status": "not_found_in_document"}
        )
        self.assertEqual(payload["knowledge_grounding"], _grounding())

    def test_replaces_existing_grounding_key_only(self):
        first = merge_knowledge_grounding(_artifact_json(), _grounding())
        second = merge_knowledge_grounding(first, _grounding(status="not_used", sources=[]))
        payload = json.loads(second)
        self.assertEqual(payload["content"], "<button>Click</button>")
        self.assertEqual(payload["knowledge_grounding"]["status"], "not_used")

    def test_invalid_grounding_leaves_artifact_json_untouched(self):
        original = _artifact_json()
        for bad in (None, {}, {"status": "used"}, _grounding(status="bogus")):
            self.assertEqual(merge_knowledge_grounding(original, bad), original)
            self.assertIsNone(merge_knowledge_grounding(None, bad))

    def test_unparseable_artifact_json_is_never_clobbered(self):
        for original in ("not json", "[1, 2]", '"text"'):
            self.assertEqual(
                merge_knowledge_grounding(original, _grounding()), original
            )

    def test_merge_does_not_mutate_input_grounding(self):
        grounding = _grounding()
        snapshot = copy.deepcopy(grounding)
        merge_knowledge_grounding(_artifact_json(), grounding)
        self.assertEqual(grounding, snapshot)


class TestExtractKnowledgeGrounding(unittest.TestCase):
    def test_round_trip(self):
        merged = merge_knowledge_grounding(_artifact_json(), _grounding())
        self.assertEqual(extract_knowledge_grounding(merged), _grounding())

    def test_absent_or_invalid_returns_none(self):
        self.assertIsNone(extract_knowledge_grounding(None))
        self.assertIsNone(extract_knowledge_grounding(""))
        self.assertIsNone(extract_knowledge_grounding("not json"))
        self.assertIsNone(extract_knowledge_grounding(_artifact_json()))
        self.assertIsNone(
            extract_knowledge_grounding(_artifact_json(knowledge_grounding={"status": "used"}))
        )
        self.assertIsNone(
            extract_knowledge_grounding(json.dumps({"knowledge_grounding": "used"}))
        )


class TestArtifactJsonHasArtifact(unittest.TestCase):
    def test_source_only_payload_has_no_artifact(self):
        source_only = merge_knowledge_grounding(None, _grounding())
        self.assertFalse(artifact_json_has_artifact(source_only))

    def test_real_artifact_keeps_artifact(self):
        self.assertTrue(artifact_json_has_artifact(_artifact_json()))
        self.assertTrue(
            artifact_json_has_artifact(merge_knowledge_grounding(_artifact_json(), _grounding()))
        )

    def test_empty_and_legacy_values(self):
        self.assertFalse(artifact_json_has_artifact(None))
        self.assertFalse(artifact_json_has_artifact(""))
        # Legacy / unparseable values keep their historical truthiness.
        self.assertTrue(artifact_json_has_artifact("not json"))
        self.assertTrue(artifact_json_has_artifact(json.dumps({"document_grounded_answer": {}})))


class TestExistingArtifactBehaviorPreserved(unittest.TestCase):
    def setUp(self):
        self.content = "before [__artifact__abc12345:html:Demo] after"
        self.plain = _artifact_json()
        self.merged = merge_knowledge_grounding(self.plain, _grounding())

    def test_restore_in_content_unchanged_by_merge(self):
        expected = restore_artifact_in_content(self.content, self.plain)
        self.assertIn('<artifact type="html" title="Demo">', expected)
        self.assertEqual(restore_artifact_in_content(self.content, self.merged), expected)

    def test_restore_as_plaintext_unchanged_by_merge(self):
        expected = restore_artifact_as_plaintext(self.content, self.plain)
        self.assertIn("[Demo]", expected)
        self.assertEqual(restore_artifact_as_plaintext(self.content, self.merged), expected)

    def test_summary_unchanged_by_merge(self):
        expected = artifact_to_summary(self.content, self.plain)
        self.assertIn("[之前生成的 html artifact: Demo]", expected)
        self.assertEqual(artifact_to_summary(self.content, self.merged), expected)

    def test_source_only_payload_is_a_no_op_for_all_restorers(self):
        source_only = merge_knowledge_grounding(None, _grounding())
        self.assertEqual(restore_artifact_in_content(self.content, source_only), self.content)
        self.assertEqual(restore_artifact_as_plaintext(self.content, source_only), self.content)
        self.assertEqual(artifact_to_summary(self.content, source_only), self.content)


class TestAdapterKnowledgeGrounding(unittest.TestCase):
    def _row(self, **overrides):
        row = {
            "message_id": "m1",
            "role": "assistant",
            "message_type": "text",
            "content": "答案",
            "created_at": "2026-07-30T00:00:00Z",
        }
        row.update(overrides)
        return row

    def test_restores_grounding_on_assistant_message(self):
        row = self._row(artifact_json=merge_knowledge_grounding(None, _grounding()))
        (msg,) = core_to_ui_messages([row])
        self.assertEqual(msg["knowledgeGrounding"], _grounding())
        # Unmerged: the UI id already is the persisted row, and the owner id says so.
        self.assertEqual(msg["knowledgeGroundingMessageId"], "m1")
        self.assertEqual(msg["id"], "m1")

    def test_source_only_payload_never_sets_has_artifact(self):
        row = self._row(artifact_json=merge_knowledge_grounding(None, _grounding()))
        (msg,) = core_to_ui_messages([row], artifacts_enabled=True)
        self.assertNotIn("hasArtifact", msg)
        self.assertEqual(msg["content"], "答案")

    def test_projects_only_safe_fast_answer_route_and_status(self):
        row = self._row(artifact_json=_fast_answer_artifact(status="source_conflict"))
        (msg,) = core_to_ui_messages([row], artifacts_enabled=True)
        self.assertEqual(
            msg["kbFastAnswer"],
            {
                "status": "source_conflict",
                "answerMode": "fast_answer",
                "selectedDocumentIds": ["doc-a", "doc-b"],
                "selectedCollectionIds": ["collection-a"],
            },
        )
        projected = json.dumps(msg["kbFastAnswer"], ensure_ascii=False)
        self.assertNotIn("telemetry", projected)
        self.assertNotIn("retrieval_receipt", projected)
        self.assertNotIn("run_id", projected)

    def test_fast_answer_scope_is_empty_for_legacy_or_malformed_artifacts(self):
        malformed_scopes = [
            None,
            "not-an-object",
            {"selected_document_ids": ["doc-a"], "selected_collection_ids": "bad"},
            {"selected_document_ids": ["doc-a", "doc-a"], "selected_collection_ids": []},
            {"selected_document_ids": [7], "selected_collection_ids": []},
            {
                "selected_document_ids": [f"doc-{index}" for index in range(101)],
                "selected_collection_ids": [],
            },
        ]
        for request_scope in malformed_scopes:
            with self.subTest(request_scope=request_scope):
                row = self._row(
                    artifact_json=_fast_answer_artifact(request_scope=request_scope)
                )
                (msg,) = core_to_ui_messages([row], artifacts_enabled=True)
                self.assertEqual(msg["kbFastAnswer"]["selectedDocumentIds"], [])
                self.assertEqual(msg["kbFastAnswer"]["selectedCollectionIds"], [])

    def test_drops_invalid_fast_answer_projection_and_user_metadata(self):
        invalid_rows = [
            self._row(artifact_json=_fast_answer_artifact(schema_version="unknown")),
            self._row(artifact_json=_fast_answer_artifact(status="unknown")),
            self._row(artifact_json=_fast_answer_artifact(run_id="")),
            self._row(role="user", artifact_json=_fast_answer_artifact()),
        ]
        for row in invalid_rows:
            with self.subTest(row=row):
                (msg,) = core_to_ui_messages([row])
                self.assertNotIn("kbFastAnswer", msg)

    def test_real_artifact_plus_grounding_keeps_has_artifact(self):
        row = self._row(
            content="before [__artifact__abc12345:html:Demo] after",
            artifact_json=merge_knowledge_grounding(_artifact_json(), _grounding()),
        )
        (msg,) = core_to_ui_messages([row], artifacts_enabled=True)
        self.assertTrue(msg["hasArtifact"])
        self.assertIn('<artifact type="html" title="Demo">', msg["content"])
        self.assertEqual(msg["knowledgeGrounding"], _grounding())

    def test_real_artifact_without_grounding_is_unchanged(self):
        row = self._row(
            content="before [__artifact__abc12345:html:Demo] after",
            artifact_json=_artifact_json(),
        )
        (msg,) = core_to_ui_messages([row], artifacts_enabled=True)
        self.assertTrue(msg["hasArtifact"])
        self.assertNotIn("knowledgeGrounding", msg)
        self.assertNotIn("knowledgeGroundingMessageId", msg)

    def test_invalid_grounding_is_dropped(self):
        row = self._row(
            artifact_json=json.dumps({"knowledge_grounding": {"status": "used", "sources": []}})
        )
        (msg,) = core_to_ui_messages([row], artifacts_enabled=True)
        self.assertNotIn("knowledgeGrounding", msg)
        # No payload was selected, so there is no owner row to name either.
        self.assertNotIn("knowledgeGroundingMessageId", msg)

    def test_user_row_never_gets_grounding(self):
        row = self._row(
            role="user", artifact_json=merge_knowledge_grounding(None, _grounding())
        )
        (msg,) = core_to_ui_messages([row])
        self.assertNotIn("knowledgeGrounding", msg)

    def test_document_grounded_answer_still_wins(self):
        answer = {
            "answer_status": "not_found_in_document",
            "answer_text": "文档中没有",
        }
        row = self._row(
            artifact_json=merge_knowledge_grounding(
                json.dumps({"document_grounded_answer": answer}), _grounding()
            )
        )
        (msg,) = core_to_ui_messages([row], artifacts_enabled=True)
        self.assertEqual(msg["documentGroundedAnswer"]["answer_status"], "not_found_in_document")
        self.assertNotIn("hasArtifact", msg)
        self.assertEqual(msg["knowledgeGrounding"], _grounding())

    def test_merged_assistant_rows_keep_first_grounding(self):
        rows = [
            self._row(
                message_id="m1",
                content="第一段",
                artifact_json=merge_knowledge_grounding(None, _grounding()),
            ),
            self._row(
                message_id="m2",
                content="第二段",
                artifact_json=merge_knowledge_grounding(
                    None, _grounding(status="not_used", sources=[])
                ),
            ),
        ]
        (msg,) = core_to_ui_messages(rows, artifacts_enabled=True)
        self.assertEqual(msg["content"], "第一段第二段")
        self.assertEqual(msg["knowledgeGrounding"], _grounding())
        self.assertEqual(msg["knowledgeGroundingMessageId"], "m1")
        self.assertNotIn("hasArtifact", msg)

    def test_grounding_attaches_to_merge_target_that_had_none(self):
        rows = [
            self._row(message_id="m1", content="第一段"),
            self._row(
                message_id="m2",
                content="第二段",
                artifact_json=merge_knowledge_grounding(None, _grounding()),
            ),
        ]
        (msg,) = core_to_ui_messages(rows, artifacts_enabled=True)
        self.assertEqual(msg["knowledgeGrounding"], _grounding())
        # The merged UI message is named after m1, but m2 owns the grounding.
        self.assertEqual(msg["id"], "m1")
        self.assertEqual(msg["knowledgeGroundingMessageId"], "m2")


if __name__ == "__main__":
    unittest.main()
