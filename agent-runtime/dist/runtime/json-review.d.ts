export declare const JSON_REVIEW_VERSION = "document-source-json-review/v1";
export declare const HOST_NOTICE_REVIEW_VERSION = "document-source-json-review/host-notice-v3";
export declare const HOST_STATUS_REVIEW_VERSION = "document-source-json-review/host-status-v2";
export declare const SEGMENT_BOUND_REVIEW_VERSION = "document-source-json-review/segment-bound-v4";
export declare const MAX_REVIEW_JSON_BYTES = 65536;
/** Only the isolated Host projection opts in; normal assistant text is untouched. */
export declare function jsonReviewSource(request: any): Record<string, any> | undefined;
export declare function projectJsonReviewSource(review: Record<string, any>): Record<string, any>;
/** Only strip presentation at the review boundary, never JSON content. */
export declare function jsonReviewBody(text: string): string;
export declare function jsonReviewCarrier(source: Record<string, any>, text: string): Record<string, unknown>;
