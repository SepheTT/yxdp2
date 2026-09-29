已完成 F1–F7 修复；只改了前端，未触碰同时进行的后端修改，也未启动服务或提交代码。

- **F1**：身份状态为空时仍启动轮询；DOM 测试先复现“候选不出现”，修复后验证接口返回 `found` 时无需刷新即可显示。
- **F2**：无姓名时以“病案号 1217263 · 医院名”为主标识；有姓名时显示姓名，并将病案号放在副标题。
- **F3**：详情页遇到 403/404 时只显示说明和“返回病历中心”按钮，不再残留空标题或版本控件。
- **F4**：作废唯一有效版本时说明病历会从列表隐藏及如何恢复；有其他有效版本时保留原文案。
- **F5**：版本切换提示仅在多个版本时显示。
- **F6**：整理三个页面及病历组件的长 JSX；检查结果为 **0 行超过 160 字符**。
- **F7**：识别到号码后默认收起补录区，点击“+ 添加其他号码”展开；没有号码时默认展开，并保留用户已开始填写的内容。

主要文件：[列表页](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/app/(reviewer)/patient-records/page.tsx)、[详情页](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx)、[上传确认页](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/app/(reviewer)/patient-records/uploads/[uploadId]/page.tsx)、[展示与文案函数](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/lib/patient-records.ts)。同时更新了病历组件、对应测试和 `frontend/package.json`。逐项证据见 [REPORT.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1-fixF/REPORT.md)。

在 `frontend/` 下运行：`npm run test:patient-records` **12/12 通过**；`npm run test:route-ledger` **75/75 路由一致**；`npm run test:phase0-capabilities` **通过**；`npx tsc --noEmit -p tsconfig.json` **0 错误**。浏览器复验按分工留给 Claude。