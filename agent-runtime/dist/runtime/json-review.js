import Ajv2020Module from "ajv/dist/2020.js";
import { canonicalSha256 } from "../contracts.js";
export const JSON_REVIEW_VERSION = "document-source-json-review/v1";
export const HOST_NOTICE_REVIEW_VERSION = "document-source-json-review/host-notice-v3";
export const HOST_STATUS_REVIEW_VERSION = "document-source-json-review/host-status-v2";
export const SEGMENT_BOUND_REVIEW_VERSION = "document-source-json-review/segment-bound-v4";
export const MAX_REVIEW_JSON_BYTES = 65_536;
export const JSON_REVIEW_FORMAT_EXECUTION = "document-source-limited-explanation-review-execution/v3";
export const JSON_REVIEW_FORMAT_ERROR = "agent_review_incomplete:json_format_invalid";
export const JSON_REVIEW_FORMAT_MARKER = "[HOST_REVIEW_FORMAT_V1]";
export const JSON_REVIEW_FORMAT_FEEDBACK = "\nThe first response did not match response_schema. Review the same frozen candidate and evidence again. Return one JSON object with the required fields and exactly one check per segment in order (or only action=stop). Do not copy the source or write an answer.";
/** Only the isolated Host projection opts in; normal assistant text is untouched. */
export function jsonReviewSource(request) {
    const context = request?.context;
    if (request?.task_name !== "default_agent_turn_v1" || !Array.isArray(context?.messages)
        || context.messages.length !== 1 || !Array.isArray(context.tools) || context.tools.length !== 0
        || !context.systemPrompt?.startsWith("# Frozen-answer evidence check\n")
        || !context.systemPrompt.includes("# Review output contract\n"))
        return undefined;
    const message = context.messages[0];
    if (message?.role !== "user" || typeof message.content !== "string")
        return undefined;
    let source;
    try {
        source = JSON.parse(message.content);
    }
    catch {
        return undefined;
    }
    if (source?.schema_version !== JSON_REVIEW_VERSION && source?.schema_version !== HOST_STATUS_REVIEW_VERSION && source?.schema_version !== HOST_NOTICE_REVIEW_VERSION && source?.schema_version !== SEGMENT_BOUND_REVIEW_VERSION)
        return undefined;
    if (source.schema_version === HOST_STATUS_REVIEW_VERSION
        && source.evidence?.source_coverage?.bounded_status_policy !== "host-bounded-status/v1")
        throw new Error("agent_review_json_context_invalid");
    if ([HOST_NOTICE_REVIEW_VERSION, SEGMENT_BOUND_REVIEW_VERSION].includes(source.schema_version) && source.evidence?.source_coverage?.bounded_status_policy !== "host-owned-notice/v2")
        throw new Error("agent_review_json_context_invalid");
    if (!/^sha256:[0-9a-f]{64}$/.test(source.review_context_hash) || !source.response_schema
        || (source.format_retry !== undefined && source.format_retry !== true)) {
        throw new Error("agent_review_json_context_invalid");
    }
    return source;
}
export function projectJsonReviewSource(review) {
    const contract = review.json_review;
    if (review.tool_contract_version !== "default-agent-controlled-excerpt-tool/v22"
        || ![JSON_REVIEW_VERSION, HOST_STATUS_REVIEW_VERSION, HOST_NOTICE_REVIEW_VERSION, SEGMENT_BOUND_REVIEW_VERSION].includes(contract?.schema_version)
        || (contract?.schema_version === HOST_STATUS_REVIEW_VERSION
            && review.evidence?.source_coverage?.bounded_status_policy !== "host-bounded-status/v1"))
        throw new Error("agent_review_json_context_invalid");
    if ([HOST_NOTICE_REVIEW_VERSION, SEGMENT_BOUND_REVIEW_VERSION].includes(contract.schema_version) && review.evidence?.source_coverage?.bounded_status_policy !== "host-owned-notice/v2")
        throw new Error("agent_review_json_context_invalid");
    const view = structuredClone(contract.source_view);
    const originalView = structuredClone(review.evidence_model_view);
    if (!Array.isArray(view?.units) || view.units.length !== review.evidence.units.length) {
        throw new Error("agent_review_json_sources_invalid");
    }
    for (const [index, unit] of view.units.entries()) {
        const original = review.evidence.units[index];
        if (!Array.isArray(unit.text_spans) || !unit.text_spans.length || unit.unit_ref !== original.unit_ref
            || unit.text_spans.some((span, n) => typeof span.text !== "string"
                || span.span_id !== `u${index + 1}s${n + 1}` || Object.keys(span).sort().join() !== "span_id,text")
            || unit.text_spans.map((span) => span.text).join("") !== original.text) {
            throw new Error("agent_review_json_sources_invalid");
        }
        delete unit.text_spans;
        delete originalView.units[index].text;
    }
    if (canonicalSha256(view) !== canonicalSha256(originalView))
        throw new Error("agent_review_json_sources_invalid");
    return {
        schema_version: contract.schema_version,
        review_context_hash: review.review_context_hash,
        question: review.question,
        candidate: Object.fromEntries(Object.entries(review.candidate).filter(([key]) => !["candidate_hash", "question_hash"].includes(key))),
        evidence: contract.source_view,
        response_schema: contract.response_schema,
        ...(review.review_execution?.schema_version === JSON_REVIEW_FORMAT_EXECUTION ? { format_retry: true } : {}),
        ...(review.answer_contract === undefined ? {} : { answer_contract: review.answer_contract }),
    };
}
/** Only strip presentation at the review boundary, never JSON content. */
export function jsonReviewBody(text) {
    const opening = /^[ \t\r\n]*```(?:json)?[ \t]*\r?\n/.exec(text);
    if (!opening)
        return text;
    const closing = /\r?\n```[ \t\r\n]*$/.exec(text);
    return text.slice(opening[0].length, closing ? closing.index : text.length);
}
/** JSON.parse checks the full grammar first; this pass rejects duplicate keys
 * without reserializing or losing the original wire text sent to Python. */
