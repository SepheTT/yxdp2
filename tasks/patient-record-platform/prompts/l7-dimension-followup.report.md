# L7 住院用药检查 0.3.7：维度、事实绑定、按药检索与预览保活

## 目标与范围

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7dim2`；分支 `fix/l7-dimension-followup`。
- 实施基线 HEAD：`1052a2de56759b8e379a7fe2ad1aed6be84a1547`，包含 #654/#655/#656。没有更新 Git 引用、提交、推送、合并或修改主 checkout。
- 完成条件：台账错误能定位；保留已形成的维度结论，减少重复输出；实际交付的事实能可靠绑定，错误证据仍阻断；宿主逐药检索并按输入预算公平交付；包 0.3.7 完整性通过；离线验证及分支全量 0 failures / 0 errors。
- 本次真实数据库只读。报告及证据文件仅保留 ID、计数、状态与结构诊断，不保存患者正文。真实模型试跑由 Claude 完成，本次没有调用真实模型。

## 现场接线与库存

按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`、能力来源索引及 skill-creator 的精简原则现场核验。用户已明确授权对现有 L7 运行轨、包和检索方式实施修复，因此不重复请求接线确认；不创建或发布新 skill。

- 实际试跑版本 `bc81e9b5-2bed-42d3-b9f6-bcdb71b37b0a`，skill `5cb46d20-94a3-4993-aea2-d42ca3d908e7`；DB 确认 `general_flexible / deep_agent / tool_runtime_v1`。
- 复用 `deep_agent_tool_runtime_service` → `material_blocks.runtime.run_record_agent`、`check_one_record` 用药变体、原文回执、冻结就诊身份、宿主计算、`patient_record_result_contract.validate_report`、KB ACL/绑定及引用核验。
- 临床硬判 N/A：仍是待药师审核的提示；所有患者事实和依据继续经过原 evidence gate。宿主只恢复已实际交付的绑定，不生成新的患者事实或专业结论。
- 现有包、输出合同、schema、知识绑定清单现场存在。现有 KB 中 4 份目标药说明书均 `is_searchable=true / index_status=success`，但均未绑定到该试跑技能；其启用绑定只有 13 份。
- 补充这 4 份到包的 `kb-bindings.json`，现在清单共 17 份。该文件是 authoring metadata，**不会自动修改 live 绑定**。Claude 试跑前须通过现有 KB binding API 应用清单；否则仅增加按药查询次数仍无法检索这些说明书。没有改 ACL、扩大到未绑定知识库或写 live DB。

## 真实运行核查（0.3.6）

下表从本机 DB 复核。s1/s4 标签依据用户给定顺序与台账规模；问题数区分通过核验的问题与失败草稿中的问题。`status=success` 不等于分析完成。

| 样本 | run_id | 持久化 status | analysis_completion | 通过问题数 | 台账分布 | 耗时 |
| --- | --- | --- | --- | ---: | --- | ---: |
| s1-r1 | `64d0d085-6b9a-4ef6-833a-a982dce7e1e8` | success | partial | 0 | partial_checked 11 / not_applicable 8 / not_checked 2 | 142.156 s |
| s1-r2 | `713e79c1-ec02-4178-91ff-62005c45402a` | success | partial | 0 | 同上 | 293.221 s |
| s4-r1 | `f5d98ab6-c6ca-4075-aba8-e77293a28f68` | success | not_completed | 0 | not_checked 8 | 226.113 s |
| s4-r2 | `b197d7f8-8cf3-400a-ad53-af000170da70` | success | partial | 2 | not_applicable 6 / not_checked 1 / partial_checked 1 | 132.051 s |
| s5-r1 | `3a8a4349-bdbe-4c87-bbb3-96dddec4ba3b` | failed | 未生成 | 0（草稿 3，全部阻断） | 失败草稿：partial_checked 9 / not_applicable 2 / no_concern 1 | 365.393 s |
| s5-r2 | `e77e418a-ee44-4cc6-ac50-241e0c80b460` | failed | 未生成 | 0（草稿 3，全部阻断） | 失败草稿：partial_checked 5 / not_applicable 2 / not_checked 4 / no_concern 1 | 379.526 s |

### s4-r1 能复原与不能复原的部分

第 2 轮是 `topics_after_lookup`；第 3–5 轮都是 `report / ledger_shape_invalid`，内容长度分别 12,596 / 7,457 / 8,024 字符。审计对应 completion tokens 6,008 / 3,285 / 3,611。

