"""A name absent from the library that only swaps two adjacent characters of a library name is asked back.

Fixture: de-identified label titles and one original question only.
"""
import json
import unittest
from unittest.mock import patch

from app.services import source_qa_partitions as partitions, source_qa_service
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services.source_qa_contract import freeze
from app.services.source_qa_identity_evidence import version
from app.services.source_qa_identity_service import Resolver
from backend.tests.unit.test_source_qa_field_identity import Evidence, document
from backend.tests.unit.test_source_qa_partitions import publish_fixture

TITLES = {
    "t1": ("他克莫司软膏-齐鲁制药-0.1%(10g：10mg).pdf", "他克莫司软膏"),
    "t2": ("他克莫司滴眼液-SENJU PHARMACEUTICAL CO., LTD. Fukusaki Plant-5ml：5mg.pdf", "他克莫司滴眼液"),
    "t3": ("他克莫司胶囊-杭州中美华东制药有限公司-0.5mg.pdf", "他克莫司胶囊"),
    "t4": ("他克莫司胶囊-杭州中美华东制药有限公司-1mg.pdf", "他克莫司胶囊"),
    "tm": ("枸橼酸他莫昔芬片-四川海汇药业有限公司-10mg1片 60片.pdf", "枸橼酸他莫昔芬片"),
    "am": ("阿莫西林胶囊-石药集团-0.25g.pdf", "阿莫西林胶囊"),
}
ORIGINAL = "说明书库里 他莫克司有几个厂家和规格"
ASK = "资料库里没有“他莫克司”。你要问的是不是：他克莫司（4 份）、他莫昔芬（1 份）？请用正确的名称重新提问。"


def library():
    docs = [document(doc_id, title) for doc_id, (title, _) in TITLES.items()]
    evidence = Evidence({doc_id: {"generic_name": name} for doc_id, (_, name) in TITLES.items()})
    evidence.material_types = {doc_id: "drug_label" for doc_id in TITLES}
    return docs, Resolver(docs, evidence)


def near_miss(requirement):
    return [g for g in requirement.get("source_identity_gaps", ()) if g.get("clarification", "").startswith("资料库里没有")]


