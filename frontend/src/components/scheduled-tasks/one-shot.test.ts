import assert from 'node:assert/strict';
import { test } from 'node:test';
import { oneShotEndLabel, oneShotInputValue, oneShotInstant, shanghaiMinute } from './one-shot';

test('one-shot input is Beijing time regardless of browser timezone', () => {
  assert.equal(oneShotInstant('2099-01-01T08:00'), '2099-01-01T00:00:00.000Z');
  assert.equal(oneShotInputValue('2099-01-01T00:00:00Z'), '2099-01-01T08:00');
  assert.equal(oneShotInstant(''), undefined);
  assert.equal(oneShotInstant('2020-01-01T08:00'), undefined);
});

test('completed, missed and skipped plans are distinguished from pause', () => {
  assert.equal(oneShotEndLabel({ completed_at: null, last_skip_reason: null }), '');
  assert.equal(oneShotEndLabel({ completed_at: 'done', last_skip_reason: null }), '已完成');
  assert.equal(oneShotEndLabel({ completed_at: 'done', last_skip_reason: 'missed_schedule' }), '已错过，未执行');
  assert.equal(oneShotEndLabel({ completed_at: 'done', last_skip_reason: 'maintenance_window' }), '已跳过，未执行');
});

test("cron preview is shown in Beijing time without seconds", () => {
  assert.match(shanghaiMinute("2026-11-25T00:00:42Z"), /08:00$/);
});
