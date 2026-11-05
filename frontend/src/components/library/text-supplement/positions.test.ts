import assert from "node:assert/strict";
import {
  codepointOffset,
  utf16Offset,
  fromDisplayPoint,
  normalizedBox,
  bboxUnionRatio,
} from "./positions";
const text = " 药😀\n\u{20000} ";
for (let i = 0; i <= Array.from(text).length; i++)
  assert.equal(codepointOffset(text, utf16Offset(text, i)), i);
assert.deepEqual(fromDisplayPoint(800, 100, 90), [100, 200]);
assert.deepEqual(fromDisplayPoint(900, 800, 180), [100, 200]);
assert.deepEqual(fromDisplayPoint(200, 900, 270), [100, 200]);
assert.deepEqual(normalizedBox([1001, 900], [-1, 100]), [0, 100, 1000, 900]);
assert.equal(
  bboxUnionRatio([
    [0, 0, 100, 100],
    [0, 0, 100, 100],
  ]),
  0.01,
);
assert.equal(
  bboxUnionRatio([
    [0, 0, 100, 100],
    [900, 900, 1000, 1000],
  ]),
  0.02,
);
console.log(`positions: ${Array.from(text).length + 7} assertions passed`);
const { correctionChange } = require("./positions");
assert.deepEqual(correctionChange("原😀错尾", "原😀正尾"), {
  start: 2,
  oldText: "错",
  text: "正",
  count: 1,
});
assert.equal(correctionChange("原".repeat(300), "原".repeat(300)).count, 0);
assert.equal(
  correctionChange(
    "原".repeat(150) + "错" + "尾".repeat(150),
    "原".repeat(150) + "正" + "尾".repeat(150),
  ).count,
  1,
);
assert.equal(
  correctionChange("错" + "原".repeat(150) + "错", "正" + "原".repeat(150) + "正").count,
  2,
);
console.log("correction positions: 4 assertions passed");
