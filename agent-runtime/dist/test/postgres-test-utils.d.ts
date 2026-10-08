import { Pool } from "pg";
import { PostgresSessionRepository } from "../postgres/index.js";
import type { PostgresSessionRepositoryOptions } from "../postgres/types.js";
export declare function getPostgresTestDsn(environment?: NodeJS.ProcessEnv): string;
export declare function cleanupTestResources(...steps: Array<() => unknown | Promise<unknown>>): Promise<void>;
export interface PostgresTestDatabase {
    pool: Pool;
    repository: PostgresSessionRepository;
    schema: string;
    cleanup(): Promise<void>;
}
export declare function createPostgresTestDatabase(options?: Omit<PostgresSessionRepositoryOptions, "pool" | "schema"> & {
    poolMax?: number;
    schema?: string;
}): Promise<PostgresTestDatabase>;
