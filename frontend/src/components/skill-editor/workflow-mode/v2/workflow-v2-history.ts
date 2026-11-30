/**
 * Read-only projection of a published V2 Workflow (old canvas retired, or feature flag off).
 *
 * The freeze is explicit: with the flag off, create / edit / test / publish /
 * run are all fail-closed, but an already published V2 stays *readable*, and a
 * V2 object is never degraded to a V1 editor. That means this projection may
 * only use facts that are already in the stored definition — the member-safe
 * node catalog is flag-gated too, so a step is named by the label the author
 * gave it, not by a second frontend copy of the node vocabulary.
 */

import type { SkillVersion } from "@/lib/api";

import { WORKFLOW_V2_DISABLED_MESSAGE } from "../workflow-format-dispatch";

export type ReadOnlyStep = {
  id: string;
  /** The author's own label. Never a node type or an internal id. */
  label: string;
};

export type ReadOnlyVersionSummary = {
  versionId: string;
  versionLabel: string;
  isPublished: boolean;
  createdAt: string | null;
  releaseNote: string | null;
  steps: ReadOnlyStep[];
  stepCount: number;
  /** Counts only — never the resolved documents themselves. */
  knowledgeDocumentCount: number;
  capabilityCount: number;
  externalConnectionCount: number;
};

function isV2(version: SkillVersion): boolean {
  const compiled = version.compiled_dsl as { format?: unknown } | null | undefined;
  return Boolean(compiled) && (compiled as { format?: unknown }).format === "general_workflow_v2";
}

function frozenCounts(compiled: unknown): Pick<
  ReadOnlyVersionSummary,
  "knowledgeDocumentCount" | "capabilityCount" | "externalConnectionCount"
> {
  const frozen = (compiled as { frozen_dependencies?: unknown } | null)?.frozen_dependencies;
  const manifest = (frozen && typeof frozen === "object" ? frozen : {}) as Record<string, unknown>;
  const knowledge = (manifest.knowledge_scopes ?? {}) as Record<string, { resolved_doc_ids?: unknown[] }>;
  const documents = new Set<string>();
  for (const entry of Object.values(knowledge)) {
    for (const docId of entry?.resolved_doc_ids ?? []) documents.add(String(docId));
  }
  const external = (manifest.external_operations ?? {}) as Record<string, { connection_id?: unknown }>;
  const connections = new Set<string>();
  for (const entry of Object.values(external)) {
    if (entry?.connection_id) connections.add(String(entry.connection_id));
  }
  return {
    knowledgeDocumentCount: documents.size,
    capabilityCount: Object.keys((manifest.skills ?? {}) as Record<string, unknown>).length,
    externalConnectionCount: connections.size,
  };
}

/**
 * Published V2 versions, newest first.
 *
 * Unpublished drafts are deliberately excluded: with the flag off there is no
 * way to continue editing one, so listing it would only offer a dead end.
 */
export function readOnlyV2History(versions: SkillVersion[], requestedVersionId?: string | null): ReadOnlyVersionSummary[] {
  // An exact-version link (a bookmark, 查看批量设置) shows that version only,
  // even after a later version replaced it as the published one.
  return versions
    .filter((version) => isV2(version) && (requestedVersionId ? version.skill_version_id === requestedVersionId : version.is_published))
    .map((version) => {
      const compiled = version.compiled_dsl as { nodes?: Array<Record<string, unknown>> } | null;
      const nodes = Array.isArray(compiled?.nodes) ? compiled?.nodes ?? [] : [];
      const steps: ReadOnlyStep[] = nodes
        .map((node) => ({
          id: String(node?.id ?? ""),
          label: String(node?.label ?? "").trim(),
        }))
        .filter((step) => step.id);
      return {
        versionId: version.skill_version_id,
        versionLabel: version.version_label,
        isPublished: Boolean(version.is_published),
        createdAt: version.created_at ?? null,
        releaseNote: (version.release_note ?? "") || null,
        steps,
        stepCount: steps.length,
        ...frozenCounts(version.compiled_dsl),
      };
    })
    .sort((left, right) => String(right.createdAt ?? "").localeCompare(String(left.createdAt ?? "")));
}

export const READ_ONLY_HISTORY_COPY = {
  title: "历史记录（只读）",
  // Same sentence the dispatcher froze, so the two surfaces cannot drift.
  unavailable: WORKFLOW_V2_DISABLED_MESSAGE,
  readable: "已发布的版本仍可在这里查看。",
  notCurrent: "这是你打开的历史版本，不是当前发布的版本。",
  requestedUnreadable: "你打开的这个流程版本已不能查看步骤（可能已删除或不是这种流程格式）；已发布的流程照常运行。",
  // The old flow canvas retired: published flows still run; their steps are view-only here.
  retired: "旧的流程编辑页已停用，已发布的流程照常运行。",
  retiredReadable: "这里只能查看各版本的步骤；要做新的批量、逐段或分步处理，请用新建技能。",
  noVersions: "这个流程还没有已发布的版本可以查看。",
  stepsTitle: "步骤",
  resourcesTitle: "本版本使用的资源",
  unnamedStep: "未命名步骤",
} as const;
