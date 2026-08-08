/**
 * Which Skills may bind managed external operations, and how the选择 is shaped.
 *
 * The rule mirrors the host's single owner
 * (`external_operation_skill_tools.external_operations_runtime_eligible`)
 * exactly. It is duplicated here only to decide whether the选择区 is *shown*;
 * the server re-derives eligibility from the live rows on create-version,
 * runtime assembly and publish, so a UI that got this wrong could never smuggle
 * a binding through — it would just confuse the author.
 */

import type {
  ExternalOperationCatalog,
  ExternalOperationCatalogConnection,
  ExternalOperationCatalogOperation,
} from "@/lib/api";

import defaultAgentConstants from "./__fixtures__/default-agent-constants.json";

/**
 * The authoritative Default Agent identity, read from the one cross-boundary
 * fixture. `backend/tests/unit/test_default_agent_constants_fixture.py` fails if
 * this file drifts from `app/services/default_agent_constants.py`, so a guessed
 * literal here can no longer make the platform Default Agent look like it may
 * hold external operations while the host rejects it.
 */
export const DEFAULT_AGENT_SKILL_ID = defaultAgentConstants.DEFAULT_AGENT_SKILL_ID;
export const DEFAULT_AGENT_RUNTIME_ADAPTER = defaultAgentConstants.DEFAULT_AGENT_RUNTIME_ADAPTER;

export type ExternalOperationEligibilityInput = {
  executionProfile?: string | null;
  runtimeMode?: string | null;
  executionProtocol?: string | null;
  skillId?: string | null;
  runtimeAdapter?: string | null;
};

export function externalOperationsRuntimeEligible(input: ExternalOperationEligibilityInput): boolean {
  if (String(input.executionProfile ?? "") !== "general_flexible") return false;
  if (String(input.skillId ?? "").trim() === DEFAULT_AGENT_SKILL_ID) return false;
  if (String(input.runtimeAdapter ?? "").trim() === DEFAULT_AGENT_RUNTIME_ADAPTER) return false;
  const mode = String(input.runtimeMode ?? "default");
  if (mode === "default") return true;
  if (mode === "deep_agent") return String(input.executionProtocol ?? "") === "tool_runtime_v1";
  return false;
}

export type OperationBinding = { connection_id: string; operation_id: string };

export function bindingKey(binding: OperationBinding): string {
  return `${binding.connection_id}:${binding.operation_id}`;
}

export function normalizeBindings(raw: unknown): OperationBinding[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const bindings: OperationBinding[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const value = item as Record<string, unknown>;
    const connection_id = String(value.connection_id ?? "").trim();
    const operation_id = String(value.operation_id ?? "").trim();
    if (!connection_id || !operation_id) continue;
    const key = `${connection_id}:${operation_id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    bindings.push({ connection_id, operation_id });
  }
  return bindings.sort((left, right) => bindingKey(left).localeCompare(bindingKey(right)));
}

export function toggleBinding(bindings: OperationBinding[], binding: OperationBinding): OperationBinding[] {
  const key = bindingKey(binding);
  const without = bindings.filter((item) => bindingKey(item) !== key);
  return without.length === bindings.length
    ? normalizeBindings([...bindings, binding])
    : without;
}

export type ResolvedBinding = {
  binding: OperationBinding;
  connection: ExternalOperationCatalogConnection | null;
  operation: ExternalOperationCatalogOperation | null;
};

export function resolveBindings(
  bindings: OperationBinding[],
  catalog: ExternalOperationCatalog | null,
): ResolvedBinding[] {
  return bindings.map((binding) => {
    const connection = catalog?.connections.find((item) => item.connection_id === binding.connection_id) ?? null;
    const operation = connection?.operations.find((item) => item.operation_id === binding.operation_id) ?? null;
    return { binding, connection, operation };
  });
}

export const UNRESOLVED_OPERATION_MESSAGE = "请联系信息中心配置该操作";

/**
 * Natural-language preview line, exactly as the connection freeze fixes it:
 * `将使用：系统 > 操作`. An unresolved binding is named as such and blocks Apply.
 */
export function describeBindingsForApply(resolved: ResolvedBinding[]): {
  lines: string[];
  unresolved: string[];
  canApply: boolean;
} {
  const lines: string[] = [];
  const unresolved: string[] = [];
  for (const item of resolved) {
    if (item.connection && item.operation) {
      lines.push(`将使用：${item.connection.display_name} > ${item.operation.display_name}`);
    } else {
      unresolved.push(UNRESOLVED_OPERATION_MESSAGE);
    }
  }
  return { lines, unresolved, canApply: unresolved.length === 0 };
}

export function catalogIsEmpty(catalog: ExternalOperationCatalog | null): boolean {
  return !catalog || catalog.connections.every((connection) => connection.operations.length === 0);
}

export const EMPTY_CATALOG_MESSAGE =
  "信息中心还没有配置可用的外部操作。需要时请联系信息中心配置后再回来选择。";
