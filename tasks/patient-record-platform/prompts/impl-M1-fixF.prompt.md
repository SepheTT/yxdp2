你是资深前端工程师兼交互设计师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。Claude 在浏览器实测 M1 时发现了一些界面问题，请修复 `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md` 中的 **F1 至 F7**。

**只改前端。** 另一个任务正在同时修改 `backend/`，不要碰后端文件。

# 必读

- `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md`，以及同目录下的截图（例如 `04-identity.png`、`05-identity-reload.png`、`22-detail-p28.png`、`24-list.png`、`26-void-dialog.png`、`30-member-b-detail.txt`）
- `frontend/src/app/(reviewer)/patient-records/` 下的三个页面、`frontend/src/components/patient-records/`、`frontend/src/lib/patient-records.ts`
- `tasks/patient-record-platform/prompts/impl-M1.4.prompt.md`：原任务的交互要求，仍然有效

# 要求

- **F1**：上传完成、跳转到确认页之后，身份识别从"未开始 / 进行中"变为"已找到"时，页面必须**无需手动刷新**就能显示候选。先写一个能复现问题的 dom 测试（模拟跳转时身份状态为空、之后接口返回 found），再修复。
- **F2**：没有姓名时，详情页标题和列表的"患者"列以"病案号 1217263 · 医院名"作为主标识；姓名存在时显示姓名，并把病案号作为副标题。不再出现"姓名未填写"这种标题。
- **F3**：找不到病历或没有权限时，详情页只显示一个干净的状态（例如"没有找到这份病历，可能已被删除或您没有查看权限"，加一个"返回病历中心"按钮），不再显示空的标题和版本控件。
- **F4**：作废确认框按情况给出文案：
  - 作废唯一的有效版本："这是唯一的有效版本，作废后这份病历会从列表中隐藏，原件和处理结果会保留，可在"已作废"中恢复。"
  - 还有其他有效版本时，沿用现有文案。
- **F5**："当前查看：第 N 版……"这句提示只在存在多个版本时显示。
- **F6**：身份确认页（`uploads/[uploadId]/page.tsx`）以及其他新页面中，长度超过约 160 字符的 JSX 行要拆成可读的多行写法，或抽成子组件。**不改变行为**，现有测试必须继续通过。
- **F7**：已经识别出候选时，"添加其他号码"默认收起，显示为"+ 添加其他号码"按钮，点击后展开；没有识别到任何号码时，默认展开。

# 测试

必须全部通过，运行前 `cd frontend`：
- `npm run test:patient-records`（新增测试也加到这个脚本里）
- `npm run test:route-ledger`
- `npm run test:phase0-capabilities`
- `npx tsc --noEmit -p tsconfig.json`

# 纪律

不要 commit、push 或切换分支；不启动服务（浏览器复验由 Claude 来做）；证据放到 `tasks/patient-record-platform/evidence/m1-fixF/`。

# 最终回复

用中文写明：每一项是怎么修复的、修改的文件、测试命令和结果统计。
