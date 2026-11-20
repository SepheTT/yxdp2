import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import source_qa_partitions as partitions, source_qa_service as service
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services.source_qa_contract import CITATION_FORMAT_POLICY_V2, freeze
from app.services.source_qa_identity_evidence import version
from app.services.source_qa_identity_service import POLICY, Resolver
from backend.tests.unit.test_source_qa_field_identity import Evidence, document
from backend.tests.unit.test_source_qa_supplement_input_capacity import unit
from tests.support.model_targets import exact_target


def context(title, *, labels=(None, None), gaps=()):
    docs = [dict(document(doc_id, title, version=str(index)), version_label=label)
            for index, (doc_id, label) in enumerate(zip(("a", "b"), labels), 1)]
    bindings = [version(doc) for doc in docs]
    return dict(documents=docs, delivery_requirement=dict(source_identity_policy=POLICY,
                target_document_ids=["a", "b"], source_identity_bindings=bindings,
                source_identity_gaps=list(gaps)))


def output(*parts):
    return json.dumps({"kind": "answer", "parts": list(parts)}, ensure_ascii=False)


class PublicationTests(unittest.TestCase):
    def test_only_verified_role_subquestion_can_be_generated_and_published(self):
        doc = document("a", "示例胶囊-成都苑东.pdf")
        q = "成都苑东生产的示例胶囊与成都苑东持有的示例胶囊，有效期各多久？"
        resolver = Resolver([doc], Evidence({"a": {"generic_name": "示例胶囊", "manufacturer": "成都硕德",
                             "marketing_authorization_holder": "成都苑东"}}))
        req = freeze_delivery_requirement(q, [doc], source_identity_resolver=resolver)
        partition = partitions.freeze_parts({"documents": [doc], "delivery_requirement": req})
        part, = partition["parts"]
        self.assertEqual(part["subquestions"][0]["depends_on"], {"marketing_authorization_holder": "成都苑东"})
        self.assertNotIn("成都苑东生产", part["subquestions"][0]["question"])
        self.assertIn("有效期", part["subquestions"][0]["question"])
        frozen = {"source_partitions": partition, "question": q}
        sources = {"S1": {**part, "text": "有效期24个月"}}
        ctx = {"documents": [doc], "delivery_requirement": req}
        delivered_request = freeze(question=q, actor="u", session_id="s", context=ctx,
            history=[{"role": "user", "content": q}], scope={}, source_partitions=partition, target_delivery=True)
        messages, _ = service.generation_messages(delivered_request, {}, [], None, True)
        payload = json.loads(messages[-1]["content"])
        self.assertNotIn("成都苑东生产", messages[-1]["content"])
        self.assertEqual(payload["history_for_understanding_only"], [])
        self.assertEqual(payload["parts"][0]["subquestions"], part["subquestions"])
        with self.assertRaisesRegex(ValueError, "source_qa_part_dependency_unverified"):
            partitions.parse(output({"id": "D1", "body": "成都苑东生产的产品有效期24个月[S1]"}),
                             frozen, sources, {"S1"})
        answer = partitions.parse(output({"id": "D1", "body": "有效期24个月[S1]"}), frozen, sources, {"S1"})
        self.assertIn("本次在可用资料中未确认", answer["body"])
        self.assertIn("示例胶囊-成都苑东.pdf", answer["body"])

    def test_single_target_has_host_title_and_disables_self_contained(self):
        doc = document("a", "医保收费目录.pdf")
        q = "《医保收费目录.pdf》写明的计价单位是什么？"
        req = freeze_delivery_requirement(q, [doc], source_identity_resolver=Resolver([doc], Evidence({})))
        ctx = {"documents": [doc], "delivery_requirement": req}
        partition = partitions.freeze_parts(ctx)
        part, = partition["parts"]
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={},
                        source_partitions=partition, target_delivery=True)
        sources = {"S1": {**part, "text": "计价单位为次"}}
        raw = json.dumps({"kind": "answer", "basis": "self_contained", "body": "按次。"})
        with self.assertRaises(ValueError):
            service.parse_with_name_fallback(raw, sources, frozen, None, delivered={"S1"})
        accepted, _ = service.parse_with_name_fallback(output({"id": "D1", "body": "计价单位为次[S1]"}),
            sources, frozen, None, delivered={"S1"})
        self.assertTrue(accepted["body"].startswith("### 医保收费目录.pdf"))
        with self.assertRaises(ValueError):
            service.parse_with_name_fallback(output({"id": "D1", "body": "计价单位为次[S1]"}),
                sources, frozen, None, delivered=set())
    def test_selected_document_excerpt_is_literal_and_its_notice_is_program_owned(self):
        for title, pending in (("样品甲胶囊-甲厂.pdf", True), ("医保收费目录.pdf", False)):
            with self.subTest(title=title):
                doc = document("a", title)
                evidence = Evidence({})
                evidence.material_types = {"a": "drug_label" if pending else "billing_catalogue"}
                question = "这份文件写了什么？"
                requirement = freeze_delivery_requirement(question, [doc], selected_document_ids=["a"],
                    source_identity_resolver=Resolver([doc], evidence))
                frozen = {"source_partitions": partitions.freeze_parts({"documents": [doc],
                    "delivery_requirement": requirement}), "question": question}
                part, = frozen["source_partitions"]["parts"]
                self.assertTrue(part["excerpt_only"])
                sources = {"S1": {**part, "text": "此项登记为按次。"}}
                answer = partitions.parse(output({"id": "D1", "body": "此项登记为按次。[S1]"}),
                                          frozen, sources, {"S1"})
                self.assertIn("按指定文件摘录", answer["body"])
                self.assertEqual("产品身份待核" in answer["body"], pending)
                with self.assertRaisesRegex(ValueError, "source_qa_excerpt_not_verbatim"):
                    partitions.parse(output({"id": "D1", "body": "折算收费二次。[S1]"}), frozen, sources, {"S1"})
                with self.assertRaises(ValueError):
                    partitions.parse(output({"id": "D1", "body": "此项登记为按次。[S1]"}),
                                     frozen, {"S1": {**sources["S1"], "projection_id": "other"}}, {"S1"})
                table = {**sources["S1"], "source_type": "table_row", "text": "正文。本行标记关联表注：其他内容。",
                         "structural_ref": {"table_context_binding": {
                             "display": {"target_row": {"cells": [{"value": "正文。"}]}}}}}
                with self.assertRaisesRegex(ValueError, "source_qa_excerpt_not_verbatim"):
                    partitions.parse(output({"id": "D1", "body": "其他内容。[S1]"}),
                                     frozen, {"S1": table}, {"S1"})

    def test_acceptance_freezes_official_version_labels_only_for_new_identity_requests(self):
        ctx = context("示例规程")
        with patch("app.core.config.get_settings", return_value=type("Settings", (), {
                    "source_qa_field_identity_enabled": True})()), \
                patch("app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract",
                      return_value={"document_context": ctx}), \
                patch("app.services.document_source_quote_publication_service.controlled_scope_documents",
                      return_value=ctx["documents"]), \
                patch("app.services.label_qa_source_service.freeze_source", return_value=None), \
                patch.object(service, "fetch_all", side_effect=[[], [
                    {"doc_id": "a", "version_label": "2025版"}, {"doc_id": "b", "version_label": "2026版"}]]):
            frozen = service.accept_context(None, session={"session_id": "s"}, actor="u",
                                            is_admin=False, question="比较示例规程", scope={})
        self.assertEqual([p["title"] for p in frozen["source_partitions"]["parts"]],
                         ["示例规程（2025版）", "示例规程（2026版）"])

    def test_partition_attribution_across_document_types(self):
        for title, wording in (
                ("示例片说明书", "本品用于示例"),
                ("医保检查收费目录", "计价单位为次"),
                ("检验操作规程", "交接时记录标本")):
            with self.subTest(title=title):
                ctx = context(title, labels=("2025", "2026"))
                split = partitions.freeze_parts(ctx)
                frozen = {"source_partitions": split, "question": title}
                a, b = split["parts"]
                sources = {"S1": {**a, "text": wording}, "S2": {**b, "text": wording}}
                valid = partitions.parse(output({"id": "D2", "body": wording + "[S2]"},
                                               {"id": "D1", "body": wording + "[S1]"}),
                                         frozen, sources, set(sources))
                self.assertLess(valid["body"].index("2025"), valid["body"].index("2026"))
                self.assertEqual(valid["source_ids"], ["S1", "S2"])
                for forged in ({**b}, {**a, "parse_run_id": "p1-copy"}, {**a, "projection_id": "proj1-copy"}):
                    with self.assertRaises(ValueError):
                        partitions.parse(output({"id": "D1", "body": wording + "[S2]"}),
                                         frozen, {**sources, "S2": {**forged, "text": wording}}, set(sources))
                with self.assertRaises(ValueError):
                    partitions.parse(output({"id": "D1", "body": wording + "[S1]"}),
                                     frozen, sources, {"S2"})

    def test_fences_citation_list_whitespace_missing_source_and_local_annotation(self):
        ctx = context("示例资料", gaps=({"text": "用户指定的第三份资料"},))
        split = partitions.freeze_parts(ctx)
        frozen = {"source_partitions": split, "question": "比较资料",
                  "citation_format_policy": CITATION_FORMAT_POLICY_V2}
        a, b = split["parts"]
        sources = {"S1": {**a, "text": "保留记录"}, "S2": {**a, "text": "另存副本"},
                   "S3": {**b, "text": "未送达"}}
        parsed = partitions.parse("```json\n" + output({"id": " D1 ", "body":
            "### 生成标题\n保留记录及副本[S1, S2]\n另待确认"}) + "\n```",
            frozen, sources, {"S1", "S2"})
        self.assertTrue(parsed["body"].startswith("### 示例资料（资料 1）"))
        self.assertNotIn("### 生成标题", parsed["body"])
        self.assertIn("另待确认（此处依据待核对）", parsed["body"])
        self.assertIn("本次在可用资料中未确认 示例资料（资料 2）", parsed["body"])
        self.assertIn("本次在可用资料中未确认 用户指定的第三份资料", parsed["body"])
        self.assertEqual("partial", parsed["completeness"])
        self.assertEqual(["S1", "S2"], parsed["source_ids"])
        self.assertEqual(parsed, partitions.render(frozen, sources, {"S1", "S2"}, parsed["partition_answers"]))

    def test_frozen_binding_conflict_and_duplicate_or_unknown_model_part_are_rejected(self):
        ctx = context("示例资料")
        ctx["delivery_requirement"]["source_identity_bindings"][1]["projection_id"] = "wrong"
        with self.assertRaisesRegex(ValueError, "identity_mismatch"):
            partitions.freeze_parts(ctx)
        split = partitions.freeze_parts(context("示例资料"))
        model_part = {"id": "D1", "body": "内容"}
        for raw in (output(model_part, model_part), output({**model_part, "id": "D3"}),
                    '{"kind":"answer","parts":[],"parts":[]}'):
            with self.assertRaises(ValueError):
                partitions.parse(raw, {"source_partitions": split, "question": "比较"}, {}, set())

    def test_finish_rejects_modified_body_before_database_publish(self):
        ctx = context("示例资料")
        split = partitions.freeze_parts(ctx)
        frozen = freeze(session_id="s", actor="u", question="比较资料", context=ctx, scope={},
                        history=[], source_partitions=split)
        sources = {"S1": {**split["parts"][0], "text": "保留记录"}}
        parsed = partitions.parse(output({"id": "D1", "body": "保留记录[S1]"}), frozen, sources, {"S1"})
        parsed["body"] = "篡改"
        turn = {"state": "running", "dispatch_context_json": {"source_qa": frozen,
                "source_qa_execution": {"token": "t", "deadline_epoch": 10**12, "sources": sources,
                "attempts": [{"messages": [{"content": '{"sources":[{"citation":"S1"}]}'}]}]}}}
        with patch.object(service, "get_conn"), patch.object(service, "fetch_one", return_value=turn), \
                patch.object(service, "revalidate") as revalidate, patch.object(service, "execute") as execute:
            with self.assertRaisesRegex(ValueError, "publication_mismatch"):
                service.finish("id", "t", parsed)
        revalidate.assert_not_called()
        execute.assert_not_called()

    def test_generation_corrects_cross_document_citation_before_publish(self):
        ctx = context("示例检验规程")
        split = partitions.freeze_parts(ctx)
        frozen = freeze(session_id="s", actor="u", question="比较两版检验规程", context=ctx,
                        scope={}, history=[], source_partitions=split)
        a, b = split["parts"]
        units = [{**unit(1, "保留记录"), **a}, {**unit(2, "交接核对"), **b}]
        final, sent = [], []
        responses = iter([
            output({"id": "D1", "body": "交接核对[S2]"}),
            "```json\n" + output({"id": "D1", "body": "保留记录[S1]"},
                                 {"id": "D2", "body": "交接核对[S2]"}) + "\n```",
        ])

        async def stream(*_, messages, **__):
            sent.append(json.loads(messages[-1]["content"]))
            yield SimpleNamespace(type="text", data=next(responses))
            yield SimpleNamespace(type="terminal_receipt", data={"stop_reason": "stop"})

        with patch.object(service, "get_conn"), patch.object(service, "revalidate"), \
                patch.object(service, "retrieve", return_value=(units, {"reads": []})), \
                patch("app.llm.chat_stream.stream_chat_completion_to_target", side_effect=stream):
            outcome = asyncio.run(service.execute_source_qa(frozen, turn_id="turn", token="token",
                runtime_run_id="run", checkpoint_fn=lambda *args, **kwargs: None,
                finish_fn=lambda _turn, _token, answer, **kwargs: final.append((answer, kwargs)),
                resolve_target=lambda **_: exact_target(model_name="qwen3.6-35b-a3b", qwen36_thinking_mode="off")))
        self.assertEqual(outcome, {"completed": True}, final)
        self.assertEqual(len(sent), 2)
        self.assertEqual([p["citations"] for p in sent[0]["parts"]], [["S1"], ["S2"]])
        self.assertTrue(sent[1]["feedback"]["mechanical_error"])
        self.assertEqual(len(final), 1)
        self.assertEqual(final[0][0]["source_ids"], ["S1", "S2"])


