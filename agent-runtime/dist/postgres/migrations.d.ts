import type { Pool, PoolClient } from "pg";
export declare function validateSchemaName(schema: string): string;
export declare function quoteIdentifier(identifier: string): string;
export interface PostgresMigrationOptions {
    schema?: string;
}
export declare function applyPostgresSessionMigrations(database: Pool | PoolClient, options?: PostgresMigrationOptions): Promise<void>;
