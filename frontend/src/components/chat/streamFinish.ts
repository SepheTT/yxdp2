import { chatReviewFailureMessage } from "@/lib/chat-review-failure";

/** Server-written failure explanations start with this mark and already tell the user what to do. */
const EXPLAINED_FAILURE = /^\s*⚠️/;

type FinishedTool = { toolName: string; state: string; result?: unknown };
type FinishedMessage = {
  content?: unknown;
  toolInvocations?: FinishedTool[];
  parts?: Array<{ type: string; toolInvocation?: FinishedTool }>;
};

function explainedTerminal(tool: FinishedTool): boolean {
  if (tool.toolName !== "default_agent" || tool.state !== "result") return false;
  let payload = tool.result;
  if (typeof payload === "string") {
    try { payload = JSON.parse(payload); } catch { return false; }
  }
  if (!payload || typeof payload !== "object") return false;
  const result = payload as Record<string, unknown>;
  const sourceQa = result.sourceQa as {version?: string; status?: string} | undefined;
  if (result.mode === "source_qa" && result.terminal === true && sourceQa
    && ["source-qa/v1", "source-qa/v2"].includes(sourceQa.version ?? "")
    && ["failed", "cancelled"].includes(sourceQa.status ?? "")) return true;
  return result.contract_version === "pi_default_agent_terminal/v1"
    && result.status === "failed" && Boolean(chatReviewFailureMessage(result.error_code));
}

/** The banner to show when a reply ends in error, or null when the reply already explains the failure. */
export function streamErrorBanner(message: FinishedMessage | null | undefined): string | null {
  const text = typeof message?.content === "string" ? message.content : "";
  const tools = [
    ...(message?.toolInvocations ?? []),
    ...(message?.parts?.flatMap(part => (
      part.type === "tool-invocation" && part.toolInvocation ? [part.toolInvocation] : []
    )) ?? []),
  ];
  return EXPLAINED_FAILURE.test(text) || tools.some(explainedTerminal) ? null : "生成回复时出错，请重试";
}
