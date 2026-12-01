import {
  API_BASE,
  ApiRequestError,
  type PatientRecordEncounter as PlatformPatientRecordEncounter,
  type SkillRunProgressEvent,
  userHeaders,
} from "@/lib/api";

type ApiResponse<T> = {
  success?: boolean;
  data?: T;
  error?: { code?: string; message?: string } | null;
  detail?: string | { code?: string; message?: string };
  message?: string;
};

function withQuery(path: string, query: Record<string, string | number | boolean | null | undefined>) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value != null) params.set(key, String(value));
  }
  return params.size ? `${path}?${params}` : path;
}

async function requestJson<T>(path: string, init: RequestInit = {}, timeoutMs?: number): Promise<T> {
  const headers = new Headers(userHeaders());
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  new Headers(init.headers).forEach((value, key) => headers.set(key, value));
  const timeout = timeoutMs === undefined ? undefined : AbortSignal.timeout(timeoutMs);
  const signal = timeout && init.signal ? AbortSignal.any([timeout, init.signal]) : timeout ?? init.signal;
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers, signal });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    if (timeout?.aborted) throw new ApiRequestError(408, "请求超时，请稍后重试");
    throw new ApiRequestError(0, "无法连接平台，请检查网络后重试");
  }
  const payload = await response.json().catch(() => null) as ApiResponse<T> | null;
  const detail = payload?.detail;
  const message = typeof detail === "string" ? detail : detail?.message;
  if (!response.ok || payload?.success === false || payload === null) {
    throw new ApiRequestError(
      response.status,
      payload?.error?.message || message || payload?.message || response.statusText || "操作未完成，请稍后重试",
      payload?.error?.code || (typeof detail === "object" ? detail?.code : undefined),
      message,
      detail,
    );
  }
  // 与主线 isApiEnvelope 同一判定：带 success 且带 data/error 的才是封装。
  if (typeof payload.success === "boolean" && ("data" in payload || "error" in payload)) return payload.data as T;
  return payload as T;
}

function requestFormData<T>(path: string, body: FormData) {
  return requestJson<T>(path, { method: "POST", body });
}

const recordId = (value: string) => encodeURIComponent(value);

/** 主线病历类型加院内药师工作台用到的可选字段（后端未返回时为空，页面按空处理）。 */
export type PatientRecordEncounter = PlatformPatientRecordEncounter & {
  clinical_context?: {
    department?: string | null;
    ward?: string | null;
    bed_no?: string | null;
    sex?: string | null;
    age?: number | string | null;
    diagnoses?: string[];
    admission_status?: 'inpatient' | 'discharged' | 'outpatient' | null;
  } | null;
  read_state?: MedcaseReadState | null;
};

export async function getFilexCredential(
  signal?: AbortSignal,
): Promise<{ token: string }> {
  return requestJson('/auth/filex-credential', { signal, cache: 'no-store' });
}

export type SkillConversationTurn = {
  run_id: string;
  status: string;
  question: string;
  conclusion: string;
  /** The finished report body, so a reopened conversation shows it instead of a link. */
  report?: string | null;
  /** Already stored in the report table (saving is a deliberate click, never automatic). */
  saved?: boolean;
  /** Why a failed turn stopped, so the reader is not left with an empty answer. */
  error?: string | null;
  created_at: string | null;
  ended_at: string | null;
};

export type SavedRunReport = { saved: boolean; report_id: string; report_kind?: string; title?: string };

/** Store one run's finished report into the report table; the same click twice is a no-op. */
export async function saveSkillRunReport(runId: string): Promise<SavedRunReport> {
  return requestJson<SavedRunReport>('/medcase-reports', {
    method: 'POST',
    body: JSON.stringify({ run_id: runId }),
  });
}

