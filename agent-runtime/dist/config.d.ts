import { type Stats } from "node:fs";
export interface RuntimeConfig {
    enabled: boolean;
    host: "127.0.0.1" | "::1";
    port: number;
    serviceToken: string | undefined;
    pythonGatewayUrl: string | undefined;
    pythonServiceToken: string | undefined;
    pgDsn: string | undefined;
    pgDsnSource: "environment" | "file" | undefined;
    pgSchema: string;
    pgPoolMax: number;
    leaseTtlMs: number;
    leaseHeartbeatMs: number;
    testOnlyEffectProbeEnabled: boolean;
    deepAgentContextBudgetMode?: "off" | "bounded";
    deepAgentContextHistoryTurns?: number;
    deepAgentContextHistoryChars?: number;
}
export interface RuntimeConfigIo {
    lstat: (path: string) => Stats;
    stat: (path: string) => Stats;
    readFile: (path: string) => string;
}
export declare function assertForbiddenRuntimeConfiguration(environment: NodeJS.ProcessEnv): void;
export declare function loadRuntimeConfig(environment?: NodeJS.ProcessEnv, io?: RuntimeConfigIo): RuntimeConfig;
