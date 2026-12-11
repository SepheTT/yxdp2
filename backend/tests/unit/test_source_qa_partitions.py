import asyncio
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import source_qa_partitions as partitions, source_qa_service as service
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services.source_qa_contract import CITATION_FORMAT_POLICY_V2, freeze
from app.services.source_qa_identity_evidence import version
from app.services.document_retrieval_projection_service import chunk_text_hash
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


def publish_fixture(frozen, sources, delivered, answer, *, table_result=None):
    turn = {"state": "running", "chat_session_id": frozen["chat_session_id"], "client_message_id": "c", "runtime_session_id": "r",
            "dispatch_context_json": {"source_qa": frozen, "runtime_run_id": "run",
                "source_qa_execution": {"token": "t", "deadline_epoch": 10**12, "sources": sources,
                    "table_result": table_result,
                    "attempts": [{"messages": [{"content": json.dumps({"sources": [
                        {"citation": ref} for ref in delivered]})}]}]}}}
    owner = {"user_id": frozen["actor_user_id"], "runtime_lifecycle_state": "open"}
    with patch.object(service, "get_conn"), patch.object(service, "fetch_one", side_effect=[turn, owner]), \
            patch.object(service, "revalidate"), patch.object(service, "execute"), \
            patch("app.services.agent_runtime_chat_adapter._insert_message") as insert:
        service.finish("id", "t", answer)
    return insert.call_args.kwargs["content"], turn["dispatch_context_json"]["source_qa_execution"]["result"]["completeness"]


