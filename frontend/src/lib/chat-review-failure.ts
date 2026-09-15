/** Only Host/runtime-owned review failure codes; never inspect answer text. */
export function chatReviewFailureMessage(code: unknown): string | undefined {
  if (typeof code !== "string") return undefined;
  if (code === "agent_review_output_truncated") {
    return "本次核验输出被截断，尚未发布答案；这不表示资料中没有相关依据。";
  }
  if (code === "agent_review_incomplete" || code.startsWith("agent_review_incomplete:")) {
    return "本次核验未完成，尚未发布答案；这不表示资料中没有相关依据。";
  }
  return undefined;
}
