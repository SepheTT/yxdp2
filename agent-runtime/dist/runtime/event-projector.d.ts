import type { PostgresProjection, ProjectionCommitContext, ProjectionMutation, ProjectionSnapshot } from "../postgres/types.js";
export declare class YxdpRunProjection implements PostgresProjection {
    readonly name = "yxdp.run-projection.v1";
    projectCommit(context: ProjectionCommitContext): readonly ProjectionMutation[];
    rebuild(snapshot: ProjectionSnapshot): readonly ProjectionMutation[];
}