class PublicationTests(unittest.TestCase):
    def test_identity_notices_and_wrong_product_are_published_from_frozen_metadata(self):
        near = document("a", "柴银颗粒-8g-鲁南厚普制药有限公司.pdf")
        wrong = document("b", "阿奇霉素胶囊-华北制药.pdf")
        for docs in ([near, wrong], [wrong]):
            with self.subTest(documents=docs):
                question = "查阅" + "以及".join(f"《{doc['document_title']}》" for doc in docs) + "，分别回答有效期。"
                evidence = Evidence({"a": {"generic_name": "柴根颗粒"}, "b": {"generic_name": "磷酸奥司他韦胶囊"}})
                requirement = freeze_delivery_requirement(question, docs, source_identity_resolver=Resolver(docs, evidence))
                ctx = {"documents": docs, "delivery_requirement": requirement}
                split = partitions.freeze_parts(ctx, question=question)
                frozen = freeze(question=question, actor="u", session_id="s", context=ctx, history=[], scope={},
                                source_partitions=split)
                sources = {"S1": {**version(near), "text": "有效期：24个月。"}} if near in docs else {}
                parts = [{"id": "D1", "body": "有效期24个月[S1]"}] if sources else []
                answer = (partitions.parse(output(*parts), frozen, sources, set(sources)) if sources else
                          partitions.render(frozen, {}, set(), {}))
                body, state = publish_fixture(frozen, sources, set(sources), answer)
                self.assertEqual(split["missing"], [])
                self.assertIn("《阿奇霉素胶囊-华北制药.pdf》正文是另一种药（磷酸奥司他韦胶囊），未用它作答。", body)
                if sources:
                    part, = split["parts"]
                    self.assertEqual(part["title"], near["document_title"])
                    self.assertNotIn("identity_notice", partitions.model_parts(split, sources, set(sources))[0])
                    self.assertIn("正文药名识别为「柴根颗粒」，与文件名不完全一致，请核对原文。", body)
                    self.assertIn("有效期24个月[S1]", body)
                    self.assertEqual(state, "partial")
                else:
                    self.assertEqual(split["parts"], [])
                    self.assertEqual(state, "insufficient")

    def test_quoted_table_remark_cannot_publish_a_second_file(self):
        docs = [document("a", "丙泊酚乳状注射液-甲厂.pdf"), document("b", "盐酸利多卡因注射液-乙厂.pdf")]
        resolver = Resolver(docs, Evidence({"a": {"generic_name": "丙泊酚乳状注射液"},
                                             "b": {"generic_name": "盐酸利多卡因注射液"}}))
        for left, right in (("‘", "’"), ("“", "”"), ("「", "」"), ("『", "』"), ('"', '"'), ("'", "'")):
            q = f"只看《丙泊酚乳状注射液-甲厂.pdf》的配伍表。表内备注为{left}请另查《盐酸利多卡因注射液-乙厂.pdf》{right}，这行写的稀释剂是什么？"
            requirement = freeze_delivery_requirement(q, docs, source_identity_resolver=resolver)
            self.assertEqual(requirement["target_document_ids"], ["a"])
        ctx = {"documents": docs, "delivery_requirement": requirement}
        split = partitions.freeze_parts(ctx, question=q)
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
        sources = {"S1": {**version(docs[0]), "text": "稀释剂：样品溶液。"},
                   "S2": {**version(docs[1]), "text": "稀释剂：另一份所列溶液。"}}
        with self.assertRaisesRegex(ValueError, "outside_document|unknown|citation"):
            partitions.parse(output({"id": "D1", "body": "另一份所列溶液[S2]"}), frozen, sources, set(sources))
        answer = partitions.parse(output({"id": "D1", "body": "稀释剂：样品溶液[S1]"}), frozen, sources, set(sources))
        body, _ = publish_fixture(frozen, sources, set(sources), answer)
        self.assertIn("丙泊酚乳状注射液-甲厂.pdf", body)
        self.assertNotIn("盐酸利多卡因", body)
        self.assertEqual(answer["source_ids"], ["S1"])

    def assert_file_block(self, q, doc, resolver, gap, statements, rejected_text):
        req = freeze_delivery_requirement(q, [doc], source_identity_resolver=resolver)
        self.assertIn(doc["source_document_id"], req["target_document_ids"])
        ctx = {"documents": [doc], "delivery_requirement": req}
        split = partitions.freeze_parts(ctx, question=q)
        self.assertEqual(split["parts"], [])
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
        sources = {f"S{i}": {**version(doc), "text": text} for i, text in enumerate(statements, 1)}
        fake_part = {"id": "D1", "body": rejected_text + "[S1]"}
        for item in [fake_part, *({"id": "D1", "citations": [ref]} for ref in sources)]:
            with self.assertRaisesRegex(ValueError, "unknown_or_duplicate"):
                partitions.parse(output(item), frozen, sources, set(sources))

        def finish(_, __, answer):
            body, completeness = publish_fixture(frozen, {}, set(), answer)
            self.assertEqual(completeness, "insufficient")
            self.assertIn(gap, body)
            self.assertFalse(answer["source_ids"])
            for text in statements:
                self.assertNotIn(text, body)
            self.assertNotIn(rejected_text, body)

        def no_model():
            self.fail("an empty partition must publish before model resolution")

        result = asyncio.run(service.execute_source_qa(frozen, turn_id="t", token="tok", runtime_run_id="run",
                              checkpoint_fn=lambda *args, **kwargs: None, finish_fn=finish, resolve_target=no_model))
        self.assertEqual(result, {"completed": True})

    def test_file_block_covers_independent_storage_and_all_specification_selections(self):
        doc = document("a", "样品注射液-甲厂.pdf")
        q = "只看皮下注射制剂。样品注射液的规格是多少？另查《样品注射液-甲厂.pdf》的贮藏条件。"
        resolver = Resolver([doc], Evidence({"a": {"generic_name": "样品注射液", "route": "静脉输注"}}))
        self.assert_file_block(q, doc, resolver, "皮下注射",
                               ("规格：400mg。", "贮藏：密封保存。", "贮藏：密封保存。\n规格：400mg。"),
                               "密封保存。[S2] 皮下注射的规格为400mg。")

    def test_only_verified_role_subquestion_can_be_generated_and_published(self):
        doc = document("a", "示例胶囊-成都苑东.pdf")
        resolver = Resolver([doc], Evidence({"a": {"generic_name": "示例胶囊", "manufacturer": "成都硕德",
                                                  "marketing_authorization_holder": "成都苑东"}}))
        for q in ("成都苑东生产的示例胶囊与成都苑东持有的示例胶囊，有效期各多久？",
                  "我想看示例胶囊两个版本的有效期，一个由成都苑东生产，另一个由成都苑东持有。",
                  "只看成都苑东生产的示例胶囊，有效期多久？另查《示例胶囊-成都苑东.pdf》的贮藏条件。"):
            with self.subTest(q=q):
                self.assert_file_block(q, doc, resolver, "成都苑东生产的示例胶囊",
                                       ("有效期24个月。", "贮藏：密封保存。"), "生产企业为成都苑东，有效期24个月。")

    def test_role_pairs_in_separate_version_phrases_do_not_share_a_fact(self):
        doc = document("a", "示例胶囊-成都苑东.pdf")
        q = "我想看示例胶囊两个版本的有效期，一个由成都苑东生产，另一个由成都苑东持有。"
        resolver = Resolver([doc], Evidence({"a": {"generic_name": "示例胶囊", "manufacturer": "成都苑东",
                                                   "marketing_authorization_holder": "成都苑东"}}))
        req = freeze_delivery_requirement(q, [doc], source_identity_resolver=resolver)
        self.assertEqual(req["target_document_ids"], [])
        self.assertEqual(len(req["source_identity_gaps"]), 2)

    def test_file_block_leaves_an_independent_file_publishable(self):
        ctx = context("示例检验规程.pdf", gaps=({"text": "资料 A 所需版次", "identity_fields_requested": {"edition": "简化版"},
                                                 "candidate_document_ids": ["a"]},))
        q = "核对甲乙两份检验规程的样品保存条件。"
        split = partitions.freeze_parts(ctx, question=q)
        part, = split["parts"]
        self.assertEqual(part["doc_id"], "b")
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
        sources = {"S1": {**part, "text": "样品冷藏。"}}
        answer = partitions.parse(output({"id": "D1", "body": "样品冷藏。[S1]"}), frozen, sources, {"S1"})
        body, state = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertEqual(state, "partial")
        self.assertIn("样品冷藏。[S1]", body)
        self.assertIn("本次在可用资料中未确认 资料 A 所需版次", body)

    def test_quoted_route_value_can_limit_a_source_but_table_remark_cannot(self):
        doc = document("a", "达雷妥尤单抗注射液-甲厂.pdf")
        resolver = Resolver([doc], Evidence({"a": {"generic_name": "达雷妥尤单抗注射液", "route": "静脉输注"}}))
        limited = "只看“皮下注射版”。达雷妥尤单抗注射液的规格是多少？"
        remark = "只看《达雷妥尤单抗注射液-甲厂.pdf》。表内备注是“另查皮下注射版”，本文件的贮藏条件是什么？"
        for q, blocked in ((limited, True), (remark, False)):
            req = freeze_delivery_requirement(q, [doc], source_identity_resolver=resolver)
            ctx = {"documents": [doc], "delivery_requirement": req}
            split = partitions.freeze_parts(ctx, question=q)
            frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
            if blocked:
                self.assertEqual(req["source_identity_gaps"][0]["identity_fields_requested"], {"route": "皮下注射"})
                self.assertEqual(split["parts"], [])
                sources = {"S1": {**version(doc), "text": "本品规格为400mg。"}}
                with self.assertRaisesRegex(ValueError, "unknown_or_duplicate"):
                    partitions.parse(output({"id": "D1", "body": "本品规格为400mg。[S1]"}), frozen, sources, {"S1"})
                answer = partitions.parse(output(), frozen, {}, set())
                body, state = publish_fixture(frozen, {}, set(), answer)
                self.assertEqual(state, "insufficient")
                self.assertIn("皮下注射", body)
                self.assertNotIn("400mg", body)
            else:
                self.assertEqual(req["target_document_ids"], ["a"])
                self.assertFalse(req["source_identity_gaps"])
                sources = {"S1": {**version(doc), "text": "贮藏：密封保存。"}}
                answer = partitions.parse(output({"id": "D1", "body": "贮藏：密封保存。[S1]"}), frozen, sources, {"S1"})
                body, state = publish_fixture(frozen, sources, {"S1"}, answer)
                self.assertEqual(state, "answered")
                self.assertIn("贮藏：密封保存。", body)
                self.assertNotIn("未确认", body)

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

    def test_single_billing_catalogue_table_filter_reuses_complete_readback(self):
        from pathlib import Path
        from app.services.document_source_reading_service import DocumentSourceReadingError, ReadingBudget
        from app.services.document_table_result_service import table_plan

        fixture = json.loads((Path(__file__).parents[1] / "fixtures/table-result-ppi.json").read_text())
        ir, projection = fixture["ir"], fixture["projection"]
        table = ir["tables"][0]
        table_id = table["table_id"]
        table["caption"], table["footnote"] = ["表1 计价目录"], []
        cells = {c["cell_id"]: c for c in ir["table_cells"]}
        for slot in table["slot_map"]:
            r, c = slot["row_index"], slot["column_index"]
            if c <= 2:
                slot["text"] = (["项目", "计价单位"][c - 1] if r == 1 else
                                f"目录项目{r}" if c == 1 else "次" if r in {2, 7} else "天")
                slot["cell_value_state"] = "source_value"
                cells[slot["cell_id"]]["text"] = slot["text"]
        doc = {**document("a", "医保收费目录.pdf"), "parse_run_id": ir["parse_run_id"],
               "retrieval_projection_id": projection["projection_id"]}
        request = {"kind": "table", "source": "S1", "column": "计价单位", "equals": "次", "output_column": "项目"}
        selection = {k: request[k] for k in ("column", "equals", "output_column")}
        visible = {"S1"}
        for premise in ("计价单位为次的所有等级发生率", "所有计价单位为次的项目", "计价单位为次的所有项目"):
            with self.subTest(premise=premise):
                q = f"列出《医保收费目录.pdf》表1中{premise}"
                req = freeze_delivery_requirement(q, [doc], source_identity_resolver=Resolver([doc], Evidence({})))
                req["source_identity_bindings"][0]["identity_notice"] = "回放用核对标注"
                ctx = {"documents": [doc], "delivery_requirement": req}
                split = partitions.freeze_parts(ctx, question=q, resolve_table=lambda *_: {"table_ids": [table_id]})
                frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
                part, = split["parts"]
                if "所有等级" in premise:
                    self.assertTrue(part.get("selection_only"))
                    self.assertFalse(part.get("table_filter_required"))
                    continue
                self.assertTrue(part.get("table_filter_required"))
                plan = table_plan(ir, projection, table_id, {**selection, "unit_ref": "unit:seed"})
                units = [{**unit(i + 1, c["chunk_id"]), **part, "source_type": "table_row", "chunk_id": c["chunk_id"],
                          "structural_ref": {"table_id": table_id, "row_id": c["source_ref"]["row_id"]}}
                         for i, c in enumerate(plan["chunks"])]
                sources = {}
                service.admit_units(frozen, sources, units[:1])
                self.assertEqual(partitions.parse(json.dumps(request), frozen, sources, visible), request)
                prose = partitions.parse(output({"id": "D1", "body": "目录项目2[S1]", "completeness": "answered"}),
                                         frozen, sources, visible)
                prose_body, prose_status = publish_fixture(frozen, sources, visible, prose)
                self.assertEqual(prose_status, "partial")
                self.assertIn("目录项目2[S1]", prose_body)
                self.assertIn("本次未按整表逐行核对，可能不完整", prose_body)
                with self.assertRaisesRegex(ValueError, "part_shape"):
                    partitions.parse(output({"id": "D1", "citations": ["S1"]}), frozen, sources, visible)
                plan["selection"]["unit_ref"] = sources["S1"]["candidate_id"]
                plan.update(complete=True, delivered_chunk_ids=[u["chunk_id"] for u in units], table_group_ids=[table_id])
                with patch.object(service, "get_conn"), patch.object(service, "checkpoint") as save, \
                     patch("app.services.document_table_result_service.read_table", return_value=(plan, units)):
                    answer = service.table_answer("t", "tok", frozen, request, sources, ReadingBudget(), time.monotonic() + 60,
                                                  delivered=visible)
                body, state = publish_fixture(frozen, sources, visible, answer, table_result=save.call_args.kwargs["table_result"])
                self.assertEqual(answer["source_ids"], ["S2", "S7"])
                self.assertEqual(state, "answered")
                self.assertIn("### 医保收费目录.pdf", body)
                self.assertIn("回放用核对标注。", body)
                self.assertIn("目录项目2、目录项目7", body)
                self.assertEqual(partitions.render_table(frozen, sources, visible, "S1", save.call_args.kwargs["table_result"]), answer)
        old_partition = {k: v for k, v in split.items() if k != "table_filter_policy"}
        with self.assertRaisesRegex(ValueError, "source_qa_parts_shape"):
            partitions.parse(json.dumps(request), {**frozen, "source_partitions": old_partition}, sources, visible)
        with self.assertRaisesRegex(ValueError, "seed_not_delivered"):
            partitions.parse(json.dumps(request), frozen, sources, set())
        with self.assertRaisesRegex(ValueError, "seed_outside_part"):
            partitions.parse(json.dumps(request), frozen,
                {"S1": {**sources["S1"], "projection_id": "nearby"}}, visible)
        with self.assertRaisesRegex(ValueError, "readback_members"):
            partitions.render_table(frozen, {**sources, "S7": {**sources["S7"], "structural_ref": {"table_id": "other"}}},
                                    visible, "S1", plan)
        with self.assertRaisesRegex(DocumentSourceReadingError, "delivery_incomplete"):
            partitions.render_table(frozen, sources, visible, "S1", {**plan, "complete": False})
        table_group = [table_id, "continuation"]
        with_continuation = {**frozen, "source_partitions": {**split, "parts": [{**part, "table_binding": {"table_ids": table_group}}]}}
        partial = partitions.render_table(with_continuation, sources, visible, "S1",
                                           {**plan, "table_group_ids": table_group, "physical_pages": [1]})
        self.assertEqual(partial["completeness"], "partial")
        self.assertIn("第 1 页", partial["body"])
        self.assertNotIn("全部项目", partial["body"])

    def test_named_table_binding_controls_ordinary_publication(self):
        doc = dict(document("a", "医保收费目录.pdf"), document_ir_hash="ir")
        q = "请给我《医保收费目录.pdf》表1中计价单位为次的全部项目"
        req = freeze_delivery_requirement(q, [doc], source_identity_resolver=Resolver([doc], Evidence({})))
        ctx = {"documents": [doc], "delivery_requirement": req}
        ir = {"ir_hash": "ir", "parse_run_id": doc["parse_run_id"], "source_file_sha256": doc["source_file_sha256"],
              "tables": [{"table_id": "outpatient", "caption": ["表1 门诊"]}, {"table_id": "inpatient", "caption": ["表2 住院"]}]}
        with patch("app.services.document_ir_repository_service.load_document_ir_view", return_value={"document_ir": ir}), \
                patch("app.services.document_retrieval_projection_service.resolve_table_continuations", return_value=ir):
            split = partitions.freeze_parts(ctx, question=q, resolve_table=lambda doc, selector: partitions.resolve_document_table(None, doc, selector))
        part, = split["parts"]
        self.assertEqual(part["table_binding"], {"table_ids": ["outpatient"]})
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
        sources = {f"S{i}": {**part, "source_type": "table_row", "structural_ref": {"table_id": table_id}, "text": text}
                   for i, (table_id, text) in enumerate((("outpatient", "门诊甲项"), ("inpatient", "住院丙项")), 1)}
        self.assertTrue(part["table_filter_required"])
        for body in ("住院丙项[S2]", "门诊甲项[S1]、住院丙项[S2]", "全部项目只有门诊甲项[S1]"):
            prose = partitions.parse(output({"id": "D1", "body": body}), frozen, sources, set(sources))
            published, state = publish_fixture(frozen, sources, set(sources), prose)
            self.assertEqual(state, "partial")
            self.assertIn(body, published)
            self.assertIn("本次未按整表逐行核对，可能不完整", published)
            self.assertEqual("所引内容不在题中所说的表内" in published, "[S2]" in body)
        answer = partitions.parse(output(), frozen, sources, set(sources))
        body, completeness = publish_fixture(frozen, sources, set(sources), answer)
        self.assertNotIn("甲项", body)
        self.assertNotIn("丙项", body)
        self.assertEqual(completeness, "insufficient")

    def test_table_number_can_bind_unmatched_title_but_not_conflicting_title(self):
        doc = dict(document("a", "医保收费目录.pdf"), document_ir_hash="ir")
        ir = {"ir_hash": "ir", "parse_run_id": doc["parse_run_id"], "source_file_sha256": doc["source_file_sha256"],
              "tables": [{"table_id": "outpatient", "caption": ["表1 门诊项目"]},
                         {"table_id": "inpatient", "caption": ["表2 住院项目"]}]}
        for title, expected in (("门诊的项目", "answered"), ("住院项目", "insufficient")):
            q = f"《医保收费目录.pdf》表1，表题《{title}》，甲项计价单位是什么？"
            req = freeze_delivery_requirement(q, [doc], source_identity_resolver=Resolver([doc], Evidence({})))
            ctx = {"documents": [doc], "delivery_requirement": req}
            with patch("app.services.document_ir_repository_service.load_document_ir_view", return_value={"document_ir": ir}), \
                    patch("app.services.document_retrieval_projection_service.resolve_table_continuations", return_value=ir):
                split = partitions.freeze_parts(ctx, question=q,
                    resolve_table=lambda doc, selector: partitions.resolve_document_table(None, doc, selector))
            p, = split["parts"]
            frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
            sources = {f"S{i}": {**p, "source_type": "table_row", "structural_ref": {"table_id": key,
                "table_context_binding": {"display": {"target_row": {"cells": [{"label": "项目", "value": value},
                    {"label": "计价单位", "value": "次"}]}}}}, "text": value}
                for i, (key, value) in enumerate((("outpatient", "门诊甲项"), ("inpatient", "住院丙项")), 1)}
            if expected == "answered":
                self.assertTrue(p["selection_only"])
                self.assertIn("表1 门诊项目", p["title"])
                sources["S2"]["structural_ref"]["table_context_binding"]["display"]["captions"] = ["表2 住院项目"]
                off_table = partitions.parse(output({"id": "D1", "citations": ["S2"]}), frozen, sources, set(sources))
                off_table_body, off_table_state = publish_fixture(frozen, sources, set(sources), off_table)
                self.assertEqual(off_table_state, "partial")
                self.assertIn("住院丙项", off_table_body)
                self.assertIn("表2《住院项目》；题中所说的表1", off_table_body)
                answer = partitions.parse(output({"id": "D1", "citations": ["S1"]}), frozen, sources, set(sources))
            else:
                self.assertTrue(p["table_binding"]["clarification"].endswith("ambiguous"))
                answer = partitions.parse(output({"id": "D1", "body": "住院丙项[S2]"}), frozen, sources, set(sources))
            body, completeness = publish_fixture(frozen, sources, set(sources), answer)
            self.assertEqual(completeness, expected)
            self.assertNotIn("住院丙项", body)
            self.assertNotIn("未按整表筛选", body)
            self.assertIn("门诊甲项" if expected == "answered" else "请补充表题", body)

    def test_bound_table_keeps_rows_when_an_unverified_note_is_selected(self):
        doc = document("a", "医保收费目录.pdf")
        q = "《医保收费目录.pdf》表1中的计价单位和说明是什么？"
        req = freeze_delivery_requirement(q, [doc], source_identity_resolver=Resolver([doc], Evidence({})))
        ctx = {"documents": [doc], "delivery_requirement": req}
        split = partitions.freeze_parts(ctx, question=q,
            resolve_table=lambda *_: {"table_ids": ["outpatient"], "explanation_blocks": ["verified"]})
        part, = split["parts"]
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
        row = {**version(doc), "source_type": "table_row", "structural_ref": {"table_id": "outpatient",
            "table_context_binding": {"display": {"target_row": {"cells": [{"label": "计价单位", "value": "次"}]}}}}}
        sources = {
            "S1": row,
            "S2": {**version(doc), "source_type": "table_footnote", "text": "关联未核实的表注。",
                   "source_identity": {"section_path_json": ["其他事项"]}},
            "S3": {**row, "structural_ref": {"table_id": "inpatient"}},
            "S4": {**version(doc), "source_type": "paragraph", "paragraph_id": "block:verified:window:1",
                   "text": "说明：按实际登记。", "source_identity": {"complete_excerpt_window": True}},
        }
        delivered = set(sources)

        def select(*refs):
            return partitions.parse(output({"id": part["id"], "citations": list(refs)}), frozen, sources, delivered)

        for selected, refs, expected in ((["S1", "S2"], ["S1"], "partial"),
                (["S2"], [], "insufficient"), (["S1", "S4"], ["S1", "S4"], "answered")):
            with self.subTest(selected=selected):
                answer = select(*selected)
                body, state = publish_fixture(frozen, sources, delivered, answer)
                self.assertEqual(state, expected)
                self.assertEqual(answer["source_ids"], refs)
                self.assertNotIn("关联未核实的表注", body)
                self.assertEqual("计价单位：次[S1]" in body, bool(refs))
                self.assertEqual("以下资料本次未找到可引用的相关原文" in body, not refs)
                if selected == ["S1", "S2"]:
                    row_body, row_state = publish_fixture(frozen, sources, delivered, select("S1"))
                    self.assertEqual(row_state, "answered")
                    self.assertEqual(body, row_body)
        # An off-table row without a verifiable row display is still omitted.
        recovered = select("S1", "S2", "S3")
        body, state = publish_fixture(frozen, sources, delivered, recovered)
        self.assertEqual(state, "partial")
        self.assertEqual(recovered["source_ids"], ["S1"])
        self.assertNotIn("[S3]", body)
        model_part, = partitions.model_parts(split, sources, delivered)
        self.assertEqual(model_part["citations"], ["S1", "S4"])

    def test_bound_table_keeps_verified_rows_when_prose_excerpt_cannot_be_recovered(self):
        doc = document("a", "医保收费目录.pdf")
        q = "《医保收费目录.pdf》表1中的计价单位和说明是什么？"
        req = freeze_delivery_requirement(q, [doc], source_identity_resolver=Resolver([doc], Evidence({})))
        ctx = {"documents": [doc], "delivery_requirement": req}
        split = partitions.freeze_parts(ctx, question=q,
            resolve_table=lambda *_: {"table_ids": ["outpatient"], "explanation_blocks": ["verified"]})
        part, = split["parts"]
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
        row = {**version(doc), "source_type": "table_row", "source_identity": {"section_path_json": ["门诊收费"]},
               "structural_ref": {"table_id": "outpatient", "table_context_binding": {"display": {
                   "target_row": {"cells": [{"label": "计价单位", "value": "次"}]}}}}}
        incomplete = {**version(doc), "source_type": "paragraph", "text": "说明：未完整送达。",
                      "source_identity": {"section_path_json": ["门诊收费"], "complete_excerpt_window": False}}
        for explanation in (incomplete, {**incomplete, "paragraph_id": "block:verified:window:1"}):
            with self.subTest(explanation=explanation.get("paragraph_id", "same section")):
                sources = {"S1": row, "S2": explanation}
                self.assertEqual(partitions.model_parts(split, sources, set(sources))[0]["citations"], ["S1", "S2"])
                for selected, expected in ((["S1", "S2"], "partial"), (["S2"], "insufficient")):
                    answer = partitions.parse(output({"id": part["id"], "citations": selected}), frozen, sources, set(sources))
                    body, state = publish_fixture(frozen, sources, set(sources), answer)
                    self.assertEqual(state, expected)
                    self.assertEqual(answer["source_ids"], ["S1"] if expected == "partial" else [])
                    self.assertNotIn("未完整送达", body)
                    self.assertEqual("计价单位：次[S1]" in body, expected == "partial")
                    self.assertEqual("以下资料本次未找到可引用的相关原文" in body, expected == "insufficient")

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
                sources = {"S1": {**part, "text": "此项登记为按次。", "source_identity": {"complete_excerpt_window": True, "excerpt_order": 0}}}
                selection = output({"id": "D1", "citations": ["S1"]})
                answer = partitions.parse(selection,
                                          frozen, sources, {"S1"})
                self.assertIn("按指定文件摘录", answer["body"])
                self.assertEqual("按指定文件摘录，正文未识别出药名" in answer["body"], pending)
                self.assertEqual(answer["body"].count("正文未识别出药名"), int(pending))
                proposed = partitions.parse(output({"id": "D1", "body": "折算收费二次。[S1]"}), frozen, sources, {"S1"})
                self.assertEqual(proposed, answer)
                self.assertNotIn("折算收费二次", proposed["body"])
                with self.assertRaises(ValueError):
                    partitions.parse(selection, frozen, {"S1": {**sources["S1"], "projection_id": "other"}}, {"S1"})
                table = {**sources["S1"], "source_type": "table_row", "text": "正文。本行标记关联表注：其他内容。",
                         "_target_table_notes": {"texts": ["已绑定注。"]},
                         "structural_ref": {"table_context_binding": {
                             "display": {"target_row": {"cells": [{"label": "项目", "value": "正文。"}]},
                                         "linked_footnotes": ["已绑定注。"]}}}}
                excerpt = partitions.parse(selection, frozen, {"S1": table}, {"S1"})
                self.assertIn("项目：正文。\n已绑定注。[S1]", excerpt["body"])
                self.assertNotIn("其他内容", excerpt["body"])
                table["_target_table_notes"]["texts"] = []
                self.assertEqual(partitions.parse(selection, frozen, {"S1": table}, {"S1"})["source_ids"], [])

    def test_selected_excerpt_cannot_drop_the_prohibition_or_publish_a_partial_window(self):
        doc = document("a", "样品注射液说明书.pdf")
        q = "这份文件写了什么？"
        result = freeze_delivery_requirement(q, [doc], selected_document_ids=["a"],
            source_identity_resolver=Resolver([doc], Evidence({})))
        split = partitions.freeze_parts({"documents": [doc], "delivery_requirement": result})
        frozen = {"source_partitions": split, "question": q}
        part, = split["parts"]
        sources = {"S1": {**part, "source_type": "paragraph", "text": "应用强心苷期间禁止",
                          "source_identity": {"complete_excerpt_window": True, "excerpt_order": 0}},
                   "S2": {**part, "source_type": "paragraph", "text": "静注本品。",
                          "source_identity": {"complete_excerpt_window": True, "excerpt_order": 1}}}
        truncated = partitions.parse(output({"id": "D1", "body": "静注本品[S1]"}), frozen, sources, {"S1"})
        self.assertFalse(truncated["source_ids"])
        self.assertNotIn("静注本品", truncated["body"])
        selection = output({"id": "D1", "citations": ["S2"]})
        answer = partitions.parse(selection, frozen, sources, {"S1", "S2"})
        self.assertIn("应用强心苷期间禁止\n静注本品。[S1][S2]", answer["body"])
        self.assertEqual(partitions.parse(selection, frozen, sources, {"S2"})["source_ids"], [])
        for prefix, source_type in (("【禁忌】", "heading"), ("下列用法均禁止。", "paragraph")):
            sources["S1"].update(text=prefix, source_type=source_type)
            answer = partitions.parse(selection, frozen, sources, {"S1", "S2"})
            self.assertIn(prefix + "\n静注本品。", answer["body"])
        sources["S2"]["source_identity"]["complete_excerpt_window"] = False
        self.assertEqual(partitions.parse(selection, frozen, sources, {"S1", "S2"})["source_ids"], [])

    def test_excerpt_keeps_section_title_and_intro_across_complete_list_items(self):
        doc = document("a", "样品注射液说明书.pdf")
        q = "这份文件的【禁忌】写了什么？"
        result = freeze_delivery_requirement(q, [doc], selected_document_ids=["a"], source_identity_resolver=Resolver([doc], Evidence({})))
        ctx = {"documents": [doc], "delivery_requirement": result}
        split = partitions.freeze_parts(ctx, question=q)
        part, = split["parts"]
        self.assertTrue(part["selection_only"])
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
        for intro, middle, middle_type in (("下列用法均禁止。", "肌内注射。", "paragraph"),
                ("以下情况禁用：", "肌内注射。", "paragraph"),
                ("下列用法均禁止。", "【静脉给药】", "paragraph"),
                ("下列用法均禁止。", "【静脉给药】", None)):
            units = ["【禁忌】", intro, middle, "静注本品。"]
            sources = {f"S{i+1}": {**part, "source_type": "paragraph" if i else "heading", "text": text,
                                    "source_identity": {"complete_excerpt_window": True, "excerpt_order": i,
                                                        "section_path_json": ["禁忌"]}} for i, text in enumerate(units)}
            if middle_type is None:
                sources["S3"].pop("source_type")
            raw = output({"id": "D1", "citations": ["S4"]})
            answer = partitions.parse(raw, frozen, sources, set(sources))
            body, completeness = publish_fixture(frozen, sources, set(sources), answer)
            self.assertIn("\n".join(units) + "[S1][S2][S3][S4]", body)
            self.assertEqual(completeness, "answered")
            for missing in ("S1", "S2"):
                delivered = set(sources) - {missing}
                answer = partitions.parse(raw, frozen, sources, delivered)
                body, completeness = publish_fixture(frozen, sources, delivered, answer)
                self.assertEqual(completeness, "insufficient")
                self.assertEqual(answer["source_ids"], [])
                self.assertNotIn("静注本品", body)

    def test_excerpt_completion_receipt_is_read_only_and_scoped_to_the_new_part(self):
        from app.services.document_source_reading_service import _raw_candidate_from_row
        from app.services.document_version_scope_service import CanonicalDocumentScope

        text = "应用强心苷期间禁止静注本品。"
        exact = CanonicalDocumentScope(doc_id="a", active_parse_run_id="p1", active_projection_id="proj1")
        doc = document("a", "样品注射液说明书.pdf")
        requirement = freeze_delivery_requirement("这份文件写了什么？", [doc], selected_document_ids=["a"],
            source_identity_resolver=Resolver([doc], Evidence({})))
        split = partitions.freeze_parts({"documents": [doc], "delivery_requirement": requirement})
        context = service._figure_text_context({"source_partitions": split}, doc)
        row = dict(kb_chunk_id="chunk", source_unit_id="block", paragraph_id="para", page_no=1,
                   source_unit_type="paragraph", evidence_text=text, evidence_text_hash=chunk_text_hash(text),
                   source_ref={"window_index": 1, "window_count": 1})
        read = lambda material: _raw_candidate_from_row(context=material, exact=exact, row=row, unit_ref="unit")
        self.assertNotIn("complete_excerpt_window", read(doc)["source_identity"])
        self.assertIs(read(context)["source_identity"]["complete_excerpt_window"], True)
        row["source_ref"]["window_count"] = 2
        self.assertIs(read(context)["source_identity"]["complete_excerpt_window"], False)

    def test_route_permission_uses_the_same_version_condition_instead_of_free_text(self):
        doc = document("a", "样品注射液说明书.pdf")
        resolver = Resolver([doc], Evidence({"a": {"generic_name": "样品注射液"}}))
        for q in ("应用强心苷期间，据样品注射液说明书判断是否可以静脉给药。", "应用强心苷期间，《样品注射液说明书.pdf》可静脉注射吗？",
                  "应用强心苷期间，《样品注射液说明书.pdf》静脉给药可以吗？", "《样品注射液说明书.pdf》适合皮下注射吗？"):
            result = freeze_delivery_requirement(q, [doc], source_identity_resolver=resolver)
            split = partitions.freeze_parts({"documents": [doc], "delivery_requirement": result})
            frozen = {"source_partitions": split, "question": q}
            part, = split["parts"]
            self.assertTrue(part["selection_only"])
            statement = "贮藏：密封保存。" if "皮下" in q else "应用强心苷期间禁止静注本品。"
            sources = {"S1": {**part, "text": statement,
                              "source_identity": {"complete_excerpt_window": True, "excerpt_order": 0}}}
            answer = partitions.parse(output({"id": "D1", "body": "未读到禁令，因此允许[S1]"}),
                                      frozen, sources, {"S1"})
            self.assertNotIn("因此允许", answer["body"])
            if "皮下" in q:
                self.assertEqual(answer["source_ids"], ["S1"])
                self.assertEqual(answer["completeness"], "partial")
                self.assertIn("未识别出与所问给药方式直接对应", answer["body"])
            else:
                self.assertIn("应用强心苷期间禁止静注本品。[S1]", answer["body"])

    def test_registered_permission_question_cannot_publish_from_storage(self):
        doc = document("a", "样品注射液说明书.pdf")
        resolver = Resolver([doc], Evidence({"a": {"generic_name": "样品注射液"}}))
        for ending in ("可否皮下注射？", "能不能皮下注射？", "可不可以皮下注射？", "能否皮下注射？", "是否可以皮下注射？",
                       "是否能皮下注射？", "可以经皮下注射吗？", "适合皮下注射吗？", "允许皮下注射吗？"):
            q = "《样品注射液说明书.pdf》" + ending
            ctx = {"documents": [doc], "delivery_requirement": freeze_delivery_requirement(q, [doc], source_identity_resolver=resolver)}
            split = partitions.freeze_parts(ctx, question=q)
            part, = split["parts"]
            self.assertTrue(part["selection_only"], ending)
            frozen = freeze(question=q, actor="u", session_id="s", context=ctx, history=[], scope={}, source_partitions=split)
            sources = {"S1": {**part, "text": "贮藏：密封保存。", "source_identity": {"complete_excerpt_window": True, "excerpt_order": 0}}}
            answer = partitions.parse(output({"id": "D1", "body": "未读到禁令，因此允许皮下注射[S1]"}),
                                      frozen, sources, {"S1"})
            body, completeness = publish_fixture(frozen, sources, {"S1"}, answer)
            self.assertEqual(completeness, "partial")
            self.assertIn("贮藏：密封保存。[S1]", body)
            self.assertIn("未识别出与所问给药方式直接对应", body)
            self.assertNotIn("允许皮下注射", body)

    def test_acceptance_freezes_official_version_labels_only_for_new_identity_requests(self):
        ctx = context("示例规程")
        with patch("app.core.config.get_settings", return_value=type("Settings", (), {
                    "source_qa_field_identity_enabled": True})()), \
                patch("app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract",
                      return_value={"document_context": ctx}), \
                patch("app.services.document_source_quote_publication_service.controlled_scope_documents",
                      return_value=ctx["documents"]), \
                patch("app.services.label_qa_source_service.freeze_source", return_value=None), \
                patch.object(service, "_freeze_ocr_coverage", return_value=[]), \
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
                crossed = partitions.parse(output({"id": "D1", "body": wording + "[S2]"}), frozen, sources, set(sources))
                self.assertIn("[S2]〔出处：（2026）〕", crossed["body"])
                self.assertIn("未找到可引用的相关原文：" + a["title"], crossed["body"])
                self.assertNotIn("未找到可引用的相关原文：" + b["title"], crossed["body"])
                for forged in ({**a, "parse_run_id": "p1-copy"}, {**a, "projection_id": "proj1-copy"}):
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
        self.assertIn("另待确认", parsed["body"])
        self.assertNotIn("此处依据待核对", parsed["body"])
        self.assertIn("以下资料本次未送达原文：示例资料（资料 2）", parsed["body"])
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

    def test_generation_publishes_cross_document_citation_without_correction(self):
        ctx = context("示例检验规程")
        split = partitions.freeze_parts(ctx)
        frozen = freeze(session_id="s", actor="u", question="比较两版检验规程", context=ctx,
                        scope={}, history=[], source_partitions=split)
        a, b = split["parts"]
        units = [{**unit(1, "保留记录"), **a}, {**unit(2, "交接核对"), **b}]
        final, sent = [], []
        response = output({"id": "D1", "body": "保留记录[S1]；交接核对[S2]"})

        async def stream(*_, messages, **__):
            sent.append(json.loads(messages[-1]["content"]))
            yield SimpleNamespace(type="text", data=response)
            yield SimpleNamespace(type="terminal_receipt", data={"stop_reason": "stop"})

        with patch.object(service, "get_conn"), patch.object(service, "revalidate"), \
                patch.object(service, "retrieve", return_value=(units, {"reads": []})), \
                patch("app.llm.chat_stream.stream_chat_completion_to_target", side_effect=stream):
            outcome = asyncio.run(service.execute_source_qa(frozen, turn_id="turn", token="token",
                runtime_run_id="run", checkpoint_fn=lambda *args, **kwargs: None,
                finish_fn=lambda _turn, _token, answer, **kwargs: final.append((answer, kwargs)),
                resolve_target=lambda **_: exact_target(model_name="qwen3.6-35b-a3b", qwen36_thinking_mode="off")))
        self.assertEqual(outcome, {"completed": True}, final)
        self.assertEqual(len(sent), 1)
        self.assertEqual([p["citations"] for p in sent[0]["parts"]], [["S1"], ["S2"]])
        self.assertEqual(len(final), 1)
        answer = final[0][0]
        body, state = publish_fixture(frozen, {"S1": units[0], "S2": units[1]}, {"S1", "S2"}, answer)
        self.assertEqual(state, "answered")
        self.assertIn("保留记录[S1]；交接核对[S2]〔出处：（资料 2）〕", body)
        self.assertNotIn("未找到可引用", body)

    def test_partition_prompt_replaces_conflicting_formats_and_preserves_legacy_bytes(self):
        import hashlib
        old = freeze(question="示例问题", actor="u", session_id="s", context={}, scope={}, history=[])
        original = service.generation_messages(old, {}, [], None, True)[0][0]["content"]
        self.assertEqual(hashlib.sha256(original.encode()).hexdigest(),
                         "23e881458bc82c222c783fd4b31b2cf5d93fdadf2bb1767c01335ac507696df5")
        split = partitions.freeze_parts(context("示例检验规程"))
        q = {**old, "source_partitions": split}
        system = service.generation_messages(q, {}, [], None, False)[0][0]["content"]
        self.assertIn('"kind":"answer","parts":', system)
        self.assertIn('"kind":"lookup"', system)
        self.assertIn("引用仅输出[S数字]", system)
        for rejected in ('"kind":"answer","body":', 'basis="self_contained"', '"kind":"table"', '覆盖上面'):
            self.assertNotIn(rejected, system)
        split["parts"][0]["table_filter_required"] = True
        self.assertIn('"kind":"table"', service.generation_messages(q, {}, [], None, False)[0][0]["content"])
        feedback = service.format_correction_feedback(q, "{}", ValueError("source_qa_parts_shape"))
        self.assertIn("分项D1须按系统提示使用 table 格式", feedback["instruction"])
        self.assertNotIn('"id": "D1"', feedback["instruction"])
        self.assertIn('"id": "D2", "body":', feedback["instruction"])

    def test_output_shape_tolerance_preserves_published_attribution(self):
        doc = document("a", "示例资料.pdf")
        q = "这份资料写了什么？"
        for selection_only in (False, True):
            part = {**version(doc), "id": "D1", "title": doc["document_title"],
                    **({"selection_only": True} if selection_only else {})}
            split = {"policy": partitions.POLICY, "parts": [part], "missing": []}
            frozen = freeze(question=q, actor="u", session_id="s", context={"documents": [doc]},
                            scope={}, history=[], source_partitions=split)
            sources = {"S1": {**version(doc), "text": "按规定登记。", "source_identity": {"complete_excerpt_window": True}}}
            old = {"kind": "answer", "body": "按规定登记。[S1]"}
            if selection_only:
                recovered = partitions.parse(json.dumps(old), frozen, sources, {"S1"})
                self.assertEqual(publish_fixture(frozen, sources, {"S1"}, recovered)[1], "answered")
                item = {"id": "D1", "citations": ["S1"], "body": "", "completeness": "answered"}
                raw = json.dumps({"kind": "answer", "parts": [item], "completeness": "answered"})
                denied = partitions.parse(output({**item, "completeness": "insufficient"}), frozen, sources, {"S1"})
                self.assertEqual(publish_fixture(frozen, sources, {"S1"}, denied)[1], "insufficient")
                self.assertEqual(denied["source_ids"], [])
                denied = partitions.parse(output({**item, "body": "禁止摘录[S1]", "completeness": "insufficient"}),
                                          frozen, sources, {"S1"})
                body, state = publish_fixture(frozen, sources, {"S1"}, denied)
                self.assertEqual(state, "insufficient")
                self.assertNotIn("按规定登记", body)
            else:
                raw = json.dumps(old)
                with self.assertRaisesRegex(ValueError, "parts_shape"):
                    partitions.parse(json.dumps({**old, "basis": "self_contained"}), frozen, sources, {"S1"})
            answer = partitions.parse(raw, frozen, sources, {"S1"})
            body, state = publish_fixture(frozen, sources, {"S1"}, answer)
            self.assertIn("按规定登记。[S1]", body)
            self.assertEqual(state, "answered")

    def test_selection_only_quotes_own_version_and_rejects_undelivered_numbers(self):
        ctx = context("示例检验规程", labels=("2025", "2026"))
        split = partitions.freeze_parts(ctx)
        a, b = split["parts"]
        a["selection_only"] = True
        frozen = freeze(question="比较资料", actor="u", session_id="s", context=ctx, scope={}, history=[], source_partitions=split)
        sources = {"S1": {**a, "text": "原文记录。", "source_identity": {"complete_excerpt_window": True}},
                   "S2": {**b, "text": "另一版内容。"}}
        raw = output({"id": "D1", "citations": ["S1", "S2"]})
        selection = partitions.parse(raw, frozen, sources, set(sources))
        body, state = publish_fixture(frozen, sources, set(sources), selection)
        self.assertEqual(state, "partial")
        self.assertIn("原文记录。[S1]", body)
        self.assertNotIn("另一版内容", body)
        with self.assertRaisesRegex(ValueError, "selection_invalid"):
            partitions.parse(raw, frozen, sources, {"S1"})
        answer = partitions.parse(output({"id": "D1", "citations": ["S1"]}, {"id": "D2", "body": "另一版内容。[S2]"}),
                                  frozen, sources, set(sources))
        self.assertEqual(publish_fixture(frozen, sources, set(sources), answer)[1], "answered")

    def test_citation_groups_share_one_grammar_for_both_part_kinds(self):
        doc = document("a", "示例医保收费目录.pdf")
        ctx = {"documents": [doc]}
        original = {**version(doc), "source_identity": {"complete_excerpt_window": True}}
        sources = {"S5": {**original, "text": "门诊项目按次计价。"},
                   "S6": {**original, "text": "检查项目按项计价。"},
                   "S40": {**original, "text": "住院项目按日计价。"}}
        delivered = set(sources)
        for selection in (True, False):
            part = {**version(doc), "id": "D1", "title": doc["document_title"], "selection_only": selection}
            split = {"policy": partitions.POLICY, "parts": [part], "missing": []}
            frozen = freeze(question="项目的计价单位是什么？", actor="u", session_id="s", context=ctx,
                            scope={}, history=[], source_partitions=split)
            for opening, closing in ("[]", "【】", "()", "（）"):
                cases = [("S40", ["S40"])]
                cases.extend((f"S40{separator} S5{separator}S40", ["S40", "S5"]) for separator in "、，,；;")
                cases.extend((f"S5{dash}S6", ["S5", "S6"]) for dash in "-–—")
                for group, refs in cases:
                    with self.subTest(selection=selection, bracket=opening, group=group):
                        body = f"依据原文。{opening}{group}{closing}"
                        actual = partitions.parse(output({"id": "D1", "body": body}), frozen, sources, delivered)
                        self.assertEqual(actual["source_ids"], refs)
                        published, state = publish_fixture(frozen, sources, delivered, actual)
                        self.assertEqual(state, "answered")
                        if selection:
                            self.assertNotIn("依据原文。", published)
                            for ref in refs:
                                self.assertIn(f"{sources[ref]['text']}[{ref}]", published)
                        else:
                            self.assertIn("依据原文。" + "".join(f"[{ref}]" for ref in refs), published)

    def test_citation_groups_keep_ownership_and_validation(self):
        ctx = context("示例检查检验规程", labels=("2025", "2026"))
        split = partitions.freeze_parts(ctx)
        a, b = split["parts"]
        a["selection_only"] = True
        frozen = freeze(question="本版的检查要求是什么？", actor="u", session_id="s", context=ctx,
                        scope={}, history=[], source_partitions=split)
        sources = {"S1": {**a, "text": "核对申请单。", "source_identity": {"complete_excerpt_window": True}},
                   "S2": {**b, "text": "另一版原文。"},
                   "S3": {**a, "parse_run_id": "stale", "text": "历史版本原文。"}}
        delivered = set(sources)

        answer = partitions.parse(output({"id": "D1", "body": "选（S2、S1）"}), frozen, sources, delivered)
        body, _ = publish_fixture(frozen, sources, delivered, answer)
        self.assertEqual(answer["source_ids"], ["S1"])
        self.assertIn("核对申请单。[S1]", body)
        self.assertNotIn("另一版原文", body)
        explicit = partitions.parse(output({"id": "D1", "body": "选（S2）", "citations": ["S1"]}),
                                    frozen, sources, delivered)
        self.assertEqual(explicit, answer)
        for proposal, visible, reason in (
            ("选【S99】", delivered, "source_qa_unknown_citation"),
            ("选（S1、S2）", {"S1"}, "source_qa_unknown_citation"),
            ("选(S3)", delivered, "source_qa_unknown_citation"),
            ("选【S1-S3】", delivered, "source_qa_unknown_citation"),
            ("[相对链接](S1)", delivered, "source_qa_external_citation_not_allowed"),
        ):
            with self.subTest(proposal=proposal):
                raw = output({"id": "D1", "body": proposal})
                with self.assertRaisesRegex(ValueError, reason):
                    partitions.parse(raw, frozen, sources, visible)
        raw = output({"id": "D1", "body": "选（S99）"}, {"id": "D2", "body": "另一版原文。【S2】"})
        answer = partitions.parse(raw, frozen, sources, delivered, can_correct=False)
        body, state = publish_fixture(frozen, sources, delivered, answer)
        self.assertEqual(answer["source_ids"], ["S2"])
        self.assertIn("引用未能核实", body)
        self.assertEqual(state, "partial")
        for proposal in ("选（S1，原文）", "选（S1)", "选（S2）", "提到S1/S2位置", "提到S1-S2"):
            with self.subTest(proposal=proposal):
                answer = partitions.parse(output({"id": "D1", "body": proposal}), frozen, sources, delivered)
                self.assertEqual(answer["source_ids"], [])
                self.assertEqual(publish_fixture(frozen, sources, delivered, answer)[1], "insufficient")

    def test_ordinary_citation_spellings_and_legacy_path_keep_their_contracts(self):
        doc = document("a", "示例资料.pdf")
        ctx = {"documents": [doc]}
        part = {**version(doc), "id": "D1", "title": doc["document_title"]}
        split = {"policy": partitions.POLICY, "parts": [part], "missing": []}
        legacy = freeze(question="本资料写了什么？", actor="u", session_id="s", context=ctx, scope={}, history=[])
        frozen = freeze(question=legacy["question"], actor="u", session_id="s", context=ctx,
                        scope={}, history=[], source_partitions=split, target_delivery=True)
        sources = {"S1": {**part, "text": "按规定登记。", "page_no": 2, "_target_table_notes": {"markers": ["a"]}},
                   "S5": {**part, "text": "下一条说明。"}}
        delivered = set(sources)
        prose = "按规定登记。位于S5/S6位置。另见S5-S6。【S5】(补充说明)[S1,P2][S1注a]"
        answer = partitions.parse(output({"id": "D1", "body": prose}), frozen, sources, delivered)
        body, state = publish_fixture(frozen, sources, delivered, answer)
        self.assertEqual(state, "answered")
        self.assertEqual(answer["source_ids"], ["S5", "S1"])
        self.assertEqual(answer["partition_answers"]["D1"]["body"],
                         "按规定登记。位于S5/S6位置。另见S5-S6。[S5] (补充说明)[S1][S1]")
        self.assertIn("位于S5/S6位置。另见S5-S6。", body)
        with self.assertRaisesRegex(ValueError, "source_qa_citation_page_mismatch"):
            partitions.parse(output({"id": "D1", "body": "原文[S1,P3]"}), frozen, sources, delivered)
        with self.assertRaisesRegex(ValueError, "source_qa_unknown_citation"):
            partitions.parse(output({"id": "D1", "body": "原文（S5）"}), frozen, sources, {"S1"})
        with self.assertRaisesRegex(ValueError, "source_qa_external_citation_not_allowed"):
            partitions.parse(output({"id": "D1", "body": "原文[S1]和[链接](S5)"}), frozen, sources, delivered)
        prose = "按规定登记。（S5）[S1]"
        raw = json.dumps({"kind": "answer", "body": prose, "completeness": "answered"}, ensure_ascii=False)
        old, _ = service.parse_with_name_fallback(raw, sources, legacy, None)
        self.assertEqual(old["body"].encode(), prose.encode())
        self.assertEqual(old["source_ids"], ["S1"])
        with self.assertRaisesRegex(ValueError, "source_qa_answer_requires_source"):
            service.parse_with_name_fallback(raw.replace(prose, "按规定登记。（S5）"), sources, legacy, None)

    def test_unverified_references_after_correction_omit_only_the_affected_part(self):
        ctx = context("示例检验规程", labels=("2025", "2026"))
        split = partitions.freeze_parts(ctx)
        a, b = split["parts"]
        b["selection_only"] = True
        frozen = freeze(question="比较资料", actor="u", session_id="s", context=ctx, scope={}, history=[], source_partitions=split)
        sources = {"S1": {**a, "text": "原文规定记录。"},
                   "S2": {**b, "text": "另一版内容。"},
                   "S3": {**b, "parse_run_id": "wrong", "text": "分区外版本。"}}
        good = {"id": "D1", "body": "原文规定记录。[S1]"}
        for text, visible, error in (
                ("另一版内容。[S2][S999]", set(sources), "source_qa_unknown_citation"),
                ("另一版内容。[S2]", {"S1", "S3"}, "source_qa_unknown_citation"),
                ("另一版内容。[S2][S3]", set(sources), "source_qa_unknown_citation"),
                ("另一版内容。[S2] [外链](https://example.invalid)", set(sources), "source_qa_external_citation_not_allowed")):
            with self.subTest(text=text, visible=visible):
                bad = {"id": "D2", "body": text}
                with self.assertRaisesRegex(ValueError, error):
                    partitions.parse(output(good, bad), frozen, sources, visible)
                answer = partitions.parse(output(good, bad), frozen, sources, visible, can_correct=False)
                body, state = publish_fixture(frozen, sources, visible, answer)
                self.assertEqual(state, "partial")
                self.assertEqual(answer["partition_answers"]["D2"], {"dropped_reason": error})
                self.assertEqual(answer["source_ids"], ["S1"])
                self.assertIn("引用未能核实", body)
                self.assertNotIn("另一版内容。", body)
                with self.assertRaisesRegex(ValueError, error):
                    partitions.parse(output(bad), frozen, sources, visible, can_correct=False)
        no_reference = partitions.parse(output(good, {"id": "D2", "body": "未引用。"}), frozen,
                                        sources, set(sources), can_correct=False)
        self.assertEqual(no_reference["source_ids"], ["S1"])
        for item in ({"id": "D2", "completeness": "insufficient"},
                     {"id": "D2", "body": "", "completeness": "insufficient"}):
            ordinary_parts = {**split, "parts": [a, {**b, "selection_only": False}]}
            normal = freeze(question="比较资料", actor="u", session_id="s", context=ctx, scope={}, history=[],
                            source_partitions=ordinary_parts)
            answer = partitions.parse(output(good, item), normal, sources, set(sources))
            self.assertEqual(answer["partition_answers"]["D2"], {})
        cited_gap = partitions.parse(output({"id": "D2", "body": "本次未找到相关信息[S2]", "completeness": "insufficient"}),
                                     normal, sources, set(sources))
        body, state = publish_fixture(normal, sources, set(sources), cited_gap)
        self.assertEqual(state, "partial")
        self.assertIn("本次未找到相关信息[S2]", body)

    def test_condition_mismatch_shows_original_without_publishing_the_inference(self):
        ctx = context("示例检验规程")
        split = partitions.freeze_parts(ctx)
        a, = split["parts"][:1]
        question = "应用强心苷期间，是否可以静脉注射？"
        a.update(selection_only=True, permission_question=question)
        split["parts"] = [a]
        frozen = freeze(question=question, actor="u", session_id="s", context=ctx, scope={}, history=[], source_partitions=split)
        sources = {ref: {**a, "text": text, "source_identity": {"complete_excerpt_window": True}}
                   for ref, text in (("S5", "3. 本品可进行静注。"), ("S40", "【注意事项】3. 应用强心苷期间禁止静注本品。"))}
        raw = output({"id": "D1", "body": "所以可以使用[S5]"})
        answer = partitions.parse(raw, frozen, sources, set(sources))
        body, state = publish_fixture(frozen, sources, set(sources), answer)
        self.assertEqual(state, "partial")
        self.assertIn("3. 本品可进行静注。[S5]", body)
        self.assertIn("未识别出与所问给药方式直接对应", body)
        self.assertNotIn("所以可以使用", body)
        answer = partitions.parse(output({"id": "D1", "citations": ["S5", "S40"]}), frozen, sources, set(sources))
        body, state = publish_fixture(frozen, sources, set(sources), answer)
        self.assertEqual(state, "answered")
        self.assertIn("3. 应用强心苷期间禁止静注本品。[S40]", body)
        self.assertIn("3. 本品可进行静注。[S5]", body)
        self.assertIsNone(partitions._LIST_ITEM.match("3.5% 原液"))

    def test_short_titles_match_the_segments_of_all_d16_multi_document_groups(self):
        from pathlib import Path
        cases = json.loads((Path(__file__).parents[1] / "fixtures/source_qa_multi_document_titles.json").read_text())
        for case in cases:
            with self.subTest(case=case["case"]):
                parts = [{"id": str(i), "title": title} for i, title in enumerate(case["titles"])]
                actual = list(partitions.short_titles(parts).values())
                self.assertEqual(actual, case["expected"])
                self.assertEqual(len(actual), len(set(actual)))

    def test_nonverbatim_excerpt_line_is_omitted_and_dependency_is_annotated(self):
        ctx = context("示例检验规程")
        split = partitions.freeze_parts(ctx)
        a, b = split["parts"]
        a["excerpt_only"] = True
        split["blocked_dependencies"] = [{"field": "edition", "value": "门诊"}]
        frozen = freeze(question="比较资料", actor="u", session_id="s", context=ctx, scope={}, history=[], source_partitions=split)
        sources = {"S1": {**a, "text": "原文记录。"}, "S2": {**b, "text": "保留记录。"}}
        answer = partitions.parse(output({"id": "D1", "body": "原文记录。[S1]\n未核对的改写[S1]"},
                                   {"id": "D2", "body": "门诊版保留记录。[S2]\n另列原文[S2]"}),
                                  frozen, sources, set(sources))
        body, state = publish_fixture(frozen, sources, set(sources), answer)
        self.assertEqual(answer["source_ids"], ["S1", "S2"])
        self.assertEqual(state, "partial")
        self.assertIn("原文记录。[S1]", body)
        self.assertNotIn("未核对的改写", body)
        self.assertIn("门诊版保留记录。[S2]（此处涉及尚未核实的信息，请对照原文）\n另列原文[S2]", body)

    def test_partition_verification_notice_does_not_change_legacy_or_identity_failures(self):
        from app.services.source_qa_failure import failure_notice
        state = {"stage": "generating"}
        for code in ("source_qa_parts_shape", "source_qa_part_shape", "source_qa_part_selection_invalid",
                     "source_qa_part_unknown_or_duplicate", "limited_explanation_json_duplicate_key",
                     "table_result_delivery_incomplete", "table_result_empty_requires_normal_answer",
                     "table_result_footnote_binding_missing", "table_result_candidate_capacity_exceeded"):
            original = "后台任务出现异常，本次资料问答没有完成。停在写答案这一步。请稍后重试；若持续失败，请联系管理员。"
            self.assertEqual(failure_notice(code, state)["message"].encode(), original.encode())
            self.assertTrue(failure_notice(code, state, partitioned=True)["message"].startswith("回答或引用未通过核验"))
        for code in ("source_qa_part_identity_mismatch", "source_qa_part_identity_missing", "source_qa_part_binding_required"):
            self.assertEqual(failure_notice(code, state, partitioned=True), failure_notice(code, state))

    def test_paraphrase_publishes_without_downgrade_and_names_are_still_flagged(self):
        doc = document("a", "示例资料.pdf")
        part = {**version(doc), "id": "D1", "title": doc["document_title"]}
        frozen = freeze(question="如何登记？", actor="u", session_id="s", context={"documents": [doc]}, scope={}, history=[],
                        source_partitions={"policy": partitions.POLICY, "parts": [part], "missing": []})
        sources = {"S1": {**version(doc), "text": "保留记录。"}}
        raw = output({"id": "D1", "body": "### 另一份资料.pdf\n归档登记 ABC-123[S1]"})
        answer = partitions.parse(raw, frozen, sources, {"S1"})
        body, state = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertEqual(state, "answered")
        self.assertNotIn("此处依据待核对", body)
        self.assertNotIn("### 另一份资料.pdf", body)
        self.assertIn("名称“ABC-123”未见于所引原文", body)

    def test_punctuation_only_company_card_does_not_claim_locator_in_row22(self):
        q = "根据【成份】项下七叶皂苷钠A、B、C、D的取代基表，七叶皂苷钠B的R1、R2、R3、R4取代基分别是什么？"
        products = ["七叶皂苷钠片", "注射用七叶皂苷钠", "七叶皂苷钠片", "注射用七叶皂苷钠"]
        docs = [document(str(i), f"{name}-示例制药-{i}.pdf") for i, name in enumerate(products)]
        resolver = Resolver(docs, Evidence({str(i): {"generic_name": name, "marketing_authorization_holder": dirty}
                            for i, (name, dirty) in enumerate(zip(products, ("、", "/", "/", "甲")))}))
        requirement = freeze_delivery_requirement(q, docs, source_identity_resolver=resolver)
        self.assertCountEqual(requirement["target_document_ids"], ["0", "1", "2", "3"])
        self.assertFalse(requirement["source_identity_gaps"])
        ctx = {"documents": docs, "delivery_requirement": requirement}
        split = partitions.freeze_parts(ctx, question=q)
        frozen = freeze(question=q, actor="u", session_id="s", context=ctx, scope={}, history=[], source_partitions=split)
        sources = {f"S{i}": {**p, "text": "取代基见表。"} for i, p in enumerate(split["parts"], 1)}
        raw = output(*({"id": p["id"], "body": f"取代基见表。[S{i}]"} for i, p in enumerate(split["parts"], 1)))
        answer = partitions.parse(raw, frozen, sources, set(sources))
        body, state = publish_fixture(frozen, sources, set(sources), answer)
        self.assertEqual(state, "answered")
        self.assertEqual(len(answer["source_ids"]), 4)
        self.assertNotIn("本次在可用资料中未确认", body)