export async function createSkillConversationTurn(payload: {
  skill_id: string;
  skill_version_id?: string;
  encounter_id?: string;
  version_id?: string;
  content: string;
  inputs?: Record<string, unknown>;
  input_files?: string[];
  supplementary_files?: Array<Record<string, unknown>>;
}): Promise<{
  run_id: string;
  status: string;
  question: string;
  conversation_key: string;
}> {
  return requestJson('/skill-conversations/turns', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function listSkillConversationTurns(
  skillId: string,
  encounterId = '',
  versionId = '',
): Promise<{ items: SkillConversationTurn[]; conversation_key: string }> {
  return requestJson(
    withQuery('/skill-conversations/turns', {
      skill_id: skillId,
      encounter_id: encounterId,
      version_id: versionId,
    }),
  );
}

export type SkillRunProgressUpdate = {
  status: string;
  events: SkillRunProgressEvent[];
  next_after_seq: number;
  event_count: number;
  terminal: boolean;
  /** Characters of the finished report the server will replay next (0 = none). */
  report_chars?: number;
};

/**
 * Tail one background run's durable progress log over the data-stream transport.
 *
 * The server owns no live channel: it re-reads `general_run_events` from
 * `afterSeq`, so a closed tab/reconnect resumes with the last seen cursor and
 * never restarts the run. Callers still read `/skill-runs/{runId}/progress` for
 * the first snapshot; this only continues from there.
 */
export async function streamSkillRunProgress(
  runId: string,
  options: {
    afterSeq?: number;
    signal?: AbortSignal;
    onUpdate: (update: SkillRunProgressUpdate) => void;
    /** Display-only "generating" text; the terminal result is authoritative. */
    onDraft?: (draft: { text: string; round: number }) => void;
    /**
     * The finished report body, replayed by the server in chunks so it reads as
     * being written. `done` closes the replay; `text` is always the chunk text.
     */
    onReportDelta?: (delta: { text: string; seq: number; done: boolean }) => void;
    /** Last report chunk already shown; a reconnect resumes after it. */
    reportChunk?: number;
  },
): Promise<void> {
  if (typeof fetch !== 'function')
    throw new ApiRequestError(500, '当前环境不支持运行进度订阅');
  const response = await fetch(
    `${API_BASE}/skill-runs/${encodeURIComponent(runId)}/stream?after_seq=${options.afterSeq ?? 0}&report_chunk=${options.reportChunk ?? 0}`,
    {
      headers: { ...userHeaders(), Accept: 'text/plain' },
      cache: 'no-store',
      signal: options.signal,
    },
  );
  if (!response.ok) {
    const body = await response.text().catch(() => '');
    throw new ApiRequestError(
      response.status,
      body || response.statusText || '运行进度订阅失败',
    );
  }
  const reader = response.body?.getReader();
  if (!reader) throw new ApiRequestError(500, '运行进度流不可读');
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() ?? '';
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        if (trimmed.startsWith('d:')) return;
        if (!trimmed.startsWith('2:')) continue;
        let parts: unknown;
        try {
          parts = JSON.parse(trimmed.slice(2));
        } catch {
          continue;
        }
        if (!Array.isArray(parts)) continue;
        for (const part of parts as Array<Record<string, unknown>>) {
          if (part?.type === 'skill_run_progress') {
            options.onUpdate({
              status: String(part.status || ''),
              events: Array.isArray(part.events)
                ? (part.events as SkillRunProgressEvent[])
                : [],
              next_after_seq: Number(part.nextAfterSeq || 0),
              event_count: Number(part.eventCount || 0),
              terminal: Boolean(part.terminal),
              report_chars: Number(part.reportChars || 0),
            });
          } else if (part?.type === 'skill_run_draft') {
            options.onDraft?.({
              text: String(part.text || ''),
              round: Number(part.round || 0),
            });
          } else if (part?.type === 'skill_run_report_delta') {
            options.onReportDelta?.({
              text: String(part.delta || ''),
              seq: Number(part.seq || 0),
              done: Boolean(part.done),
            });
          } else if (part?.type === 'skill_run_error') {
            throw new ApiRequestError(
              503,
              String(part.message || '运行进度订阅中断'),
            );
          }
        }
      }
    }
  } finally {
    try {
      await reader.cancel();
    } catch {
      // The stream may already be closed by the server.
    }
    reader.releaseLock?.();
  }
}

export type MedcaseRecord = {
  id: string;
  userid: string | null;
  platform_user_id: string | null;
  instid: string | null;
  patient_code: string | null;
  patient_name: string | null;
  visit_type: number;
  visit_number: string | null;
  visit_date: string | null;
  mc_code: string | null;
  note: string | null;
  created_at: string | null;
  updated_at: string | null;
  can_edit: boolean;
  can_delete: boolean;
  category_ids?: string[];
  gender?: string | null;
  age?: number | string | null;
  department?: string | null;
  diagnosis?: string | null;
  bed_number?: string | null;
  admission_status?: 'inpatient' | 'discharged' | 'outpatient' | null;
  read_state?: MedcaseReadState;
};

export type MedcaseCategory = {
  id: string;
  name: string;
  parent_id: string | null;
  sort_order: number;
};

export function getMedcaseImportProfile(signal?: AbortSignal) {
  return requestJson<{ med_ext_id: string | null }>(
    '/auth/me',
    { signal, cache: 'no-store' },
    30000,
  );
}

export type MedcaseAutoRead = {
  job_id: string;
  kind: 'inpatient' | 'discharged' | 'manual';
  mc_code: string;
  remote_task_id: string | null;
  status: string;
  error_code: string | null;
  version_id: string | null;
  encounter_id: string | null;
  updated_at: string;
  can_retry: boolean;
};

export type MedcaseReadState = {
  detail_count: number;
  version_id: string | null;
  encounter_id: string | null;
  has_version: boolean;
  status: string;
  using_previous: boolean;
  job: MedcaseAutoRead | null;
};

export type MedcaseBatchReadItem = {
  medcase_id: string;
  status: 'accepted' | 'reused' | 'failed';
  job?: MedcaseAutoRead;
  error_code?: string;
};

export function readMedcaseBatch(medcaseIds: string[]) {
  return requestJson<{ items: MedcaseBatchReadItem[] }>('/medcases/read-batch', {
    method: 'POST',
    body: JSON.stringify({ medcase_ids: medcaseIds }),
  });
}

export function readMedcase(id: string) {
  return requestJson<MedcaseAutoRead>(`/medcases/${recordId(id)}/read`, {
    method: 'POST',
  });
}

