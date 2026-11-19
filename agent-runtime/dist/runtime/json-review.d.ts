export declare const JSON_REVIEW_VERSION = "document-source-json-review/v1";
export declare const HOST_NOTICE_REVIEW_VERSION = "document-source-json-review/host-notice-v3";
export declare const HOST_STATUS_REVIEW_VERSION = "document-source-json-review/host-status-v2";
export declare const SEGMENT_BOUND_REVIEW_VERSION = "document-source-json-review/segment-bound-v4";
export declare const MAX_REVIEW_JSON_BYTES = 65536;
export declare const JSON_REVIEW_FORMAT_EXECUTION = "document-source-limited-explanation-review-execution/v3";
export declare const JSON_REVIEW_FORMAT_ERROR = "agent_review_incomplete:json_format_invalid";
export declare const JSON_REVIEW_FORMAT_MARKER = "[HOST_REVIEW_FORMAT_V1]";
export declare const JSON_REVIEW_FORMAT_FEEDBACK = "\nThe first response did not match response_schema. Review the same frozen candidate and evidence again. Return one JSON object with the required fields and exactly one check per segment in order (or only action=stop). Do not copy the source or write an answer.";
/** Only the isolated Host projection opts in; normal assistant text is untouched. */
export declare function jsonReviewSource(request: any): Record<string, any> | undefined;
export declare function projectJsonReviewSource(review: Record<string, any>): Record<string, any>;
/** Only strip presentation at the review boundary, never JSON content. */
export declare function jsonReviewBody(text: string): string;
export declare function jsonReviewCarrier(source: Record<string, any>, text: string): Record<string, unknown>;
