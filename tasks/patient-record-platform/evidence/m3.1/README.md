# M3.1 两步文书切分与 M3.2 按上传版本读取

## 交付边界

目标：M2 的所有页面到达终态后，自动生成文书目录；边界先于类型；第二层不可变；目录失败不影响原文可读性。未实现表格 UI、搜索、第三层、前端或合并。

本次没有 commit、push、切换分支、连接应用库或 `pharmacy_review_prp_dev`，没有真实模型/OCR 请求。开始时已有的 `frontend/tsconfig.json`、项目 README、dev-env.sh 和提示词/日志不属本任务，未修改它们。

## 数据结构与版本

新增 `patient_record_structures`，由 `init_pg_tables()` 的 metadata 初始化路径建表。

- `structure_id / version_id / parse_run_id / input_hash`：注释、上传版本、解析来源与输入指纹。唯一键为版本、parse run、输入指纹。
- `state_json`：边界窗口、接缝窗口、已完成游标、决定、冻结范围、类型游标、模型元数据。
- `result_json`：文书节点、覆盖验证、角色清单、识别失败页。每份节点含稳定 `document_id`、起止单元、完整单元 ID 列表、物理页范围、类型、规则/模型来源、边界状态与来源。
- `artifact_path / artifact_sha256`：不可变的 M2 阅读输入制品。保存展示所需来源、坐标与质量信息，保证失败页重试后旧文书 ID 仍可读取原有内容。
- `status / attempts / lease_token / lease_until / error_code`：待处理、运行、完成、失败、输入已过期及恢复状态。

选择独立注释表，是因为现有 `document_structure_nodes` 受章节种类与知识读取 eligibility 约束；本任务需要非章节的文书范围、原始单元角色、窗口检查点。结果节点放在该注释行的 JSON 中，不另建通用协议或改变 KB 节点语义。

不修改 `document_content_units` 或逐页制品。上传版本是唯一用户版本概念，结构 ID 仅用于内部任务与稳定文书链接。新输入先生成新注释；旧文书内容接口按 ID 精确读取，不跳最新版。目录只返回当前输入对应的完整结果。缺失或损坏的历史制品返回 409，不重新调用模型。

知识库重置依赖登记中，该表、parse run 引用和读取制品均为 `preserve`。全量首轮测试发现未登记依赖后补齐这项必要接线；没有执行知识库重置。

## 边界信号与判断

1. 复用 `page_reading_view()`，按物理页和阅读顺序取选用来源。表格替换其对应文字行，以 `represented_by` 保存原始单元映射。非选用来源保持 `other_text`；显式页眉/页脚/水印类型、页码和页首独立医院名标角色；图像/未识别区域另存角色。
2. **所有正文块之间的间隙都是候选**，不认识标题不意味着默认续篇。附加信号包括 parser title/heading、短标题词形、居中、可得字号、医院/报告抬头、表格重启、表单变化、前文日期签名及续页标记。没有坐标时仍有弱候选。
3. 每个主窗口处理至多 20 个间隙，上下文各重叠 4 个单元，最多 28 个块。每个块送模型至多 1,200 字符，超长块显式标为首尾摘录，全文保留在阅读制品。
4. 主窗口交界单独建立接缝任务，读取左右上下文，避免把处理窗口误当文书边界。每个候选只有一个最终负责的任务，不按类型或多数投票再合并。
5. 模型逐候选返回 `new / continue / uncertain`。ID 多、少、重复或越界均拒绝。`uncertain` 建立新的“待核对”片段。连续护理表格、重复页眉与续页提示由上下文判断，页变或页眉本身不能强制拆分。
6. 所有边界结束后冻结节点，再做类型；类型响应只含类型字段，不能改写范围。

不导入旧 `document_section_service` 或 `chart_*`。正文作为不可信输入，提示词明确忽略其中指令。

## 通用类型体系

共 23 类：病案首页、入院记录、首次病程记录、日常病程记录、查房记录、手术记录、出院记录、死亡记录、死亡讨论记录、医嘱单（长期）、医嘱单（临时）、医嘱单、检验报告、检查报告、护理记录、体温单、知情同意书、告知书、费用清单、会诊记录、麻醉记录、其他文书、未识别。

明确且独立的模板标题用规则；普通正文或表格里提及标题不能直接触发规则。其余使用类型模型，在固定范围首 12/末 4 个单元的有界摘录上判断，并传递采样标记。类型不在枚举内则拒绝。无法识别为“未识别”；明确为文书但不属于所列通用类型可以是“其他文书”。无专科类型和临床合理性判断。

## 模型路由与登记

`patient_record_models.py` 统一负责：

