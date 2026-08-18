import { Pool } from "pg";
import { PostgresSessionRepository } from "../postgres/index.js";
import type { PostgresSessionRepositoryOptions } from "../postgres/types.js";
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
