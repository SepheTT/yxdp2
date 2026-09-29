// Offline-checkable contract for run-dev6 enhanced result audits.
export function validateEnhancedAudit(actual, id) {
  if (actual.answerability_runtime_mode !== 'legacy' || !actual.answerability_runtime_mode_source?.includes('2026-09-28'))
    throw new Error(`Missing legacy receipt for ${id}`);
  if (!['passed', 'revised', 'partial', 'rejected', 'revision_failed', 'error'].includes(actual.semantic_review))
    throw new Error(`Missing enhanced review for ${id}`);
  const source = '病历单次调用显式 disabled（不读取全局设置）';
  if (!actual.steps?.length || actual.steps.some(s =>
    !['completed', 'failed'].includes(s.status) || s.model !== 'qwen3.8-27b' ||
    s.thinking !== 'disabled' || s.thinking_source !== source ||
    !Number.isFinite(s.elapsed_seconds) || s.elapsed_seconds < 0))
    throw new Error(`Invalid per-step model audit for ${id}`);
  for (const role of ['answerability', 'generation', 'semantic_review']) {
    if (!actual.steps.some(s => s.role === role)) throw new Error(`Missing ${role} attempt for ${id}`);
  }
  if (actual.semantic_review === 'revised') {
    for (const role of ['revision', 'semantic_recheck']) {
      if (!actual.steps.some(s => s.role === role)) throw new Error(`Missing ${role} attempt for ${id}`);
    }
  }
  if (actual.answer_body && !['passed', 'revised', 'partial'].includes(actual.semantic_review))
    throw new Error(`Unreviewed body for ${id}`);
}
