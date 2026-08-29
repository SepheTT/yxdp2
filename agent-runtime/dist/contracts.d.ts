export declare const CONTRACT_FILES: readonly ["authoring-candidate-snapshot.schema.json", "authoring-draft-get-args.schema.json", "authoring-draft-revise-args.schema.json", "capability-grant.schema.json", "model-gateway-request.schema.json", "model-stream.schema.json", "model-receipt.schema.json", "tool-invocation.schema.json", "tool-receipt.schema.json", "completion-request.schema.json", "completion-receipt.schema.json", "tool-acceptance.schema.json", "tool-accepted-entry.schema.json", "tool-invocation-status.schema.json", "host-directive.schema.json", "assistant-finalization-request.schema.json", "assistant-finalization-receipt.schema.json", "run-skill-result.schema.json", "committed-messages.schema.json", "live-event.schema.json", "run-binding-entry.schema.json", "run-terminal-entry.schema.json", "agent-event.schema.json"];
export declare const repositoryRoot: string;
export declare const contractRoot: string;
export declare function validateContract(schemaFile: string, value: unknown): {
    valid: boolean;
    errors: string[];
};
export declare function canonicalBytes(value: unknown): Buffer;
export declare function canonicalSha256(value: unknown): string;
export declare function projectHashPreimage(domain: string, input: unknown): unknown;
export declare function canonicalDomainHash(domain: string, input: unknown): string;
export declare function uuidV5(namespace: string, name: string): string;
export declare function readRuntimeConstants(): Record<string, unknown>;
export declare function readDefaultAgentSystemPrompt(): string;
