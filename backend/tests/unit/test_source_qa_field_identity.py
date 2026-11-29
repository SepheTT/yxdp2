import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import source_qa_service
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services.document_identity_extractor import anchors, snapshot
from app.services.document_retrieval_projection_service import chunk_text_hash
from app.services.source_qa_contract import freeze, validate_frozen
from app.services.source_qa_identity_evidence import (
    LiveEvidence, bilingual_file_label, fact, original_fields, original_identity_windows,
)
from app.services.source_qa_identity_service import POLICY, Resolver, exact_strength


def document(doc_id, title, *, version="1"):
    return dict(source_document_id=doc_id, document_title=title, parse_run_id="p" + version,
                retrieval_projection_id="proj" + version, source_file_sha256=doc_id + version)


class Evidence:
    def __init__(self, values):
        self.names = {}
        self.advisory = {}
        self.originals = {}
        for doc_id, fields in values.items():
            parsed = {name: [fact(value, "original", anchor=[{"doc_id": doc_id, "chunk_id": doc_id + name}],
                                  original=str(value))] for name, value in fields.items()}
            self.originals[doc_id] = parsed
            self.names[doc_id] = {name: parsed[name] for name in ("generic_name", "brand_name") if name in parsed}
            self.advisory[doc_id] = parsed

    def fields(self, doc_ids, required):
        return {doc_id: {name: fields[name] for name in required if name in fields}
                for doc_id in doc_ids if (fields := self.originals.get(doc_id))}


