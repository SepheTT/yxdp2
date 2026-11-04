import { createHash } from "node:crypto";
import { canonicalSha256, contractRoot } from "../contracts.js";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
const hash = (value) => `sha256:${canonicalSha256(value)}`;
const textHash = (value) => `sha256:${createHash("sha256").update(value, "utf8").digest("hex")}`;
const length = (value) => Array.from(value).length;
const equal = (a, b) => canonicalSha256(a) === canonicalSha256(b);
// The policy is shared with Python; cross-language fixtures verify its interpreter.
const rules = JSON.parse(readFileSync(resolve(contractRoot, "recognition-view.json"), "utf8"));
function recognitionView(value, figure, table) {
    if (value === null || typeof value !== "object" || Array.isArray(value))
        return value;
    const pick = (keys) => Object.fromEntries(keys.filter((k) => Object.hasOwn(value, k)).map((k) => [k, structuredClone(value[k])]));
    if (rules.record_keys.some((k) => Object.hasOwn(value, k)))
        return pick(rules.record_keys);
    const result = pick([...rules.keys, ...(table ? rules.table_keys : [])]);
    result.notice = figure ? rules.figure_notice : rules.notice;
    // Ordinary snapshots already carry original OCR limitations as issue codes.
    const issues = new Set(result.issue_codes ?? []);
    if (issues.size)
        result.issue_codes = [...issues].sort();
    return result;
}
/** Reconstruct the Python model evidence view; a rehashed but lossy view fails. */
export function validateJoinedReadingUnits(evidence, view) {
    if (!Array.isArray(evidence.units) ||
        !Array.isArray(evidence.documents) ||
        !Array.isArray(view.units)) {
        throw new Error("agent_review_joined_view_invalid");
    }
    const originals = evidence.units;
    const presentation = evidence.evidence_presentation_version;
    if (presentation !== undefined &&
        ![
            "document-evidence-presentation/v1",
            "document-evidence-presentation/v2",
            "document-evidence-presentation/v3",
        ].includes(presentation)) {
        throw new Error("agent_review_presentation_version_invalid");
    }
    if (presentation !== undefined) {
        if (view.evidence_presentation_version !== presentation ||
            !equal(view.section_context_policy, evidence.section_context_policy)) {
            throw new Error("agent_review_presentation_binding_invalid");
        }
        const expectedCoverage = structuredClone(evidence.source_coverage);
        const sources = expectedCoverage?.sources;
        if (Array.isArray(sources) &&
            sources.length > 1 &&
            typeof sources[0]?.instruction === "string" &&
            sources[0].instruction.length > 0 &&
            sources.every((s) => s.instruction === sources[0].instruction)) {
            expectedCoverage.shared_source_instruction = sources[0].instruction;
            sources.forEach((s) => {
                delete s.instruction;
                s.instruction_ref = "source_coverage.shared_source_instruction";
            });
        }
        if (expectedCoverage !== undefined && !equal(expectedCoverage, view.source_coverage)) {
            throw new Error("agent_review_presentation_coverage_mismatch");
        }
    }
    const units = originals.map((unit) => {
        const result = {};
        for (const key of [
            "unit_ref",
            "document_ref",
            "document_id",
            "document_title",
            "document_version",
            "usage",
            "evidence_role",
            "page_no",
            "locator",
            "source_type",
            "text",
            "evidence_recognition",
            "reading_status",
            "source_metadata",
        ]) {
            if (Object.hasOwn(unit, key))
                result[key] = structuredClone(unit[key]);
        }
        if (presentation === "document-evidence-presentation/v1" &&
            Object.hasOwn(unit, "section_context")) {
            const section = unit.section_context;
            if (section?.role !== "organization_only_not_citable" ||
                !Array.isArray(section.path) ||
                section.path.some((value) => typeof value !== "string")) {
                throw new Error("agent_review_section_context_invalid");
            }
            result.section_context = structuredClone(section);
        }
        if (unit.source_type === "figure_text") {
            // Mirrors Python model_evidence_unit_view: node position facts only, never coordinates.
            const ref = unit.structural_ref ?? {};
            const figure = {};
            for (const key of [
                "figure_id",
                "node_id",
                "page_no",
                "char_start",
                "char_end",
                "window_index",
                "window_count",
            ]) {
                figure[key] = structuredClone(ref[key]);
            }
            result.figure_text = {
                ...figure,
                text_only: true,
                notice: rules.figure_notice,
                complete_node: ref.window_count === 1,
            };
            if (ref.window_count > 1) {
                result.reading_status = "figure_node_not_fully_read";
                result.evidence_role = "canonical_node_text_window";
            }
        }
        else if (unit.structural_ref !== undefined) {
            const binding = unit.structural_ref?.table_context_binding;
            if (binding?.display === undefined)
                throw new Error("agent_review_joined_table_context_invalid");
            result.table_semantics = {};
            for (const key of ["context_scope", "relation_status", "display"]) {
                if (Object.hasOwn(binding, key))
                    result.table_semantics[key] = structuredClone(binding[key]);
            }
        }
        if (Object.hasOwn(result, "evidence_recognition")) {
            result.evidence_recognition = recognitionView(result.evidence_recognition, unit.source_type === "figure_text", unit.source_type === "table_row");
        }
        return result;
    });
    const byChunk = new Map();
    originals.forEach((original, index) => {
        if (original.reading_group_chunk_id) {
            if (byChunk.has(original.reading_group_chunk_id))
                throw new Error("agent_review_joined_duplicate_member");
            byChunk.set(original.reading_group_chunk_id, { original, visible: units[index] });
        }
    });
    const emitted = new Set();
    originals.forEach((original, index) => {
        const group = original.reading_group;
        if (group === undefined)
            return;
        const { group_id: groupId, ...unsigned } = group;
        const document = evidence.documents.find((d) => d.document_ref === original.document_ref);
        if (!["verified-cross-page-reading/v1", "verified-cross-page-reading/v2"].includes(group.schema_version) ||
            group.citable !== false ||
            group.complete !== true ||
            groupId !== hash(unsigned) ||
            !Array.isArray(group.members) ||
            group.members.length < 2 ||
            !document ||
            [
                "document_id",
                "parse_run_id",
                "projection_id",
                "document_ir_hash",
                "source_file_sha256",
            ].some((key) => group[key] !== document[key]) ||
            !group.members.some((m) => m.chunk_id === original.reading_group_chunk_id)) {
            throw new Error("agent_review_joined_binding_invalid");
        }
        if (group.members.some((m) => !byChunk.has(m.chunk_id))) {
            units[index].reading_status = "group_not_fully_read";
            return;
        }
        if (emitted.has(groupId))
            return;
        emitted.add(groupId);
        let text = "";
        const spans = [];
        for (const member of group.members) {
            const { original: authority, visible: target } = byChunk.get(member.chunk_id);
            const value = authority.text;
            if (typeof value !== "string" ||
                !equal(authority.reading_group, group) ||
                textHash(value) !== member.text_hash ||
                authority.page_no !== member.page_no ||
                authority.locator !== member.locator ||
                member.char_start !== length(text) ||
                member.char_end !== length(text) + length(value)) {
                throw new Error("agent_review_joined_span_invalid");
            }
            text += value;
            spans.push({
                unit_ref: authority.unit_ref,
                page_no: member.page_no,
                locator: member.locator,
                char_start: member.char_start,
                char_end: member.char_end,
            });
            delete target.text;
            delete target.reading_status;
            target.text_location = {
                reading_unit_id: groupId,
                char_start: member.char_start,
                char_end: member.char_end,
            };
        }
        if (textHash(text) !== group.text_hash)
            throw new Error("agent_review_joined_text_invalid");
        byChunk.get(group.members[0].chunk_id).visible.reading_unit = {
            reading_unit_id: groupId,
            citable: false,
            complete: true,
            text,
            recognition_status: group.recognition_status,
            human_review_status: group.human_review_status,
            source_spans: spans,
        };
    });
    if (!equal(units, view.units))
        throw new Error("agent_review_joined_view_replay_mismatch");
}
//# sourceMappingURL=joined-reading-view.js.map