/**
 * Friendly copy for a failed saved-version preview.
 *
 * The preview status now comes from `GET /skill-editor/previews/{run_id}`, which
 * carries the backend's stable `authoring_result_*` code.  A terminal failure
 * must explain what actually went wrong instead of leaving the panel on the
 * generic "source unavailable" state.
 */

const PREVIEW_ERROR_MESSAGES: Record<string, string> = {
  workflow_encounter_batch_size_invalid: "请重新选择至少一份可运行的病历，再开始试跑。",
  authoring_result_contract_missing: "该版本声明了结果契约，但版本里没有保存契约定义，无法校验输出。",
  authoring_result_contract_invalid: "该版本的结果契约类型无效，请回到草稿修正输出约定。",
  authoring_result_text_empty: "运行结束但没有产生任何文本输出。",
  authoring_result_json_invalid: "输出不是合法 JSON，不符合该版本声明的结构化结果契约。",
  authoring_result_file_missing: "该版本声明输出文件，但本次运行没有产生任何文件。",
  deep_agent_preflight_failed: "Deep Agent 运行环境预检失败，请检查包内容和运行配置。",
  runtime_route_unavailable: "运行模型未配置，无法真实运行。",
  user_stop: "本次运行已被手动停止。",
};

export function savedVersionPreviewErrorMessage(errorText?: string | null): string {
  const raw = String(errorText || "").trim();
  if (!raw) return "运行失败，但没有返回具体原因。";

  const direct = PREVIEW_ERROR_MESSAGES[raw];
  if (direct) return direct;

  // Missing-keys carries its own payload: authoring_result_json_missing_keys:a,b
  if (raw.startsWith("authoring_result_json_missing_keys")) {
    const keys = raw.split(":").slice(1).join(":").trim();
    return keys
      ? `输出缺少该版本要求的字段：${keys}。`
      : "输出缺少该版本要求的字段。";
  }
  for (const [code, message] of Object.entries(PREVIEW_ERROR_MESSAGES)) {
    if (raw.startsWith(`${code}:`)) {
      const detail = raw.slice(code.length + 1).trim();
      return detail ? `${message}（${detail}）` : message;
    }
  }
  // Unknown code: show it verbatim rather than hiding the only clue we have.
  return `运行失败：${raw}`;
}

/** Convert FastAPI error payloads into render-safe, actionable text. */
export function savedVersionPreviewHttpErrorMessage(status: number, rawText: string): string {
  const fallback = `请求失败 (${status})`;
  if (!rawText.trim()) return fallback;
  try {
    const parsed = JSON.parse(rawText) as {
      error?: { message?: unknown } | string;
      message?: unknown;
      detail?: unknown;
    };
    const detail = parsed.detail;
    if (typeof parsed.message === "string" && parsed.message.trim()) return parsed.message;
    if (typeof parsed.error === "object" && typeof parsed.error?.message === "string") {
      return parsed.error.message;
    }
    if (typeof parsed.error === "string") return parsed.error;
    if (typeof detail === "string") return PREVIEW_ERROR_MESSAGES[detail] || detail;
    if (detail && typeof detail === "object") {
      const item = detail as { error?: unknown; fields?: unknown; message?: unknown };
      if (typeof item.message === "string" && item.message.trim()) return item.message;
      if (item.error === "missing_required_fields" && Array.isArray(item.fields)) {
        return `缺少必填输入：${item.fields.map(String).join("、")}`;
      }
      return `请求失败 (${status})：${JSON.stringify(detail)}`;
    }
  } catch {
    return rawText;
  }
  return fallback;
}
