你是资深后端工程师。在 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`、分支 `fix/patient-record-structure-degrade`（基于 origin/main 22e966f25）上修一个病历文书整理的缺陷。用户已批准修改生产代码，范围仅限下文。

# 现象（已由 Claude 核实）

本机一份用户上传的病历（version f9a81953-...，60 份文书）在"整理文书目录"阶段整体失败，`patient_record_structures.error_code=DOCUMENT_TYPE_INVALID`，attempts=1。原因：

- `backend/app/services/patient_record_structure.py` 的 `advance()` 中，第 18 份文书（type_cursor=17）规则没认出类型，交给模型；模型返回的 `document_type` 不在 `TYPES`（34 种）里，第 410 行直接 `raise ValueError('DOCUMENT_TYPE_INVALID')`。
- `patient_record_structure_storage.py` 的 `process_step` 把 `DOCUMENT_TYPE_INVALID`、`BOUNDARY_MEMBERSHIP_INVALID` 列为"已知错误码"，遇到即 `failed`、不重试。
- 结果：一份文书类型没认准 → 整份病历 60 份文书作废 → 关键事实整理（facts）从未开始 → 界面分类信息全空。
- 前端 `frontend/src/components/patient-records/RecordFacts.tsx` 第 267–270 行：文书整理失败时 facts 阶段是 `not_started`，显示"文书目录整理完成后会自动开始。"——这句话在失败时是错的，永远不会开始。
- 模型当时返回的原值没有被记录。

# 根因与原则

根因：**模型对单个单元的输出不合规，被当成整份病历的致命错误**。这违反本项目已定的"失败时降级，不整题失败"（决策记录 C 节，原用于病历问答；用户 2026-09-30 同意同样适用于文书整理）。同类问题有两处，一并按同一原则修：文书类型（DOCUMENT_TYPE_INVALID）与边界判断（BOUNDARY_MEMBERSHIP_INVALID）。

# 要求

1. **文书类型：从源头约束。** `DocumentType.document_type` 改为只能取 `TYPES` 中的值（Literal/enum），让结构化输出的 schema 把 34 种类型直接交给模型。先确认 `call_structured_exact` 实际如何把 schema 传给模型（是否用 json schema / response_format），在报告中写明这一约束实际是否会下发到模型端，不要假设。
2. **文书类型：不合规时降级。** 模型返回不合规（不在清单内，或 schema 校验失败）时：
   - 在同一步内重试一次；
   - 仍不合规，则该文书 `document_type='未识别'`、`type_source='model_degraded'`（或等价字段），并标 `type_status='待核对'`（与已有 `boundary_status` 同风格），其他文书照常继续；
   - 把模型返回的原始类型值记入 state（截断到 40 字符，只记类型字段本身，不记病历正文），供以后判断是否要扩充 TYPES；
   - 注意 `call_model` 内部 `schema.model_validate` 会先抛 ValidationError（会被 process_step 归为 STRUCTURE_STEP_FAILED 而重试整步 3 次后失败），降级逻辑必须覆盖这条路径。
3. **边界判断：不合规时降级。** `Boundaries` 的决定集合与候选集合不一致时：先重试一次；仍不一致则：多余/未知 unit_id 丢弃；重复的取第一个；缺失的候选记为 `'uncertain'`（已有语义：边界 `待核对`）。记录一次降级计数到 state。
4. **不改变的部分**：coverage/order/range/page/role 这些**本地一致性校验**（STRUCTURE_*_INVALID）仍然是致命错误——它们代表代码 bug 而非模型输出问题，保持原样。模型授权/MiniMax/模型不匹配类错误保持原样。process_step 的"已知错误码"列表中，DOCUMENT_TYPE_INVALID 与 BOUNDARY_MEMBERSHIP_INVALID 在新逻辑下应不再被抛出；保留还是移除由你判断并说明。
5. **RULESET**：如果改动影响已完成 state 的语义，按现有惯例处理 `RULESET`，并说明已失败的那份病历在 `retry_structure` 之后会从断点续跑还是整体重跑（两者都可以接受，写清楚即可）。
6. **前端提示**：`RecordFacts.tsx` 在文书整理失败（progress 里 document_structure.status==='failed'，确认实际字段）时，显示"文书目录整理失败，分类信息无法生成。原文仍然可以查阅。"，不再显示"会自动开始"。文书目录里若已有展示 `boundary_status=待核对` 的方式，让 `type_status=待核对` 以同样方式显示；没有现成方式则只在报告中说明，不新做 UI。
7. **测试**（用 fake model，不调真实模型）：
   - 类型第一次不合规、重试合规 → 用合规值，无降级标记；
   - 类型两次不合规 → 该文书为 未识别/待核对，其余文书正常完成，整体 complete；
   - ValidationError 路径同样降级；
   - 边界：缺失、多余、重复三种情况各一例，重试后仍不合规时按第 3 条降级，整体 complete；
   - 本地一致性校验仍然致命（至少一例回归）；
   - 前端：失败时显示新文案、不显示"会自动开始"（沿用该组件现有测试方式）。
   - 跑相关单测：`PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_patient_record_structure backend.tests.unit.test_patient_record_structure_fix1 backend.tests.unit.test_patient_record_structure_fix2 backend.tests.unit.test_patient_record_structure_storage -v`（从 worktree 根目录运行），以及前端对应测试。全量后端测试由 Claude 在沙箱外跑。

# 非目标

- 不扩充 TYPES 清单，不改规则识别（rule_type），不改 facts 阶段，不改问答。
- 不做"重新整理"按钮等新 UI。
- 不碰数据库、不重启服务、不处理那份失败的病历（修复部署后由 Claude 处理）。

# 纪律

不读取或打印 `.env`/密钥；MiniMax 永久禁用；不提交、不推送（Claude 审核后提交）；改动保持最小，匹配周边代码风格（该文件是紧凑写法）。

# 最终回复

中文：改了哪些文件和原因；第 1 条中 schema 是否实际下发到模型端的核实结论；第 5 条续跑还是重跑；测试命令与结果；未做或有疑问的点。