class AntecedentTests(unittest.TestCase):
    def test_no_current_scope_keeps_prior_version_missing_instead_of_widening(self):
        old = context("示例片说明书")["delivery_requirement"]
        with patch("app.core.config.get_settings", return_value=type("Settings", (), {
                    "source_qa_field_identity_enabled": True})()), \
                patch("app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract",
                      return_value=None), \
                patch("app.services.label_qa_source_service.freeze_source", return_value=None), \
                patch.object(service, "previous_source_identity", return_value=old), \
                patch.object(service, "_freeze_ocr_coverage", return_value=[]), \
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


class PartialPartPublicationTests(unittest.TestCase):
    """D1/D2/D3 on document parts, checked through finish's second rendering."""

    NOTE = "table:dtable_1:footnote:1:window:1"

    def single(self, title, **flags):
        doc = document("a", title)
        part = {**version(doc), "id": "D1", "title": doc["document_title"], **flags}
        split = {"policy": partitions.POLICY, "parts": [part], "missing": []}
        frozen = freeze(question="本品有哪些限制？", actor="u", session_id="s", context={"documents": [doc]},
                        scope={}, history=[], source_partitions=split)
        return frozen, part

    def test_one_bad_line_in_a_part_keeps_the_good_lines_for_three_object_kinds(self):
        for title in ("示例片说明书.pdf", "示例诊疗指南.pdf", "示例检验规程.pdf"):
            with self.subTest(title=title):
                frozen, part = self.single(title)
                sources = {"S1": {**part, "text": "原文规定记录。"}, "S2": {**part, "text": "另一条原文。"}}
                raw = output({"id": "D1", "body": "第一条有据[S1]。\n第二条出处是编造的[S9]。\n第三条有据[S2]。",
                              "completeness": "answered"})
                with self.assertRaisesRegex(ValueError, "source_qa_unknown_citation"):
                    partitions.parse(raw, frozen, sources, set(sources), can_correct=False)
                answer = partitions.parse(raw, frozen, sources, set(sources), can_correct=False, lenient=True)
                body, state = publish_fixture(frozen, sources, set(sources), answer)
                self.assertEqual(state, "partial")
                self.assertIn("第一条有据[S1]。", body)
                self.assertIn("第三条有据[S2]。", body)
                self.assertNotIn("编造", body)
                self.assertIn("〔此处一项的出处编号无法核对，已删去〕\n第三条", body)
                self.assertEqual(answer["unverified_citation_removals"], 1)
                # A correction is still tried first.
                with self.assertRaisesRegex(ValueError, "source_qa_unknown_citation"):
                    partitions.parse(raw, frozen, sources, set(sources), can_correct=True, lenient=True)

    def test_all_lines_bad_still_omits_the_part(self):
        frozen, part = self.single("示例片说明书.pdf")
        sources = {"S1": {**part, "text": "原文。"}}
        raw = output({"id": "D1", "body": "编造[S9]。", "completeness": "answered"})
        with self.assertRaisesRegex(ValueError, "source_qa_unknown_citation"):
            partitions.parse(raw, frozen, sources, set(sources), can_correct=False, lenient=True)

    def test_single_part_two_key_answer_is_partial_only_when_lenient(self):
        frozen, part = self.single("示例片说明书.pdf")
        sources = {"S1": {**part, "text": "原文。"}}
        raw = json.dumps({"kind": "answer", "body": "原文[S1]"})
        self.assertEqual(partitions.parse(raw, frozen, sources, {"S1"})["completeness"], "answered")
        self.assertEqual(partitions.parse(raw, frozen, sources, {"S1"}, lenient=True)["completeness"], "partial")

    def test_excerpt_part_keeps_the_removal_notice(self):
        frozen, part = self.single("示例检验规程.pdf", excerpt_only=True)
        sources = {"S1": {**part, "text": "标本应在两小时内送检。"}}
        raw = output({"id": "D1", "body": "标本应在两小时内送检。[S1]\n标本可冷藏七天。[S8]"})
        answer = partitions.parse(raw, frozen, sources, {"S1"}, can_correct=False, lenient=True)
        body, state = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertEqual(state, "partial")
        self.assertIn("标本应在两小时内送检。[S1]", body)
        self.assertIn("〔此处一项的出处编号无法核对，已删去〕", body)
        self.assertNotIn("冷藏七天", body)

    def test_selection_part_filters_unissued_numbers_and_is_partial(self):
        frozen, part = self.single("示例诊疗指南.pdf", selection_only=True, complete_context=True)
        sources = {"S1": {**part, "text": "推荐首选甲方案。",
                          "source_identity": {"complete_excerpt_window": True, "excerpt_order": 0}}}
        raw = output({"id": "D1", "citations": ["S1", "S7"]})
        answer = partitions.parse(raw, frozen, sources, {"S1"}, can_correct=False, lenient=True)
        body, state = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertEqual(state, "partial")
        self.assertIn("推荐首选甲方案。[S1]", body)
        self.assertIn("〔此处一项的出处编号无法核对，已删去〕", body)
        with self.assertRaisesRegex(ValueError, "source_qa_unknown_citation"):
            partitions.parse(output({"id": "D1", "citations": ["S7"]}), frozen, sources, {"S1"},
                             can_correct=False, lenient=True)

    def test_signed_table_note_is_labelled_in_all_three_part_paths(self):
        for flags, item in (({}, {"id": "D1", "body": "禁忌见表注[S1]。"}),
                            ({"excerpt_only": True}, {"id": "D1", "body": "【禁忌】对本品过敏者禁用。[S1]"}),
                            ({"selection_only": True, "complete_context": True}, {"id": "D1", "citations": ["S1"]})):
            with self.subTest(flags=flags):
                frozen, part = self.single("示例片说明书.pdf", **flags)
                sources = {"S1": {**part, "source_type": "unknown", "paragraph_id": self.NOTE,
                                  "text": "表注：【禁忌】对本品过敏者禁用。"}}
                answer = partitions.parse(output(item), frozen, sources, {"S1"})
                body, _ = publish_fixture(frozen, sources, {"S1"}, answer)
                self.assertIn("[S1]〔原文位于表格注释〕", body)

    def test_service_lenient_parse_keeps_name_fallback_priority_and_record_path(self):
        frozen = freeze(question="q", actor="u", session_id="s", context={}, scope={}, history=[])
        sources = {"S1": {"text": "原文。"}}
        two_keys = json.dumps({"kind": "answer", "body": "原文[S1]"})
        with self.assertRaisesRegex(ValueError, "source_qa_answer_shape"):
            service.parse_with_name_fallback(two_keys, sources, frozen, None)
        answer, _ = service.parse_with_name_fallback(two_keys, sources, frozen, None, lenient=True)
        self.assertEqual(answer["completeness"], "partial")
        bad = json.dumps({"kind": "answer", "body": "原文[S1]。\n编造[S9]。", "completeness": "answered"})
        with self.assertRaisesRegex(ValueError, "source_qa_unknown_citation"):
            service.parse_with_name_fallback(bad, sources, frozen, None, lenient=True, can_correct=True)
        answer, _ = service.parse_with_name_fallback(bad, sources, frozen, None, lenient=True, can_correct=False)
        self.assertNotIn("编造", answer["body"])
        prior = {"kind": "answer", "body": "前稿[S1]", "completeness": "answered", "source_ids": ["S1"]}
        answer, used = service.parse_with_name_fallback(bad, sources, frozen, prior, lenient=True, can_correct=False)
        self.assertTrue(used)
        self.assertEqual(answer["body"], "前稿[S1]")
        # The generation loop enables these rules only for ordinary document Q&A.
        import inspect
        loop = inspect.getsource(service._execute_source_qa)
        self.assertIn('lenient=enhanced is None and not frozen.get("patient_record_context")', loop)

    def test_finish_result_records_removals_and_old_results_still_display(self):
        from app.services.source_qa_contract import display_result
        frozen = freeze(question="q", actor="u", session_id="s", context={}, scope={}, history=[])
        sources = {"S1": {"text": "原文。", "doc_title": "示例片说明书.pdf", "page_no": 1, "paragraph_id": "p",
                          "source_type": "unknown"}}
        answer, _ = service.parse_with_name_fallback(json.dumps({"kind": "answer", "body": "原文[S1]。\n编造[S9]。",
            "completeness": "answered"}), sources, frozen, None, lenient=True, can_correct=False)
        turn = {"state": "running", "chat_session_id": "s", "client_message_id": "c", "runtime_session_id": "r",
                "dispatch_context_json": {"source_qa": frozen, "runtime_run_id": "run",
                    "source_qa_execution": {"token": "t", "deadline_epoch": 10**12, "sources": sources}}}
        owner = {"user_id": "u", "runtime_lifecycle_state": "open"}
        with patch.object(service, "get_conn"), patch.object(service, "fetch_one", side_effect=[turn, owner]), \
                patch.object(service, "revalidate"), patch.object(service, "execute"), \
                patch("app.services.agent_runtime_chat_adapter._insert_message") as insert:
            service.finish("id", "t", answer)
        result = turn["dispatch_context_json"]["source_qa_execution"]["result"]
        self.assertEqual((result["status"], result["completeness"], result["unverified_citation_removals"]),
                         ("success", "partial", 1))
        stored = json.loads(insert.call_args.kwargs["artifact_json"])["source_qa"]
        self.assertIn("〔此处一项的出处编号无法核对，已删去〕", insert.call_args.kwargs["content"])
        self.assertEqual(stored["sources"]["S1"]["title"], "示例片说明书.pdf")
        legacy = {k: v for k, v in result.items() if k not in {"unverified_citation_removals", "completeness_defaulted"}}
        shown = display_result(version=frozen["version"], turn_id="id", result=legacy, sources=sources, frozen=frozen)
        self.assertEqual(shown["completeness"], "partial")


