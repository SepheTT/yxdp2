import { test } from 'node:test';
import assert from 'node:assert/strict';
import { validateEnhancedAudit } from './enhanced-audit.mjs';

const source = '病历单次调用显式 disabled（不读取全局设置）';
const step = role => ({ role, status: 'completed', model: 'qwen3.8-27b',
  thinking: 'disabled', thinking_source: source, elapsed_seconds: 1 });

test('accepts completed five-step revision audit', () => {
  assert.doesNotThrow(() => validateEnhancedAudit({
    answerability_runtime_mode: 'legacy', answerability_runtime_mode_source: '沿用主系统配置（2026-09-28 核实）',
    semantic_review: 'revised', answer_body: '已审核',
    steps: ['answerability', 'generation', 'semantic_review', 'revision', 'semantic_recheck'].map(step),
  }, 'fixture'));
});

test('accepts failed review without published body', () => {
  assert.doesNotThrow(() => validateEnhancedAudit({
    answerability_runtime_mode: 'legacy', answerability_runtime_mode_source: '沿用主系统配置（2026-09-28 核实）',
    semantic_review: 'error', answer_body: '',
    steps: [step('answerability'), step('generation'), { ...step('semantic_review'), status: 'failed' }],
  }, 'fixture'));
});

test('rejects missing generation status and audit fields', () => {
  const base = { answerability_runtime_mode: 'legacy', answerability_runtime_mode_source: '沿用主系统配置（2026-09-28 核实）',
    semantic_review: 'passed', answer_body: '已审核', steps: [step('answerability'), step('generation'), step('semantic_review')] };
  for (const key of ['status', 'model', 'thinking', 'thinking_source', 'elapsed_seconds']) {
    const bad = structuredClone(base);
    delete bad.steps[1][key];
    assert.throws(() => validateEnhancedAudit(bad, 'fixture'), /Invalid per-step model audit/);
  }
});
