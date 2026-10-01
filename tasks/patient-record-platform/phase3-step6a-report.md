# Phase 3 Slice 1 · Step 6a：住院用药合理性点评双路径创建

日期：2026-10-02（北京时间）。现场 main HEAD：`561d89b7f89741014752fa7329bf0376e3144177`。内容来源：`skill-inpatient-medication-review-draft.md` v0.3。

**结果：路径 1 已创建未发布版本并绑定 13 份资料；路径 2 被浏览器权限拒绝，尚未进入创作中心或发起模型生成。6a 双路径未全部完成。另有输出契约冲突，不能据包导入成功宣称已兼容 S3 或已具备 6b 运行条件。**

## 范围与接线

用户本次已明确授权双路径创建，按 Skill 创建协议核对现有 owner、实时目录与库存后执行，无需重复确认已授权的接线。完成条件为两个未发布版本、声明与资料绑定回读，以及保留真实生成或失败证据。硬判范围为 N/A：v0.3 没有确定性临床规则，全部为待药师审核提示；不判断治疗方案、医保费用或护理执行。

复用 `deep_agent + tool_runtime_v1`、现有包导入/物化 API、六个病历工具、`search_skill_kb` 和 reference 绑定 API。只新建场景包和本报告，没有扩展平台机制。协议第 5 步的运行 smoke 按用户“不得运行 Skill”的明确限制留到 6b；本轮自证是静态契约检查、真实导入与只读落库回查。

现场证据：

- `GET /api/v1/skills/runtime-capability-catalog` 返回 encounter 可用，六个病历工具及 KB 工具均 available=true；这只证明组装与前提可用，不授予具体记录权限。
- `GET /api/v1/skills` 查到 3815 个 Skill，没有同名“住院用药合理性点评”，已有“住院药历”等不同资产；本任务按授权新建场景 Skill，没有复用这些不同场景。
- 包入口 owner 为 `local_skill_package_service.py:import_local_skill_package/materialize_local_skill_package`；声明校验为 `runtime_capability_catalog_service.py:normalize_runtime_declarations`；保存为 `skill_service.py:_create_general_version`。
- 仅由平台现有配置 loader 在内存读取配置，主库只读事务确认 `current_database()=pharmacy_review`。未自行打开、打印或保存 .env 或任何秘密。
- 只读查询模型路由：`general_capability_authoring_v1` 和 `patient_record_skill_run` 均为 `qwen3.8-27b`、chat；没有修改路由或思考模式，没有调用禁用模型。

## 路径 1：开发侧包

包目录：`tasks/patient-record-platform/skills/inpatient-medication-review/`。没有患者数据。

| 文件 | 用途 |
|---|---|
| `SKILL.md` | 系统提示词：转换 v0.3 §3/4/6/7，八类检查、按需取事实、回读原文、短主题检索、每次最多三次检索/每条最多 500 字、逐药台账、待药师审核、直接 JSON |
| `skill.pkg.json` | deep_agent/tool_runtime_v1、输入、七工具、evidence_required、JSON 结果声明；max_steps=50、timeout_seconds=300 |
| `references/output_contract.md` | ID-only facts、issues/ledger/gaps 约束与当前 S3 差异 |
| `references/output_contract.schema.json` | 用户指定输出形状的 JSON Schema；静态说明，不是平台新 gate |
| `kb-bindings.json` | 经主库核对的资料 ID、标题、绑定角色与优先级；通过 API 绑定，不假定导入器自动消费该文件 |

导入调用已有 `POST /api/v1/skills/packages/import-local`，以 files 和 relative_paths[] 上传五个文件；再调用 `POST /api/v1/skills/packages/{package_id}/materialize`。两次请求成功。

| 项目 | 结果 |
|---|---|
| package_id | `80d1001d-077f-439d-b8b6-e189a89eed07` |
| Skill 名 | 住院用药合理性点评（开发包 v0.3） |
| skill_id | `6e6b7db5-d17a-4aae-a90e-7b3dc72e8305` |
| version_id | `d18ae993-f91f-4b18-93ce-6e0478e7f4b7` |
| pack_format | deep_agent_bundle |
| runtime_mode / runtime_adapter | deep_agent / deep_agent |
| execution_protocol | tool_runtime_v1 |
| is_published | 0（只读数据库回查） |
| last_dryrun_run_id / dryrun_approved_at | null / null |
| 该 Skill 的 general_runs | 0 |

