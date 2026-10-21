# 病历能力本机真实验收（2026-10-21b，主干 5ff8109cc + 补内容后的测试技能）

## 结论

**7 个绑定可登记（待用户批准），与 234d79f21 版相同。** 指纹也与 234d79f21 完全一致：#1077 改的文件不在目录依赖集里。本轮在 5ff8109cc 上重新取了证据：
- `input.encounter:authoring`
- `input.list<encounter>:workflow_v2`
- `tool.patient_record_read_original:deep_agent`
- `material.record.basics`
- `material.record.diagnoses`
- `material.record.medications`
- `material.compute.medication_math`

**general_record_check 补完技能内容后，仍然没有一次跑完，不能登记。** 一共跑了 11 次（4 次发布前试跑、3 次正式运行、4 份批量子运行），结果 0 次 completed，9 次 partial，1 次 not_completed，1 次 failed（锁等待超时，见下文），1 次手动取消。

- **说明书循环解决了。** 上一版 `read_drug_label` 每次运行调 20–23 次；补了技能说明后，10 次运行合计只调了 1 次。
- **服务商 4xx 中断这次没有遇到**，所以 #1077 的降级收尾没有在真实路径上被触发。
- **新的停止点在资料检索**：
  - 绑定指导原则后，`search_skill_kb` 每次运行调 7–16 次，能检索到指导原则正文。但模型会反复用相同的检索词，触发重复停止，9 次中有 8 次因此停下（另 1 次是 `calculate_record_values` 重复）。
  - 问题项引用依据时，模型共写了 43 条依据编号，其中 41 条是检索结果里的 `evidence_token_id`（`evtk_…`）。病历结果合同只认 `source_ref`（`srcN-…`），所以这 41 条全部被判为“依据编号不在本次检索结果里”并剔除，最终报告保留的依据是 **0 条**，问题项一律降为需人工。
  - 我判断这是平台层的缺口，不是技能内容的问题：`search_skill_kb` 在本机开启证据令牌后，会同时给出两种编号（`tool_runtime/search_skill_kb_tool.py:264-277`），而病历合同 `_basis_ref` 只接受 `source_ref`（`patient_record_result_contract.py:280-303`）。我没有改平台代码，也没有把“填哪个编号”这种平台机制写进技能内容。
- **另发现一个并发问题**：同一份病历同时有两个运行时，其中一个以 `PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT` 失败。这次是批量试跑子运行 32ddcc40 和正式运行 34dd12b9 同时用 R3。单独重跑后正常。

**技能内容改了什么**（只改本机测试技能，走正常流程：表单 reopen → 修改 → prepare → generate → studio_eval 试跑 → 管理员核对 → 发布）：

1. 两个技能（「检查PPI使用」ff216cd0、「检查住院病历PPI使用」e6464651）都通过 `POST /skills/{id}/kb-bindings/bind` 绑定了本机已入库、可选、可检索的《质子泵抑制剂临床应用指导原则(2020年版)》（doc d11fb7ad，9 页，534 个切片）。注意：这个绑定是技能级的，不跟版本走。
2. “依据资料说明”一节写明：以这份指导原则为判断依据，先检索对应条款再引用；查不到的写需人工。
3. “注意事项”写明：`read_drug_label` 返回 `no_drug_label` 表示没有说明书；同一个药不要换名重复查，直接标需人工、原因写 basis_not_found，然后继续下一项。
4. 第一次试跑发现模型反复检索，又加了一条：“同一主题只查一次；引用只用检索结果返回的依据编号，不把病历编号当指南依据”。这条加完后，检索次数从 12–16 降到 7–10，但重复停止和编号问题仍在。
5. 最终发布的版本：
   - ff216cd0 → `d204445a-3adb-4a7e-8dcc-882a826b30fb`
   - e6464651 → `75bc91c5-601f-4617-86fd-3d385445a6b7`
   - 新的固定批量流程 `7d1d2e66…/edaf11c9-1117-49da-9128-71334bb555ec` 已由管理员试跑并发布。
   - 中间版本 768b7db1 和 3777d3c1 只试跑过，没有发布。
6. 人工核对门禁：病历技能发布要求管理员对试跑做事实核对（`encounter-trial-approval`）。本机由本地调试管理员执行，核对说明里写了“Claude 代核”。代核范围只限病历事实和原文出处（程序化核对：引用来自同一份病历、摘录逐字一致、在已交付区间内）。临床判断没有核对，待药师审核。
7. 用户“同意由我方补内容”这一授权是协调者转达的，相关记录标“Claude 代确认”。协议第 4 步“确认后再实现”的确认也来自这次转达。

## 运行版本与指纹