class NameTranspositionTests(unittest.TestCase):
    def freeze(self, question):
        docs, resolver = library()
        return docs, freeze_delivery_requirement(question, docs, source_identity_resolver=resolver)

    def test_original_question_asks_back_with_strict_candidates_only(self):
        docs, requirement = self.freeze(ORIGINAL)
        self.assertTrue(requirement["needs_clarification"])
        self.assertEqual([], requirement["target_document_ids"])
        gap, = requirement["source_identity_gaps"]
        self.assertEqual(ASK, gap["clarification"])
        self.assertEqual(["t1", "t2", "t3", "t4"], gap["candidate_document_ids"])
        self.assertNotIn("tm", {c["document_id"] for c in requirement["title_candidates"]})
        split = partitions.freeze_parts({"documents": docs, "delivery_requirement": requirement}, question=ORIGINAL)
        self.assertEqual([], split["parts"])
        self.assertEqual([ASK], split["clarifications"])
        self.assertEqual([], split["missing"])

    def test_correct_names_and_quoted_text_do_not_ask_back(self):
        for question in ("说明书库里 他克莫司有几个厂家和规格", "孕妇用他克莫司滴眼液可以吗",
                         "他莫昔芬片怎么服用", "请问他克莫司胶囊和阿莫西林胶囊能同用吗",
                         "《他莫克司》有几个厂家", "患者说“他莫克司”是什么药"):
            with self.subTest(question=question):
                _, requirement = self.freeze(question)
                self.assertEqual([], near_miss(requirement))
        _, requirement = self.freeze("说明书库里 他克莫司有几个厂家和规格")
        self.assertEqual(["t1", "t2", "t3", "t4"], requirement["target_document_ids"])
        self.assertFalse(requirement["needs_clarification"])

    def test_strict_candidates_come_from_the_name_owner_not_a_shared_brand(self):
        docs = [document("a", "甲乙丙片-甲厂.pdf"), document("b", "丁戊己片-乙厂.pdf")]
        evidence = Evidence({"a": {"generic_name": "甲乙丙片"},
                             "b": {"generic_name": "丁戊己片", "brand_name": "甲乙丙片"}})
        evidence.material_types = {"a": "drug_label", "b": "drug_label"}
        requirement = freeze_delivery_requirement("甲丙乙有哪些规格", docs,
                                                  source_identity_resolver=Resolver(docs, evidence))
        gap, = near_miss(requirement)
        self.assertEqual(["a"], gap["candidate_document_ids"])
        self.assertEqual("资料库里没有“甲丙乙”。你要问的是不是：甲乙丙（1 份）？请用正确的名称重新提问。",
                         gap["clarification"])

    def test_history_text_never_asks_back(self):
        docs, resolver = library()
        records = resolver.match(ORIGINAL, [d["source_document_id"] for d in docs], origin="history")
        self.assertEqual([], [r for r in records if r.get("clarification")])

    def test_mixed_question_answers_the_correct_target_and_appends_the_question_back(self):
        question = "他莫克司和阿莫西林胶囊能同用吗"
        docs, requirement = self.freeze(question)
        self.assertFalse(requirement["needs_clarification"])
        self.assertEqual(["am"], requirement["target_document_ids"])
        self.assertEqual([ASK], [g["clarification"] for g in near_miss(requirement)])
        ctx = {"documents": docs, "delivery_requirement": requirement}
        split = partitions.freeze_parts(ctx, question=question)
        self.assertEqual(["am"], [p["doc_id"] for p in split["parts"]])
        frozen = freeze(question=question, actor="u", session_id="s", context=ctx, history=[], scope={},
                        source_partitions=split)
        amoxicillin = next(d for d in docs if d["source_document_id"] == "am")
        sources = {"S1": {**version(amoxicillin), "text": "本品与丙磺舒合用可延缓排泄。"}}
        answer = partitions.parse(json.dumps({"kind": "answer", "parts": [
            {"id": split["parts"][0]["id"], "body": "说明书写明与丙磺舒合用可延缓排泄[S1]"}]}, ensure_ascii=False),
            frozen, sources, set(sources))
        body, state = publish_fixture(frozen, sources, set(sources), answer)
        self.assertIn("说明书写明与丙磺舒合用可延缓排泄[S1]", body)
        self.assertIn(ASK, body)
        self.assertTrue(answer["body"].endswith(ASK))
        self.assertEqual("partial", state)


def stem_library(rows, readable=None):
    """rows: doc_id -> (title, generic name or None); items without a name are other material."""
    docs = [document(doc_id, title) for doc_id, (title, _) in rows.items()]
    evidence = Evidence({doc_id: {"generic_name": name} for doc_id, (_, name) in rows.items() if name})
    evidence.material_types = {doc_id: "drug_label" if name else "other" for doc_id, (_, name) in rows.items()}
    return docs, Resolver(docs, evidence)


def gaps(resolver, question, readable):
    return [r for r in resolver.match(question, readable)
            if r.get("clarification", "").startswith("资料库里没有")]


