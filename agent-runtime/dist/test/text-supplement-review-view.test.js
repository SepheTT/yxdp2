import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { repositoryRoot } from "../contracts.js";
import { validateJoinedReadingUnits } from "../runtime/joined-reading-view.js";
const cases = JSON.parse(readFileSync(resolve(repositoryRoot, "backend/tests/fixtures/text_supplement/review-view.json"), "utf8"));
for (const fixture of cases) {
    test(`Python → Node recognition replay: ${fixture.name}`, () => {
        validateJoinedReadingUnits(fixture.evidence, fixture.evidence_model_view);
        const changed = structuredClone(fixture.evidence_model_view);
        changed.units[0].evidence_recognition.notice = "tampered";
        assert.throws(() => validateJoinedReadingUnits(fixture.evidence, changed), /replay_mismatch/);
        if (fixture.evidence_model_view.units[0].evidence_recognition.issue_codes.length) {
            const lossy = structuredClone(fixture.evidence_model_view);
            lossy.units[0].evidence_recognition.issue_codes = [];
            assert.throws(() => validateJoinedReadingUnits(fixture.evidence, lossy), /replay_mismatch/);
        }
    });
}
test("ordinary, whole and mixed body evidence use the same delivery contract", () => {
    const shape = (value) => Array.isArray(value) ? "array"
        : value === null ? "null"
            : typeof value === "object" ? Object.fromEntries(Object.keys(value).sort().map(k => [k, shape(value[k])]))
                : typeof value;
    const bodies = cases.slice(0, 3);
    for (const key of ["evidence", "evidence_model_view"]) {
        const expected = shape(bodies[0][key].units[0]);
        for (const fixture of bodies) {
            const unit = fixture[key].units[0];
            assert.deepEqual(shape(unit), expected);
            assert.doesNotMatch(JSON.stringify(unit), /receipt_hash|repair_ref|text.supplement|source_proof|"segments"|confirmation_receipt|tsb_/);
        }
    }
});
//# sourceMappingURL=text-supplement-review-view.test.js.map