export function getMedcaseImportConfig(signal?: AbortSignal) {
  return requestJson<{ auto_read_enabled: boolean }>('/medcase-import/config', {
    signal,
    cache: 'no-store',
  });
}

export function queryMedcaseAutoReads(
  kind: 'inpatient' | 'discharged',
  task_ids: string[],
  signal?: AbortSignal,
) {
  return requestJson<{ enabled: boolean; items: MedcaseAutoRead[] }>(
    '/medcase-import/auto-reads/query',
    {
      method: 'POST',
      body: JSON.stringify({ kind, task_ids }),
      signal,
      cache: 'no-store',
    },
  );
}

export function retryMedcaseAutoRead(jobId: string) {
  return requestJson<MedcaseAutoRead>(
    `/medcase-import/auto-reads/${encodeURIComponent(jobId)}/retry`,
    { method: 'POST' },
  );
}

export function retryMedcaseImport(
  kind: 'inpatient' | 'discharged',
  task_id: string,
) {
  return requestJson<{ success: boolean; message: string }>(
    '/medcase-import/retry',
    {
      method: 'POST',
      body: JSON.stringify({ kind, task_id }),
    },
    35000,
  );
}

export function cancelMedcaseImport(task_id: string) {
  return requestJson<{ success: boolean; message: string }>(
    '/medcase-import/cancel',
    {
      method: 'POST',
      body: JSON.stringify({ kind: 'discharged', task_id }),
    },
    35000,
  );
}

/** 病案导入查询代理：路径相对 /medcase-import，后端按登录账号代填导入服务凭据。 */
export function queryMedcaseImport<T>(path: string, signal?: AbortSignal) {
  return requestJson<T>(`/medcase-import${path}`, { signal, cache: 'no-store' }, 30000);
}

export async function submitMedcaseImport<T>(
  kind: 'inpatient' | 'discharged',
  mc_codes: string[],
  category_ids: string[],
) {
  try {
    return await requestJson<T>(
      '/medcase-import',
      {
        method: 'POST',
        body: JSON.stringify({ kind, mc_codes, category_ids }),
      },
      35000,
    );
  } catch (error) {
    if (error instanceof ApiRequestError && [0, 408].includes(error.status)) {
      throw new ApiRequestError(
        error.status,
        '导入提交结果未知，请检查任务列表后再重试',
      );
    }
    throw error;
  }
}

export function listMedcaseCategories(signal?: AbortSignal) {
  return requestJson<MedcaseCategory[]>('/medcase-categories', {
    signal,
    cache: 'no-store',
  });
}

export function createMedcaseCategory(name: string, parent_id: string | null) {
  return requestJson<{ id: string }>('/medcase-categories', {
    method: 'POST',
    body: JSON.stringify({ name, parent_id }),
  });
}

export function renameMedcaseCategory(id: string, name: string) {
  return requestJson<{ success: boolean }>(
    `/medcase-categories/${encodeURIComponent(id)}`,
    {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    },
  );
}

export function deleteMedcaseCategory(id: string) {
  return requestJson<{ success: boolean }>(
    `/medcase-categories/${encodeURIComponent(id)}`,
    { method: 'DELETE' },
  );
}

export function assignMedcaseCategories(
  medcase_ids: string[],
  category_ids: string[],
  mode: 'replace' | 'add' | 'remove' | 'move',
  source_category_id?: string,
) {
  return requestJson<{ success: boolean }>('/medcase-categories/assign', {
    method: 'POST',
    body: JSON.stringify({ medcase_ids, category_ids, mode, source_category_id }),
  });
}

export function listMedcases(params: Record<string, string | number>) {
  const query = new URLSearchParams(
    Object.entries(params)
      .filter(([, value]) => value !== '')
      .map(([key, value]) => [key, String(value)]),
  );
  return requestJson<{ items: MedcaseRecord[]; total: number }>(
    `/medcases?${query}`,
  );
}

export function deleteMedcase(id: string) {
  return requestJson<{ deleted: boolean }>(`/medcases/${recordId(id)}`, {
    method: 'DELETE',
  });
}

/** 病案智能体报告：单项智能体结果 + 患者综合报告。 */
export type MedcaseReportRecord = {
  id: string;
  report_kind: 'summary' | 'item';
  mcid: string | null;
  mc_code: string | null;
  patient_name: string | null;
  title: string;
  remark: string;
  agent_id: string | null;
  agent_name: string | null;
  agent_description: string | null;
  content_size: number | null;
  status: number | null;
  created_by: string | null;
  /** 创建人显示名（后端按用户表回查，查不到退回用户编号）。 */
  created_by_name?: string | null;
  created_at: string | null;
  job_id: string | null;
  job_item_id: string | null;
  result_id: string | null;
};

export type ReportSource = {
  source_kind: string | null;
  document_name: string | null;
  page_no: number | null;
  quote: string | null;
  source_ref?: string | null;
  location?: string | null;
  original_source_url?: string | null;
  version_id?: string | null;
  parse_run_id?: string | null;
  unit_id?: string | null;
  quality?: string | null;
  scan_origin?: string | null;
  page_handwriting_signal?: string | null;
  /** 跳到病历原文用：哪份病历、在哪条明细（与主线结果页的出处定位同一格式）。 */
  encounter_id?: string | null;
  original_page_url?: string | null;
  source_date?: string | null;
  locator?: import('@/lib/api').SnapshotLocator | null;
  original_locations?: { locator: import('@/lib/api').SnapshotLocator; start: number; end: number }[];
  start?: number;
  end?: number;
};

