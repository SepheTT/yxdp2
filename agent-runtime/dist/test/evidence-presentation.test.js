import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { validateJoinedReadingUnits } from "../runtime/joined-reading-view.js";
test("versioned section paths and exact repeated coverage survive cross-language replay", () => {
    const fixture = JSON.parse(readFileSync("src/test/fixtures/joined-reading-v21.json", "utf8")).reviewer_context;
    const evidence = fixture.evidence;
    const view = fixture.evidence_model_view;
    evidence.evidence_presentation_version = view.evidence_presentation_version = "document-evidence-presentation/v1";
    evidence.section_context_policy = view.section_context_policy = "Organization only; claims require Read.";
    for (let i = 0; i < evidence.units.length; i++) {
        const section = { role: "organization_only_not_citable", path: ["Treatment", "Follow-up may require maintenance"] };
        evidence.units[i].section_context = structuredClone(section);
        view.units[i].section_context = structuredClone(section);
    }
    evidence.source_coverage = { sources: [
            { doc_id: "one", instruction: "No source-wide absence", excluded_pages: [3] },
            { doc_id: "two", instruction: "No source-wide absence", excluded_pages: [] },
        ] };
    view.source_coverage = { shared_source_instruction: "No source-wide absence", sources: evidence.source_coverage.sources.map(({ instruction, ...s }) => ({ ...s, instruction_ref: "source_coverage.shared_source_instruction" })) };
    validateJoinedReadingUnits(evidence, view);
    for (const mutate of [
        (v) => { v.units[0].section_context.path = []; },
        (v) => { v.units[0].section_context.role = "citable"; },
        (v) => { v.source_coverage.sources[0].excluded_pages = []; },
        (v) => { v.evidence_presentation_version = "unknown"; },
    ]) {
        const changed = structuredClone(view);
        mutate(changed);
        assert.throws(() => validateJoinedReadingUnits(evidence, changed));
    }
});
test("v2 omits unbound organizational text but preserves formally read text and rejects reinjection", () => {
    const fixture = JSON.parse(readFileSync("src/test/fixtures/joined-reading-v21.json", "utf8")).reviewer_context;
    const evidence = fixture.evidence, view = fixture.evidence_model_view;
    evidence.evidence_presentation_version = view.evidence_presentation_version = "document-evidence-presentation/v2";
    evidence.section_context_policy = view.section_context_policy = "Read needed canonical headings through normal source gates.";
    for (const unit of evidence.units)
        unit.section_context = { role: "organization_only_not_citable", path: ["unread clinical condition"] };
    validateJoinedReadingUnits(evidence, view);
    const changed = structuredClone(view);
    changed.units[0].section_context = evidence.units[0].section_context;
    assert.throws(() => validateJoinedReadingUnits(evidence, changed), /replay_mismatch/);
    const lossy = structuredClone(view);
    delete lossy.units[0].reading_unit;
    assert.throws(() => validateJoinedReadingUnits(evidence, lossy));
});
test("v3 keeps v2 Review source validation, including full coverage and table/reading bindings", () => {
    const fixture = JSON.parse(readFileSync("src/test/fixtures/joined-reading-v21.json", "utf8")).reviewer_context;
    const evidence = fixture.evidence, view = fixture.evidence_model_view;
    evidence.evidence_presentation_version = view.evidence_presentation_version = "document-evidence-presentation/v3";
    evidence.section_context_policy = view.section_context_policy = "Read verified source text only.";
    validateJoinedReadingUnits(evidence, view);
    const lossy = structuredClone(view);
    delete lossy.units[0].reading_unit;
    assert.throws(() => validateJoinedReadingUnits(evidence, lossy));
});
//# sourceMappingURL=evidence-presentation.test.js.map