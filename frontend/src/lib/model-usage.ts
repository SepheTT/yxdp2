/** Reader wording for the model tokens a run recorded. */
export function usageText(tokens: number, run: '试跑' | '运行' = '试跑') {
  const amount = tokens >= 10000 ? `${(tokens / 10000).toFixed(1)} 万` : String(tokens);
  return `本次${run}的模型用量约为 ${amount} tokens。`;
}
