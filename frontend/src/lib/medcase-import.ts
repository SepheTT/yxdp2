import { cancelMedcaseImport, retryMedcaseImport, submitMedcaseImport } from "@/lib/api";

/**
 * 任务接口走前端同源 /aimcapi，由 Next 服务端固定代理到
 * <院内导入服务地址，见部署配置 MEDCASE_IMPORT_API_URL>，与页面访问入口无关，浏览器无需直连导入实例。
 */
export const MED_EXT_API = "/aimcapi";

export const EXT_INST_ID = ""; // 活 C：改为后端调用后删除
const EXT_TOKEN = "";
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
  `medcase-import:v1:${JSON.stringify([MED_EXT_API, userId, extUserId, EXT_INST_ID])}`;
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
function responseMessage(
  data: { detail?: unknown; message?: string },
  fallback: string,
) {
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail))
    return data.detail.map((item) => item.msg || "参数错误").join("；");
  return data.message || fallback;
}
export function createMedcaseImportApi(extUserId: string) {
  async function request<T>(
    path: string,
    method = "GET",
    body?: unknown,
    signal?: AbortSignal,
  ): Promise<T> {
    if (!MED_EXT_API)
      throw new MedImportError("未配置医疗外部系统地址，请联系管理员");
    if (!extUserId.trim())
      throw new MedImportError(
        "当前账号未配置医疗外部系统用户 ID，请联系管理员",
      );
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) controller.abort();
    const timer = setTimeout(abort, 30000);
    try {
      const response = await fetch(path, {
        method,
        signal: controller.signal,
        credentials: "omit",
        headers: {
          "X-Ext-Token": EXT_TOKEN,
          "X-User-Id": extUserId,
          "X-Inst-Id": EXT_INST_ID,
          ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const raw = await response.text();
      let data;
      try {
        data = raw ? JSON.parse(raw) : {};
      } catch {
        throw new MedImportError(
          `外部接口返回格式错误 (${response.status})`,
          response.status,
        );
      }
      if (!response.ok || data?.success === false)
        throw new MedImportError(
          responseMessage(data || {}, `外部请求失败 (${response.status})`),
          response.status,
        );
      return data as T;
    } catch (error) {
      if (signal?.aborted || error instanceof MedImportError) throw error;
      throw new MedImportError(
        controller.signal.aborted
          ? "外部接口请求超时，请重试"
          : "外部接口连接失败，请检查网络后重试",
      );
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
    }
  }
  return {
    listInpatientTasks: (
      page: number,
      pageSize: number,
      signal?: AbortSignal,
    ) =>
      request<ImportHistory>(
        `/aimcapi/medical-record-import/tasks?${new URLSearchParams({ page: String(page), page_size: String(pageSize) })}`,
        "GET",
        undefined,
        signal,
      ),
    createBatch: (codes: string[], category_ids: string[] = []) =>
      submitMedcaseImport<ImportBatch>("inpatient", codes, category_ids),
    retryBatchTask: (id: string) =>
      retryMedcaseImport("inpatient", id),
    getBatch: (id: string, signal?: AbortSignal) =>
      request<ImportBatch>(
        `/aimcapi/medical-record-import/batch/${encodeURIComponent(id)}`,
        "GET",
        undefined,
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
      return request<TaskList>(
        `/aimcapi/tasks?${params}`,
        "GET",
        undefined,
        signal,
      );
    },
    getTask: (id: string, signal?: AbortSignal) =>
      request<ImportTask>(
        `/aimcapi/tasks/taskInfo?task_id=${encodeURIComponent(id)}&include_logs=false`,
        "GET",
        undefined,
        signal,
      ),
    getLogs: (id: string, signal?: AbortSignal) =>
      request<{ logs: ImportTaskLog[]; total: number }>(
        `/aimcapi/tasks/${encodeURIComponent(id)}/logs?limit=50`,
        "GET",
        undefined,
        signal,
      ),
    taskAction: (id: string, action: "cancel" | "retry") =>
      action === "retry" ? retryMedcaseImport("discharged", id) : cancelMedcaseImport(id),
  };
}
export type MedcaseImportApi = ReturnType<typeof createMedcaseImportApi>;
