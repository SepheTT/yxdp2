import assert from "node:assert/strict";
import { plainLatex } from "./plain-latex";

// Strings seen on the middle machine on 2026-10-21/22.
const cases: Array<[string, string]> = [
  ["最大使用量：24片/天（碘量2400\\mu \\mathrm{g}）无不良反应。", "最大使用量：24片/天（碘量2400μg）无不良反应。"],
  ["发热体温超过38.5 ^ {\\circ} \\mathrm{C}", "发热体温超过38.5° C"],
  ["维生素B_{2}用量需增加", "维生素B₂用量需增加"],
  ["本品为PGE_{1}药物", "本品为PGE₁药物"],
  ["商品名称：柏西(Espumisan^{2})", "商品名称：柏西(Espumisan²)"],
  ["剂量范围为2 - 3.5\\mathrm{mg / kg}，呕吐(9\\%)", "剂量范围为2 - 3.5mg / kg，呕吐(9%)"],
  ["计算：$2400 \\mu g \\div 24 \\text{片} = 100 \\mu g$/片", "计算：2400 μg ÷ 24 片 = 100 μg/片"],
  ["单次剂量为 $8.5 \\times 3 = 25.5$ mg", "单次剂量为 8.5 × 3 = 25.5 mg"],
  ["$6 \\times 0.4\\text{g} = \\mathbf{2.4\\text{g}}$", "6 × 0.4g = 2.4g"],
  ["安瑞克芬是选择性\\kappa受体激动剂", "安瑞克芬是选择性κ受体激动剂"],
  ["约 $10^{2}$ 个", "约 10² 个"],
  ["呕吐($9%$)", "呕吐(9%)"],
  ["费用 $5，目标 $C_{min}$，窗口 $AUC_0~24h/MIC$", "费用 $5，目标 C_min，窗口 AUC_0~24h/MIC"],
  ["$C_min$ 和 $AUC_{0\\sim24h}/MIC$", "C_min 和 AUC_0~24h/MIC"],
];
for (const [input, expected] of cases) assert.equal(plainLatex(input), expected, input);

// Untouched: plain text, money, unknown commands and Windows-like paths.
for (const text of ["每日3次，每次2ml", "费用 $5 和 $6", "\\unknown{x}", "C:\\data\\file", "C:\\music\\file", "\\multicolumn", "$5 and $6", "$10 + $20", "合计 $3 = $3", ""]) {
  assert.equal(plainLatex(text), text);
}
console.log("plain-latex tests passed");
