import assert from "node:assert/strict";
import { test } from "node:test";
import type { PatientRecordFact } from "./api";
import {
  formatPatientAge, labMetric, shanghaiDate, summaryFromFacts,
} from "./pharmacist-workstation-summary";

function fact(fields: Record<string, string | null>, quality: "confirmed" | "needs_review" = "confirmed"): PatientRecordFact {
  return { fact_id: JSON.stringify(fields), dimension: "basic_info", fields, normalized: {}, quality, combination_unclear: false, sources: [] };
}

test("age keeps a complete source phrase and adds 岁 only to a bare number", () => {
  assert.equal(formatPatientAge("54"), "54 岁");
  assert.equal(formatPatientAge("6岁7月"), "6岁7月");
  assert.equal(formatPatientAge("  "), "");
});

test("lab metrics keep only high/low/abnormal rows", () => {
  assert.equal(labMetric(fact({ name: "不规则抗体", result: "阴性", abnormal_flag: "negative" })), null);
  assert.deepEqual(labMetric(fact({ name: "D-二聚体", result: "39.81", unit: "μg/mL", abnormal_flag: "high" })),
    { name: "D-二聚体", value: "39.81", unit: "μg/mL", flag: "high" });
  assert.equal(labMetric(fact({ name: "低值", result: "1", abnormal_flag: "low" }))?.flag, "low");
});

test("summary prefers the primary diagnosis, reads demographics and de-duplicates metrics", () => {
  const basic = [
    fact({ name: "性别", value: "女" }),
    fact({ name: "年龄", value: "6岁7月" }),
    fact({ name: "药物过敏", value: "无" }),
  ];
  const diagnosis = [
    fact({ category: "入院诊断", name: "肺炎" }),
    fact({ category: "主要诊断", name: "肺恶性肿瘤" }),
    fact({ category: "其他诊断", name: "肺炎" }),
  ];
  const labs = [
    fact({ name: "血红蛋白", result: "59", unit: "g/L", abnormal_flag: "low" }),
    fact({ name: "血红蛋白", result: "60", unit: "g/L", abnormal_flag: "low" }),
    fact({ name: "白细胞", result: "9.73", unit: "10^9/L", abnormal_flag: "high" }),
    fact({ name: "血小板", result: "418", unit: "10^9/L", abnormal_flag: "high" }),
    fact({ name: "阴性项", result: "阴性", abnormal_flag: "negative" }),
  ];
  const summary = summaryFromFacts(basic, diagnosis, labs, null);
  assert.equal(summary.sex, "女");
  assert.equal(summary.age, "6岁7月");
  assert.equal(summary.allergy, "无");
  assert.deepEqual(summary.diagnosis, ["肺恶性肿瘤", "肺炎"]);
  assert.deepEqual(summary.metrics.map((item) => item.name), ["血红蛋白", "白细胞", "血小板"]);
  assert.equal(summaryFromFacts([fact({ name: "药物过敏", value: "缺" })], [], [], null).allergy, "");
});

test("display dates use the hospital timezone", () => {
  assert.equal(shanghaiDate("2026-11-06T01:54:40+00:00"), "2026-11-06");
  assert.equal(shanghaiDate("2026-11-05T20:30:00Z"), "2026-11-06");
  assert.equal(shanghaiDate(null), "");
});
