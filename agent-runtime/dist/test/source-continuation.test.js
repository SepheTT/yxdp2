import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { validateJoinedReadingUnits } from '../runtime/joined-reading-view.js';
const fixture = JSON.parse(readFileSync(new URL('../../src/test/fixtures/source-continuation-v2.json', import.meta.url), 'utf8'));
test('Python v2 exact continuation view roundtrip retains all original refs and text', () => {
    validateJoinedReadingUnits(fixture.evidence, fixture.evidence_model_view);
    const view = fixture.evidence_model_view;
    assert.equal(view.units.length, 3);
    assert.equal(view.units.filter((u) => u.reading_unit).length, 1);
    const text = Array.from(view.units[0].reading_unit.text);
    for (let i = 0; i < 3; i++) {
        const u = view.units[i], span = u.text_location;
        assert.equal(text.slice(span.char_start, span.char_end).join(''), fixture.evidence.units[i].text);
        assert.equal(u.unit_ref, fixture.evidence.units[i].unit_ref);
    }
});
test('v2 view cannot replace text, citation authority, member order or scope', () => {
    for (const mutate of [
        (v) => { v.units[0].reading_unit.text += 'x'; },
        (v) => { v.units[0].reading_unit.citable = true; },
        (v) => { v.units.reverse(); },
        (v) => { v.units[1].unit_ref = 'forged'; },
        (v) => { v.units[2].text_location.char_start = 0; },
    ]) {
        const v = structuredClone(fixture.evidence_model_view);
        mutate(v);
        assert.throws(() => validateJoinedReadingUnits(fixture.evidence, v));
    }
});
//# sourceMappingURL=source-continuation.test.js.map