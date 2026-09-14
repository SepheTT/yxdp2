type ObjectValue = Record<string, unknown>;
/** A single database snapshot; this path never materializes/drives a Session. */
export interface InputMeasurementSnapshot {
    session_id: string;
    run_id: string;
    attempt_id: string;
    terminal_outcome: string | null;
    fact: unknown;
    state: unknown;
    assistant_id: string;
    assistant: unknown;
    result_committed: boolean;
}
export declare function measureControlledNextInput(runId: string, input: ObjectValue, snapshot: InputMeasurementSnapshot | undefined): ObjectValue;
export {};
