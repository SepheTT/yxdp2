/**
 * The external-write half of a general Skill's saved-version Preview.
 *
 * A Skill that binds a write operation carries exactly the same promise a
 * Workflow write step does: 样例 by default, 真实写入 only behind an explicit
 * confirmation, never an automatic retry, and a publish that depends on a real
 * proven run rather than on a page remembering it ran one. This module holds
 * that logic as plain values so both halves — the run request and the publish
 * verdict — can be tested without a browser.
 */

import type {
  ExternalOperationCatalog,
  SkillExternalWriteReadiness,
} from "@/lib/api";
import type { ExternalWriteTarget } from "./workflow-mode/v2/WorkflowV2ExternalWriteDialog";

import { resolveBindings, type OperationBinding } from "./external-operation-selection";

export type ExternalWriteTestMode = "sample" | "real";

/**
 * The bound writes, named the way the confirmation shows them.
 *
 * Read operations are deliberately absent: they are called in both modes, so
 * listing them under 「真实执行时将发送」 would misstate what the choice controls.
 */
export function externalWriteTargets(
  bindings: OperationBinding[],
  catalog: ExternalOperationCatalog | null,
): ExternalWriteTarget[] {
  return resolveBindings(bindings, catalog)
    .filter((item) => item.operation?.effect === "write")
    .map((item) => ({
      systemName: item.connection?.display_name ?? "",
      operationName: item.operation?.display_name ?? "",
      fieldNames: (item.operation?.request_fields ?? []).map((field) => field.display_name),
    }));
}

/**
 * How far the operation catalog has got.
 *
 * This has to be a state rather than "did we get any targets", because an
 * unloaded catalog and a version with no writes both produce zero targets — and
 * treating the first as the second is exactly how a run reaches a live system
 * with nobody having chosen anything.
 */
export type ExternalCatalogStatus = "loading" | "ready" | "failed";

export type ExternalWriteGate =
  /** Start the run, sending exactly these options. */
  | { kind: "allowed"; runtimeOptions: Record<string, unknown> }
  /** Open the confirmation for these targets first. */
  | { kind: "confirm"; targets: ExternalWriteTarget[] }
  /** Do not start the run; show this, in business language. */
  | { kind: "blocked"; reason: string };

const CATALOG_LOADING =
  "正在确认这个版本会用到哪些外部系统，稍等一下再开始测试。";
const CATALOG_FAILED =
  "暂时读不到可用操作清单，无法确认这次测试会不会真实写入外部系统。请稍后重试，或联系信息中心。";
const BINDING_UNRESOLVED =
  "这个版本绑定的外部操作当前不可用，请联系信息中心确认后再测试。";

/**
 * The single decision for "may this run start, and with what".
 *
 * Both the veto in front of the run and the panel above it read this one
 * function, so what the screen says and what the run does cannot disagree.
 *
 * Only the saved-version route can reach an external operation at all — the
 * draft 试跑 runs the edit box's prompt with no runtime tools — so a draft test
 * is never gated and never carries a mode.
 */
export function externalWriteRunGate(input: {
  savedVersionRun: boolean;
  /** The *saved* version's bindings; an unsaved tick must not add a target. */
  bindings: OperationBinding[];
  catalogStatus: ExternalCatalogStatus;
  catalog: ExternalOperationCatalog | null;
  chosenMode: ExternalWriteTestMode | null;
}): ExternalWriteGate {
  if (!input.savedVersionRun || input.bindings.length === 0) {
    return { kind: "allowed", runtimeOptions: {} };
  }
  if (input.catalogStatus === "loading") return { kind: "blocked", reason: CATALOG_LOADING };
  if (input.catalogStatus === "failed") return { kind: "blocked", reason: CATALOG_FAILED };

  const resolved = resolveBindings(input.bindings, input.catalog);
  // A binding the catalog cannot resolve is not "no write": it is an operation
  // whose effect this build does not know, so it must not be run blind.
  if (resolved.some((item) => !item.connection || !item.operation)) {
    return { kind: "blocked", reason: BINDING_UNRESOLVED };
  }

  const targets = externalWriteTargets(input.bindings, input.catalog);
  if (targets.length === 0) {
    // Reads only. The mode is still sent explicitly so the request can never be
    // mistaken for an older client that had no choice to make.
    return { kind: "allowed", runtimeOptions: { external_write_test_mode: "sample" } };
  }
  if (input.chosenMode === null) return { kind: "confirm", targets };
  return { kind: "allowed", runtimeOptions: { external_write_test_mode: input.chosenMode } };
}