兼容扫描返回 compatible_with_warnings，说明仅含 references/assets、无 scripts，引用文件在 deep_agent 挂载为只读。扫描建议协议为 code_block_v1，但 manifest 的显式 runtime/protocol 经物化后保存为 tool_runtime_v1；以最终数据库行确认，不把扫描建议当最终运行声明。validation_result=pass 是版本创建校验，不是报告运行通过。

**声明落库：**

| 数据库字段 | 现场回查 |
|---|---|
| input_schema_json | encounter：key=encounter、type=encounter、required=true；关注范围：key=focus_scope、type=text、required=false；与包一致 |
| tool_runtime_tools_json | schema_version=tool_runtime_tools_v1，enabled_tools 含下列七工具；与包一致 |
| authoring_meta_json | evidence_required=true；无 encounter_trial_approval |
| output_schema_json.result_contract | kind=json；required_keys=encounter_ref/facts/issues/ledger/gaps；与包一致 |
| logic_notes | 与上传 SKILL.md 的全文精确一致；general_task_service.py:_build_system_prompt 首选此字段 |
| skill_kb_bindings | 13 项，全部 specific_skill、reference、enabled=true；与包列出的 ID 集合一致 |

工具为 `patient_record_overview`、`patient_record_list_records`、`patient_record_search`、`patient_record_read_original`、`patient_record_qa`、`patient_record_medication_list`、`search_skill_kb`。

### 知识资料核对及绑定

主库 `kb_documents` 共有 29 项；普通 `GET /kb/documents` 仅显示 system/department 资料，本轮读到三项，不能据此断言共识不存在。只读查询主库并经新 Skill 的 `GET /kb-selectable` 二次确认，找到以下 13 项，均 index_status=success、is_searchable=true。《指导原则》指定 ID 与标题一致，priority=100，其余为 0。其余多数是个人资料库文档，不调整其可见性。

每项通过 `POST /api/v1/skills/{skill_id}/kb-bindings/bind` 写入，随后 `GET /kb-bindings` 回读确认。没有 SQL 写入。

| 主库实际标题 | doc_id |
|---|---|
| 临床重症与药学超说明书用药专家共识·2025版.pdf | `9db1470a-3de1-41d9-a100-9040d0f11433` |
| 儿童流感诊疗及预防指南(1).pdf | `ddaf7daf-1f51-4f95-a33c-1b27ca7b10f6` |
| 儿童质子泵抑制剂合理使用专家共识(2019年版)_王刚.pdf | `4925d0cf-b06c-4091-a35a-c1273ee2f9b1` |
| 国家基本药物目录（2026年版） - 副本_加水印(1).pdf | `3c202a3d-2ba6-4c43-87c2-fe84110ae803` |
| 多黏菌素临床应用中国专家共识.pdf | `15307166-f668-4412-81b6-51d82648b233` |
| 抗菌药物临床应用指导原则（2015年版）.pdf | `3c5ba92b-8d35-4fab-a53c-bfec1e42d687` |
| 抗菌药物药代动力学_药效学理论临床应用专家共识.pdf | `e04e3129-9586-49cf-bb99-24d54e4b171e` |
| 胆道外科抗菌药物规范化应用专家共识(2019版).pdf | `8c4b806d-c7d6-475c-980a-fa3ef428ed4d` |
| 质子泵抑制剂临床应用指导原则(2020年版).pdf | `d11fb7ad-f11f-446b-a295-f939817dfc5d` |
| 质子泵抑制剂优化应用专家共识.pdf | `62311f88-6ac6-42b1-b94a-987ac533a2af` |
| 质子泵抑制剂审方规则专家共识.pdf | `b3b9e47d-d713-479c-8ad5-545ccd80c28a` |
| 连续性肾替代治疗抗菌药物剂量调整专家共识（2024年版）.pdf | `db4b9eed-8f28-4c8c-9e59-7fe0718f9886` |
| 抗流行性感冒病毒药物合理使用专家共识.pdf | `a11e5c23-eb2f-416a-8d33-93de39a709e3` |

v0.3 §5 的资料均已对应到实存文档；仍缺完整儿童剂量参考与常用药说明书，未上传替代资料。绑定和索引可用不证明某条指南已被本次 Skill 实际阅读或适用于某患者。

## 路径 2：Creation Center + 27B

**状态：browser_access_denied / generation_not_started。**

拟输入的医院用户需求为：