class AntecedentTests(unittest.TestCase):
    def test_no_current_scope_keeps_prior_version_missing_instead_of_widening(self):
        old = context("示例片说明书")["delivery_requirement"]
        with patch("app.core.config.get_settings", return_value=type("Settings", (), {
                    "source_qa_field_identity_enabled": True})()), \
                patch("app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract",
                      return_value=None), \
                patch("app.services.label_qa_source_service.freeze_source", return_value=None), \
                patch.object(service, "previous_source_identity", return_value=old), \
                patch.object(service, "fetch_all", return_value=[]):
            frozen = service.accept_context(None, session={"session_id": "s"}, actor="u",
                                            is_admin=False, question="本品有什么限制？", scope={})
        self.assertEqual(frozen["source_partitions"]["parts"], [])
        self.assertEqual(frozen["source_partitions"]["missing"], ["上一轮指定的资料版本"])

    def test_only_immediate_previous_confirmed_versions_continue(self):
        docs = [document("x", "示例片-甲厂.pdf", version="1"), document("y", "示例片-甲厂.pdf", version="2")]
        resolver = Resolver(docs, Evidence({doc_id: {"generic_name": "示例片"} for doc_id in ("x", "y")}))
        def resolve(question, permitted=None, previous=None):
            return freeze_delivery_requirement(question, docs, selected_document_ids=permitted,
                source_identity_resolver=resolver, previous_source_identity=previous)
        previous = resolve("示例片-甲厂 说明书列出哪些内容？")
        self.assertEqual(set(previous["target_document_ids"]), {"x", "y"})
        for pronoun in ("本品", "该药", "这份说明书"):
            with self.subTest(pronoun=pronoun):
                result = resolve(pronoun + "能读到什么？", previous=previous)
                self.assertEqual(set(result["target_document_ids"]), {"x", "y"})
                self.assertEqual(result["source_identity_bindings"], [
                    {**binding, "subquestion": {"question": pronoun + "能读到什么？", "depends_on": {}}}
                    for binding in previous["source_identity_bindings"]])
                self.assertEqual(resolve(pronoun + "能读到什么？", previous={})["target_document_ids"], [])
        scoped = resolve("本品能读到什么？", permitted=["x"], previous=previous)
        self.assertEqual(scoped["target_document_ids"], ["x"])
        self.assertTrue(scoped["source_identity_gaps"])
        old_y = dict(previous["source_identity_bindings"][1], projection_id="superseded")
        drift = resolve("本品能读到什么？", previous={**previous,
                        "source_identity_bindings": [previous["source_identity_bindings"][0], old_y]})
        self.assertEqual(len(drift["target_document_ids"]), 1)
        self.assertTrue(drift["source_identity_gaps"])
        renamed = resolve("本品能读到什么？", previous={**previous,
                          "source_identity_bindings": [{**b, "document_title": "旧文件名"}
                                                      for b in previous["source_identity_bindings"]]})
        self.assertEqual(set(renamed["target_document_ids"]), {"x", "y"})
        self.assertTrue(all("file_locator" not in b["field_evidence"] for b in renamed["source_identity_bindings"]))

    def test_previous_user_message_without_source_turn_ends_antecedent(self):
        with patch.object(service, "fetch_one", return_value={"frozen": None}) as fetch:
            self.assertEqual(service.previous_source_identity(None, session_id="s", actor="u"), {})
        sql = fetch.call_args.args[1]
        self.assertIn("LEFT JOIN", sql)
        self.assertIn("ORDER BY m.seq DESC LIMIT 1", sql)


if __name__ == "__main__":
    unittest.main()