export type MedcaseReportDetail = MedcaseReportRecord & {
  content: string | null;
  reviewed_content: string | null;
  sources_json?: Record<string, ReportSource> | null;
};

export function listMedcaseReports(
  params: Record<string, string | number | boolean>,
) {
  const query = new URLSearchParams(
    Object.entries(params)
      .filter(([, value]) => value !== '' && value !== false)
      .map(([key, value]) => [key, String(value)]),
  );
  return requestJson<{ items: MedcaseReportRecord[]; total: number }>(
    `/medcase-reports?${query}`,
  );
}

export function getMedcaseReport(id: string, kind?: 'summary' | 'item') {
  const query = kind ? `?report_kind=${kind}` : '';
  return requestJson<MedcaseReportDetail>(
    `/medcase-reports/${recordId(id)}${query}`,
  );
}

/** 药师审核：保存草稿或发布（发布后状态变为已审核）。 */
export function reviewMedcaseReport(
  id: string,
  body: { content: string; publish: boolean },
  kind?: 'summary' | 'item',
) {
  const query = kind ? `?report_kind=${kind}` : '';
  return requestJson<MedcaseReportDetail>(
    `/medcase-reports/${recordId(id)}/review${query}`,
    {
      method: 'POST',
      body: JSON.stringify(body),
    },
  );
}

/** 行内编辑报告备注：只改备注，不动正文和审核状态。 */
export function updateMedcaseReportRemark(
  id: string,
  body: { remark: string },
  kind?: 'summary' | 'item',
) {
  const query = kind ? `?report_kind=${kind}` : '';
  return requestJson<{ id: string; remark: string }>(
    `/medcase-reports/${recordId(id)}/remark${query}`,
    {
      method: 'PATCH',
      body: JSON.stringify(body),
    },
  );
}

/** 删除报告：AI 原文和药师审核内容一起删，不可恢复。 */
export function deleteMedcaseReport(id: string, kind?: 'summary' | 'item') {
  const query = kind ? `?report_kind=${kind}` : '';
  return requestJson<{ deleted: boolean }>(
    `/medcase-reports/${recordId(id)}${query}`,
    { method: 'DELETE' },
  );
}

/** 病案智能体页读取的病案概览（表头、摘要、分类计数、本账号的病历副本）。 */
export type MedcaseSummary = {
  patient_name?: string | null;
  gender?: string | null;
  age?: number | null;
  diagnosis?: string | null;
  summary?: string | null;
  admission_date?: string | null;
  discharge_date?: string | null;
  department?: string | null;
  bed_number?: string | null;
  visit_number?: string | null;
  height?: string | null;
  weight?: string | null;
  sba?: string | null;
};

export type MedcaseWorkspace = {
  medcase: MedcaseRecord;
  summary: MedcaseSummary | null;
  categories: { key: string; label: string; count: number }[];
  record: {
    version_id: string | null;
    encounter_id: string | null;
    last_read_at: string | null;
  };
};

export type MedcaseDetailItem = {
  id: string;
  data_source: string;
  data_type: string;
  visit_date: string | null;
  preview: string;
  source_label: string;
  type_label: string;
};

export type MedcaseDetail = MedcaseDetailItem & {
  keywords: string[] | null;
  data_json: Record<string, unknown> | null;
  data_content: string;
  header_content: string | null;
  reference_source: string | null;
};

export function getMedcaseWorkspace(id: string) {
  return requestJson<MedcaseWorkspace>(`/medcases/${recordId(id)}/workspace`);
}

export function listMedcaseDetails(
  id: string,
  params: Record<string, string | number> = {},
) {
  const query = new URLSearchParams(
    Object.entries(params)
      .filter(([, value]) => value !== '')
      .map(([key, value]) => [key, String(value)]),
  );
  return requestJson<{ items: MedcaseDetailItem[]; total: number }>(
    `/medcases/${recordId(id)}/details?${query}`,
  );
}

export function getMedcaseDetail(
  id: string,
  detailId: string,
  signal?: AbortSignal,
) {
  return requestJson<MedcaseDetail>(
    `/medcases/${recordId(id)}/details/${recordId(detailId)}`,
    { signal },
  );
}

export type MedcaseClinicalTab = 'orders' | 'diagnosis' | 'labs' | 'course';

export type MedcaseClinicalItem = {
  detail_id: string;
  visit_date: string | null;
  data_source?: string;
  data_type?: string;
  source_label?: string;
  type_label?: string;
  fields: Partial<Record<string, string>>;
  /** 检验：整理不出项目和结果的行（不进主表，放在折叠分组里看原文）。 */
  unresolved?: boolean;
  /** 检验折叠分组：该行原文开头。 */
  preview?: string;
};