function strictReviewObject(body) {
    const value = JSON.parse(body);
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
        throw new Error("agent_review_incomplete:json_object_required");
    }
    const objects = [];
    const tokens = /"(?:[^"\\]|\\[\s\S])*"|[{}\[\]]/g;
    for (const token of body.matchAll(tokens)) {
        if (token[0] === "{")
            objects.push(new Set());
        else if (token[0] === "[")
            objects.push(null);
        else if (token[0] === "}" || token[0] === "]")
            objects.pop();
        else if (/^[ \t\r\n]*:/.test(body.slice(token.index + token[0].length))) {
            const keys = objects[objects.length - 1];
            const key = JSON.parse(token[0]);
            if (keys.has(key))
                throw new Error("agent_review_incomplete:json_duplicate_key");
            keys.add(key);
        }
    }
    return value;
}
export function jsonReviewCarrier(source, text) {
    if (Buffer.byteLength(text, "utf8") > MAX_REVIEW_JSON_BYTES)
        throw new Error("agent_review_incomplete:json_size_limit");
    let args;
    try {
        args = strictReviewObject(jsonReviewBody(text));
    }
    catch (error) {
        if (source.format_retry === true && (error instanceof SyntaxError
            || (error instanceof Error && error.message === "agent_review_incomplete:json_object_required"))) {
            throw new Error(JSON_REVIEW_FORMAT_ERROR);
        }
        throw error;
    }
    const Ajv = Ajv2020Module;
    const ajv = new Ajv({ strict: false, allErrors: source.format_retry === true });
    let validate = ajv.compile(source.response_schema);
    let valid = validate(args);
    if (!valid && source.schema_version === SEGMENT_BOUND_REVIEW_VERSION) {
        // Never authorize support here. Preserve only this known policy violation
        // for Python's existing unbound-ref rejection and native revision path.
        // The advertised schema stays strict; unknown spans/positions stay invalid.
        const rejectionEnvelope = structuredClone(source.response_schema);
        for (const item of rejectionEnvelope.properties.segment_checks.prefixItems ?? []) {
            delete item.allOf[0].then.properties.source_span_ids.items;
        }
        validate = ajv.compile(rejectionEnvelope);
        valid = validate(args);
    }
    const checked = args;
    const wrongPosition = checked.action === "review" && Array.isArray(checked.segment_checks)
        && checked.segment_checks.some((row, index) => typeof row?.segment_id === "string" && row.segment_id !== source.candidate.segments[index]?.segment_id);
    if (!valid) {
        const invalidRefs = validate.errors?.some(({ instancePath, keyword }) => /^\/segment_checks\/\d+\/(?:source_span_ids|segment_id)(?:\/|$)/.test(instancePath)
            && ["enum", "const", "minItems", "uniqueItems"].includes(keyword));
        throw new Error(source.format_retry === true && !wrongPosition && !invalidRefs
            ? JSON_REVIEW_FORMAT_ERROR : "agent_review_incomplete:json_schema_invalid");
    }
    if (wrongPosition) {
        throw new Error("agent_review_incomplete:json_segment_identity_invalid");
    }
    // Preserve raw JSON for Python's strict duplicate-key decoding and source
    // validation. This internal carrier cannot itself authorize publication.
    return { action: args.action, review_json: text };
}
//# sourceMappingURL=json-review.js.map