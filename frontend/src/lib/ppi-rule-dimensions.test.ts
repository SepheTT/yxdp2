import assert from "node:assert/strict";

import {
  PPI_RULE_DIMENSIONS,
  comparePpiRuleDimensions,
  ppiRuleDimensionLabel,
  ppiRuleOperatorLabel,
} from "./ppi-rule-dimensions";

assert.deepEqual(PPI_RULE_DIMENSIONS, [
  "indication",
  "drug_selection",
  "duplicate_medication",
  "dose_route_frequency",
  "ddi",
]);

assert.equal(ppiRuleDimensionLabel("indication"), "适应证评估");
assert.equal(ppiRuleDimensionLabel("dose_route_frequency"), "用法用量");
assert.equal(ppiRuleDimensionLabel("unknown_dimension"), "unknown_dimension");
assert.equal(ppiRuleDimensionLabel(""), "未分组");
assert.equal(ppiRuleOperatorLabel("ddi_pair_in_catalog"), "命中 DDI 字典");
assert.equal(ppiRuleOperatorLabel("custom_op"), "custom_op");

const sorted = ["ddi", "unknown_b", "indication", "dose_route_frequency", "unknown_a"].sort(comparePpiRuleDimensions);
assert.deepEqual(sorted, ["indication", "dose_route_frequency", "ddi", "unknown_a", "unknown_b"]);

console.log("ppi-rule-dimensions tests passed");
