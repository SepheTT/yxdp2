你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`；M2 的前后端修改已在工作区中，尚未提交）。请修复一个过度报警问题。

# 问题

电子版样例 1 第 28 页（长期医嘱单）的表格，在转录视图中同时显示了两条提示：
- 橙色的"这张表的行列未能可靠对应，请以原图为准。"
- 温和的"表格结构由图像识别得到，数值以原文文字为准。"

数据库中，这张表共有 3 份表示：
1. 文字层几何表格候选，限制说明为"原生几何表格候选；行列和合并关系尚未核对"
2. 页面块中的表格，其 `structure_quality` 为 `needs_review`
3. OCR 表格，限制说明为"结构来自 OCR、数值尚未对齐"

阅读视图把这些说明合并到一起后，前端（`frontend/src/components/patient-records/RecordTranscript.tsx` 约第 29 行）凡是看到"尚未核对"或 `needs_review` 就显示橙色警告。结果**每一张电子表格都会挂上橙色警告**。

"未经自动核对"并不等于"结构有缺陷"。

# 要求

1. **后端**：在阅读视图（`backend/app/services/patient_record_reading.py` 及页面内容接口）中，为每个表格明确给出两个字段：
   - `structure_defect`（布尔值）：只有在确实存在结构缺陷时才为真。缺陷包括：M2-A 中记录的行列冲突、合并关系异常、结构缺失 / 解析失败、单元格越界等（先读 `backend/app/services/patient_record_pages.py` 中的 `structure_issues` 取值，列出哪些属于缺陷、哪些只是"未核对"）。
   - `structure_note`：给用户看的温和说明，例如电子页上的"表格结构由图像识别得到，数值以原文文字为准"。

   同时保留原有字段。
2. **前端**：只在 `structure_defect` 为真时显示橙色的"行列未能可靠对应"；只有 `structure_note` 时，只显示灰色的温和说明。字段缺失时（旧接口），默认不显示橙色警告。
3. 测试：
   - 后端：样例 1 第 28 页的表格 `structure_defect` 为假，并且有 `structure_note`；构造一个带真实缺陷（例如行列冲突）的表格时，`structure_defect` 为真。
   - 前端：更新 `RecordTranscript` / `RecordWorkspace` 相关的 dom 测试，覆盖两种显示条件。
4. 验证：
   - 后端：运行病历相关模块，并跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许新增失败（已知情况：沙箱中 `ps` 相关的 5 条失败）。环境变量：

         TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
         PYTHONPYCACHEPREFIX=/tmp/pycache-prp
         PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend

     解释器为 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`。
   - 前端：运行前 `cd frontend`，必须通过 `npm run test:patient-records`、`npm run test:route-ledger`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`。

# 纪律

不要 commit、push 或切换分支；不启动服务；不连接应用库；`frontend/tsconfig.json` 中由开发服务自动产生的改动不算你的改动。证据放到 `tasks/patient-record-platform/evidence/m2-fix2/`。

# 最终回复

中文，写明：哪些 `structure_issues` 属于缺陷、字段定义、测试结果统计。
