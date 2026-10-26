/** Server-written failure explanations start with this mark and already tell the user what to do. */
const EXPLAINED_FAILURE = /^\s*⚠️/;

type FinishedMessage = { content?: unknown };

/** The banner to show when a reply ends in error, or null when the reply already explains the failure. */
export function streamErrorBanner(message: FinishedMessage | null | undefined): string | null {
  const text = typeof message?.content === "string" ? message.content : "";
  return EXPLAINED_FAILURE.test(text) ? null : "生成回复时出错，请重试";
}
