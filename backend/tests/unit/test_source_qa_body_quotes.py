"""Paired bare ASCII quotes inside a part body no longer fail the whole answer.

Only after strict parsing fails, and only quotes that close a "body" string
early and are followed by prose; anything that may be structure is refused
with the original error, and every later check still applies.
"""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import source_qa_partitions as partitions, source_qa_service as service
from app.services.source_qa_contract import freeze
from backend.tests.unit.test_source_qa_partitions import context, output
from backend.tests.unit.test_source_qa_supplement_input_capacity import unit
from tests.support.model_targets import exact_target


def bare(obj):
    """The model's output: valid JSON whose escaped body quotes are written bare."""
    return json.dumps(obj, ensure_ascii=False).replace('\\"', '"')


def answer(*parts):
    return {"kind": "answer", "parts": list(parts)}


class BodyQuoteTests(unittest.TestCase):
    def setUp(self):
        self.split = partitions.freeze_parts(context("示例资料"))
        self.frozen = {"source_partitions": self.split, "question": "比较资料"}
        a, b = self.split["parts"]
        self.sources = {"S1": {**a, "text": "未提及该药。"}, "S2": {**b, "text": "监测指标。"}}

    def parse(self, raw, delivered=None, **kwargs):
        return partitions.parse(raw, self.frozen, self.sources,
                                set(self.sources) if delivered is None else delivered, **kwargs)

    def strict_error(self, raw):
        with self.assertRaises(json.JSONDecodeError) as caught:
            json.loads(raw)
        return caught.exception

    def assert_refused(self, raw):
        expected = self.strict_error(raw)
        with self.assertRaises(json.JSONDecodeError) as caught:
            self.parse(raw)
        self.assertEqual((expected.msg, expected.pos), (caught.exception.msg, caught.exception.pos))

    def test_paired_bare_quotes_in_each_part_are_repaired(self):
        obj = answer({"id": "D1", "body": '本次读取的说明书中未提及"兰拉索唑"这一名称，笼统提到"某些伴随用药"[S1]',
                      "completeness": "partial"},
                     {"id": "D2", "body": '建议"在开始或停止服用其他药物时"监测 INR[S2]'})
        raw = bare(obj)
        self.strict_error(raw)
        repaired = self.parse(raw)
        expected = self.parse(json.dumps(obj, ensure_ascii=False))
        self.assertEqual({**expected, "body_quotes_escaped": 6}, repaired)
        self.assertIn('未提及"兰拉索唑"这一名称', repaired["body"])
        self.assertEqual(["S1", "S2"], repaired["source_ids"])
        # A fenced answer is repaired the same way.
        self.assertEqual(repaired, self.parse("```json\n" + raw + "\n```"))

    def test_strict_output_never_reaches_the_repair(self):
        valid = [output({"id": "D1", "body": '写明\\"甲\\"[S1]'}),
                 output({"id": "D1", "body": '原文含 "id" 与 "completeness" 字样[S1]'}),
                 output({"id": "D1", "body": "说明书写明“甲”[S1]"})]
        with patch.object(partitions, "_escape_body_quotes", side_effect=AssertionError("must not repair")):
            for raw in valid:
                with self.subTest(raw=raw):
                    self.assertNotIn("body_quotes_escaped", self.parse(raw))

    def test_prose_mentioning_key_words_is_repaired(self):
        obj = answer({"id": "D1", "body": '原文列出"id"和"completeness"两个词[S1]'})
        repaired = self.parse(bare(obj))
        self.assertEqual(4, repaired["body_quotes_escaped"])
        self.assertIn('列出"id"和"completeness"两个词', repaired["body"])

    def test_possible_structure_is_refused_with_the_original_error(self):
        head = '{"kind":"answer","parts":[{"id":"D1","body":'
        for raw in (
                # A full-width comma and colon before a key: the key would be swallowed.
                head + '"甲[S1]"，"completeness"："partial"}]}',
                head + '"甲[S1]"，"id"："D2"}]}',
                # A Chinese closing quote typed instead of the ASCII terminator.
                head + '"规定“甲”[S1]。”,"completeness":"answered"}]}',
                # A key written inside the body.
                head + '"见"completeness":"partial"字段[S1]"}]}',
                # Quote followed by comma (either width) or colon.
                head + '"列出"A","B"等[S1]","completeness":"answered"}]}',
                head + '"未提及"甲"，乙[S1]"}]}',
                head + '"原文"甲"：乙[S1]"}]}',
                # Unpaired: the repair would borrow the body's real closing quote.
                head + '"未提及"兰拉索唑。[S1]"}]}',
                # The body ends in a bare quote.
                head + '"提到"甲"","completeness":"partial"}]}',
                # Quote inside the id, missing key quote, truncated tail.
                '{"kind":"answer","parts":[{"id":"D"1","body":"x[S1]"}]}',
                head + '"x[S1]。",completeness":"partial"}]}',
                head + '"未提及"甲"乙',
                # Truncated right after a closing quote, with and without paired bare quotes.
                head + '"甲[S1]"',
                head + '"未提及"甲"乙[S1]"',
                # Full-width opening brackets are structure too.
                head + '"甲"｛乙"丙[S1]"}]}',
                head + '"甲"［乙"丙[S1]"}]}',
                head + '"甲"（乙"丙[S1]"}]}',
                # A part whose body lost its closing quote runs into the next part.
                head + '"甲"乙"丙[S1]},{"id":"D2","body":"丁[S2]"}]}'):
            with self.subTest(raw=raw):
                self.assert_refused(raw)

    def test_more_than_the_limit_is_refused(self):
        self.assert_refused(bare(answer({"id": "D1", "body": '"甲"乙' * 9 + "[S1]"})))
        self.assertEqual(16, self.parse(bare(answer({"id": "D1", "body": '"甲"乙' * 8 + "[S1]"})))["body_quotes_escaped"])

    def test_repaired_output_keeps_every_later_check(self):
        cases = (
            (answer({"id": "D1", "body": '未提及"甲"[S9]'}), set(), "unknown_citation"),
            (answer({"id": "D1", "body": '未提及"甲"[S2]'}), {"S1"}, ""),
            (answer({"id": "D1", "body": '未提及"甲"[S1]'}), {"S2"}, ""),
            (answer({"id": "D1", "body": '未提及"甲"[S1]'}, {"id": "D1", "body": '又"乙"[S1]'}), set(), "duplicate"),
            (answer({"id": "D3", "body": '未提及"甲"[S1]'}), set(), "unknown_or_duplicate"),
            (answer({"id": "D1", "body": '未提及"甲"[S1]', "note": "x"}), set(), "part_shape"),
            ({**answer({"id": "D1", "body": '未提及"甲"[S1]'}), "extra": 1}, set(), "parts_shape"))
        for obj, delivered, error in cases:
            with self.subTest(obj=obj):
                visible = delivered or set(self.sources)
                with self.assertRaises(ValueError) as strict:
                    self.parse(json.dumps(obj, ensure_ascii=False), visible)
                with self.assertRaises(ValueError) as repaired:
                    self.parse(bare(obj), visible)
                self.assertNotIsInstance(repaired.exception, json.JSONDecodeError)
                self.assertEqual(str(strict.exception), str(repaired.exception))
                self.assertIn(error, str(repaired.exception))

    def test_duplicate_keys_lookup_and_table_keep_the_original_error(self):
        for raw in ('{"kind":"answer","parts":[{"id":"D1","body":"甲"乙"丙[S1]","body":"丁"}]}',
                    '{"kind":"lookup","body":"甲"乙"丙","query":"示例"}',
                    '{"kind":"table","body":"甲"乙"丙","source":"S1"}'):
            with self.subTest(raw=raw):
                self.assert_refused(raw)