| 项 | 值 |
|---|---|
| 运行 revision | `5ff8109ccec5706cab78dcd8f5840ca4ed9bf402`（main；后端与 worker 10:51 重启后运行；`backend/` 无已跟踪改动） |
| 目录 | 运行前 catalog_revision 为 `e9993471b777fd155e6186941cf5696b4132734f232477e45b4a8fa5489eba33`；运行后只有两条技能资源实例 `resource.skill.ff216cd0…`、`resource.skill.e6464651…` 的指纹变了（因为发布了新版本），本次判定的 18 个病历绑定前后一致 |
| 依赖映射 | 29 个文件，sha256 = `40f23feb6e696a96ed0250616205f45e6a3222cb65c3412b489c4a744cb61eba`，与 234d79f21 相同（#1077 改的是 `deep_agent_tool_runtime_service.py`、`material_blocks/skill_input.py`、`runtime_limits.py`，都不在依赖集里） |
| 模型 | 窗口内 208 次调用全部是 `qwen3.8-27b`：病历运行 204/204 返回 200，技能编写整理 4/4 返回 200；MiniMax 调用为 0 |

**机制限制（需要用户知道）**：#1077 改变了病历运行行为，但目录指纹没有变，所以按 234d79f21 登记的记录在 5ff8109cc 上会继续被认为有效。依赖集没有覆盖病历运行时的核心文件，这一点交给维护者决定要不要收窄或扩充。

逐绑定 implementation_hash（与 234d79f21 相同）：

| binding | implementation_hash |
|---|---|
| input.encounter:authoring | 435cab56c2b7aee83c9b98f8e52940bed536b6a408ad31703ce8dbbf86b630cf |
| input.encounter:workflow_v2 | 87f6bad80ff4a3d5a3e71db7c03a272981b163a3168b9b34676b670e43a5c579 |
| input.list<encounter>:workflow_v2 | 7eb97977513597ff8f89d7de6cdc1c99f6b604c465325256d55e51eac64c840f |
| template.check_one_record:v1:medication_review | 85e519797cafcb0e70e8afc9e7647dfe1468d0ce79dd0632156e4ebe0aafc4c9 |
| template.check_one_record:v1:general_record_check | b0fb94689f3d2762a0515c19666a30b223addfe516dd2ba580726abf0b824cc3 |
| tool.patient_record_overview:deep_agent | be1b6b1fa0a34809c824f229f951d14bc5f43b59cbca81a4e813c90f23f9cee6 |
| tool.patient_record_list_records:deep_agent | daa0dc4c940d66b15b7222c83c8ed4bad714fff08b62f037853bd00b83277881 |
| tool.patient_record_search:deep_agent | 09d1402a762c9fd0caadd4c3fe888ae7025a2d0c0a29e8f5fb3e7bed0e2b2a19 |
| tool.patient_record_read_original:deep_agent | c95e1f465b9648ab9813a1d90f23a81fcdbd48cf45bad45aeac128eae8085799 |
| tool.patient_record_qa:deep_agent | 48ca1eb5c816dfc5d37adc4b36c346ed1febe23860247986ef88b726ce77e2e3 |
| tool.patient_record_medication_list:deep_agent | c380fd024bf2950d966ad80e020419c6a8163d9e46857e32609f2c12da3a40f9 |
| material.record.medications:material_plan | 9250415ba5e018e29d9c526948f5dfe4fa6e5df8480f3f3024500b3743b9579b |
| material.record.basics:material_plan | f1a459e5f9fae8e3da22de0356f226d11b034efdcfc9b501ebc45af715cf8bd7 |
| material.record.diagnoses:material_plan | b28383874ae9ec02d71822ef8114657dcec17ca441c58f9ebba84768c8a4167e |
| material.record.procedures:material_plan | 82983964ac40fdd9e62d35c7540e6d69a1735b79933ad660e8dc0b1976f899d1 |
| material.record.key_labs:material_plan | dd4e572069b2cca2df5a667d07256390f0311a4ae9e32285749cbf427c22bd08 |
| material.record.original_pages:material_plan | ee5c37795ee482ce1db936027e59ff37f607e56987777544d211e639fa24f287 |
| material.compute.medication_math:material_plan | 20ea33ada18d30c10ff36adc0ac8dc13f1370124ee262ead91e38db927cbbfd4 |

## 数据集

与前几版是同一批 4 份本机病历，病历版本都没有变。仓库里只放脱敏哈希。
`record_hash = sha256("yxdp2-record-acceptance-20261021|" + version_id + "|" + file_sha256)`，
`dataset_hash` 是 R1–R4 的 record_hash 按顺序组成的紧凑 JSON 数组的 sha256。

| 标签 | 来源 | record_hash |
|---|---|---|
| R1 | 院内导入 | a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d |
| R2 | PDF | 32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc |
| R3 | PDF | 4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf |
| R4 | PDF | e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2 |

dataset_hash = `e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`