export type MedcaseClinicalPage = {
  items: MedcaseClinicalItem[];
  total: number;
  total_groups?: number;
  /** 检验：整理不出项目和结果的全部行（不受“仅异常”筛选影响）。 */
  unresolved_items?: MedcaseClinicalItem[];
  unresolved_total?: number;
  page_size?: number;
};

export function listMedcaseClinicalDetails(
  id: string,
  tab: MedcaseClinicalTab,
  filter: string,
  page: number,
  signal?: AbortSignal,
  groupBy?: 'start_date',
) {
  const query = new URLSearchParams({ tab, filter, page: String(page) });
  if (groupBy) query.set('group_by', groupBy);
  return requestJson<MedcaseClinicalPage>(
    `/medcases/${recordId(id)}/clinical-details?${query}`,
    { signal },
  );
}

export type AgentGroup = {
  id: string;
  name: string;
  description: string;
  status: number;
  type: number;
  sort_order: number;
  member_count: number;
  created_at: string;
  updated_at: string;
  members?: { agent_id: string; name: string | null; idx: number }[];
};

export type AgentGroupInput = {
  name: string;
  description: string;
  status: 1 | 2;
  agent_ids: string[];
};

export function listAgentGroups(params: Record<string, string | number>) {
  const query = new URLSearchParams(
    Object.entries(params)
      .filter(([, value]) => value !== '')
      .map(([key, value]) => [key, String(value)]),
  );
  return requestJson<{
    items: AgentGroup[];
    total: number;
    last_sort_order: number;
  }>(`/agent-groups?${query}`);
}

export function getAgentGroup(id: string) {
  return requestJson<AgentGroup>(`/agent-groups/${recordId(id)}`);
}

export function saveAgentGroup(body: AgentGroupInput, id?: string) {
  return requestJson<AgentGroup>(
    id ? `/agent-groups/${recordId(id)}` : '/agent-groups',
    {
      method: id ? 'PUT' : 'POST',
      body: JSON.stringify(body),
    },
  );
}

export function deleteAgentGroup(id: string) {
  return requestJson<{ deleted: boolean }>(`/agent-groups/${recordId(id)}`, {
    method: 'DELETE',
  });
}

export function moveAgentGroup(id: string, direction: 'up' | 'down') {
  return requestJson<{ message: string }>(
    `/agent-groups/${recordId(id)}/move`,
    {
      method: 'POST',
      body: JSON.stringify({ direction }),
    },
  );
}

export const BATCH_JOB_STATUSES = [
  '待处理',
  '运行中',
  '已暂停',
  '已停止',
  '已完成',
  '部分完成',
  '失败',
  '未运行',
] as const;

export const isActiveBatchJob = (status: string) =>
  ['待处理', '运行中', '已暂停'].includes(status);

export type BatchJobInput = {
  job_name: string;
  medcase_ids: string[];
  agent_id?: string;
  group_id?: string;
  concurrency: number;
  scheduled_at: string | null;
  request_id: string;
};

export type BatchJob = {
  id: string;
  job_name: string;
  status: string;
  group_id: string;
  group_name: string;
  concurrency: number;
  total_count: number;
  success_count: number;
  failed_count: number;
  skipped_count: number;
  progress: number;
  summary_total: number;
  summary_done: number;
  summary_failed: number;
  summary_skipped: number;
  scheduled_at: string | null;
  is_scheduled: boolean;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  error_msg: string | null;
  duration: number;
};

export type BatchJobItem = {
  id: string;
  patient_id: string;
  patient_name: string | null;
  patient_code: string | null;
  agent_id: string;
  agent_name: string;
  status: string;
  retry_count: number;
  result_id: string | null;
  duration: number | null;
  error_msg: string | null;
};

export type BatchJobPatient = {
  id: string;
  patient_id: string;
  patient_name: string | null;
  patient_code: string | null;
  status: string;
  error_msg: string | null;
};

const batchQuery = (params: Record<string, string | number>) =>
  new URLSearchParams(
    Object.entries(params)
      .filter(([, value]) => value !== '')
      .map(([key, value]) => [key, String(value)]),
  );