> 针对一次住院病历，检查住院期间用药是否合理，重点看抗菌药物、剂量、疗程、溶媒，每个问题给出病历原文出处和指南依据，输出用药点评报告。

该文字尚未提交；没有粘贴 v0.3 草稿，没有修改模型生成草稿。拟绑定资料与路径 1 上表一致，但路径 2 尚未建立对象，实际未绑定。

尝试通过 Playwright 创建隔离浏览器：本地默认 Chromium 缓存缺可执行文件；使用已有 Chrome 启动时进程 SIGABRT。随后查看可用浏览器控制，iab 不可用；请求在 Chrome 打开本机 3000 时，自动审批明确拒绝：`The user declined permission for this action`，并禁止换浏览器、间接执行或其他绕过。已向用户请求在权限界面允许该地址，未获新的许可前停止全部相关浏览器尝试。未用 API 替代 Creation Center 的生成或 Apply。

| 所需记录 | 实际结果 |
|---|---|
| 实际输入 | 未提交；上文只是拟输入 |
| 生成是否声明 encounter | N/A，未生成 |
| 选择的工具 | N/A，未生成 |
| evidence_required | N/A，未生成 |
| prompt 要点 | N/A，未生成 |
| 生成耗时 | N/A，没有发起生成，不将浏览器排障时间冒充模型耗时 |
| authoring session / turn / failure details | 无：尚未到创建页面，没有产生模型 turn；失败为上述浏览器访问拒绝 |
| 点击应用草稿 | 未执行 |
| skill_id / version_id | 无 |

本轮不是“27B 生成失败”，无法评价模型是否会自行使用能力目录。路由只读确认是 27B，不是模型调用证据。

## 两条路径的差异

| 项目 | 开发包 | 27B 创作路径 |
|---|---|---|
| 来源 | v0.3 §3/4/6/7 完整转写 | 拟使用一句普通需求，未提交 |
| 声明与提示词 | 已保存且只读核验 | 未生成，不能比较内容 |
| 知识绑定 | 13 项已绑定 | 未建立 Skill，未绑定 |
| 未发布版本 | 已创建 | 无 |
| 是否验证模型自主选能力 | 没有，此路径人工写包 | 尚未获得证据 |

## 问题与当前边界

1. **输出要求与当前 S3 不一致。** `patient_record_result_contract.py:report_prompt/validate_report` 只允许 encounter_ref/facts/issues/gaps；facts 必须为 fact_id/dimension/raw_fields/assertion/record_refs 对象，assertion 和字面字段需实际原文回执。没有 ledger 字段，也没有此路径 ID-only facts 的宿主补齐。v0.3 与此次要求的“事实只填 ID、原文宿主补齐、独立 ledger”不能同时称为当前第 3 步契约。按用户指定保存未发布包并显式记录，未偷偷改输出为旧格式、未修改宿主。运行时还会注入当前 S3 提示词，和包要求冲突；按当前 owner 推断该格式会被 report_shape_invalid 拒绝，**未真实运行证明**。6b 前需用户决定采用当前格式，或另行授权补齐对应宿主能力。
2. **浏览器访问拒绝阻断路径 2。** 需要该地址的浏览器权限恢复后继续；不能把另一入口生成冒充 UI 实验，也不能编造草稿/turn。
3. **说明书和儿童剂量资料缺口仍在。** 已在提示词中保留缺依据的处理；未扩展资料收集范围。
4. v0.3 要求关闭思考；本包要求不输出思考过程，但这不等同于模型传输关闭思考。本轮未修改全局或专用模型策略，实际参数留到获授权的运行验证，不声称已控制。

## 自证与停止条件

已执行：已有导入与物化 API、13 次绑定 API、只读主库声明与零运行核验；后端现有 venv 的 JSON Schema 元结构检查；输入/工具/evidence/result_contract 与包内容逐项一致检查；13 项绑定回读集合与角色/启用/范围一致检查。全部通过。系统 python3 缺 jsonschema，改用现有 backend venv 后静态检查通过，没有安装依赖。

未执行 Skill 运行、病历读取、报告生成、试跑批准、发布、commit/push；未改其他 worktree或平台生产代码。现有 tasks/lessons.md 等无关修改保留。静态 Schema 仅说明文件结构，导入回读仅说明声明保存，均不能证明用药点评准确性或报告 gate 通过。

**NOT READY：双路径 6a 尚缺路径 2；6b 前另需解决输出契约冲突。**
