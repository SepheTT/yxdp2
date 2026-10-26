import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import { validateJoinedReadingUnits } from "../runtime/joined-reading-view.js";
// Written by the Python reviewer-view producer for one figure-text unit.
const fixture = JSON.parse(readFileSync(new URL("../../src/test/fixtures/figure-text-review-view.json", import.meta.url), "utf8"));
test("Python figure-text reviewer view replays exactly", () => {
    validateJoinedReadingUnits(fixture.evidence, fixture.evidence_model_view);
    const unit = fixture.evidence_model_view.units[0];
    assert.equal(unit.source_type, "figure_text");
    assert.equal(unit.figure_text.text_only, true);
    assert.equal(Object.hasOwn(unit, "table_semantics"), false);
});
test("a figure-text view that drops or rewrites its node facts is rejected", () => {
    for (const mutate of [
        (v) => { v.units[0].figure_text.notice = "已人工核对"; },
        (v) => { v.units[0].figure_text.complete_node = !v.units[0].figure_text.complete_node; },
        (v) => { delete v.units[0].figure_text; },
        (v) => { v.units[0].figure_text.node_id = "other"; },
    ]) {
        const view = structuredClone(fixture.evidence_model_view);
        mutate(view);
        assert.throws(() => validateJoinedReadingUnits(fixture.evidence, view));
    }
});
//# sourceMappingURL=figure-text-review-view.test.js.map