import assert from "node:assert/strict";
import { test } from "node:test";
import type { AuthoringAnnotation } from "@/lib/api";
import { annotationRange, highlightedParts } from "./AnnotatedField";

function note(id: string, quote: string, start: number, end: number, status = "unique") {
  return { id, quote, anchor: { status, start_utf16: start, end_utf16: end } } as AuthoringAnnotation;
}
test("UTF16 offsets preserve emoji CRLF and whitespace", () => {
  const text = " 😀\r\n尾部 "; const item = note("a", "😀\r\n", 1, 5);
  assert.deepEqual(annotationRange(text, item), { start: 1, end: 5 });
  assert.equal(highlightedParts(text, [item]).map(p => p.text).join(""), text);
});
test("overlap is segmented with all annotation identities intact", () => {
  const parts = highlightedParts("abcdef", [note("a", "abcd", 0, 4), note("b", "cdef", 2, 6)]);
  assert.deepEqual(parts.map(p => [p.text, p.ids]), [["ab", ["a"]], ["cd", ["a", "b"]], ["ef", ["b"]]]);
});
test("ambiguous repeated quotes never select first occurrence", () => {
  assert.equal(annotationRange("重复 重复", note("a", "重复", 0, 2, "ambiguous")), null);
  assert.ok(highlightedParts("重复 重复", [note("a", "重复", 0, 2, "ambiguous")]).every(p => !p.ids.length));
});
test("invalid missing empty fractional and out-of-bounds anchors fail closed", () => {
  for (const item of [note("a", "x", 0, 1), note("a", "a", -1, 1), note("a", "a", 0, 10), note("a", "a", 0.1, 1), note("a", "", 0, 0), note("a", "a", 0, 1, "missing")])
    assert.equal(annotationRange("abc", item), null);
});
test("editing text invalidates previously correct coordinate", () => {
  const item = note("a", "原文", 0, 2);
  assert.ok(annotationRange("原文", item)); assert.equal(annotationRange("新原文", item), null);
});
test("identical spans preserve multiple annotations and long lines remain exact", () => {
  const text = "长".repeat(3000) + "\n";
  const parts = highlightedParts(text, [note("a", text, 0, text.length), note("b", text, 0, text.length)]);
  assert.equal(parts.length, 1); assert.deepEqual(parts[0].ids, ["a", "b"]); assert.equal(parts[0].text, text);
});