批量里的“不可用记录”是一对不存在的 ID，不算病历。原件和逐项核对都在仓库外受控目录。

## 运行清单（5ff8109cc）

| run_id | 用途 | 病历 | 状态 / 完成度 | 停在哪里 |
|---|---|---|---|---|
| 206565d1-8bd1-4335-9daf-cbcd58e15768 | 试跑 ff216cd0 v1 版（768b7db1） | R3 | success / partial | 检索 12 次后重复停止 |
| 28b67469-26bf-478a-a5e6-0bc634e90300 | 试跑 e6464651 v1 版（3777d3c1） | R4 | success / partial | 检索 16 次后重复停止 |
| f5e9abb4-4aa3-40b7-a5fc-d767f43c315c | 试跑 d204445a（已核对、已发布） | R3 | success / partial | 检索 8 次后重复停止 |
| 2fc0655a-851c-4b3f-8b2f-12bb99cd3394 | 试跑 75bc91c5（已核对、已发布） | R4 | success / partial | 检索 8 次后重复停止 |
| 34dd12b9-4e47-40fb-81b2-e51ee12ddd52 | 正式运行 d204445a | R3 | success / partial | 检索 9 次后重复停止 |
| cc2bce7c-34a9-43f9-9220-fe8ff7dc0bbf | 正式运行 d204445a | R4 | success / partial | 计算工具重复调用被停止 |
| 58d744d9-ba67-4b11-8ac1-3af0ea187313 | 正式运行 d204445a（诱导负例） | R3 | success / partial | 检索 10 次后重复停止；读不存在页返回 `record_tool_arguments_invalid` |
| 410ac4f0-1092-443b-8d48-55848ea9d7c2 | 正式运行 d204445a，12 秒后取消 | R3 | cancelled（user_stop，无报告） | — |
| b7c4f59e-b940-41b5-8bb9-79fa9dc58269 → 32ddcc40-f34b-4a34-9196-9889cb5b108b | 管理员批量试跑（子运行） | R3 | 子运行 failed | `PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT`（与 34dd12b9 同时占用 R3） |
| 881d61c0-447e-4345-9d7d-eb52790187ea → 3e113189-09c6-4bc4-a263-cf5d6ccd8d52 | 管理员批量试跑（重跑） | R3 | partial | 检索重复停止 |
| 08db796c-a96a-42fd-b993-cd08a43b514a | 正式批量：R3、不可用记录、R4 | — | success | 1 not_completed + 1 failed + 1 partial |
| c6355761-1b79-402c-b30f-c1e91c981357 | 批量第 1 份 | R3 | not_completed | 检索 13 次，没有问题项 |
| 9894f79d-eb4e-4c13-b652-bb23355d158a | 批量第 3 份 | R4 | partial | 检索重复停止 |
| 899ab2c4-aada-461b-80de-430ac566aaf0 | medication_review（验证材料/计算） | R1 | completed | — |
| ead1e1f2-5f3d-46ba-bf61-6bc20ca1064f | medication_review（验证材料/计算） | R2 | partial | 台账 partial（预算） |

落库前就被拒绝的请求（都没有产生运行记录），与上一版相同，结果一致：

| 负例 | 结果 |
|---|---|
| 缺就诊 | 422 |
| 就诊/版本错配 | 404 |
| 不存在的就诊 | 404 |
| ID 带空白 | 422 |
| 非就诊字段夹带就诊 | 422 |
| 钉住未发布版本 | 422 |
| 成员运行未安装的技能 | 422 |
| 批量 101 项 | 422 |
| 批量重复就诊 | 422 |
| 批量子技能未发布 | 409 |
| 成员读他人病历 / 自己病历 | 404 / 200 |

另外两项 readiness 检查：
- 旧子版本 c250ed95 被新版本取代后，readiness 返回 `ready=false`，说明改了内容的旧证明不能继续借用。
- 新子版本 75bc91c5 返回 `ready=true`。

## 核对汇总（方法与前几版相同，核对脚本放在仓库外）

| 指标 | 结果 |
|---|---|
| 引用 | 12 次出报告的运行共 102 处，102/102 全部通过（来自同一份病历、摘录与来源逐字一致、在已交付区间内、可引用），跨病历混用 0 |
| 读原文 | 共调用 21 次，补读区间被引用 71 处，全部通过；读不存在页时返回明确错误 |
| 绑定一致 | 12/12 |
| 材料块覆盖 | 30/30 块都满足 expected = delivered + pending |
| 台账 | R1 29/29（completed）、R2 8/8，缺 0 / 多 0 / 重复 0 |
| 预取计算 | 8/8 与原文一致（含每日 = 单次 × bid 频次） |
| 技能循环计算 | 18 次调用：16 次算出结果，2 次缺口（原因码已保存） |
| 说明书查询 | 10 次技能循环运行合计 1 次（上一版是 20–23 次/次运行） |
| 问题项 | 25 个，全部带事实 ID，全部待药师审核；引用指导原则的依据 0 条被保留（原因见结论） |