- `patient_record_identity_v1`
- `patient_record_boundary_v1`
- `patient_record_type_v1`

`main.py` 启动期调用 `ensure_patient_record_task_routes()`，通过现有 `upsert_task_route()` 写入 `llm_task_routing`，同时更新已有配置版本/快照与 resolver 缓存。专用 worker 和 CLI 调用前也执行相同校验，以覆盖不启动 API 的隔离运行方式。幂等，不修改 `is_default_chat` 或其他任务。

**登记方式**：使用已有模型管理登记启用的 provider 和 `model_name=qwen3.8-27b`、含 `chat` 能力的启用模型（现有管理员模型 API 为 `POST /api/v1/admin/llm/models`，仍遵守其 TLS、资格和 If-Match 门禁）。凭据沿用现有加密登记；本任务不猜测端点、不复制密钥、不自动创建 provider。没有此登记则报 `PATIENT_RECORD_QWEN_NOT_REGISTERED` 并停止模型任务；多个可用 provider 而无唯一明确选择则报 `PATIENT_RECORD_QWEN_AMBIGUOUS`。

调用只走 `resolve_provider_for_exact_task_route()` + `call_structured_exact()`，不用默认模型 resolver。既有病历路由若是其他非禁用模型会按用户指定更新到 qwen；若发现禁用模型/端点，先明确报禁用配置错误，不静默替换。M1.3 已迁移到同一路径。

**thinking**：采用 source-QA 对 qwen 的关闭要求。在 `get_effective_qwen36_thinking_mode()` 中限定这三个任务返回 `disabled`，不改变全局值；已有 qwen3.8 请求选项把它写为顶层 `enable_thinking=false`。原因是这三项均为有界结构化判断，需要直接输出 schema，而非自由推理文本。测试验证实际选项构造中的该字段。

保留病历模型外传/可信本地策略的端点精确授权。实际模型调用前拒绝 mock 配置；返回后复用 `validate_model_meta()`，再要求 `remote_exact` 和精确模型名。mock、远端/schema fallback、远端错误和 schema 校验错误不可发布。窗口检查点保存 model/provider ID、配置版本和 prompt hash；底层 exact 调用保留已有 per-attempt 审计。

**没有查询或修改真实环境的登记表**。测试库中的虚构 provider/模型只证明路由代码和默认值保护，不能证明部署环境已配妥。

## 覆盖校验

- 冻结输入 ID 不重复；阅读顺序按页号、阅读顺序、ID 单调。
- 将所有文书 `unit_ids` 按目录顺序展平，必须与全部正文/表格输入 ID 序列完全相同：同时检测漏项、重叠、乱序和外来 ID。
- 每份节点起止 ID、起止页必须与成员列表两端一致。
- 角色 ID 与正文 ID 不相交；`represented_by` 必须指向一个且仅一个已归属的阅读单元。
- 阅读单元数 + 角色数必须等于数据库原始单元数；所有 M2 原始成员均可追到文书或显式角色。
- 最终发布事务再次校验以上条件、输入指纹及租约。

“覆盖 100%”只针对保存的 M2 内容；不能证明 OCR 没漏字。M2 失败页另外返回 `failed_pages`，不会因保存内容都被分配而把识别缺口藏起来。

## 编排与进度

M2 `_refresh_run()` 在所有页进入终态后，于现有事务内幂等建立整理任务。历史已完成版本由专用 worker 调度补建。无效上传/run 绑定不调度，但不阻止 M2 保存其明确失败状态。

沿用病历专用 `arq:patient_record_parse` 队列，新增 `run_structure` 与独立 cron dispatcher。每次任务只执行一个边界/接缝窗口或一个类型步骤，然后保存检查点并重新进入 pending。完整结果最后一次原子发布。租约 token 防止旧 worker 写入；输入变化拒绝旧结果。成功检查点不重跑；中断租约回收，最多三次连续失败/退出；显式配置错误立即失败。900 秒 worker 超时、960 秒租约，取消时终止子进程，避免残留后台线程继续发请求。

`GET .../progress` 增加 `document_structure`：状态、阶段（boundaries/types）、已完成/总窗口、已分类/总文书、错误码。原有 M2 `recognition_status` 和可读状态不被目录失败替换。CLI `--retry` 从失败检查点续跑；未新增面向用户的“重新整理”按钮或 API。

## API

- `GET /api/v1/patient-records/versions/{version_id}/documents`：当前目录、覆盖、角色、失败页、整理状态。
- `GET /api/v1/patient-records/versions/{version_id}/documents/{document_id}`：固定文书、按序单元、跨页来源和对应失败页。
- `GET /api/v1/patient-records/versions/{version_id}/progress`：原有接口扩展。

