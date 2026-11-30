import { ApiRequestError } from "@/lib/api";
import {
  cancelMedcaseImport,
  queryMedcaseImport,
  retryMedcaseImport,
  submitMedcaseImport,
} from "@/lib/hospital-api";

/**
 * 病案导入的提交、查询、轮询全部走平台后端 /api/v1/medcase-import 代理；
 * 浏览器不持有导入服务地址、令牌、机构号或工号，由后端按登录账号代填。
 */
export const MED_EXT_API = "/medcase-import";
export type ImportStatus = "pending" | "running" | "success" | "failed";
export type ImportTaskScope = "all" | "mine";
export interface ImportItem {
  mc_code: string;
  task_id?: string;
  status: ImportStatus;
  message: string;
  mcid?: string;
  source: "oracle" | "xml";
  sync_results?: Record<string, unknown>;
}
export interface ImportBatch {
  batch_id: string;
  total: number;
  items: ImportItem[];
  source: "oracle" | "xml";
}
export interface ImportHistoryItem extends ImportItem {
  task_id: string;
  batch_id: string;
  created_at: string | null;
  completed_at: string | null;
}
export interface ImportHistory {
  summary: ImportSummary;
  items: ImportHistoryItem[];
  total: number;
  page: number;
  page_size: number;
}
export interface ImportSummary {
  total: number;
  success: number;
  failed: number;
  processing: number;
  cancelled?: number;
}
export interface ImportTask {
  id: string;
  task_type: string;
  task_entity_key?: string;
  task_data?: Record<string, unknown> | null;
  status: number;
  current_step: string;
  priority: number;
  created_at: string;
  started_at?: string;
  completed_at?: string;
  error_message?: string;
  result?: Record<string, unknown>;
}
export interface ImportTaskLog {
  id: number;
  log_type: string;
  log_content: string;
  created_at: string;
}
export interface TaskList {
  stats: {
    total: number;
    pending: number;
    running: number;
    retry: number;
    completed: number;
    failed: number;
    cancelled: number;
  };
  tasks: ImportTask[];
  total: number;
  page: number;
  page_size: number;
}
export interface TaskResult {
  success: boolean;
  message: string;
  data?: { results?: { mc_code: string; status: string; message: string }[] };
}
export const TASK_STATUSES: Record<number, string> = {
  0: "等待中",
  1: "执行中",
  2: "重试中",
  3: "已取消",
  4: "失败",
  5: "已完成",
};
export const STEP_LABELS: Record<string, string> = {
  crawler: "抓取图片",
  ocr: "OCR识别",
  ocr_process: "处理OCR结果",
  import_data: "导入数据",
  completed: "已完成",
};
export const isActiveTask = (status: number) => [0, 1, 2].includes(status);
export const canCancelTask = (status: number) => status === 0 || status === 2;
export const canRetryTask = (status: number) => status === 4;
export const batchFinished = (batch: ImportBatch) =>
  batch.items.length > 0 &&
  batch.items.every(
    (item) => item.status === "success" || item.status === "failed",
  );
export const normalizeImportCodes = (text: string) => [
  ...new Set(text.split(/[\s,，]+/).filter(Boolean)),
];
export function validateInpatientCodes(codes: string[]): string | null {
  if (!codes.length) return "请输入病案号";
  if (codes.length > 20) return "每批最多导入 20 份病历";
  const invalid = codes.filter((code) => !/^[A-Za-z0-9]+-\d+$/.test(code));
  return invalid.length
    ? `病案号格式不正确：${invalid.join("、")}。格式为字母数字-数字`
    : null;
}
export function mergeImportBatch(
  previous: ImportBatch,
  current: ImportBatch,
): ImportBatch {
  const rejected = previous.items.filter(
    (item) =>
      !item.task_id &&
      item.status === "failed" &&
      !current.items.some((next) => next.mc_code === item.mc_code),
  );
  const items = [...current.items, ...rejected];
  return { ...current, items, total: items.length };
}
export const importStorageKey = (userId: string, extUserId: string) =>
  `medcase-import:v1:${JSON.stringify([MED_EXT_API, userId, extUserId])}`;
export function restoreImportBatch(
  storage: Pick<Storage, "getItem">,
  key: string,
): ImportBatch | null {
  try {
    const batch = JSON.parse(storage.getItem(key) || "null");
    if (
      !batch ||
      typeof batch.batch_id !== "string" ||
      !Array.isArray(batch.items) ||
      !batch.items.length
    )
      return null;
    if (
      !batch.items.every(
        (item: ImportItem) =>
          item &&
          typeof item.mc_code === "string" &&
          typeof item.message === "string" &&
          ["pending", "running", "success", "failed"].includes(item.status),
      )
    )
      return null;
    return batch as ImportBatch;
  } catch {
    return null;
  }
}
export class MedImportError extends Error {
  constructor(
    message: string,
    public status = 0,
  ) {
    super(message);
    this.name = "MedImportError";
  }
}
export function createMedcaseImportApi(extUserId: string) {
  async function request<T>(path: string, signal?: AbortSignal): Promise<T> {
    if (!extUserId.trim())
      throw new MedImportError(
        "当前账号未配置医疗外部系统用户 ID，请联系管理员",
      );
    try {
      return await queryMedcaseImport<T>(path, signal);
    } catch (error) {
      if (signal?.aborted) throw error;
      if (error instanceof ApiRequestError)
        throw new MedImportError(error.message, error.status);
      throw new MedImportError("外部接口连接失败，请检查网络后重试");
    }
  }
  return {
    listInpatientTasks: (
      page: number,
      pageSize: number,
      signal?: AbortSignal,
    ) =>
      request<ImportHistory>(
        `/medical-record-import/tasks?${new URLSearchParams({ page: String(page), page_size: String(pageSize) })}`,
        signal,
      ),
    createBatch: (codes: string[], category_ids: string[] = []) =>
      submitMedcaseImport<ImportBatch>("inpatient", codes, category_ids),
    retryBatchTask: (id: string) =>
      retryMedcaseImport("inpatient", id),
    getBatch: (id: string, signal?: AbortSignal) =>
      request<ImportBatch>(
        `/medical-record-import/batch/${encodeURIComponent(id)}`,
        signal,
      ),
    createTasks: (codes: string[], category_ids: string[] = []) =>
      submitMedcaseImport<TaskResult>("discharged", codes, category_ids),
    listTasks: (
      status: string,
      page: number,
      pageSize: number,
      signal?: AbortSignal,
      scope: ImportTaskScope = "all",
    ) => {
      const params = new URLSearchParams({
        page: String(page),
        page_size: String(pageSize),
        scope,
      });
      if (status !== "all") params.set("status", status);
      return request<TaskList>(`/tasks?${params}`, signal);
    },
    getTask: (id: string, signal?: AbortSignal) =>
      request<ImportTask>(
        `/tasks/taskInfo?task_id=${encodeURIComponent(id)}&include_logs=false`,
        signal,
      ),
    getLogs: (id: string, signal?: AbortSignal) =>
      request<{ logs: ImportTaskLog[]; total: number }>(
        `/tasks/${encodeURIComponent(id)}/logs?limit=50`,
        signal,
      ),
    taskAction: (id: string, action: "cancel" | "retry") =>
      action === "retry" ? retryMedcaseImport("discharged", id) : cancelMedcaseImport(id),
  };
}
export type MedcaseImportApi = ReturnType<typeof createMedcaseImportApi>;
