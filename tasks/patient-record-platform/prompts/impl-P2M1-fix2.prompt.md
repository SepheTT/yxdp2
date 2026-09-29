你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`。阶段 2 M1 以及 fix1 都未提交，请保留。Claude 在浏览器复验中又发现 3 个问题，截图见 `tasks/patient-record-platform/evidence/m1-browser/103-p2m1-overview.png`、`105-p2m1-search.png`、`108-p2m1-question.png`。**只修这 3 个问题。**

# 问题

5. **概况把所有页都算作"低可信度/需核对"**
   - 位置：`backend/app/services/patient_record_tools.py:41`。
   - 现象：样例 4 共 80 页，全部是 success，概况却显示"低可信度／需核对页：80"。
   - 原因：代码读取 `r.get('quality_grade')`，但查询这些行的时候并没有带出这一列，结果永远是 None。
   - 要求：
     - 复用现有的页面质量评级，不要另立一套规则。可以参考 `patient_record_processing.py:430` 附近的统计方式，以及页面内容接口返回的 `quality_grade`。
     - "低可信度"和"需核对"分开列出。
     - 测试要使用真实的页面状态和评级数据，不能用替身绕过。
6. **读原文结果卡太啰嗦**
   - 位置：`frontend/src/components/chat/PatientRecordResultCard.tsx`。
   - 现象：每个单元都重复一遍"质量：较可靠 / 请核对原页；表格结构存在风险时……"。
   - 要求：按页分组展示，同一页、同一质量只显示一次质量说明。单元之间只用轻量分隔，不要每个单元套一个卡片。每个单元的出处按钮保留。
7. **同一页同一段内容在不同表示中重复命中**
   - 位置：搜索。
   - 现象：样例 4 第 22 页的同一段文字，同时存在于正文块和表格两种表示里，搜索时各命中一次，展示成多条几乎相同的结果。
   - 要求：同一页内、归一化后文字相同或一方包含另一方的命中片段，合并为一条展示，同时保留全部出处（多个 `unit_id` 或 representation）。不能按 bbox 猜测，只按文字判断。`total` 与 `match_count` 的口径照旧说明清楚。
   - 这同样适用于问答服务将来读取的搜索结果，避免重复消耗读取预算。

# 验证

- 后端先写测试。只跑改动涉及的测试；如果环境不能绑定端口，在报告里写明，Claude 会跑。
- 前端：`npm run test:patient-records`、`npx tsc --noEmit -p tsconfig.json`，以及 chat 相关测试。

# 纪律

不要 commit、push 或切换分支；不要启停服务；不要连接 `pharmacy_review_prp_dev`；不要读 `.env`。另有 Codex 任务在并行修改 `evaluation/gold-candidates/` 和 `evidence/phase1-closeout/`，不要修改这些目录。证据放到 `tasks/patient-record-platform/evidence/p2m1-fix2/`。

# 最终回复

用中文逐条说明根因、修改点和测试统计。
