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