旧 validator 遇到台账形状错误直接清空 facts/issues/ledger，trace 只留粗粒度错误；`llm_call_audit` 留用量和耗时，没有响应正文。因此**不能从现存记录确定哪一行、哪个字段错误**，不能声称已经还原某个具体缺字段、枚举或额外字段。为避免导出患者内容，没有寻找或保存响应正文。

### s5 事实绑定因果链

1. 两次 s5 都交付 12 条用药导航、23 个原文 ref，模型请求输入的估算值 32,320，实际报告请求约 30.5k–31.0k prompt tokens；没有触及 48,000 输入预算。
2. 三个失败事实 ID：`m_c9680429563a354dda5dec07`、`m_37b7464c3f84ff0af422933c`、`m_6066e9c03c0a0d747f1b38eb`。其去掉 `m_` 后均属于已交付药品 entry_id，**导航可见不等于事实原文已交付**。
3. s5-r1 最后稿的这三项 `record_refs=[]`；三个问题均引用它们，因此出现 `record_evidence_missing / issue_fact_not_verified`。第 2 轮还存在 `issue_invalid_placeholder_or_text`，第 4 轮出现 `ref_not_delivered_to_model`。中间稿没有保存，无法列出那一轮所猜的具体 ref/range。
4. s5-r2 最后稿有 12 个有效 facts，其中 9 个是用药事实；以上三 ID 不在 facts 中，却在 issues.fact_ids 中。最终只有三个 `issue_fact_not_verified`。这不是 evidence gate 误拒绝，而是模型尝试引用未绑定的药品事实。
5. 同一就诊旧运行 `efd6b37c-1b2d-45c8-b966-f22978de5d0d`、`5a7d6e74-cd70-47c2-b254-e0bee43596cc` 各有 6 个通过核验的问题、16 个 facts（12 个用药事实），没有引用拒绝；耗时 77.338 / 77.808 s。其报告调用分别 3,755 / 3,685 completion tokens。
6. 旧与新的 encounter/version/file_sha256/parse_run/structure 身份均一致，但冻结 generation 不同：旧 `b7c2be16ae1e4526b9f3d88e3f18b05f` 没有 terminology_context，新 `03480aaa9d204b05a5db0a7a5f0aabd9` 有 S3 术语快照，terminology_ref 也不同。不能当成单变量技能版本比较。
7. 根因 owner 是 `assembly.add`：完整药品紧凑行先保留，原文与 fact_id/record_refs 富化却仍受 24,000 字符块上限约束；不够时留下纯导航行。`m_ + entry_id` 的存在并不能赋予原文资格。#655 的 model_medication 投影在装配后发生，不能把它直接认作块内丢失绑定的原因；新术语快照改变了装配输入量，维度输出又增加了模型输出/修复负担。

利用冻结 generation 与已存原文回执做只读、内存内装配回放：旧代码仍保留 12 条导航但只有 3 条有绑定，9 条缺绑定，包含上述三 ID；修复后 12/12 绑定，材料 41,906 字符。**旧回执不是原始 tool envelope 的完整序列，回放的 3 条不能冒充原运行实际保留的 9 条**；这个回放证明预算丢绑定路径，真实 s5-r2 的 9 条来自持久化结果。没有导出回放中的患者正文。

ID/计数证据：`.codex-out/verification/run-metrics.json`。

## 实现及理由

### 1. 具体台账诊断

`ledger_shape_diagnostics` 给出 `path + rule`，包括 object_required、required_field_missing、string_required、nonempty_string_required、additional_field_forbidden、unknown_dimension；非法维度 verdict 另给具体路径和 dimension_verdict_invalid。例：`ledger[0].dimensions.dose.reason / required_field_missing`。

- 写入 `material_draft_check.ledger_diagnostics`，修复提示复用同一列表。
- 不记录模型值。任意额外键可能包含患者文字，因此未知字段/维度用序号定位，允许的维度仍显示真实 schema 键。
- trace 同时增加实际交付 fact_id → record_refs 绑定、引用 ID 集合及未交付集合；未知模型字符串以 SHA256 表示，不把任意 ID 字段当安全日志。
- 枚举错误先按既有规则安全降级，并给模型具体修复机会；无有效问题/证据不会因此获得结论。

### 2. 稀疏维度与宿主事实绑定

选择现有对象格式的稀疏维度，而非再发明位置数组：省掉重复未判断维度及药级汇总，保留有语义的维度键和 reason，兼容旧结果，少一套顺序映射错误。