class NameStemTests(unittest.TestCase):
    """A library name with its last character dropped (salt, dosage form) is a near-miss target too."""

    ROWS = {
        "r1": ("瑞舒伐他汀钙片-甲厂-10mg.pdf", "瑞舒伐他汀钙片"),
        "r2": ("瑞舒伐他汀钙片-乙厂-5mg.pdf", "瑞舒伐他汀钙片"),
        "o1": ("奥美拉唑肠溶胶囊-甲厂-20mg.pdf", "奥美拉唑肠溶胶囊"),
        "o2": ("注射用奥美拉唑钠-乙厂-40mg.pdf", "注射用奥美拉唑钠"),
        "h1": ("黄体酮注射液-甲厂-1ml：20mg.pdf", "黄体酮注射液"),
        "h2": ("黄体酮软胶囊-乙厂-0.1g.pdf", "黄体酮软胶囊"),
        "h3": ("黄体酮软胶囊-丙厂-0.1g.pdf", "黄体酮软胶囊"),
        "d1": ("双氯芬酸钠肠溶片-甲厂-25mg.pdf", "双氯芬酸钠肠溶片"),
        "d2": ("双氯芬酸钾片-乙厂-25mg.pdf", "双氯芬酸钾片"),
        "f1": ("腰椎穿刺术.pdf", None),
        "f2": ("穴位贴敷治疗.pdf", None),
    }

    def setUp(self):
        self.docs, self.resolver = stem_library(self.ROWS)
        self.ids = [d["source_document_id"] for d in self.docs]

    def ask(self, question, readable=None):
        found = gaps(self.resolver, question, readable or self.ids)
        return [(g["text"], g["candidate_document_ids"], g["clarification"]) for g in found]

    def test_dropped_salt_stem_asks_back_with_its_own_documents(self):
        (word, ids, text), = self.ask("说明书库里 瑞舒他伐汀有几个厂家和规格")
        self.assertEqual("瑞舒他伐汀", word)
        self.assertEqual(["r1", "r2"], ids)
        self.assertIn("你要问的是不是：瑞舒伐他汀（2 份）", text)

    def test_correct_names_do_not_ask_back(self):
        for question in ("说明书库里 瑞舒伐他汀有几个厂家和规格", "瑞舒伐他汀钙片的用法",
                         "瑞舒伐他汀和阿托伐他汀哪个好", "奥美拉唑注射液怎么配", "黄体酮软胶囊怎么吃"):
            with self.subTest(question=question):
                self.assertEqual([], self.ask(question))

    def test_existing_whole_name_keeps_its_own_count(self):
        # 奥美拉唑钠 / 黄体酮软 drop one character onto a whole name: no union.
        (_, ids, text), = self.ask("奥美唑拉的不良反应")
        self.assertEqual(["o1"], ids)
        self.assertIn("奥美拉唑（1 份）", text)
        (_, ids, text), = self.ask("黄酮体的用法")
        self.assertEqual(["h1"], ids)
        self.assertIn("黄体酮（1 份）", text)

    def test_several_whole_names_share_one_new_stem(self):
        (_, ids, text), = self.ask("双氯酸芬能和阿司匹林同用吗")
        self.assertEqual(["d1", "d2"], ids)
        self.assertIn("双氯芬酸（2 份）", text)

    def test_readable_scope_filters_stem_candidates(self):
        (_, ids, text), = self.ask("瑞舒他伐汀有几个规格", readable=["r2", "o1"])
        self.assertEqual(["r2"], ids)
        self.assertIn("瑞舒伐他汀（1 份）", text)
        self.assertEqual([], self.ask("瑞舒他伐汀有几个规格", readable=["o1"]))

    def test_fee_item_stem_asks_back(self):
        (word, ids, text), = self.ask("腰穿椎刺怎么收费")
        self.assertEqual(("腰穿椎刺", ["f1"]), (word, ids))
        self.assertIn("腰椎穿刺（1 份）", text)

    def test_two_dropped_characters_never_ask_back(self):
        # 穴位贴敷 is two characters short of 穴位贴敷治疗; stems are not shortened again.
        self.assertEqual([], self.ask("做穴位敷贴多少钱"))


class NameTranspositionPublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_question_finishes_with_the_question_back_before_any_read_or_model(self):
        docs, resolver = library()
        requirement = freeze_delivery_requirement(ORIGINAL, docs, source_identity_resolver=resolver)
        ctx = {"delivery_requirement": requirement, "documents": docs}
        frozen = freeze(question=ORIGINAL, actor="u", session_id="s", history=[], scope={}, context=ctx,
                        source_partitions=partitions.freeze_parts(ctx, question=ORIGINAL))
        with patch.object(source_qa_service, "retrieve", side_effect=AssertionError("must not read")) as retrieve, \
             patch("app.llm.chat_stream.stream_chat_completion_to_target",
                   side_effect=AssertionError("must not call model")) as model, \
             patch.object(source_qa_service, "checkpoint"), patch.object(source_qa_service, "finish") as finish:
            result = await source_qa_service.execute_source_qa(frozen, turn_id="t", token="tok", runtime_run_id="r")
        retrieve.assert_not_called()
        model.assert_not_called()
        self.assertEqual({"completed": True}, result)
        published = finish.call_args.args[2]
        self.assertEqual(ASK, published["body"])
        self.assertEqual("insufficient", published["completeness"])
        self.assertEqual([], published["source_ids"])


if __name__ == "__main__":
    unittest.main()