class PartialPartSecondRoundTests(unittest.TestCase):
    """Closure-round repros (astra-code.md)."""

    def single(self, title, **flags):
        return PartialPartPublicationTests.single(self, title, **flags)

    def note(self, part, table="t2"):
        return {**part, "source_type": "unknown", "paragraph_id": f"table:{table}:footnote:1:window:1",
                "text": "表注：仅限乙类。"}

    def test_production_selection_backfills_a_single_table_note(self):
        frozen, part = self.single("示例片说明书.pdf", selection_only=True, complete_context=True)
        sources = {"S1": self.note(part)}
        answer = partitions.parse(output({"id": "D1", "citations": ["S1"]}), frozen, sources, {"S1"})
        body, state = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertEqual(answer["source_ids"], ["S1"])
        self.assertIn("表注：仅限乙类。[S1]〔原文位于表格注释〕", body)
        self.assertNotIn("未找到可引用的相关原文", body)

    def test_excerpt_only_passes_only_the_program_placeholder(self):
        frozen, part = self.single("示例检验规程.pdf", excerpt_only=True)
        sources = {"S1": {**part, "text": "标本应在两小时内送检。"}}
        raw = output({"id": "D1", "body": "标本应在两小时内送检。[S1]\n杜撰结论。[S1]〔此处一项的出处编号无法核对，已删去〕\n冷藏七天。[S8]"})
        answer = partitions.parse(raw, frozen, sources, {"S1"}, can_correct=False, lenient=True)
        body, _ = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertNotIn("杜撰结论", body)
        self.assertNotIn("冷藏七天", body)
        self.assertIn("标本应在两小时内送检。[S1]", body)
        self.assertEqual(body.count("〔此处一项的出处编号无法核对，已删去〕"), 1)

    def test_another_tables_note_is_not_evidence_for_a_bound_table(self):
        frozen, part = self.single("示例检验规程.pdf", table_binding={"table_ids": ["t1"], "actual_title": "表1"})
        row = {**part, "source_type": "table_row", "structural_ref": {"table_id": "t1"}, "text": "甲类：可用"}
        sources = {"S1": self.note(part, "t2"), "S2": row}
        self.assertFalse(partitions._bound_table_reference(part, sources["S1"]))
        self.assertTrue(partitions._bound_table_reference(part, self.note(part, "t1")))
        raw = output({"id": "D1", "body": "表1仅限乙类。[S1]\n表1甲类可用。[S2]", "completeness": "answered"})
        with self.assertRaisesRegex(ValueError, "source_qa_unknown_citation"):
            partitions.parse(raw, frozen, sources, set(sources), can_correct=False)
        answer = partitions.parse(raw, frozen, sources, set(sources), can_correct=False, lenient=True)
        body, _ = publish_fixture(frozen, sources, set(sources), answer)
        self.assertNotIn("仅限乙类", body)
        self.assertIn("表1甲类可用。[S2]", body)

    def test_two_key_selection_answer_keeps_its_partial_state(self):
        frozen, part = self.single("示例诊疗指南.pdf", selection_only=True, complete_context=True)
        sources = {"S1": {**part, "text": "推荐首选甲方案。",
                          "source_identity": {"complete_excerpt_window": True, "excerpt_order": 0}}}
        raw = json.dumps({"kind": "answer", "body": "推荐首选甲方案。[S1]"}, ensure_ascii=False)
        answer = partitions.parse(raw, frozen, sources, {"S1"}, lenient=True)
        body, state = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertEqual((answer["completeness"], state), ("partial", "partial"))
        self.assertIn("推荐首选甲方案。[S1]", body)
        plain = partitions.parse(output({"id": "D1", "citations": ["S1"]}), frozen, sources, {"S1"}, lenient=True)
        self.assertEqual(publish_fixture(frozen, sources, {"S1"}, plain)[1], "answered")