- 新模型行只需 `entry_id/dimensions`；写 checked、issue:Ix、明确 not_applicable，明确事实/依据缺口仍保留 not_checked/原因/basis_not_found。
- 省略维度补 not_checked，原因包含“模型未判断”；省略药行公开全部未查。药级 verdict/reason 由宿主汇总，部分检查保持 partial_checked。
- 整药豁免仍需原 category_code/reason。旧 0.3.5 全量行继续可读；不从旧 no_concern 反推十项检查。
- 仅 0.3.7 的 opt-in 路径允许 `facts:[{"fact_id":"实际交付ID"}]`，或由 issues.fact_ids 补入实际交付目录中的 facts。显式 record_refs 不自动覆盖；未知 ID、错误范围、未交付原文继续由原 gate 阻断。
- 用药原文的 24k 块上限改为软边界，不再因纯展示块预算丢绑定；最终输入裁剪、运输准入、冻结身份和证据范围规则保持。不是通过把导航伪装成证据修复 s5。

### 3. 宿主按药检索与公平交付

包启用 `material_plan.medication_kb_lookup=true`；复用原 KB executor，不开放新的模型工具。

- 不同药名逐个确定性查询“药名 儿童 用法用量 说明书 指南”，top_k=8 候选，优先药名匹配的说明书/指南，每药交付最相关 1–2 段；同药多条医嘱共享查询并关联全部 entry_id。
- 第一遍每药分配一段，再分配第二段。使用现有 48,000 估算 token 预算及实际 messages/schema/control 开销；不为指南挤掉优先保留的患者事实。
- 预算紧张时按药均分第一段空间，只取完整句边界的原始前缀，并带截断标记/实际 delivered_end；不能容纳完整句时公开未交付，不在剂量中间切断。只核验模型实际收到的前缀。
- 输出 `medication_kb_delivery` 和公开 gaps，区分 input_budget、basis_not_found、检索失败、未完成、检索片段原有截断。公开清单关联药名和 entry_id，不声称全部依据已读。
- host_kb_queries 独立计数，不消耗模型 supplement/model tool 轮次；仅宿主上下文可以绕过原三次模型检索上限。普通模型调用仍最多三次，Default Agent 的现有独立限制也不改变。
- 顺序查询，耗时近似为 N 个不同药名的检索耗时之和；省去原主题模型调用，稀疏输出降低报告 token。净收益由 Claude 实测，不能从离线假调用声称加速。沿用 720 秒补充停止预算，给 900 秒总预算保留报告时间；未查药公开列出。

### 4. 预览流保活与 300 秒边界

此接口实际使用 AI SDK Data Stream v1，不是原生 SSE 文本事件。原 deep_agent 分支一次性 await 后台线程，最后才发送报告；365–379 秒运行期间没有响应体帧。后端保存仍由线程收尾，所以客户端断开不代表运行结束。

- 复用已有 `format_keepalive`，立即发送协议保活帧，每 15 秒续发；原执行在首帧前已调度，关闭流会清理等待任务，线程仍负责保存终态；保活不泄露或提前发布未经 gate 的报告。
- 仅固定 encounter 的 deep_agent 预览/运行流接入，不改变其他 streaming 路径或部署配置。
- 包 agent_policy.timeout_seconds 从 300 对齐为 900；material run budget 原本已是 900，provider call 仍按剩余预算限制。
- 现场 preview route / skill_run_service / 前端 TestRunner 没有 300 秒总 timer；本机 Next rewrite proxy 的默认是 30 秒，不是 300。已安装的 Undici 源码存在默认 bodyTimeout=3e5，符合“长时间无响应体”的候选原因，**没有证据证明 Claude 的实际请求走了它**。
- **尚缺 Claude 请求脚本/实际 URL 路径及断开异常名，无法最终区分请求客户端、代理还是其他 HTTP 层的 300 秒限制。** 已异步请求该信息。保活关闭了确认存在的长静默路径，但不能声称定位了该次断开的精确层级，也不能承诺修复一个尚未证明的绝对总时限。

### 5. 包与测试环境

SKILL.md / skill.pkg.json 均为 0.3.7，输出合同、schema、绑定清单及版本测试同步。使用 `portable_method_package_contract.build_checksums_manifest / compute_package_hash` 重算并互相核验：

`sha256:da1e5cfe30cb5a56927e1de6612d3ad3ec8236fefb4d291c28702660648ccda9`

为遵守临时文件全部置于 `.codex-out`，本次使用 TMPDIR 指向其子目录。首轮全量因此暴露旧测试的环境假设：外部输出 guard、镜像布局、存储 root、隐藏父目录扫描。只在对应合成测试夹具中模拟其外部/沙箱边界，生产路径保护不改；软链逃逸仍经过真实 guard。一次夹具试跑产生的合成 `P01-a.json` 已删除，没有覆盖用户文件。预览取消测试改为跳过保活帧等待报告，验证线程仍独立保存终态。

