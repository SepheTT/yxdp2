import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { AnalysisFailureMessage, analysisFailureMessage } from "./AnalysisFailureMessage";
const { renderToStaticMarkup } = require("react-dom/server") as { renderToStaticMarkup: (value: React.ReactNode) => string };

test("all format failure categories have plain, safe messages", () => {
  for (const category of ["non_empty_content", "tool_call_count", "tool_call_name", "arguments_type", "arguments_json", "arguments_keys", "schema_error", "invalid_output"]) {
    assert.equal(analysisFailureMessage(`analysis_${category}`), "模型返回格式不对，可重试。");
  }
});

test("quote, timeout, cancelled and provider failures stay distinct", () => {
  for (const category of ["envelope_location_mismatch", "envelope_quote_mismatch", "envelope_error"]) {
    assert.equal(analysisFailureMessage(`analysis_${category}`), "批注与原文未能核对，可重试。");
  }
  assert.match(analysisFailureMessage("analysis_invalid_finish_reason"), /未完整结束/);
  assert.match(analysisFailureMessage("analysis_timeout"), /超时/);
  assert.match(analysisFailureMessage("analysis_cancelled_or_expired"), /取消或过期/);
  assert.match(analysisFailureMessage("analysis_route_or_provider_unavailable"), /暂时不可用/);
});

test("component never echoes unknown reason text or claims success", () => {
  for (const code of [null, undefined, "PRIVATE-ORIGINAL<script>", "analysis_schema_error"]) {
    const html = renderToStaticMarkup(<AnalysisFailureMessage reasonCode={code} />);
    assert.match(html, /本栏分析未完成/);
    assert.doesNotMatch(html, /PRIVATE|script|没发现|通过|analysis_/);
  }
});