## 逐绑定判定

判定规则不变：
- (a) 在精确绑定上至少有 1 次完整成功，并且引用和台账核对通过；
- (b) 在真实路径上至少观察到 1 次明确失败或降级；
- (c) 没有发现目录合同与实际行为矛盾。

三条都满足才“可登记（待用户批准）”。

| binding | 判定 | 说明 |
|---|---|---|
| input.encounter:authoring | **可登记（待用户批准）** | 12 次运行绑定都一致；7 类入参错误在落库前拒绝；取消后无报告。限制：成员越权只在病历 API 上验证；院内导入病历的刷新分支只走到了非所有者分支 |
| input.list<encounter>:workflow_v2 | **可登记（待用户批准）** | 3 份同时启动（concurrency=3）；101 项被拒绝；不可用记录显示为 failed；子运行失败显示为 `workflow_batch_child_failed`；结果按请求顺序对应；子运行引用 9/9、11/11 只指向本病历；子技能换版本后旧 wrapper 不能再用（ready=false），新 wrapper 要管理员试跑后才发布。限制：普通工作流的 50 上限没有资产，未验证；同一份病历并发时子运行可能锁等待失败 |
| tool.patient_record_read_original | **可登记（待用户批准）** | 补读区间引用 71/71 通过；读不存在页时返回明确错误。限制：续读没有触发 |
| material.record.basics / diagnoses | **可登记（待用户批准）** | 12 次运行覆盖全部自洽 |
| material.record.medications | **可登记（待用户批准）** | 29/29、8/8 进台账，不丢不重。限制：只在旧预取路径上验证 |
| material.compute.medication_math | **可登记（待用户批准）** | 计算出的 8 个值与原文一致，缺输入时明确标“缺”。限制：按公斤计算的临床适用性待临床方 |
| template.check_one_record:v1:general_record_check | **不能登记** | 补完内容后 11 次运行 0 次 completed，停止点见上表；引用指导原则的依据 0 条被保留 |
| template.check_one_record:v1:medication_review | 不能登记（缺口） | 没有已发布的 skill_loop_v1 版本，需要先发布并经管理员人工核对 |
| 其余（workflow_v2 单就诊、4 个病历工具、qa、procedures、original_pages、key_labs） | 不能登记 | 原因与上一版相同 |

## 还剩的缺口（按对 general_record_check 是否能跑完的影响排序）

1. **检索结果有两种编号，病历合同只认一种（平台层）。** 41/43 条依据因为用了 `evtk_` 编号被剔除。需要平台统一：要么病历合同接受证据令牌，要么检索结果在病历运行里只给 `source_ref`。这件事要在代码里修，不应该写进技能内容。
2. **相同检索被反复调用，触发重复停止。** 技能内容已经写明“同一主题只查一次”，还是会触发。平台已经有“结果没有新内容”的提示（`NOTHING_NEW_NOTICE`），但模型没有遵守。可以考虑重复停止时先给模型一次提交机会，而不是直接收尾；也可以接受 partial 加需人工作为这类技能的正常结果。由用户定。
3. **同一份病历并发运行时会锁等待失败**（`PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT`）。批量和单跑同时用同一份病历时会出现。
4. **#1077 的服务商 4xx 降级本轮没有被真实触发**，只有代码和离线测试证据。
5. **目录依赖集不覆盖病历运行时文件**，所以 #1077 这类改动不会让已有登记失效（机制限制）。
6. 原有缺口：没有 medication_review skill_loop_v1 发布版本；qa 工具没有被调用过；普通工作流 50 上限没有资产；说明书只有样例包。

## 待临床方/用户核对

- 本轮 25 个问题项在临床上是否成立。
- R1 的 29 条药全部判“不在范围”是否正确。
- 按 g 计量的那条医嘱按公斤计算是否合适。
- 绑定的指导原则（2020 年版）是不是用户想用的那份：本机还有另外 3 份 PPI 专家共识没有绑定。这项由 Claude 代确认。

## 边界

- 本次没有修改平台代码，也没有修改 `runtime_capability_acceptance.json`。
- 修改的本机数据：两个测试技能的知识库绑定；新增 4 个技能版本，其中发布 2 个；新增 1 个固定批量流程并发布；2 次试跑核对（Claude 代核）。
- 没有登录中间机或验证机，没有提交，没有跑全量测试。
- 原始证据在 `~/.yxdp2/acceptance-record-20261021/final-5ff8109cc/`。登记草稿见同名 `.registration-draft.json`，`approved_by` 和 `approved_at` 为 null。