## 验证

- 集中验证：13 个相关/环境回归模块，308 项，0 failures / 0 errors / 1 skipped，14.567 s（最终绑定清单完成后再核验）；skip 为未提供真实患者快照的可选回放，不计作真实样本测试。日志 `.codex-out/verification/focused-package-final.log`。
- 新增合成测试覆盖稀疏/旧台账、漏药、具体路径与值脱敏、格式修复、非法枚举修复、已交付 ID 绑定、未知 ID/错误引用不替换、21 药确定性检索、实际 executor 保留普通模型三次限制、公平预算及截断/公开遗漏、块上限不再丢后续原文、保活和取消清理。
- 首次全量：12,166 项，5 failures / 13 errors / 114 skipped，413.526 s。已分别定位取消帧语义和受限 TMPDIR 环境原因，没有以 main 失败对照抵扣。
- 最终全量：12,166 项，0 failures / 0 errors / 114 skipped，381.296 s；日志 `.codex-out/verification/full-final.log`。
- 114 项 skip 的逐项原因已汇总在 `.codex-out/verification/skip-reasons.json`：未启用的隔离 PG 集成、真实患者/模型历史包不在 Git、Docker/Node 及宿主进程元数据不可用、已退役路径。没有把 skip 写成验证通过，也没有绕过生产保护。
- 全量始终在当前 backend 目录运行，使用主 checkout 的已有 venv、专用测试库 `l7_dimension_followup_20261005_test`。设置 TMPDIR、ALLOW_UNSAFE_REPO_STORAGE=true 仅用于可丢弃的合成测试临时存储；真实 .env 加载由既有 test_env 禁用，真实库连接和外网/应用 Redis/Qdrant 由测试隔离 guard 禁止。
- 未修改前端，因此 tsc 为 N/A；未安装 npm、导出 main、建立仓库副本或使用 /tmp 缓存。
- 已删除专用测试库 `l7_dimension_followup_20261005_test`、本任务 `.codex-out/pycache`（192 MB）及测试临时目录（11 MB）；保留小型验证日志与 ID/计数证据。
- 最终 `git diff --check` 通过。全量测试后的源码 hash 与冻结清单一致；仅包 checksums/hash 随最后四份绑定清单按计划重算，随后 308 项回归再次通过。最终文件 hash 另存 `.codex-out/verification/final-source-hashes.json`；没有发现外部并发改动。

## Claude 0.3.7 真实运行口径

1. 应用本 worktree 的 runtime 修复，导入 0.3.7（核对 package_hash），通过现有 API 应用 17 份引用绑定；核查新增四说明书可被该 skill 实际读取。此次没有进行发布或 live 绑定写入。
2. s1/s4/s5 各两次，沿用同一源文件、关注范围、模型和输入预算；记录冻结 generation/terminology_ref，避免再把 S3 材料变化归咎于包版本。新 run_id 由 Claude 填入。
3. 对比 analysis_completion、通过 gate 的问题数、台账分布（包括各维度）、所有 draft_check 拒绝及具体诊断、host_kb_queries、每药返回/交付/遗漏计数、输入/输出 token 和总耗时。失败草稿的问题不算通过的问题，partial 不写成 completed。
4. s4 核对不再有主题步骤，格式修复确实收到具体 path/rule；s5 核对三条导航都有实际交付绑定，问题不再因为宿主丢绑定失败，同时错误引用仍被阻断。
5. 预览流记录保活间隔、请求直连/代理路径、断开异常及服务端最终状态，验证 >300 秒时仍能读取；真实结论不由本次合成测试代替。

## Now / Later / Not needed

- **Now**：代码、0.3.7 包、具体诊断、绑定修复、按药检索、公平预算、绑定清单、保活、离线回放与分支全量；不提交。
- **Later**：Claude 应用绑定并完成六次真实验收；补充实际请求/异常，确定 300 秒精确层级。若发现绝对代理总时限，再只调整该已证实 owner，不盲改全局代理。
- **Not needed**：新 runtime、平台协议、全局模型策略、证据放宽、S3 词库或患者数据修补、并行检索服务、前端重构、大规模模型基准。

当前缺口：Claude 的 preview-stream 请求脚本或调用路径、断开异常名。缺这些证据无法完成“定位哪一层 300 秒”的要求；其余代码、包和离线验证已完成。未进行真实模型验收、发布、提交或 live 数据修改。

BLOCKED