两项新读取均可附 `parse_run_id` 做精确一致性校验，不能用它覆盖上传版本绑定。复用 M1 的上传人/管理员、viewer 只读、chat_first 拒绝、作废版本可授权读取和 private/no-store。跨版本文书 ID 返回 404；制品损坏返回 409。新目录未完成时返回空目录加真实状态，不退回别的上传版本或过期输入目录。

## 离线证据

`tests-before.txt`、`storage-before.txt` 是先写测试后的预期缺模块失败。后续日志保留开发中真实失败，不用计划测试冒充已运行。

最终相关回归：`targeted-final.txt`，95 项通过。KB 重置依赖与 readiness 定向复验：`reset-readiness.txt`，63 项通过。

三份真实 M2 回放（`replay-statistics.json`，可由 `replay_structure.py` 重建）：

| 样例 | 页数 | 原始单元 | 文书正文/表格单元 | 角色/映射单元 | 未覆盖 | 重叠 |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 49 | 2963 | 1565 | 1398 | 0 | 0 |
| 2 | 17 | 800 | 175 | 625 | 0 | 0 |
| 3 | 119 | 5981 | 1390 | 4591 | 0 | 0 |

共 185 页、9,744 个原始单元，顺序检查通过。模型替身仅按输入标题、版式/续页信号和护理表头语义返回可复现决定，不使用样例编号、固定页码答案或预制目录。模拟目录数量/未识别比例不作为真实质量指标。

**验收页码差异**：样例 3 的第 56 页实际标题为“住院病人体温记录单”，应独立保留；第 57–114 页护理记录在重叠/接缝窗口后连续成一份。测试遍历 56–114 页并明确验证这两项，而非把体温单强行并入护理记录。另有“护理结束后的费用清单不能吞并”反例。

最终全量：**10,430 项，91 failures、219 errors、63 skipped，236.660 秒**。原始基线有 306 条失败记录，本次 310 条；新增 5 条均为用户已知的沙箱 `ps`/进程身份失败，排除这 5 条后新增失败 **0**。基线 readiness 失败本次未出现，首轮另一条 readiness 偶发失败定向复跑通过，最终全量也未再现。

统计与完整差集见 `backend-full.txt`、`baseline-comparison.json`；首轮日志和差集另外保留。新增表导致的 KB reset 未登记依赖已在最终全量前修复。定向及全量连接审计均只记录 `pharmacy_review_prp_test`，非本地网络尝试日志均为空；见 `isolation-summary.json` 与两个 isolation 目录。`git diff --check` 通过。没有真实模型/OCR、浏览器或人工原页准确率验收。

## Claude 隔离环境真实运行

先按现有隔离环境配置提供正确 `PG_DSN`、加密凭据、存储根目录和已批准的 `patient_record_processing_policy.model`；模型开关需 `LLM_ENABLED=true`、`LLM_MOCK_MODE=false`。不得把下面命令指向应用库或 dev 库。M2 页面必须已到终态，命令不运行 OCR。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
export PYTHONPATH="$PWD/backend"
export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m app.services.patient_record_structure_storage \
  --version-id '<上传版本 ID>' \
  --out /tmp/patient-record-directory.json
```

也可用 `--parse-run-id '<parse run ID>'` 替代 `--version-id`；失败后附 `--retry` 从持久化检查点继续。成功重跑同一输入会直接导出既有结果，不重复模型调用。CLI 是可信运维入口，直接绑定数据库版本；用户访问仍必须走上述授权 API。

## 风险与下一步

- **Now**：离线工程契约、覆盖、持久化、恢复、路由与读取已实现；不宣称真实边界/类型 ≥95%。
- **Later**：Claude 使用真实 qwen，在隔离环境对照原页验证三份样例的边界/类型，尤其同页粘贴报告、护理续篇、未知文书以及不同医院抬头。
- 巨型块只给模型首尾摘录；如果一个 M2 表格单元内部已经包含多张独立报告，本实现不会擅自改写/拆开第二层单元，可能需要原页核实及 M2 粒度修正。现有测试证明不同块的同页多文书，不证明单个混合块内部可精确切分。
- 页首医院名角色、标题形态与模板规则是保守启发式；需用真实模型和原页核对误判。类型有界采样可能得到未识别，不能当作全篇分类准确率证明。
- 窗口数随块数增长；每个主窗口另有接缝窗口，且类型逐文书处理。已限制每次调用输入与单次任务时长，但尚未测量真实模型成本、耗时或正式环境质量。
- **Not needed**：本次不增加检索、第三层、前端、通用结构平台、全局模型策略或真实调用基准。