/** What the last run proved, in one line, for the test panel. */
export function describeExternalWriteMode(mode: ExternalWriteTestMode | null): string {
  if (mode === "real") return "本次为真实写入，外部系统里的数据已经真的改动。";
  if (mode === "sample") return "本次只检查字段映射，没有向外部系统真实写入。";
  return "开始测试前需要先选择写入方式。";
}

/** Why the host will not accept this Version for publishing yet. */
const READINESS_REASON_MESSAGES: Record<string, string> = {
  external_operation_proof_required: "还没有用当前的外部操作设置完整测试过一次，请先运行一次已保存版本测试。",
  external_operation_proof_owner_unknown: "这个能力还没有负责人，无法确认由谁完成过测试，请联系管理员。",
  external_operations_runtime_not_supported: "当前的运行方式不支持外部操作，请调整后重新保存。",
  connection_not_found: "绑定的外部系统已经不存在，请重新选择。",
  connection_inactive: "绑定的外部系统已停用，请联系信息中心。",
  connection_not_ready: "绑定的外部系统需要重新检查连接，请联系信息中心。",
  operation_not_found: "绑定的外部操作已被删除，请重新选择。",
  operation_contract_mismatch: "外部操作的字段已经被改动，请重新测试一次。",
  external_operation_unavailable: "绑定的外部操作暂时不可用，请联系信息中心。",
  // The host's own stable code (`AMBIGUOUS_OPERATION_ID_CODE`). Keyed on the
  // real value, not a paraphrase of it: under the old alias this refusal fell
  // through to the generic "请重新测试一次", which cannot fix anything — the
  // runtime tool signature carries no connection, so two systems sharing one
  // operation name stays unrunnable until the information centre renames one.
  external_operation_id_ambiguous:
    "有多个系统使用了同一个操作名称，平台无法确定该调用哪一个；请让信息中心区分开后再发布。",
};

export function externalWriteReadinessMessage(reason: string | null | undefined): string {
  const key = String(reason || "");
  if (!key) return "";
  return READINESS_REASON_MESSAGES[key] ?? "当前的外部操作设置还不能发布，请重新测试一次。";
}

export type ExternalWritePublishView = {
  /** Whether to show this block at all. */
  visible: boolean;
  ready: boolean;
  /** 「已用样例测试过」 / 「已真实写入测试过」 / the reason it is not ready. */
  message: string;
  /** 系统 > 业务操作, one line per bound write. */
  operationLines: string[];
};

/**
 * The publish-time projection of the host's verdict.
 *
 * Every fact here comes from `readiness`; nothing is inferred from a run this
 * page happened to see, which is what makes it survive a refresh and what makes
 * a connection edit invalidate it without the page having to notice.
 */
export function externalWritePublishView(
  readiness: SkillExternalWriteReadiness | null,
): ExternalWritePublishView {
  if (!readiness || !readiness.applicable) {
    return { visible: false, ready: true, message: "", operationLines: [] };
  }
  const operationLines = (readiness.write_operations ?? []).map(
    (item) => `${item.system_name || "未命名系统"} > ${item.operation_name || "未命名操作"}`,
  );
  if (!readiness.ready) {
    return {
      visible: true,
      ready: false,
      message: externalWriteReadinessMessage(readiness.reason_code),
      operationLines,
    };
  }
  const message =
    readiness.test_mode === "real"
      ? "已完成真实写入测试，可以发布。"
      : readiness.test_mode === "sample"
        ? "已完成样例测试（外部写入未真实发送），可以发布。"
        : "外部操作检查通过，可以发布。";
  return { visible: true, ready: true, message, operationLines };
}
