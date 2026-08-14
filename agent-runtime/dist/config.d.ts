export interface RuntimeConfig {
    enabled: boolean;
    host: "127.0.0.1" | "::1";
    port: number;
    serviceToken: string | undefined;
    testOnlyEffectProbeEnabled: boolean;
}
export declare function assertForbiddenRuntimeConfiguration(environment: NodeJS.ProcessEnv): void;
export declare function loadRuntimeConfig(environment?: NodeJS.ProcessEnv): RuntimeConfig;