class BodyQuoteGenerationTests(unittest.TestCase):
    def run_turn(self, responses):
        ctx = context("示例检验规程")
        split = partitions.freeze_parts(ctx)
        frozen = freeze(session_id="s", actor="u", question="比较两版检验规程", context=ctx,
                        scope={}, history=[], source_partitions=split)
        a, b = split["parts"]
        units = [{**unit(1, "保留记录"), **a}, {**unit(2, "交接核对"), **b}]
        final, sent, audits = [], [], []
        replies = iter(responses)

        async def stream(*_, messages, **__):
            sent.append(json.loads(messages[-1]["content"]))
            yield SimpleNamespace(type="text", data=next(replies))
            yield SimpleNamespace(type="terminal_receipt", data={"stop_reason": "stop"})

        def checkpoint(*_, **kwargs):
            if "attempts" in kwargs:
                audits.append(json.loads(json.dumps(kwargs["attempts"])))

        with patch.object(service, "get_conn"), patch.object(service, "revalidate"), \
                patch.object(service, "retrieve", return_value=(units, {"reads": []})), \
                patch("app.llm.chat_stream.stream_chat_completion_to_target", side_effect=stream):
            outcome = asyncio.run(service.execute_source_qa(frozen, turn_id="turn", token="token",
                runtime_run_id="run", checkpoint_fn=checkpoint,
                finish_fn=lambda _turn, _token, answer, **kwargs: final.append((answer, kwargs)),
                resolve_target=lambda **_: exact_target(model_name="qwen3.6-35b-a3b", qwen36_thinking_mode="off")))
        return outcome, final, sent, audits

    def test_repaired_answer_publishes_without_a_correction_round(self):
        raw = bare(answer({"id": "D1", "body": '原文写"保留记录"[S1]；"交接核对"[S2]'}))
        outcome, final, sent, audits = self.run_turn([raw])
        self.assertEqual({"completed": True}, outcome)
        self.assertEqual(1, len(sent))
        published, = final
        self.assertIn('原文写"保留记录"[S1]', published[0]["body"])
        self.assertEqual(4, audits[-1][-1]["body_quotes_escaped"])
        self.assertEqual(raw, audits[-1][-1]["raw"])

    def test_truncated_output_still_gets_the_format_correction(self):
        good = bare(answer({"id": "D1", "body": "保留记录[S1]"}))
        for truncated in ('{"kind":"answer","parts":[{"id":"D1","body":"甲[S1]"',
                          '{"kind":"answer","parts":[{"id":"D1","body":"未提及"甲"乙[S1]"'):
            with self.subTest(raw=truncated):
                outcome, final, sent, _ = self.run_turn([truncated, good])
                self.assertEqual({"completed": True}, outcome)
                self.assertEqual(2, len(sent))
                self.assertIn("previous_output", json.dumps(sent[1], ensure_ascii=False))
                self.assertIn("保留记录[S1]", final[-1][0]["body"])

    def test_refused_output_keeps_the_single_correction_and_failure(self):
        refused = '{"kind":"answer","parts":[{"id":"D1","body":"甲[S1]"，"completeness"："partial"}]}'
        outcome, final, sent, audits = self.run_turn([refused, refused])
        self.assertEqual({"completed": False, "error": "JSONDecodeError"}, outcome)
        self.assertEqual(2, len(sent))
        self.assertIn("Expecting ',' delimiter", final[-1][1]["error"])
        self.assertNotIn("body_quotes_escaped", json.dumps(audits))


if __name__ == "__main__":
    unittest.main()
