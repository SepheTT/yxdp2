# M2 前端修复证据

范围：FINDINGS.md 的 U1–U5。未启动服务；本次验证是 DOM、接口类型、路由清单和 TypeScript 静态检查。

## 实现核对

- U1：对照模式在 `xl`（≥1280px）采用左右两栏。进入对照时收起页面列表，列表仍可手动展开。原件和转录各自有 `75vh` 上限与独立滚动。
- U2：默认使用接口 `units` 的阅读视图；旧接口仅有 `units` 时仍显示原单元列表。段落和表格按文档排版；点击或键盘激活内容块定位。`other_text` 在末尾的折叠区。
- U3：一次读取完整页面清单，计算四类质量汇总；点击汇总项按对应状态筛选。较可靠页面只显示页号。
- U4：病案号、住院号、入院日期完整显示；仅身份证号在展示时部分隐藏。
- U5：结构提示依据实际 `structure_issues`，数值未对齐单独显示温和说明。电子页借用 OCR 表格结构时同时显示原文文字。
- 坐标：继续使用现有页面旋转换算；遵守 `can_highlight`，兼容旧 OCR 候选坐标空间，在范围内显示精确框。

## 检查结果

工作目录：`frontend/`。

| 命令 | 结果 | 记录 |
| --- | --- | --- |
| `npm run test:patient-records` | 19 通过，0 失败 | `patient-records.log` |
| `npm run test:route-ledger` | 75/75 路由登记通过 | `route-ledger.log` |
| `npm run test:phase0-capabilities` | 8 通过，0 失败；内含路由登记 75/75 | `phase0-capabilities.log` |
| `npx tsc --noEmit -p tsconfig.json` | 退出码 0 | `tsc.log`（空输出） |

另外执行了 `git diff --check -- frontend` 和 JSX 行长检查，均无报错。1366/1440 的响应式类名由 DOM 测试检查；本次按要求未启动服务，因此没有浏览器截图验收。
