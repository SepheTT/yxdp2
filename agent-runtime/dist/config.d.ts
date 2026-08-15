export interface RuntimeConfig {
    enabled: boolean;
    host: "127.0.0.1" | "::1";
    port: number;
    serviceToken: string | undefined;
    pythonGatewayUrl: string | undefined;
    pythonServiceToken: string | undefined;
    pgDsn: string | undefined;
    pgSchema: string;
    pgPoolMax: number;
    leaseTtlMs: number;
    leaseHeartbeatMs: number;
    testOnlyEffectProbeEnabled: boolean;
}
export declare function assertForbiddenRuntimeConfiguration(environment: NodeJS.ProcessEnv): void;
export declare function loadRuntimeConfig(environment?: NodeJS.ProcessEnv): RuntimeConfig;