class ResolverTests(unittest.TestCase):
    def freeze(self, question, documents, evidence, *, selected=None, history=None):
        return freeze_delivery_requirement(question, documents, history,
            selected_document_ids=selected, selected_source_classes=True,
            source_identity_resolver=Resolver(documents, Evidence(evidence)))

    def test_chaiyin_legacy_acceptance_bytes_are_unchanged_without_identity_policy(self):
        from app.services.source_qa_partitions import freeze_parts

        question = "柴银颗粒的用法用量是什么？孕妇能不能用？"
        docs = [document("d", "柴银颗粒-8g-鲁南厚普制药有限公司.pdf")]
        requirement = freeze_delivery_requirement(question, docs, selected_source_classes=True)
        self.assertIsNone(freeze_parts({"documents": docs, "delivery_requirement": requirement}, question=question))
        serialized = json.dumps(requirement, ensure_ascii=False, sort_keys=True).encode()
        self.assertEqual(hashlib.sha256(serialized).hexdigest(),
                         "bba51d95b66b09b3a7c85033f662d0784e1728c7fe9561b0619a778ae9aeb8f0")

    def test_daratumumab_single_selected_scope_does_not_prove_subcutaneous_route(self):
        docs = [document("iv", "达雷妥尤单抗注射液-Cilag AG-400mg.pdf")]
        fields = {"iv": dict(generic_name="达雷妥尤单抗注射液", route="静脉输注")}
        q = "达雷妥尤单抗注射液（皮下注射）的规格是多少？"
        result = self.freeze(q, docs, fields, selected=["iv"])
        self.assertTrue(result["needs_clarification"])
        self.assertEqual([], result["target_document_ids"])
        self.assertEqual("route", result["source_identity_gaps"][0]["field_decisions"][0]["field"])

    def test_prefixed_and_continued_route_are_checked_on_current_version(self):
        docs = [document("iv", "达雷妥尤单抗注射液-400mg.pdf")]
        evidence = Evidence({"iv": {"generic_name": "达雷妥尤单抗注射液", "route": "静脉输注"}})
        resolver = Resolver(docs, evidence)
        def resolve(q, previous=None):
            return freeze_delivery_requirement(q, docs, source_identity_resolver=resolver,
                previous_source_identity=previous, selected_document_ids=["iv"])
        previous = resolve("达雷妥尤单抗注射液（静脉输注）的规格是多少？")
        self.assertEqual(previous["target_document_ids"], ["iv"])
        for q in ("只看皮下注射制剂，达雷妥尤单抗注射液怎么用？",
                  "只看皮下注射制剂。达雷妥尤单抗注射液怎么用？", "本品的皮下注射版规格是多少？"):
            result = resolve(q, previous)
            self.assertTrue(result["needs_clarification"])
            self.assertEqual(result["target_document_ids"], [])
            self.assertEqual(result["source_identity_gaps"][0]["identity_fields_requested"], {"route": "皮下注射"})
        result = resolve("不要皮下版，只看静脉版。达雷妥尤单抗注射液规格是什么？", previous)
        self.assertEqual(result["target_document_ids"], [])
        self.assertEqual(result["clarification_reason"], "source_identity_qualification_ambiguous")
        self.assertIn("皮下还是静脉", result["source_identity_gaps"][0]["clarification"])
        for statement in ("本品不用于皮下注射。", "【警告】\n本品仅供皮下注射。", "皮下注射给药：不建议。",
                          "对照组仅供皮下注射。", "禁忌：禁止皮下注射。", "【给药途径】皮下注射：禁用。"):
            self.assertFalse(any(field == "route" for field, *_ in original_fields(statement)))

    def test_distinct_iv_methods_and_original_prohibition(self):
        text = "本品仅供静脉输注。禁止静脉注射。"
        extracted = [(k, v, text[a:b]) for k, v, a, b in original_fields(text)]
        self.assertFalse(any(f == "route" for f, *_ in extracted))
        self.assertIn(("route_prohibited", "静脉注射", "禁止静脉注射。"), extracted)
        docs = [document("iv", "示例注射液.pdf")]
        proof = dict((f, value) for f, value, *_ in original_fields("【给药途径】静脉输注"))
        evidence = {"iv": {"generic_name": "示例注射液", **proof, **{field: value for field, value, _ in extracted}}}
        self.assertEqual(self.freeze("只看静脉注射制剂。示例注射液怎么用？", docs, evidence)["target_document_ids"], [])
        self.assertEqual(self.freeze("只看静脉输注制剂。示例注射液怎么用？", docs, evidence)["target_document_ids"], ["iv"])

    def test_route_version_before_name_and_qualified_parentheses_do_not_use_iv(self):
        doc = document("iv", "达雷妥尤单抗注射液.pdf")
        resolver = Resolver([doc], Evidence({"iv": {"generic_name": "达雷妥尤单抗注射液", "route": "静脉输注"}}))
        prior = freeze_delivery_requirement("达雷妥尤单抗注射液", [doc], source_identity_resolver=resolver)
        for question in ("请问皮下注射版达雷妥尤单抗注射液的规格是多少？",
                         "达雷妥尤单抗注射液（皮下注射用）的规格是多少？"):
            for previous in (None, prior):
                result = freeze_delivery_requirement(question, [doc], source_identity_resolver=resolver,
                                                     previous_source_identity=previous)
                self.assertEqual(result["target_document_ids"], [], question)
                self.assertEqual(result["source_identity_gaps"][0]["identity_fields_requested"], {"route": "皮下注射"})

    def test_route_gap_removes_all_parts_for_the_same_file(self):
        from app.services.source_qa_partitions import freeze_parts
        doc = document("iv", "样品注射液-甲厂.pdf")
        question = "请问皮下注射版样品注射液的规格是多少？另查《样品注射液-甲厂.pdf》的贮藏条件。"
        result = self.freeze(question, [doc], {"iv": {"generic_name": "样品注射液", "route": "静脉输注"}})
        self.assertEqual(result["target_document_ids"], ["iv"])
        gap, = result["source_identity_gaps"]
        self.assertEqual(gap["identity_fields_requested"], {"route": "皮下注射"})
        partition = freeze_parts({"documents": [doc], "delivery_requirement": result}, question=question)
        self.assertEqual(partition["parts"], [])
        self.assertTrue(partition["missing"])

    def test_named_target_does_not_turn_scenario_drugs_into_sources(self):
        from app.services.source_qa_partitions import freeze_parts
        cases = [
            ("丙泊酚乳状注射液（广东嘉博制药有限公司）【用法用量】项的混合稀释表中，与盐酸利多卡因注射液的比例如何？",
             "丙泊酚乳状注射液", "广东嘉博制药有限公司", "盐酸利多卡因注射液"),
            ("甲泼尼龙片-山东新华鲁抗-4mg\n根据药物相互作用表，卡马西平与甲泼尼龙合用时属于什么类型？",
             "甲泼尼龙片", "山东新华鲁抗", "卡马西平"),
            ("患者正在使用地高辛治疗，此次拟用氯化钙注射液。依据氯化钙注射液（山西诺成）说明书判断依据。",
             "氯化钙注射液", "山西诺成", "地高辛"),
        ]
        for question, target, maker, incidental in cases:
            docs = [document("main", f"{target}-{maker}-4mg.pdf"), document("other", f"{incidental}-乙厂-10mg.pdf")]
            result = self.freeze(question, docs, {"main": {"generic_name": target},
                                                 "other": {"generic_name": incidental}})
            self.assertEqual(result["target_document_ids"], ["main"])
            parts = freeze_parts({"documents": docs, "delivery_requirement": result})["parts"]
            self.assertEqual([(p["doc_id"], p["parse_run_id"], p["projection_id"]) for p in parts],
                             [("main", "p1", "proj1")])

    def test_picked_and_named_file_have_the_same_conflict_gate(self):
        doc = document("d", "样品甲胶囊-甲厂.pdf")
        for q, selection in (("这份说明书的推荐剂量是多少？", ["d"]),
                             ("根据所选的文件，有效期多久？", ["d"]),
                             ("有效期多久？", ["d"]),
                             ("《样品甲胶囊-甲厂.pdf》的推荐剂量是多少？", None)):
            r = self.freeze(q, [doc], {"d": {"generic_name": "磷酸奥司他韦胶囊"}}, selected=selection)
            binding, = r["source_identity_bindings"]
            self.assertEqual(binding["identity_pending"], "product_different")
            self.assertEqual(binding["actual_product"], "磷酸奥司他韦胶囊")
        other = document("x", "示例说明书.pdf")
        result = self.freeze("《示例说明书.pdf》的推荐剂量是多少？", [other], {})
        self.assertEqual(result["source_identity_bindings"][0]["identity_notice"], "正文未识别出药名")
        result = self.freeze("《示例说明书.pdf》的禁忌是什么？", [other], {})
        self.assertFalse(result["source_identity_bindings"][0].get("navigation_only"))
        catalog = document("x", "医保收费目录.pdf")
        result = self.freeze("《医保收费目录.pdf》的计价单位是什么？", [catalog], {})
        self.assertFalse(result["source_identity_bindings"][0].get("navigation_only"))
        self.assertNotIn("identity_notice", result["source_identity_bindings"][0])

    def test_near_ocr_name_allows_filename_product_and_selected_file_navigation(self):
        doc = document("d", "柴银颗粒-8g-鲁南厚普制药有限公司.pdf")
        fields = {"d": {"generic_name": "柴根颗粒"}}
        for question, selected in (
            ("柴银颗粒的用法用量是什么？孕妇能不能用？", None),
            (f"《{doc['document_title']}》的用法用量是什么？", None),
            ("根据所选的文件，用法用量是什么？", ["d"]),
        ):
            with self.subTest(question=question):
                result = self.freeze(question, [doc], fields, selected=selected)
                binding, = result["source_identity_bindings"]
                self.assertEqual(result["target_document_ids"], ["d"])
                self.assertFalse(binding.get("navigation_only"))
                self.assertEqual(binding["identity_notice"], "正文药名识别为「柴根颗粒」，与文件名不完全一致，请核对原文")

    def test_matching_reading_keeps_the_version_and_reports_only_other_names(self):
        doc = document("d", "罗库溴铵注射液-广东星昊.pdf")
        evidence = Evidence({"d": {"generic_name": "罗库溴铵注射液"}})
        evidence.originals["d"]["generic_name"].extend(
            {**fact(name, "original"), "basis": "field"}
            for name in ("注射用头孢哌酮钠舒巴坦钠", " 注射用头孢哌酮钠舒巴坦钠 ", " 罗库溴铵注射液 "))
        resolver = Resolver([doc], evidence)
        for question in ("罗库溴铵注射液的用法用量是什么？", f"《{doc['document_title']}》的用法用量是什么？"):
            result = freeze_delivery_requirement(question, [doc], source_identity_resolver=resolver)
            binding, = result["source_identity_bindings"]
            self.assertFalse(binding.get("navigation_only"))
            self.assertEqual(binding["identity_notice"], "正文另出现「注射用头孢哌酮钠舒巴坦钠」")

    def test_other_type_readings_are_reported_even_when_their_aliases_match(self):
        doc = document("d", "西格列汀二甲双胍片-捷诺达-50mg.pdf")
        evidence = Evidence({"d": {"generic_name": "西格列汀二甲双胍片"}})
        evidence.originals["d"]["generic_name"].extend(
            {**fact(name, "original"), "basis": "field"}
            for name in ("西格列汀二甲双胍片（Ⅰ）", "西格列汀二甲双胍片（Ⅱ）"))
        resolver = Resolver([doc], evidence)
        result = freeze_delivery_requirement(f"《{doc['document_title']}》的用法用量是什么？", [doc],
            source_identity_resolver=resolver)
        binding, = result["source_identity_bindings"]
        self.assertEqual(binding["identity_notice"],
                         "正文另出现「西格列汀二甲双胍片（Ⅰ）」、「西格列汀二甲双胍片（Ⅱ）」")

    def test_noise_and_brand_meaning_do_not_hard_block_filename_navigation(self):
        for title, value, basis, brand in (
            ("示例甲胶囊", "请仔细阅读本说明书", "label_title", None),
            ("示例甲胶囊", "磷酸奥司他韦胶囊", "label_title", None),
            ("示例甲胶囊", "こちらの医薬品カプセル", "field", None),
            ("示例甲胶囊", "Use only as directed", "field", None),
            ("NOVARTIS示例甲胶囊（成人装）", "示例乙片", "field", None),
            ("示例甲胶囊（供医院-试用）", "示例乙片", "field", None),
            ("示例商品", "磷酸奥司他韦胶囊", "field", "示例商品"),
        ):
            with self.subTest(title=title, value=value):
                doc = document("d", f"{title}-甲厂.pdf")
                proof = Evidence({"d": {"generic_name": value, **({"brand_name": brand} if brand else {})}})
                proof.originals["d"]["generic_name"][0]["basis"] = basis
                proof.material_types = {"d": "drug_label"}
                result = freeze_delivery_requirement(f"《{doc['document_title']}》的用法用量是什么？",
                    [doc], source_identity_resolver=Resolver([doc], proof))
                binding, = result["source_identity_bindings"]
                self.assertFalse(binding.get("navigation_only"))
                if brand:
                    self.assertIn("brand_name", binding["field_evidence"])
                else:
                    self.assertIn(f"「{value}」", binding["identity_notice"])

    def test_followup_preserves_an_allowed_identity_notice_but_cannot_inherit_a_blocked_source(self):
        doc = document("d", "柴银颗粒-8g-鲁南厚普制药有限公司.pdf")
        for reading, blocked in (("柴根颗粒", False), ("磷酸奥司他韦胶囊", True)):
            with self.subTest(reading=reading):
                resolver = Resolver([doc], Evidence({"d": {"generic_name": reading}}))
                first = freeze_delivery_requirement("柴银颗粒的用法用量是什么？", [doc], source_identity_resolver=resolver)
                original, = first["source_identity_bindings"]
                second = freeze_delivery_requirement("本品的有效期是多久？", [doc],
                    source_identity_resolver=resolver, previous_source_identity=first)
                if blocked:
                    self.assertEqual(original["identity_pending"], "product_different")
                    self.assertEqual(second["target_document_ids"], [])
                    self.assertFalse(second.get("source_identity_bindings"))
                else:
                    again, = second["source_identity_bindings"]
                    self.assertEqual(again["doc_id"], "d")
                    self.assertEqual(again["identity_notice"], original["identity_notice"])

    def test_table_comparison_cannot_open_other_files_even_by_full_title(self):
        docs = [document("a", "丙泊酚乳状注射液-甲厂.pdf"), document("b", "盐酸利多卡因注射液-乙厂.pdf"),
                document("c", "芬太尼注射液-丙厂.pdf")]
        fields = {d["source_document_id"]: {"generic_name": d["document_title"].split("-")[0]} for d in docs}
        for q in ("只看丙泊酚乳状注射液说明书，比较表中盐酸利多卡因注射液与芬太尼注射液两行的稀释要求",
                  "只看丙泊酚乳状注射液说明书，比较表中《盐酸利多卡因注射液-乙厂.pdf》与芬太尼注射液两行",
                  "仅以《丙泊酚乳状注射液-甲厂.pdf》的配伍表为依据，比较其中标为《盐酸利多卡因注射液-乙厂.pdf》和芬太尼注射液的两行",
                  "依据丙泊酚乳状注射液说明书中的表，分别查《盐酸利多卡因注射液-乙厂.pdf》与芬太尼注射液两行"):
            self.assertEqual(self.freeze(q, docs, fields)["target_document_ids"], ["a"])
        q = "查阅《丙泊酚乳状注射液-甲厂.pdf》以及《盐酸利多卡因注射液-乙厂.pdf》，比较两份说明书。"
        self.assertEqual(self.freeze(q, docs, fields)["target_document_ids"], ["a", "b"])
        q = "患者正在使用《盐酸利多卡因注射液-乙厂.pdf》，只看丙泊酚乳状注射液说明书的配伍表，两者的要求是什么？"
        self.assertEqual(self.freeze(q, docs, fields)["target_document_ids"], ["a"])
        q = "只看《丙泊酚乳状注射液-甲厂.pdf》和《盐酸利多卡因注射液-乙厂.pdf》这两份说明书。"
        self.assertEqual(self.freeze(q, docs, fields)["target_document_ids"], ["a", "b"])
        q = "比较“丙泊酚乳状注射液-甲厂.pdf”与“盐酸利多卡因注射液-乙厂.pdf”两份说明书。"
        self.assertEqual(self.freeze(q, docs, fields)["target_document_ids"], ["a", "b"])
        q = "只看《丙泊酚乳状注射液-甲厂.pdf》的配伍表。另查《盐酸利多卡因注射液-乙厂.pdf》的有效期。"
        self.assertEqual(self.freeze(q, docs, fields)["target_document_ids"], ["a", "b"])

    def test_full_filename_compares_product_separately_from_author_and_markers(self):
        docs = [document("a", "清咽滴丸-甲厂-20mg.pdf"),
                document("b", "注射用苯唑西林钠-倍特药业-0.5g.pdf"),
                document("c", "注射用苯唑西林钠-倍特药业-1g.pdf")]
        fields = {"a": {"generic_name": "清咽滴丸"},
                  "b": {"generic_name": "注射用苯唑西林钠"},
                  "c": {"generic_name": "注射用苯唑西林钠"}}
        for doc in docs:
            for file in ("《" + doc["document_title"] + "》", doc["document_title"].removesuffix(".pdf")):
                result = self.freeze("请根据" + file + "回答有效期", docs, fields)
                binding, = result["source_identity_bindings"]
                self.assertEqual(binding["doc_id"], doc["source_document_id"])
                self.assertFalse(binding.get("navigation_only"))

    def test_middle_long_chain_spelling_only_normalizes_that_phrase(self):
        docs = [document("a", "ω-3鱼油中长链脂肪乳注射液-甲厂-250ml.pdf")]
        result = self.freeze("ω-3鱼油中长链脂肪乳注射液本品浓度是什么？", docs,
                             {"a": {"generic_name": r"\omega-3鱼油中/长链脂肪乳注射液"}})
        binding, = result["source_identity_bindings"]
        self.assertEqual(binding["field_evidence"]["generic_name"][0]["value"], r"\omega-3鱼油中/长链脂肪乳注射液")
        self.assertFalse(exact_strength("10mg/ml", "10mg"))

    def test_only_selecting_the_holder_does_not_prove_manufacturing_role(self):
        docs = [document("a", "示例胶囊-成都苑东-110mg.pdf")]
        fields = {"a": {"generic_name": "示例胶囊", "manufacturer": "成都硕德",
                         "marketing_authorization_holder": "成都苑东"}}
        for q in ("只看成都苑东生产的产品，有效期多久？",
                  "只看成都苑东生产的示例胶囊，有效期多久？",
                  "按《示例胶囊-成都苑东-110mg.pdf》，只看成都苑东生产的产品，有效期多久？"):
            with self.subTest(q=q):
                result = self.freeze(q, docs, fields, selected=["a"])
                self.assertTrue(result["needs_clarification"])
                self.assertEqual(result["target_document_ids"], [])

    def test_unambiguous_file_excerpt_requires_an_explicit_file_and_no_name_conflict(self):
        doc = document("a", "样品甲胶囊-甲厂.pdf")
        evidence = Evidence({})
        evidence.material_types = {"a": "drug_label"}
        resolver = Resolver([doc], evidence)
        for question, selected, allowed in (
                ("样品甲胶囊写了什么？", None, False),
                ("这份文件写了什么？", ["a"], True),
                ("这份文件写了什么？能否用于皮下注射？", ["a"], False),
                ("《样品甲胶囊-甲厂.pdf》写了什么？", None, True),
                ("《样品甲胶囊-甲厂.pdf》的推荐剂量是什么？", None, False)):
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, [doc], selected_document_ids=selected,
                                                     source_identity_resolver=resolver)
                binding, = result["source_identity_bindings"]
                self.assertEqual(bool(binding.get("excerpt_only")), allowed)
                self.assertEqual(binding["identity_notice"], "正文未识别出药名")
                self.assertFalse(binding.get("navigation_only"))
        conflict = Evidence({"a": {"generic_name": "磷酸奥司他韦胶囊"}})
        result = freeze_delivery_requirement("《样品甲胶囊-甲厂.pdf》写了什么？", [doc],
                                             source_identity_resolver=Resolver([doc], conflict))
        binding, = result["source_identity_bindings"]
        self.assertEqual(binding["identity_pending"], "product_different")
        self.assertTrue(binding["navigation_only"])
        self.assertFalse(binding.get("excerpt_only"))

    def test_bind_glued_name_and_verified_registry_without_clearing_a_card_conflict(self):
        row = {"doc_id": "a", "active_parse_run_id": "p1", "active_retrieval_projection_id": "proj1",
               "file_sha256": "a1"}
        def window(key, text, page=1, table=None, **extra):
            ref = {"char_start": 0, "char_end": len(text), "unit_kind": "table_row" if table else "block",
                   **({"table_id": table, "row_id": key} if table else {}), **extra}
            return {"chunk_id": key, "source_unit_id": key, "text": text, "source_ref": ref,
                    "page_no": page, "chunk_order": 3, "evidence_text_hash": chunk_text_hash(text)}
        glued = window("name", "通用名称：示例甲片汉语拼音：Shili")
        self.assertEqual([f["value"] for _, f in original_identity_windows(row, [glued])], ["示例甲片"])
        logo = window("logo", "EXAMPLE 示例甲片说明书")
        self.assertEqual([f["value"] for _, f in original_identity_windows(row, [logo, glued])], ["示例甲片"] * 2)
        chunks = [
            window("heading", "示例甲片说明书"),
            window("error", "通用名称：示例乙片", source_boundary_receipt={
                "status": "ocr_accepted", "source_file_sha256": "a1",
                "quality_issues": ["source_pdf_bbox_text_unavailable"]}),
            window("r1", "表格行：备案号；123", 3, "t"),
            window("r2", "表格行：药品通用名称；示例甲片", 3, "t"),
            window("r3", "表格行：药品批准文号/登记号；567", 3, "t")]
        doc = document("a", "示例甲片-甲厂.pdf")
        evidence = Evidence({"a": {"generic_name": "示例甲片"}})
        evidence.originals["a"]["generic_name"] = [item for field, item in original_identity_windows(row, chunks)]
        resolver = Resolver([doc], evidence)
        def bound():
            r = freeze_delivery_requirement("《示例甲片-甲厂.pdf》的有效期？", [doc], source_identity_resolver=resolver)
            return r["source_identity_bindings"][0]
        self.assertFalse(bound().get("navigation_only"))
        evidence.originals["a"]["generic_name"].append(fact("示例乙片", "confirmed_card"))
        self.assertEqual(bound()["identity_notice"], "正文另出现「示例乙片」")
        self.assertFalse(bound().get("navigation_only"))

    def test_evidence_backed_simplified_edition_keeps_source(self):
        docs = [document("s", "艾地苯醌片-齐鲁制药-30mg.pdf")]
        fields = {"s": dict(generic_name="艾地苯醌片", brand_name="申维", edition="简化版",
                            specifications=["30mg"])}
        q = "艾地苯醌片（齐鲁·申维，30mg）该艾地苯醌片（简化版）说明书收载了【禁忌】信息吗？"
        result = self.freeze(q, docs, fields)
        self.assertFalse(result["needs_clarification"])
        self.assertEqual(["s"], result["target_document_ids"])
        self.assertIn("edition", {field for part in result["source_identity_bindings"]
                                  for field in part["field_evidence"]})
        del fields["s"]["edition"]
        missing = self.freeze(q, docs, fields)
        self.assertTrue(missing["needs_clarification"])
        self.assertEqual([], missing["target_document_ids"])

    def test_only_a_and_two_manufacturer_independent_sources(self):
        docs = [document("a", "样品甲乙片-甲厂.pdf"), document("b", "样品甲乙片-乙厂.pdf")]
        fields = {"a": dict(generic_name="样品甲乙片"), "b": dict(generic_name="样品甲乙片")}
        result = self.freeze("样品甲乙片的禁忌？只看甲厂，不用乙厂。", docs, fields)
        self.assertEqual(["a"], result["target_document_ids"])
        docs = [document("union", "玻璃酸钠滴眼液-珠海联邦制药-0.3%.pdf"),
                document("push", "玻璃酸钠滴眼液-成都普什制药-0.1%.pdf")]
        fields = {doc["source_document_id"]: dict(generic_name="玻璃酸钠滴眼液") for doc in docs}
        result = self.freeze("比较玻璃酸钠滴眼液的规格，珠海联邦与成都普什分别是什么？", docs, fields)
        self.assertFalse(result["needs_clarification"])
        self.assertEqual({"union", "push"}, set(result["target_document_ids"]))
        result = self.freeze("本目录另有一份“玻璃酸钠滴眼液-珠海联邦制药-0.3%”。"
                             "请依据玻璃酸钠滴眼液（成都普什）说明书回答并比较两种规格。", docs, fields)
        self.assertEqual({"union", "push"}, set(result["target_document_ids"]))

    def test_two_precise_manufacturers_share_a_role_verb_but_select_independently(self):
        docs = [document("a", "样品甲乙片-甲辰药业有限公司.pdf"),
                document("b", "样品甲乙片-乙辰生化制药股份有限公司.pdf")]
        fields = {"a": dict(generic_name="样品甲乙片", manufacturer="甲辰药业有限公司"),
                  "b": dict(generic_name="样品甲乙片", manufacturer="乙辰生化制药股份有限公司")}
        result = self.freeze("病区同时备有甲辰与乙辰两家生产的样品甲乙片。请分别说明有效期。", docs, fields)
        self.assertFalse(result["needs_clarification"])
        self.assertEqual({"a", "b"}, set(result["target_document_ids"]))

    def test_roman_type_is_checked_on_this_source(self):
        name = "甘精胰岛素利司那肽注射液"
        docs = [document("i", name + "（I）-甲厂.pdf"), document("ii", name + "（II）-甲厂.pdf")]
        fields = {"i": dict(generic_name=name + "（Ⅰ）"), "ii": dict(generic_name=name + "(Ⅱ)")}
        for literal, expected in (("（I）", ["i"]), ("II型", ["ii"]), ("", ["i", "ii"]), ("I/II型", ["i", "ii"])):
            with self.subTest(literal=literal):
                r = self.freeze(name + literal + "的规格？", docs, fields)
                self.assertEqual(expected, r["target_document_ids"])
        self.assertTrue(self.freeze(name + "（Ⅱ）的规格？", docs, fields, selected=["i"])["needs_clarification"])

    def test_named_files_do_not_turn_title_manufacturers_into_roles(self):
        w = "孟鲁司特钠片"
        e = "达比加群酯胶囊"
        docs = [document("w", w + "-江苏万高药业股份有限公司-10mg.pdf"),
                document("e", e + "-成都苑东生物制药股份有限公司-110mg.pdf")]
        fields = {"w": dict(generic_name=w), "e": dict(generic_name=e, manufacturer="成都硕德药业有限公司",
                                                     marketing_authorization_holder="成都苑东生物制药股份有限公司")}
        for q, target in [(w + "（江苏万高）有哪些禁忌？", "w"), ("依据成都苑东版" + e + "回答。", "e"),
                          ("只看成都硕德生产的" + e + "。", "e")]:
            with self.subTest(q=q):
                self.assertEqual([target], self.freeze(q, docs, fields)["target_document_ids"])
        for q in ["只看江苏万高生产的" + w + "。", "只看成都苑东生产的" + e + "。"]:
            with self.subTest(q=q):
                r = self.freeze(q, docs, fields)
                self.assertEqual([], r["target_document_ids"])
                self.assertTrue(r["needs_clarification"])

    def test_strength_boundaries_and_event_quantities(self):
        for lhs, rhs in [("25mg", "5ml:25mg"), ("10mg×5片", "10mg×10片"),
                         ("100ml2g", "100ml:2g"), ("10mg", "10mg(按某成分计)"),
                         ("3ml:300单位/瓶", "300单位:3ml/瓶")]:
            self.assertFalse(exact_strength(lhs, rhs))
        self.assertTrue(exact_strength("5 mL：0.025g", "5ml:25mg"))
        self.assertFalse(exact_strength("甲2mg+乙4mg", "甲4mg+乙2mg"))
        r = self.freeze("误输约 3000ml，产品每瓶总量 100ml。", [], {})
        self.assertEqual({"administration_event": ["3000ml"], "package_total": ["100ml"]},
                         r["source_identity_quantities"])

    def test_catalogue_and_test_procedure_bind_before_location(self):
        for doc_id, title in [("bill", "检查收费目录（区域甲）.pdf"), ("lab", "仪器甲检查规程.pdf")]:
            with self.subTest(doc_id=doc_id):
                other = document("other", "无关资料.pdf")
                doc = document(doc_id, title, version="2")
                r = self.freeze(f"按表 1《{title}》回答。", [doc, other], {})
                self.assertEqual([doc_id], r["target_document_ids"])
                self.assertEqual(("p2", "proj2", "表1"), (
                    r["source_identity_bindings"][0]["parse_run_id"],
                    r["source_identity_bindings"][0]["projection_id"],
                    r["source_identity_bindings"][0]["location"]))

    def test_scope_count_and_history_do_not_widen(self):
        docs = [document("s", "样品甲片-甲厂.pdf"), document("t", "资料甲")]
        fields = {"s": dict(generic_name="样品甲片")}
        r = self.freeze("对比所选两份资料中的样品甲片。", docs, fields, selected=["s"])
        self.assertEqual("selected_count_mismatch", r["clarification_reason"])
        self.assertEqual([], r["target_document_ids"])
        r = self.freeze("该说明书有什么禁忌？", docs, fields,
                        history=[dict(role="user", content="样品甲片说明书")])
        self.assertEqual(["s"], r["target_document_ids"])
        r = self.freeze("只看所选资料中的样品甲片。", docs, fields, selected=["outside"])
        self.assertTrue(r["needs_clarification"])

    def test_original_reader_requires_a_positive_field(self):
        fields = list(original_fields("通用名称：样品甲片\n【规格】\n【禁忌】\n不得皮下注射给药。"))
        self.assertEqual([("generic_name", "样品甲片")], [(f, v) for f,v,*_ in fields])
        values = list(original_fields("本说明书为简化版\n生产企业：甲厂\n上市许可持有人：乙厂\n【给药途径】静脉输注"))
        self.assertEqual({("manufacturer", "甲厂"), ("marketing_authorization_holder", "乙厂"),
                          ("route", "静脉输注"), ("edition", "简化版")}, {(f,v) for f,v,*_ in values})

    def test_complete_field_values_reject_prose_and_keep_verified_boundaries(self):
        for text in ("【给药途径】皮下注射：不适用于本品。", "【给药途径】皮下注射\n本品限特殊情形。",
                     "【给药途径】皮下注射【不适用于本品】", "[给药途径]皮下注射[仅用于其他制剂]",
                     "生产企业：甲厂\n（原生产企业，现已变更为乙厂）",
                     "生产企业：甲厂。\n另有更正说明，此字段已不适用。", "生产企业：甲厂与乙厂"):
            self.assertFalse(any(field in {"route", "manufacturer"} for field, *_ in original_fields(text)), text)
        for text, expected in (("【上市许可持有人】\n企业名称：甲（中国）有限公司注册地址：甲地址", "甲（中国）有限公司"),
                               ("【上市许可持有人】\n名称：Baxter S.p.A.\n持有人地址：甲地址", "Baxter S.p.A.")):
            self.assertIn(("marketing_authorization_holder", expected), [(f, v) for f, v, *_ in original_fields(text)])
        self.assertIn(("route", "皮下注射"), [(f, v) for f, v, *_ in
                      original_fields("【给药途径】皮下注射【禁忌】此处另行说明。")])

    def test_unavailable_form_does_not_take_a_shorter_family_match(self):
        docs = [document("s", "样品甲片-甲厂.pdf")]
        result = self.freeze("样品甲胶囊的规格？", docs, {"s": dict(generic_name="样品甲片")})
        self.assertEqual([], result["target_document_ids"])
        self.assertTrue(result["needs_clarification"])

    def test_title_keeps_missing_identity_in_navigation_and_respects_scope(self):
        docs = [document("labelled", "样品甲胶囊-甲厂.pdf"), document("other", "样品乙胶囊-乙厂.pdf")]
        evidence = Evidence({})
        evidence.material_types = {d["source_document_id"]: "drug_label" for d in docs}
        q = "样品甲胶囊说明书的禁忌是什么？"
        resolver = Resolver(docs, evidence)
        r = freeze_delivery_requirement(q, docs, source_identity_resolver=resolver)
        self.assertEqual(["labelled"], r["target_document_ids"])
        binding, = r["source_identity_bindings"]
        self.assertFalse(binding.get("navigation_only"))
        self.assertEqual(binding["identity_notice"], "正文未识别出药名")
        self.assertEqual({"file_locator"}, set(binding["field_evidence"]))
        r = freeze_delivery_requirement(q, docs, selected_document_ids=["other"], source_identity_resolver=resolver)
        self.assertTrue(r["needs_clarification"])
        self.assertEqual([], r["target_document_ids"])

    def test_filename_strength_marker_and_a_strength_condition_are_distinct(self):
        docs = [document("a", "样品甲片-甲厂-10mg.pdf"),
                document("b", "样品甲片-乙厂-5ml：10mg.pdf")]
        fields = {d["source_document_id"]: dict(generic_name="样品甲片", specifications=["5ml:10mg"])
                  for d in docs}
        result = self.freeze("样品甲片（10mg）的生产企业和批准文号是什么？", docs, fields)
        self.assertEqual(["a"], result["target_document_ids"])
        binding, = result["source_identity_bindings"]
        self.assertIn("file_strength_marker", binding["field_evidence"])
        self.assertNotIn("specifications", binding["field_evidence"])
        self.assertEqual([], self.freeze("只看样品甲片（规格10mg）的生产企业。", docs, fields)["target_document_ids"])

    def test_trailing_source_clause_still_requires_original_edition_or_route(self):
        title = "样品甲注射液-2025版-皮下注射.pdf"
        docs = [document("d", title)]
        fields = {"d": dict(generic_name="样品甲注射液", revision_date="2024年01月01日", route="静脉输注")}
        for spec in ("2025版", "皮下注射版"):
            with self.subTest(spec=spec):
                r = self.freeze(f"样品甲注射液怎么用？请依据{spec}说明书回答。", docs, fields)
                self.assertEqual([], r["target_document_ids"])
                self.assertTrue(r["needs_clarification"])

    def test_list_binds_each_local_locator_to_its_own_form(self):
        docs = [document("one", "样品缓释胶囊-甲辰药业-0.3g.pdf"),
                document("copy", "样品缓释胶囊-甲辰制药-0.3g.pdf"),
                document("two", "样品混悬液-乙辰药业-100ml：2g.pdf"),
                document("three", "样品注射用浓溶液-丙辰药业-4ml：0.4g.pdf")]
        fields = {"one": dict(generic_name="样品缓释胶囊"),
                  "two": dict(generic_name="样品涅悬液"), "three": dict(generic_name="样品注射用浓溶液")}
        evidence = Evidence(fields)
        evidence.material_types = {d["source_document_id"]: "drug_label" for d in docs}
        q = ("有三种剂型：样品缓释胶囊（甲辰·0.3g）、样品混悬液（乙辰·100ml:2g）、"
             "样品注射用浓溶液（丙辰·4ml:0.4g）。请依据各自说明书回答规格与用法的差异。")
        r = freeze_delivery_requirement(q, docs, source_identity_resolver=Resolver(docs, evidence))
        self.assertEqual({"one", "copy", "two", "three"}, set(r["target_document_ids"]))
        self.assertEqual([], r["source_identity_gaps"])

    def test_compound_pack_and_non_label_combination_guard_component_names(self):
        cases = [
            ([document("pack", "样品甲片样品甲乙片复合包装-甲厂.pdf"), document("single", "样品乙片.pdf")],
             "请依据样品甲片/样品甲乙片复合包装说明书回答：含10mg样品乙片的片子是什么颜色？",
             {"pack": dict(generic_name="样品甲片/样品甲乙片复合包装"),
              "single": dict(generic_name="样品乙片")}, "pack"),
            ([document("combined", "血常规血常规联合网织红细胞检验规程.pdf"),
              document("component", "网织红细胞检验规程.pdf")],
             "请依据血常规/血常规联合网织红细胞检验规程回答：网织红细胞检验规程计数部分如何写？",
             {}, "combined"),
        ]
        for docs, q, fields, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual([expected], self.freeze(q, docs, fields)["target_document_ids"])
                blocked = self.freeze(q, docs, fields, selected=[docs[1]["source_document_id"]])
                self.assertEqual([], blocked["target_document_ids"])
                self.assertTrue(blocked["needs_clarification"])
        docs = [document("source", "样品甲注射液-甲厂.pdf"), document("co", "样品乙胶囊-乙厂.pdf")]
        evidence = Evidence({"source": dict(generic_name="样品甲注射液")})
        evidence.material_types = {"co": "drug_label"}
        q = "样品甲注射液说明书的表中，本品+样品乙+对照药组如何标记？"
        self.assertEqual(["source"], freeze_delivery_requirement(q, docs,
            source_identity_resolver=Resolver(docs, evidence))["target_document_ids"])

    def test_title_alias_uses_independent_product_and_approval_on_each_source(self):
        docs = [document("a", "样品甲软胶囊-甲厂.pdf"), document("b", "样品甲胶囊-甲厂.pdf"),
                document("c", "样品甲胶囊-乙厂.pdf")]
        fields = {d["source_document_id"]: dict(generic_name="样品甲胶囊",
                                              approval_number="国药准字H1234567" + ("9" if idx == 2 else "8"))
                  for idx, d in enumerate(docs)}
        r = self.freeze("样品甲软胶囊的主要成分是什么？", docs, fields)
        self.assertEqual({"a", "b"}, set(r["target_document_ids"]))
        peer = next(part for part in r["source_identity_bindings"] if part["doc_id"] == "b")
        self.assertFalse(peer.get("navigation_only"))
        self.assertIn("「样品甲胶囊」", peer["identity_notice"])
        self.assertIn("approval_number", peer["field_evidence"])

    def test_bilingual_file_mark_is_navigation_and_cannot_prove_role(self):
        doc = document("a", "样品注射液-Example Pharma Ltd.pdf")
        alias = bilingual_file_label("Example Pharma\n示例制药", doc["document_title"])
        self.assertEqual("示例制药", alias[0])
        self.assertIsNone(bilingual_file_label("Different Pharma\n示例制药", doc["document_title"]))
        evidence = Evidence({"a": dict(generic_name="样品注射液", manufacturer="另一企业")})
        evidence.file_aliases = {"a": [fact(alias[0], "original_file_label")]}
        resolver = Resolver([doc], evidence)
        named = freeze_delivery_requirement("请按示例制药版样品注射液说明书回答。", [doc],
            source_identity_resolver=resolver)
        self.assertEqual(["a"], named["target_document_ids"])
        factual = freeze_delivery_requirement("只看示例制药生产的样品注射液。", [doc],
            source_identity_resolver=resolver)
        self.assertTrue(factual["needs_clarification"])
        self.assertEqual([], factual["target_document_ids"])

    def test_ordered_file_marks_do_not_prove_a_strength_requirement(self):
        docs = [document("right", "样品注射液-甲辰药厂-50%-20ml.pdf"),
                document("reversed", "样品注射液-甲辰药厂-20ml-50%.pdf")]
        fields = {d["source_document_id"]: dict(generic_name="样品注射液", specifications=["50%"]) for d in docs}
        named = self.freeze("拟用样品注射液（50%·20ml）-甲辰药厂。请依据说明书回答。", docs, fields)
        self.assertEqual(["right"], named["target_document_ids"])
        binding, = named["source_identity_bindings"]
        self.assertIn("file_strength_marker", binding["field_evidence"])
        self.assertNotIn("specifications", binding["field_evidence"])
        factual = self.freeze("只看样品注射液（规格50%·20ml）-甲辰药厂。", docs, fields)
        self.assertTrue(factual["needs_clarification"])
        self.assertEqual([], factual["target_document_ids"])

    def test_identical_display_title_keeps_distinct_versions(self):
        docs = [document("a", "样品注射液-甲辰制药-5ml.pdf", version="1"),
                document("b", "样品注射液- 甲辰制药-5ml.pdf", version="2")]
        fields = {d["source_document_id"]: dict(generic_name="样品注射液") for d in docs}
        r = self.freeze("样品注射液（甲辰制药）的相互作用是什么？", docs, fields)
        self.assertEqual({"a", "b"}, set(r["target_document_ids"]))
        self.assertEqual({"p1", "p2"}, {p["parse_run_id"] for p in r["source_identity_bindings"]})

    def test_switch_scenario_keeps_both_forms_without_certifying_oral_route(self):
        docs = [document("a", "样品甲缓释片（I）-甲辰制药.pdf"),
                document("b", "样品甲注射用浓溶液-乙辰制药.pdf")]
        evidence = Evidence({"b": dict(generic_name="样品甲注射用浓溶液")})
        evidence.material_types = {"a": "drug_label"}
        resolver = Resolver(docs, evidence)
        q = "拟在样品甲缓释片（口服）与样品甲注射用浓溶液之间切换剂型。请依据说明书回答。"
        r = freeze_delivery_requirement(q, docs, source_identity_resolver=resolver)
        self.assertEqual({"a", "b"}, set(r["target_document_ids"]))
        oral = next(b for b in r["source_identity_bindings"] if b["doc_id"] == "a")
        self.assertFalse(oral.get("navigation_only"))
        self.assertEqual(oral["identity_notice"], "正文未识别出药名")
        self.assertNotIn("route", oral["field_evidence"])
        q = "只看样品甲缓释片（口服）的说明书。"
        self.assertEqual([], freeze_delivery_requirement(q, docs, source_identity_resolver=resolver)["target_document_ids"])

    def test_following_source_labels_are_bound_to_independent_files(self):
        docs = [document("a", "样品注射液-甲辰药厂-2ml：1g.pdf"),
                document("b", "样品注射液-乙辰药厂-10ml：5g.pdf")]
        fields = {"a": dict(generic_name="样品注射液", specifications=["2ml:1g"]),
                  "b": dict(generic_name="样品注射液", specifications=["10ml:5g"])}
        q = "本份样品注射液（甲辰，2ml:1g）与另一份同名同剂型说明书（乙辰，10ml:5g）有何差异？"
        r = self.freeze(q, docs, fields)
        self.assertEqual({"a", "b"}, set(r["target_document_ids"]))
        self.assertTrue(any(f.get("file_strength_marker_requested") == "10ml:5g" and
                            f["retained_document_ids"] == ["b"] for f in r["source_references"]))
        q = "本目录收载《样品注射液-甲辰药厂-2ml：1g》；另有一份乙辰药厂10ml:5g版本。比较有效期。"
        self.assertEqual({"a", "b"}, set(self.freeze(q, docs, fields)["target_document_ids"]))

    def test_named_list_does_not_treat_a_brand_as_another_form(self):
        docs = [document("a", "样品注射液-示例牌-0.5g.pdf"),
                document("b", "样品注射液-乙辰制药-0.5x5.pdf"),
                document("c", "样品片-示例牌-0.5g.pdf")]
        fields = {"a": dict(generic_name="样品注射液", brand_name="示例牌°Example"),
                  "b": dict(generic_name="样品注射液"),
                  "c": dict(generic_name="样品片", brand_name="示例牌")}
        r = self.freeze("本科室同时备有两种样品注射液（0.5g）：示例牌（Example）与国产（乙辰）。"
                        "执行标准分别属于哪一份？", docs, fields)
        self.assertEqual({"a", "b"}, set(r["target_document_ids"]))
        self.assertEqual([], r["source_identity_gaps"])

    def test_independent_identifier_parentheses_for_non_label_title(self):
        docs = [document("sp", "样本检验规程(SP).pdf"), document("tpf", "样本检验规程(TPF).pdf")]
        result = self.freeze("按《样本检验规程SP》核对表1。", docs, {})
        self.assertEqual(["sp"], result["target_document_ids"])
        both = self.freeze("比较《样本检验规程TPF》和《样本检验规程（SP）》。", docs, {})
        self.assertEqual({"tpf", "sp"}, set(both["target_document_ids"]))

    def test_bare_text_cannot_widen_named_form_but_all_matching_makers_remain(self):
        docs = [document("a", "样品甲注射液-甲厂-5ml：5mg.pdf"),
                document("b", "样品甲注射液-乙厂-5ml.pdf"),
                document("c", "样品甲-丙厂.pdf"),
                document("d", "样品甲注射液-丁厂-5ml：3mg.pdf")]
        fields = {"a": dict(generic_name="样品甲注射液", specifications=["5ml:5mg"]),
                  "b": dict(generic_name="样品甲注射液", specifications=["5ml:5mg"]),
                  "c": dict(generic_name="样品甲"),
                  "d": dict(generic_name="样品甲注射液", specifications=["5ml:3mg"])}
        q = "样品甲注射液（规格5ml:5mg）说明书表格写“样品甲与下列成分合用”是什么意思？"
        self.assertEqual({"a", "b"}, set(self.freeze(q, docs, fields)["target_document_ids"]))
        named = self.freeze("甲厂的样品甲注射液说明书表格写“样品甲与下列成分合用”是什么意思？", docs, fields)
        self.assertEqual(["a"], named["target_document_ids"])

    def test_qualified_subquestion_cannot_borrow_fields_across_documents(self):
        docs = [document("a", "样品甲片-甲厂-25mg.pdf"),
                document("b", "样品甲片-乙厂-25mg.pdf")]
        result = self.freeze("样品甲片（甲厂，25mg）有什么禁忌？", docs, {
            "a": dict(generic_name="样品甲片", specifications=["5ml:25mg"]),
            "b": dict(generic_name="样品甲片", specifications=["25mg"]),
        })
        self.assertEqual([], result["target_document_ids"])
        self.assertTrue(result["needs_clarification"])

    def test_stale_or_forged_anchor_cannot_prove_a_formal_field(self):
        doc = dict(document("d", "样品甲片.pdf"), source_file_id="f")
        row = dict(doc_id="d", doc_type="drug_label", doc_title="资料标题", original_name="样品甲片.pdf",
                   source_file_id="f", file_sha256="d1", active_parse_run_id="p1",
                   active_retrieval_projection_id="proj1", active_projection_hash="h",
                   confirmed=True, identity_card_draft_json=None)
        original = "通用名称：样品甲片"
        chunk = dict(doc_id="d", parse_run_id="p1", projection_id="proj1", chunk_id="c",
                     source_ref={"char_start": 10, "char_end": 10+len(original)},
                     source_unit_id="u", page_no=1, text=original, evidence_text_hash=chunk_text_hash(original))
        locator = anchors([(0, len(original), chunk, 0)], 5, len(original), row)
        self.assertEqual(1, len(locator))
        for test_locator, expected in ((locator, ["d"]), ([{**locator[0], "char_start": 8}], [])):
            row["identity_card_json"] = dict(source_snapshot=snapshot(row),
                product={"generic_name": "样品甲片"}, provenance={"product.generic_name": test_locator})
            with patch("app.services.source_qa_identity_evidence._identity_rows", return_value=[row]), \
                 patch("app.services.source_qa_identity_evidence._chunks",
                       side_effect=lambda conn, doc_ids, **kw: [chunk] if kw.get("chunk_ids") else []):
                resolution = freeze_delivery_requirement("样品甲片的规格？", [doc],
                    source_identity_resolver=Resolver([doc], LiveEvidence(None, [doc])))
            self.assertEqual(expected, resolution["target_document_ids"])

    def test_valid_anchor_for_unrelated_text_cannot_prove_manufacturer_and_is_reused(self):
        doc = dict(document("d", "示例片-甲厂.pdf"), source_file_id="f")
        row = dict(doc_id="d", doc_type="drug_label", doc_title=doc["document_title"], original_name=None,
                   source_file_id="f", file_sha256="d1", active_parse_run_id="p1",
                   active_retrieval_projection_id="proj1", active_projection_hash="h",
                   confirmed=True, identity_card_draft_json=None)
        original = "密封保存"
        fragment = dict(doc_id="d", parse_run_id="p1", projection_id="proj1", chunk_id="c",
                        source_ref={"char_start": 0, "char_end": len(original)},
                        source_unit_id="u", page_no=1, text=original, evidence_text_hash=chunk_text_hash(original))
        locator = anchors([(0, len(original), fragment, 0)], 0, len(original), row)
        row["identity_card_json"] = dict(source_snapshot=snapshot(row), product={"manufacturer": "甲厂"},
                                         provenance={"product.manufacturer": locator})
        with patch("app.services.source_qa_identity_evidence._identity_rows", return_value=[row]), \
             patch("app.services.source_qa_identity_evidence._chunks",
                   side_effect=lambda conn, rows, **kw: [fragment] if kw.get("chunk_ids") else []) as windows:
            evidence = LiveEvidence(None, [doc])
            facts = evidence.fields(["d"], {"manufacturer"})
            self.assertEqual(facts["d"]["manufacturer"][0]["source"], "unverified_card")
            prior_calls = windows.call_count
            self.assertEqual(evidence.fields(["d"], {"manufacturer"}), facts)
            self.assertEqual(windows.call_count, prior_calls)
            result = freeze_delivery_requirement("只看甲厂生产的示例片，有效期多久？", [doc],
                source_identity_resolver=Resolver([doc], evidence))
        self.assertEqual(result["target_document_ids"], [])

    def test_draft_strength_requires_a_verified_adjacent_original_heading(self):
        doc = dict(document("d", "样品甲片-25mg.pdf"), source_file_id="f")
        row = dict(doc_id="d", doc_type="drug_label", doc_title=doc["document_title"], original_name=None,
                   source_file_id="f", file_sha256="d1", active_parse_run_id="p1",
                   active_retrieval_projection_id="proj1", active_projection_hash="h",
                   confirmed=False, identity_card_json=None)

        def window(text, chunk_id, order):
            return dict(doc_id="d", parse_run_id="p1", projection_id="proj1", chunk_id=chunk_id,
                        chunk_order=order, source_ref={"char_start": 0, "char_end": len(text)},
                        source_unit_id=chunk_id, page_no=1, text=text, evidence_text_hash=chunk_text_hash(text))

        name = window("通用名称：样品甲片", "n", 0)
        value = window("25mg", "v", 4)
        row["identity_card_draft_json"] = dict(source_snapshot=snapshot(row),
            product={"specifications": ["25mg"]},
            provenance={"product.specifications": anchors([(0, 4, value, 0)], 0, 4, row)})
        for heading_order, expected in ((3, ["d"]), (2, [])):
            with patch("app.services.source_qa_identity_evidence._identity_rows", return_value=[row]), \
                 patch("app.services.source_qa_identity_evidence._chunks",
                       side_effect=lambda conn, doc_ids, **kw: [value] if kw.get("chunk_ids")
                           else [name, window("【规格】", "h", heading_order)]):
                result = freeze_delivery_requirement("样品甲片（25mg）的规格？", [doc],
                    source_identity_resolver=Resolver([doc], LiveEvidence(None, [doc])))
            self.assertEqual(expected, result["target_document_ids"])

    def test_confirmed_manufacturer_requires_the_full_value_in_both_readback_paths(self):
        doc = dict(document("d", "示例片-甲厂.pdf"), source_file_id="f")
        row = dict(doc_id="d", doc_type="drug_label", doc_title=doc["document_title"], original_name=None,
                   source_file_id="f", file_sha256="d1", active_parse_run_id="p1",
                   active_retrieval_projection_id="proj1", active_projection_hash="h", confirmed=True,
                   identity_card_draft_json=None)

        def window(text, chunk_id, order):
            return dict(doc_id="d", parse_run_id="p1", projection_id="proj1", chunk_id=chunk_id,
                        chunk_order=order, source_ref={"char_start": 0, "char_end": len(text)},
                        source_unit_id=chunk_id, page_no=1, text=text, evidence_text_hash=chunk_text_hash(text))

        name = window("通用名称：示例片", "n", 0)
        heading = window("【生产企业】", "h", 2)
        for text, stored, fragment, continuation, expected in (
                ("乙厂（不再委托甲厂）", "甲厂", "甲厂", None, []),
                ("生产企业：甲厂\n（原生产企业，现已变更为乙厂）", "甲厂", "甲厂", None, []),
                ("甲厂。", "甲厂", "甲厂", "（原生产企业，现已变更为乙厂）", []),
                ("甲厂。", "甲厂", "甲厂", "【原生产企业，现已变更为乙厂】", []),
                ("甲厂", "甲厂", "甲厂", None, ["d"])):
            block = window(text, "v", 3)
            offset = text.index(fragment)
            row["identity_card_json"] = dict(source_snapshot=snapshot(row), product={"manufacturer": stored},
                provenance={"product.manufacturer": anchors([(0, len(text), block, 0)],
                                                              offset, offset + len(fragment), row)})
            full = [name, heading, block]
            if continuation:
                full.append(window(continuation, "next", 4))
            with patch("app.services.source_qa_identity_evidence._identity_rows", return_value=[row]), \
                 patch("app.services.source_qa_identity_evidence._chunks",
                       side_effect=lambda conn, doc_ids, **kw: [block] if kw.get("chunk_ids") else full):
                evidence = LiveEvidence(None, [doc])
                result = freeze_delivery_requirement(f"只看{stored}生产的示例片，有效期多久？", [doc],
                    source_identity_resolver=Resolver([doc], evidence))
                if continuation:
                    values = evidence.fields(["d"], {"manufacturer"})["d"]["manufacturer"]
                    self.assertFalse(any(v["source"] in {"original", "confirmed_card"} for v in values))
            self.assertEqual(result["target_document_ids"], expected, text)