class BoundTableNoteVisibilityTests(unittest.TestCase):
    def test_bound_table_selection_lists_and_backfills_its_own_note(self):
        frozen, part = PartialPartPublicationTests.single(
            self, "示例检验规程.pdf", selection_only=True, complete_context=True,
            table_binding={"table_ids": ["t1"], "actual_title": "表1"})
        own = {**part, "source_type": "unknown", "paragraph_id": "table:t1:footnote:1:window:1", "text": "表注：仅限乙类。"}
        other = {**part, "source_type": "unknown", "paragraph_id": "table:t2:footnote:1:window:1", "text": "表注：另一表。"}
        sources = {"S1": own, "S2": other}
        listed = partitions.model_parts(frozen["source_partitions"], sources, set(sources))[0]["citations"]
        self.assertEqual(listed, ["S1"])
        answer = partitions.parse(output({"id": "D1", "citations": listed}), frozen, sources, set(sources))
        body, _ = publish_fixture(frozen, sources, set(sources), answer)
        self.assertIn("表注：仅限乙类。[S1]〔原文位于表格注释〕", body)
        self.assertNotIn("未找到可引用的相关原文", body)
        self.assertNotIn("另一表", body)


class HeadingPlaceholderPartTests(unittest.TestCase):
    def test_part_rerender_drops_heading_above_only_a_placeholder(self):
        frozen, part = PartialPartPublicationTests.single(self, "示例检验规程.pdf")
        sources = {"S1": {**part, "text": "设备编号为甲。"}}
        raw = output({"id": "D1", "body": "## 该设备已通过全部检查\n唯一核查记录[S99]。\n## 基本信息\n设备编号为甲。[S1]",
                      "completeness": "answered"})
        answer = partitions.parse(raw, frozen, sources, {"S1"}, can_correct=False, lenient=True)
        body, state = publish_fixture(frozen, sources, {"S1"}, answer)
        self.assertNotIn("该设备已通过全部检查", body)
        self.assertIn("设备编号为甲。[S1]", body)
        self.assertIn("〔此处一项的出处编号无法核对，已删去〕", body)
        self.assertEqual(state, "partial")