export function createBatchJob(body: BatchJobInput) {
  return requestJson<BatchJob>('/batch-jobs', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export type BatchJobBlocked = {
  medcase_id: string;
  agent_id: string;
  agent_name: string;
  code?: string | null;
  message: string;
};

/** 提交前检查：哪些病案不能由所选智能体运行（主线运行前同一套检查）。 */
export function precheckBatchJob(body: { medcase_ids: string[]; agent_id?: string; group_id?: string }) {
  return requestJson<{ blocked: BatchJobBlocked[]; unread_ids: string[] }>('/batch-jobs/precheck', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function listBatchJobs(params: Record<string, string | number>) {
  return requestJson<{ items: BatchJob[]; total: number }>(
    `/batch-jobs?${batchQuery(params)}`,
  );
}

export function batchJobStatistics(params: Record<string, string | number>) {
  return requestJson<Record<string, number>>(
    `/batch-jobs/statistics?${batchQuery(params)}`,
  );
}

export function getBatchJob(id: string) {
  return requestJson<BatchJob>(`/batch-jobs/${recordId(id)}`);
}

export function listBatchJobItems(id: string, page: number) {
  return requestJson<{ items: BatchJobItem[]; total: number }>(
    `/batch-jobs/${recordId(id)}/items?page=${page}&page_size=20`,
  );
}

export function listBatchJobPatients(id: string, page: number) {
  return requestJson<{ items: BatchJobPatient[]; total: number }>(
    `/batch-jobs/${recordId(id)}/patients?page=${page}&page_size=20`,
  );
}

export function getBatchJobPatientReport(
  jobId: string,
  patientRecordId: string,
) {
  return requestJson<{
    id: string;
    title: string;
    content: string;
    created_at: string;
  }>(
    `/batch-jobs/${recordId(jobId)}/patients/${recordId(patientRecordId)}/report`,
  );
}

export function controlBatchJob(
  id: string,
  action: 'pause' | 'continue' | 'stop',
) {
  return requestJson<BatchJob>(`/batch-jobs/${recordId(id)}/${action}`, {
    method: 'POST',
  });
}

export type BatchReportRow = {
  id: string;
  title: string;
  created_at: string;
  job_id: string;
  mcid: string | null;
  job_name: string | null;
  patient_record_id: string | null;
  patient_name: string | null;
  patient_code: string | null;
  agent_name: string | null;
};

export function listBatchReports(limit = 5) {
  return requestJson<{ items: BatchReportRow[] }>(
    `/batch-jobs/reports?limit=${limit}`,
  );
}

export function getBatchReportCount(day?: string) {
  return requestJson<{ count: number; date: string | null }>(
    `/batch-jobs/reports/count${day ? `?day=${encodeURIComponent(day)}` : ''}`,
  );
}

// ── 任务中心（协作任务）────────────────────────────────────────────
export type TaskScope = 'assigned' | 'created';

export type TaskMember = {
  user_id: string;
  name: string | null;
  avatar_url: string | null;
  hospital: string | null;
  department: string | null;
  title: string | null;
  role: string | null;
  org_ids: string[];
  org_names: string[];
  is_self: boolean;
};

export type TaskAttachment = { name: string; url: string; size: number };

export type TaskRow = {
  id: string;
  title: string;
  content: string;
  status: string;
  priority: number;
  org_id: string | null;
  creator_id: string;
  creator_name: string | null;
  due_at: string | null;
  assignee_total: number;
  assignee_done: number;
  submission_total: number;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  my_status: string | null;
  my_submission_count: number;
  pending_review_count: number;
  is_overdue: boolean;
};

export type TaskAssignee = {
  id: string;
  assignee_id: string;
  name: string | null;
  avatar_url: string | null;
  hospital: string | null;
  department: string | null;
  status: string;
  submission_count: number;
  accepted_at: string | null;
  last_submitted_at: string | null;
  completed_at: string | null;
};

export type TaskSubmission = {
  id: string;
  task_id: string;
  assignee_id: string;
  assignee_name: string | null;
  version: number;
  content: string;
  attachments: TaskAttachment[];
  review_status: string;
  review_comment: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
};

export type TaskPermissions = {
  accept: boolean;
  submit: boolean;
  review: boolean;
  cancel: boolean;
};

export type TaskDetail = {
  task: TaskRow;
  assignees: TaskAssignee[];
  submissions: TaskSubmission[];
  my: TaskAssignee | null;
  can: TaskPermissions;
};

export type TaskStats = {
  total: number;
  pending: number;
  in_progress: number;
  submitted: number;
  completed: number;
  cancelled: number;
  overdue: number;
  pending_review: number;
};

export type TaskCreateInput = {
  title: string;
  content: string;
  assignee_ids: string[];
  due_at: string | null;
};

export type TaskSubmissionInput = {
  content: string;
  attachments: TaskAttachment[];
};

export const TASK_STATUS_LABELS: Record<string, string> = {
  pending: '待接收',
  in_progress: '进行中',
  submitted: '待确认',
  completed: '已完成',
  cancelled: '已取消',
};

export const TASK_ASSIGNEE_STATUS_LABELS: Record<string, string> = {
  pending: '待接收',
  in_progress: '进行中',
  submitted: '待确认',
  completed: '已完成',
};

export const TASK_REVIEW_STATUS_LABELS: Record<string, string> = {
  pending: '待验收',
  approved: '已通过',
  rejected: '已驳回',
};

export const TASK_STATUS_TABS: { value: string | null; label: string }[] = [
  { value: null, label: '全部' },
  { value: 'pending', label: '待接收' },
  { value: 'in_progress', label: '进行中' },
  { value: 'submitted', label: '待确认' },
  { value: 'completed', label: '已完成' },
];

export function formatTaskDueDate(value: string | null): string {
  if (!value) return '未设置';
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value));
}

/** datetime-local（"2026-09-30T18:00"）按东八区解释成带时区的 ISO。 */
export function taskDueInputToISO(value: string): string | null {
  if (!value) return null;
  const normalized = value.length === 16 ? `${value}:00+08:00` : value;
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

export function listTaskMembers(keyword = '') {
  return requestJson<TaskMember[]>(
    `/tasks/members${keyword ? `?keyword=${encodeURIComponent(keyword)}` : ''}`,
  );
}

export function fetchTaskStats(scope: TaskScope) {
  return requestJson<TaskStats>(`/tasks/stats?scope=${scope}`);
}

export function listOrgTasks(params: {
  scope: TaskScope;
  status?: string | null;
  keyword?: string;
  page: number;
  page_size: number;
}) {
  const query = new URLSearchParams({
    scope: params.scope,
    page: String(params.page),
    page_size: String(params.page_size),
  });
  if (params.status) query.set('status', params.status);
  if (params.keyword) query.set('keyword', params.keyword);
  return requestJson<{
    items: TaskRow[];
    total: number;
    page: number;
    page_size: number;
  }>(`/tasks?${query}`);
}

export function createOrgTask(body: TaskCreateInput) {
  return requestJson<TaskDetail>('/tasks', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function getOrgTask(id: string) {
  return requestJson<TaskDetail>(`/tasks/${encodeURIComponent(id)}`);
}

export function acceptOrgTask(id: string) {
  return requestJson<TaskDetail>(`/tasks/${encodeURIComponent(id)}/accept`, {
    method: 'POST',
  });
}

export function submitOrgTaskArtifact(id: string, body: TaskSubmissionInput) {
  return requestJson<TaskDetail>(
    `/tasks/${encodeURIComponent(id)}/submissions`,
    {
      method: 'POST',
      body: JSON.stringify(body),
    },
  );
}

export function reviewOrgTaskSubmission(
  id: string,
  submissionId: string,
  action: 'approve' | 'reject',
  comment: string,
) {
  return requestJson<TaskDetail>(
    `/tasks/${encodeURIComponent(id)}/submissions/${encodeURIComponent(submissionId)}/review`,
    { method: 'POST', body: JSON.stringify({ action, comment }) },
  );
}

export function cancelOrgTask(id: string) {
  return requestJson<TaskDetail>(`/tasks/${encodeURIComponent(id)}/cancel`, {
    method: 'POST',
  });
}

// ── 药库管理（药房基础数据 / 药品近效期分析）──────────────────────

export type PharmacyRoom = {
  room_id: string;
  name: string;
  manager_user_id: string | null;
  manager_name: string;
  senior_manager_user_id: string | null;
  senior_manager_name: string;
  is_active: boolean;
  created_at?: string;
  updated_at?: string;
};

export type PharmacyResponsibleUser = { user_id: string; name: string };

export type PharmacyReportSummary = {
  report_id: string;
  title: string;
  created_by_name: string;
  created_at: string;
  upload_count: number;
  room_count: number;
};

export type PharmacyUpload = {
  upload_id: string;
  room_id: string | null;
  room_name: string;
  kind: 'stock' | 'consumption' | 'trace';
  kind_label: string;
  file_name: string;
  row_count: number;
  created_at: string;
};

export type PharmacyReportItem = {
  room_id: string;
  room_name: string;
  drug_name: string;
  spec: string;
  unit: string;
  stock_qty: number;
  consumption_qty: number;
  consumption_detail: {
    issue_document: number;
    issue_prescription: number;
    issue_dispense: number;
  };
  consumption_note: string;
  level: '临床' | '困难' | '紧急' | '正常';
  slow_moving: boolean;
  handling: string;
  owner_name: string;
  expiry_date: string | null;
  batch_no: string | null;
};

export type PharmacyReportDetail = {
  report: {
    report_id: string;
    title: string;
    created_by: string;
    created_by_name: string;
    created_at: string;
    updated_at: string;
  };
  uploads: PharmacyUpload[];
  items: PharmacyReportItem[];
  summary: {
    total: number;
    slow_moving: number;
    levels: Record<string, number>;
  };
};

export async function listPharmacyRooms(opts?: {
  include_inactive?: boolean;
}): Promise<PharmacyRoom[]> {
  const resp = await requestJson<{ items: PharmacyRoom[] }>(
    withQuery('/pharmacy/rooms', {
      include_inactive: opts?.include_inactive ? 'true' : undefined,
    }),
  );
  return resp.items;
}

export async function listPharmacyResponsibleUsers(): Promise<
  PharmacyResponsibleUser[]
> {
  const resp = await requestJson<{ items: PharmacyResponsibleUser[] }>(
    '/pharmacy/users',
  );
  return resp.items;
}

export async function createPharmacyRoom(payload: {
  name: string;
  manager_user_id?: string | null;
  senior_manager_user_id?: string | null;
}): Promise<PharmacyRoom> {
  return requestJson<PharmacyRoom>('/pharmacy/rooms', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function updatePharmacyRoom(
  roomId: string,
  payload: {
    name?: string;
    manager_user_id?: string | null;
    senior_manager_user_id?: string | null;
    is_active?: boolean;
  },
): Promise<PharmacyRoom> {
  return requestJson<PharmacyRoom>(
    `/pharmacy/rooms/${encodeURIComponent(roomId)}`,
    {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  );
}

export async function listPharmacyReports(): Promise<PharmacyReportSummary[]> {
  const resp = await requestJson<{ items: PharmacyReportSummary[] }>(
    '/pharmacy/reports',
  );
  return resp.items;
}

export async function createPharmacyReport(payload: {
  title: string;
}): Promise<{ report_id: string; title: string }> {
  return requestJson('/pharmacy/reports', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function getPharmacyReport(
  reportId: string,
): Promise<PharmacyReportDetail> {
  return requestJson<PharmacyReportDetail>(
    `/pharmacy/reports/${encodeURIComponent(reportId)}`,
  );
}

export async function deletePharmacyReport(reportId: string): Promise<void> {
  await requestJson(`/pharmacy/reports/${encodeURIComponent(reportId)}`, {
    method: 'DELETE',
  });
}

export async function uploadPharmacyReportFiles(
  reportId: string,
  payload: {
    room_id?: string | null;
    kind: 'stock' | 'consumption' | 'trace';
    files: File[];
  },
): Promise<PharmacyUpload[]> {
  const form = new FormData();
  if (payload.room_id) form.append('room_id', payload.room_id);
  form.append('kind', payload.kind);
  for (const file of payload.files) form.append('files', file);
  const data = await requestFormData<{ items: PharmacyUpload[] }>(
    `/pharmacy/reports/${encodeURIComponent(reportId)}/uploads`,
    form,
  );
  return data.items;
}

export async function deletePharmacyUpload(
  reportId: string,
  uploadId: string,
): Promise<void> {
  await requestJson(
    `/pharmacy/reports/${encodeURIComponent(reportId)}/uploads/${encodeURIComponent(uploadId)}`,
    { method: 'DELETE' },
  );
}

function saveBlobResponse(
  response: Response,
  blob: Blob,
  fallbackName: string,
): void {
  const disposition = response.headers.get('Content-Disposition') || '';
  let filename = fallbackName;
  const starMatch = disposition.match(/filename\*=UTF-8''([^\s;]+)/i);
  if (starMatch) {
    try {
      filename = decodeURIComponent(starMatch[1]);
    } catch {
      filename = fallbackName;
    }
  }
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

async function downloadXlsx(url: string, fallbackName: string): Promise<void> {
  const response = await fetch(url, {
    headers: userHeaders(),
    cache: 'no-store',
  });
  if (!response.ok) {
    let detail = '下载失败';
    try {
      const body = await response.json();
      detail = body?.detail || body?.error?.message || detail;
    } catch {
      // binary endpoint: keep fallback message
    }
    throw new ApiRequestError(response.status, detail);
  }
  saveBlobResponse(response, await response.blob(), fallbackName);
}

export async function downloadPharmacyTemplate(
  kind: 'stock' | 'consumption' | 'trace',
): Promise<void> {
  const names = {
    stock: '库存信息模板.xlsx',
    consumption: '消耗信息模板.xlsx',
    trace: '追溯码信息模板.xlsx',
  };
  await downloadXlsx(`${API_BASE}/pharmacy/templates/${kind}`, names[kind]);
}

export async function downloadPharmacyReport(reportId: string): Promise<void> {
  await downloadXlsx(
    `${API_BASE}/pharmacy/reports/${encodeURIComponent(reportId)}/export`,
    '近效期分析报表.xlsx',
  );
}

// ── 院内用户字段与办公文档绑定 ──────────────────────────────

/** 用户管理页的院内字段：病案导入外部用户 ID、办公文档令牌是否已绑定（后端未返回时为空）。 */
export type HospitalUserFields = {
  med_ext_id?: string | null;
  has_filex_binding?: boolean;
};

export type FilexBindingPayload = {
  token: string;
};

type FilexBindingStatus = { has_filex_binding: boolean };

export function setUserFilexBinding(
  userId: string,
  payload: FilexBindingPayload,
): Promise<FilexBindingStatus> {
  return requestJson(`/users/${encodeURIComponent(userId)}/filex-binding`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export function removeUserFilexBinding(userId: string): Promise<FilexBindingStatus> {
  return requestJson(`/users/${encodeURIComponent(userId)}/filex-binding`, {
    method: 'DELETE',
  });
}

// ── 智能体中心：标签（活 A 的最小接口） ─────────────────────

export type CapabilityTag = { skill_id: string; tag: string };

export function getCapabilityTag(skillId: string, signal?: AbortSignal) {
  return requestJson<CapabilityTag>(`/capability-library/${encodeURIComponent(skillId)}/tag`, { signal });
}

/** 空字符串清除标签。 */
export function setCapabilityTag(skillId: string, tag: string) {
  return requestJson<CapabilityTag>(`/capability-library/${encodeURIComponent(skillId)}/tag`, {
    method: 'PATCH',
    body: JSON.stringify({ tag }),
  });
}

/** 智能体中心按智能体组筛选：主线 listCapabilityLibrary 加 agent_group_id（活 A 的后端参数）。 */
export function listCapabilityLibraryByAgentGroup(
  query: Parameters<typeof import('@/lib/api').listCapabilityLibrary>[0] & { agent_group_id: string },
) {
  return requestJson<import('@/lib/api').CapabilityLibraryResult>(withQuery('/capability-library', {
    presentation: query?.presentation,
    kind: query?.kind,
    relation: query?.relation,
    lifecycle: query?.lifecycle,
    sort: query?.sort,
    q: query?.q,
    category: query?.category,
    processing_target: query?.processing_target,
    agent_group_id: query.agent_group_id,
    page: query?.page,
    page_size: query?.page_size,
  }));
}