class EntryTests(unittest.TestCase):
    def test_only_new_source_qa_acceptance_opts_into_policy(self):
        with patch("app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract",
                   return_value=None) as build, patch.object(source_qa_service, "fetch_all", return_value=[]), \
             patch.object(source_qa_service, "_freeze_ocr_coverage", return_value=[]), \
             patch("app.services.source_qa_service.freeze", return_value={}) as frozen, \
             patch("app.services.label_qa_source_service.freeze_source", return_value=None), \
             patch("app.core.config.get_settings") as settings:
            for enabled in (False, True):
                settings.return_value = SimpleNamespace(source_qa_field_identity_enabled=enabled)
                source_qa_service.accept_context(None, session={"session_id": "s"}, actor="u", is_admin=False,
                                                 question="q", scope={})
                self.assertEqual(POLICY if enabled else None, build.call_args.kwargs.get("source_identity_policy"))
                context = frozen.call_args.kwargs["context"]
                self.assertEqual("source_qa_acceptance_ms" in context, enabled)
                if enabled:
                    self.assertGreaterEqual(context["source_qa_acceptance_ms"], 0)
        r = freeze_delivery_requirement("检查规程", [document("t", "检查规程.pdf")])
        self.assertNotIn("source_identity_policy", r)

    def test_frozen_policy_and_version_are_bound_by_request_hash(self):
        doc = document("t", "检查规程.pdf")
        args = dict(question="检查规程", actor="u", session_id="s", history=[], scope={})
        old_req = freeze_delivery_requirement(args["question"], [doc])
        old = freeze(**args, context={"delivery_requirement": old_req})
        new_req = freeze_delivery_requirement(args["question"], [doc],
            source_identity_resolver=Resolver([doc], Evidence({})))
        new = freeze(**args, context={"delivery_requirement": new_req})
        validate_frozen(old)
        validate_frozen(new)
        self.assertNotEqual(old["hash"], new["hash"])
        new_req["source_identity_bindings"][0]["projection_id"] = "different"
        with self.assertRaises(ValueError):
            validate_frozen(new)


class NavigationPublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_title_only_source_stops_before_read_or_model(self):
        doc = document("a", "样品甲片-甲厂.pdf")
        evidence = Evidence({})
        evidence.material_types = {"a": "drug_label"}
        question = "样品甲片说明书写了什么？"
        requirement = freeze_delivery_requirement(question, [doc],
            source_identity_resolver=Resolver([doc], evidence))
        frozen = freeze(question=question, actor="u", session_id="s", history=[], scope={},
                        context={"delivery_requirement": requirement, "documents": [doc]})
        with patch.object(source_qa_service, "retrieve", side_effect=AssertionError("must not read")) as retrieve, \
             patch.object(source_qa_service, "checkpoint"), patch.object(source_qa_service, "finish") as finish:
            result = await source_qa_service.execute_source_qa(frozen, turn_id="t", token="tok", runtime_run_id="r")
        retrieve.assert_not_called()
        self.assertEqual({"completed": True}, result)
        self.assertEqual("insufficient", finish.call_args.args[2]["completeness"])
