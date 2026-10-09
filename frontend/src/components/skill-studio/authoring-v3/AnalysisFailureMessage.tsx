import React from "react";

/** Safe presentation for target.reason_code. Unknown codes are never echoed. */
export function analysisFailureMessage(reasonCode: string | null | undefined): string {
  switch (reasonCode) {
    case "analysis_invalid_finish_reason":
      return "模型输出未完整结束，可重试。";
    case "analysis_non_empty_content":
    case "analysis_tool_call_count":
    case "analysis_tool_call_name":
    case "analysis_arguments_type":
    case "analysis_arguments_json":
    case "analysis_arguments_keys":
    case "analysis_schema_error":
    case "analysis_invalid_output":
      return "模型返回格式不对，可重试。";
    case "analysis_envelope_location_mismatch":
    case "analysis_envelope_quote_mismatch":
    case "analysis_envelope_error":
      return "批注与原文未能核对，可重试。";
    case "analysis_timeout":
      return "模型响应超时，可重试。";
    case "analysis_cancelled_or_expired":
    case "analysis_cancelled":
      return "分析已取消或过期，可重新分析。";
    case "analysis_route_changed":
    case "analysis_forbidden_route":
    case "analysis_route_or_provider_unavailable":
      return "分析服务暂时不可用，请稍后重试。";
    default:
      return "分析未能完成，可重试。";
  }
}

export function AnalysisFailureMessage({ reasonCode }: { reasonCode: string | null | undefined }) {
  return <p>本栏分析未完成。{analysisFailureMessage(reasonCode)}</p>;
}
