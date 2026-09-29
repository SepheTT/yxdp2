你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，最新提交 `32213092e`。本次实施**阶段 2 的 M1：固定绑定、统一出处、四个共用工具**。

# 必读

1. `tasks/patient-record-platform/phase2-plan.md`。这是本次唯一的实施依据，重点读：
   - §3（一个服务、四个共用工具）；
   - §3.1（每次调用的权限和版本）；
   - §3.2（工具只定义一次）；
   - §3.3（统一出处与"本轮确实读过"）；
   - §3.4（**只在表格行上跳过**，已由 Claude 收窄）；
   - §5.1（会话绑定）；
   - §5.2（消息入口，**分流放在 `pi_ordinary` 就绪检查之前**）；
   - §8 M1；
   - §9（用户已确认：新版本新开对话；病历会话只问病历）。

   计划里 E1–E14 的证据行号是起草时读的，动手前请重新核实。
2. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md` 的 C、D 节。
3. 现有病历接口和服务：`backend/app/api/v1/patient_records.py`、`backend/app/services/patient_record_*.py`。先把页面读取、授权、搜索遍历下沉到共用层，保持现有 API 的行为不变。

# M1 范围（只做这些）

1. **共用层与四个工具**：`patient_record_overview`、`patient_record_list_records`、`patient_record_search`、`patient_record_read_original`，按 §3.2 的输入、输出和上限实现。
   - 这四个工具都不调用模型。
   - 按类别列记录时必须遍历全量。
   - 搜索要取完所有分页，并且把"查询失败"和"没有命中"分开。
   - 读原文按 8k token 分片，返回 continuation。
2. **统一出处对象**：按 §3.3 实现，由服务端生成，并登记"本轮返回过的内容"。M1 先建好登记表和校验函数，给 M2 使用。
3. **表格行覆盖判断**：按 §3.4，只做表格行的判断函数，并配两类测试：
   - 反例：行里还有未表达的格子，不能跳过；
   - 正例：全行都已表达，可以跳过。

   这个函数在 M1 里不接入问答流程。
4. **chat 绑定病历**：
   - `chat_patient_record_bindings` 表，包括会话、就诊、版本、绑定人和修订号；
   - 绑定接口：只能绑定有权读取的就诊，而且只能绑定无消息的新会话；
   - 新会话类型 `patient_record` 的消息入口分流：M1 只接"直接工具操作"（查看概况、分类、搜索、读原文），自由提问返回明确的"问答将在下一步开放"；
   - 分流放在 pi 就绪检查之前。**pi 关闭时，病历会话必须可用。**
5. **前端**：
   - `PatientRecordPicker`：与"添加文件"平级的"选择病历"，只列出有权读取的就诊，显示识别号、就诊日期、版本和处理状态；
   - 绑定后，识别号和版本常驻显示；
   - 四种直接操作的原始记录卡；
   - 出处点击后，打开指定版本的原页；
   - 有新版本时提示"当前固定第 N 版；已有第 M 版"，并提供"用新版新建对话"。
6. **禁止**：
   - 不调用模型，不做六步问答（那是 M2）；
   - 不接 pi 网关，不接向量检索；
   - 不改 `agent-runtime/`；
   - 不做附件、知识库、skill 的混合。

# 测试（先写测试）

按 §8 M1 的"自动测试"逐条覆盖：
- 普通用户 A 和 B、管理员、viewer、chat_first 五种身份；
- 未绑定，以及伪造的版本或来源；
- 合并别名；
- 作废与恢复；
- 超过 500 行的表格和多页结果不能被静默截断；
- 同一页上的一条分类事实，不能遮住这一页的其余内容；
- 分类批次切换时不能串数据；
- pi 关闭时病历会话可用；
- 普通 chat 的路径不受影响。

后端只跑改动涉及的测试，结束前跑一遍病历模块。**不要跑后端全量测试。**命令如下：

    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test PYTHONPYCACHEPREFIX=/tmp/pycache-prp PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

如果执行环境不允许绑定本机端口、导致测试无法运行，在报告里写明，Claude 会自己跑。

前端（先 `cd frontend`）：`npm run test:patient-records`（新增的测试文件要加进这个脚本）、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`，以及与 chat 相关的现有前端测试。

# 纪律

- 不要 commit、push 或切换分支；不要启动或停止服务；不要连接 `pharmacy_review_prp_dev`；不要读 `.env`。
- 启动时补字段、补索引，必须沿用"先检查、存在就跳过"的方式，见 `database_pg.py`。
- 模型路由不在 M1 的范围内。
- **MiniMax-M2.7 永久禁用。**
- 另有两个 Codex 任务在同一目录并行：一个写 `tasks/patient-record-platform/evaluation/phase2/`，另一个写 `tasks/patient-record-platform/evidence/phase1-closeout/`。不要修改这两个目录。
- 证据放到 `tasks/patient-record-platform/evidence/p2m1/`。

# 最终回复

用中文说明以下内容：

1. 共用层怎样下沉，以及现有 API 的行为为什么没有变；
2. 四个工具和出处对象的实际字段；
3. 绑定与分流的位置（附"文件:行号"）；
4. 测试统计；
5. 你认为仍有风险的地方。
