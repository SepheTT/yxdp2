# L7 0.3.10：说明书剂量依据输入优先级与剂型回退

日期：2026-10-05。worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7prio`；分支：`fix/l7-label-priority`；起始/交付 HEAD：`12ec156a784cfc95e68a7e0dd956bdff76cd8e6b`。未暂存、提交、推送、合并、部署或调用真实模型。

## 目标、完成条件与因果链

目标只限宿主输入：已找到的每药用法用量/儿童用药依据优先于病历可选扩展；首选说明书不能提供关键小节时，可交付同核心药名其他剂型的相关小节并明确适用性边界。保持现有输入容量、权限、原文回执与实际交付证据规则。

完成条件：覆盖优先级、公平分配、句界软截断、重复片段、同药异剂型正反例；只读加载 s1/s4/s5 各两次真实 run，复现匹配与输入分配并输出 ID/小节/计数；核清 UCB 窗口位置；包合同、版本、hash 一致；最终分支全量 0 failures / 0 errors，完成测试库和 pycache 清理。

现场代码因果链：旧 `run_record_agent` 先 `select_materials` 裁剪病历，再按药读取说明书；报告轮次又只为**空** KB 包留位置，最后 `medication_lookup.fit` 用剩余输入额度交付。故“已匹配、已切节、首轮估算未超上限”均不能保证剂量依据交付。另一个独立原因是 `LabelReader` 只尝试剂型/途径首选集合：集合内文档 assemble 失败后，不尝试同药其他剂型。

## 协议、平台事实与复用

已读 `AGENTS.md`、`00_READ_FIRST_FOR_CODER_CLAUDE.md`、`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及能力来源索引。本次用户任务已经明确授权目标、输入、输出、方案和验证范围，按该确认实施，不重复请求同一授权。

- 主轨复用既有 `deep_agent / tool_runtime_v1`：当前包 manifest、`schemas/skills.py` adapter 声明、`deep_agent_tool_runtime_service.py` 的 `patient_report_bound → run_record_agent` 调用现场一致。
- 包复用 `tasks/patient-record-platform/skills/inpatient-medication-review`，不创建新 skill、runtime、template、rule asset 或服务。`product_registry_v1.py` 中的 clinical_case 产品是另一现有轨，本次未切换到该轨。
- 真实资产查询沿每个 run 的 `user_id/run_id`，经 `AuthorizationContext(kind='skill_run') → resolve_retrieval_scope → browse_canonical_children`。实际读到了下表所列 canonical 文档，不以包静态绑定推断授权或资产可用。
- 证据复用 `HostReceiptRegistry.mint`、`DeliverySet` 与 L7 报告 gate；原文、引用资格、实际发送边界不改变。新标注是宿主的适用性提醒，不能冒充说明书原文或临床批准。
- 本任务为输入分配修复，新增确定性临床硬判/医学规则资产：N/A；异剂型依据是否适用仍由模型说明并由药师确认。平台创建入口、发布、管理员全库存查询：N/A，不创建或发布资产。

## 改动与理由

### 预算优先级

`runtime.select_medication_materials` 在每个实际报告轮次执行：

1. 从未提前丢弃的已准备材料构造必需事实视图。药品条目及原文、基础信息各字段首次出现、既有 `required_fact_ids` 留在其中；可选扩展先退出这一预算计算视图。
2. 将**实际已取得**的用法用量/儿童用药及英文对应节，与这些事实一起估算和分配；使用真实请求的 system/user、控制指令、tools 和 response_format 开销。没有说明书结果的药不占正文公平份额；没有猜测每药应占固定字数。
3. 保留已准入的剂量依据，再从完整准备材料中按既有 `select_materials` 顺序补入可选材料；可选材料压力不能换走已准入的剂量片段。
4. 禁忌、相互作用及语义检索等用剩余额度按药轮转。已有剂量片段不在这一阶段重缩或重复加入。

`select_materials(required_only=True)` 只用于内部必需视图，沿用原事实优先规则，不引入新事实分类或新增报告门禁。其他非按药运行保持原流程。

公平额度按药、再按剂量/儿童小节分配，不按 fragment 数量平均切碎一个药的小节。过长片段只在句界软截断并带现有通知；英文句号支持句末空白，十进制小数点不当作句界。公平额度是调度偏好：首次完整句子超出该药份额时，先让其他药的主要材料尝试，再利用剩余额度尝试该完整句子，不能仅因超过公平份额把整药依据清零。

没有安全句界且整个片段也放不进既有总容量时，仅该小节保留预算缺口，不导致整份报告失败。不在缺掉/截断某个剂量前缀后继续拼入该小节后面的片段，避免缺少前文限定却给出后文剂量。`section_complete` 仍按真正交付的片段和截断状态计算。

### 重复片段与元数据

按 `(source_ref, doc_id, section_name, content)` 去重。同一 chunk 内不同小节不按 source_ref 单独合并，否则会丢掉合法内容；不同医嘱分组不因药名相似就跨途径合并。

s4 26 个片段的同键重复数为 0，分别是用法用量 16、儿童用药 2、禁忌 2、相互作用 6，来源是多个真实 canonical 单元，并非一小节整体重复 26 遍。没有新增“每药最多若干片段”的限制。

异剂型提示在读取结果生成时附于片段，实际发送包按 doc_id 集中为 `payload.label_applicability` 一份；片段仍带 `formulation_mismatch`。原因是 s5 一份小节有 48 个短片段，逐片重复同一提醒会挤占原文预算。只去重复提醒，不去原文定位、doc_id、page_no、section_name 或 source_ref。

### 剂型回退

保持原 `select_documents` 的剂型/途径首选。首选集合实际不能提供用法用量或儿童用药时，才从已经通过 `same_drug` 核心药名/别名匹配的其他文档中补缺失的主要小节。

- 首选已经提供的剂量小节保留；首选只缺儿童用药时，回退只补儿童用药，不带入其他剂型禁忌、相互作用。
- 首选 assemble 失败或无小节时，可回退提供剂量/儿童节的其他剂型文档。
- 回退片段明确标注说明书剂型与医嘱剂型/途径差异或无法确认一致，并说明按 mg/kg 儿童剂量可参考，但须核对适应证、年龄及单位、在理由中说明适用性；剂型相关内容不适用。
- 保留首选失败原因及尝试文档 ID；没有将一次失败伪装成同剂型成功。无法获得关键节时继续既有语义检索回退，没有新增真实模型调用。

### UCB assemble：定位后保留拒绝

只读检查 `kb_chunks` 的源单元、投影顺序与 char_start/char_end，未输出或导出正文：

- doc_id：`b3cad7ed-4724-4306-9033-bc4a66d0a211`。
- 517 chunks、516 source units；仅 1 次相邻窗口来自同一 source_unit。
- 这一处 source_unit_id 为 `dsu_2de3b8e1ab7fce1796f353ba0a35c622`：chunk_order 455 的窗口 `[0,1780)`；chunk_order 456 为 `[1781,1953)`，缺 `[1780,1781)` 的 1 字符。
- 因而不是跨单元的合法不连续：`assemble` 本来就对跨 source_unit 的序列加换行，并未要求它们字符连续。失败发生在同一单元的正缺口。
- `document_retrieval_projection_service._trimmed_span/_sentence_char_spans/source_unit_token_windows` 确实可能裁掉句间空白，这是已查到的可能原因。仅有位置、长度不能证明这个特定字符为空白；按本次“只看位置与计数”的范围，没有读取缺口正文来下结论。

**决定：不修改 assemble 判定，不用“1 字符以内一律放过”猜原文。** 保持 `label_order_unreliable`，通过已授权的同药其他剂型回退补剂量依据。后续若要修复此文档，应验证原 source unit 的缺口为空白，或由 canonical owner 提供已验证的空白间隔信息；不需要本轮增加全文协议或重新解析服务。位置证据：`.codex-out/ucb-window-counts.json`。

## 真实数据只读验证

读取用户指定目录中的六个 run_id。真实库连接明确使用 `REPEATABLE READ READ ONLY`，并设置 `default_transaction_read_only=on`；查询后 rollback。没有创建 QA/run/returned-source DB 记录；病历与说明书内容只留内存，不写任何正文快照到仓库或临时目录。

按固定 generation 加载真实药品服务投影；既有 replay adapter 的病历读取/回执记账替换为内存行为，再调用实际 `prepare_materials`、`LabelReader` 和本次预算 owner。LabelReader 仍使用真实 actor/run scope 与 gateway，回执 registry 是本地内存对象。`.env` 加载通过 `YXDP2_TEST_MODE=1` 关闭，不读取密钥；不启动模型、embedding 或 rerank 请求。

预算包括本包提示、宿主报告提示、控制指令与真实报告 JSON schema 形状；只重放 canonical 说明书，未调用或伪造语义 fallback 检索、provider transport、模型回答。故这是**当前代码的选择与预计交付验证**，不是历史请求完整逐字节重放，也不是实际模型已阅读。旧算法在这个简化重放里 s1 可交付 15 段，而原持久化 trace 为 0；差异来自未重放历史完整提示/其他检索包等开销，不能把简化结果冒充旧真实运行。历史 trace 的 `returned=88, delivered=0, input_budget` 已独立核对。

同一样本两次 run 的固定材料选择结果一致：

| 样本 | 本次准备阶段药品分组数 | 有说明书的分组索引（从 0 开始） | 实际选用文档 ID | 选中/预计交付的小节与数量 | 输入 token 估算（含 schema） |
| --- | ---: | --- | --- | --- | ---: |
| s1 r1/r2 | 18 | 3 | `e2ae073a-4a4a-4661-8927-8d97c5e015e0` | 候选四类共 88 段；先交付用法用量 32、儿童用药 8，共 40 段 | 47,478 |
| s4 r1/r2 | 6 | 1 | `c2ea8223-65e0-441e-8a64-9e748d6d1c80` | 用法用量 16、儿童用药 2、禁忌 2、药物相互作用 6，共 26 段 | 34,670 |
| s5 r1/r2 | 12 | 0、9 | 回退 `66d20800-cc80-492a-ba72-ffedecf1076a`；首选拒绝 `b3cad7ed-4724-4306-9033-bc4a66d0a211` | 每组用法用量 48 段；全部回退片段带剂型差异标志，包内每文档一份提醒 | 47,472 |

本次各组交付的小节均 `section_complete=true`，无正文截断；source_ref 数与片段数分别为 40/26/48，片段无重复。s1 可选禁忌/相互作用本轮未发送，不影响主要剂量节。

s5 的回退文档没有被 splitter 识别出独立【儿童用药】主节，保留 `label_pediatric_missing`。用法用量包含儿童剂量资料是用户提供的输入事实；本报告不输出该资料原文，也不把它改名成一个不存在的儿童节，更不宣称模型已据此完成剂量判断。

每组无说明书结果也明确保留：s1 索引 0–2、4–17；s4 0、2–5；s5 1–8、10–11。这些组预计说明书交付为 0、匹配文档为空，后续依旧走原搜索能力，不能因为本轮没有执行语义检索而宣称没有其他依据。准备阶段按宿主药名/途径/剂型分组；历史 trace 已经过旧模型字段投影，分组数不必完全相同，不据此声称减少了临床药品条目。全部药品条目仍由 `select_materials` 保留。

六个 run 对应关系：

| 样本 | run_id |
| --- | --- |
| s1-r1 | `30b3b0ad-79bc-4c7f-ad36-7dc5f0cc6cd8` |
| s1-r2 | `7c77ad03-86a6-4020-bbf4-8f3849c6e937` |
| s4-r1 | `88fdea65-6803-4967-8af7-75d31cd0cfde` |
| s4-r2 | `344dcf30-33fc-48b0-8594-37cf33c233dc` |
| s5-r1 | `d308b602-6697-4693-96f7-75c5fa39287b` |
| s5-r2 | `67054685-17cf-4c08-9494-05d110e3ad2f` |

计数结果：`.codex-out/replay-labels.json`；重放脚本：`.codex-out/replay_labels.py`。仅含程序和脱离正文的 ID/计数/小节/原因码；没有患者内容、药名、病历事实值或说明书正文。

## 规则必要性复核

| 新增或保留的规则 | 防止的实际风险/例子 | 更简单已有手段能否覆盖 | 违反时处理 |
| --- | --- | --- | --- |
| 实际剂量依据与必需事实先于可选材料 | s1 已切到 88 段却实际 0 交付，不能核对剂量 | 旧 fit 只处理剩余额度，无法驱逐先占位的扩展；复用 select_materials 做实际联合预算 | 超总容量只记对应未交付/截断缺口，不新增整稿门禁 |
| 药间公平、句界软截断、首句二次尝试 | 一个药多片段挤掉另一个药；公平份额小于完整句子时药被错误清零 | 沿用 RunBudget、轮转与现有截断通知；公平份额只用于顺序，不作为硬拒绝界限 | 有安全句界就截断标记；全句也放不进既有总容量才省略，其他药/维度继续 |
| 缺口之后不送同节后文 | 缺掉分龄或每日最大量前文，后续数值被当作完整剂量规则 | 已有 section_complete 只能提示不完整，无法恢复遗漏限定；最小处理是保留连续前缀 | 停在该节前缀、公开未完整；不拒绝其他节或整稿 |
| 片段精确去重、提示按文档去重 | 同一小节被重复计入预算；48 个短片段重复提醒挤掉原文 | 既有真实 source_ref + 小节名/原文；只凭 source_ref 会误删同 chunk 的不同小节 | 去重复，不删独立证据或合法不同小节 |
| 首选失败后同核心药名异剂型回退 | s5 可用同药中文剂量未入选；直接拿注射配制方法判口服又可能误判 | 复用 same_drug/select_documents；仅补缺失的主要节并带明确适用性提示 | 异剂型提示/药师复核；其他药不匹配，不能拿来替代，不整稿作废 |
| canonical 同单元原文连续性 | UCB 窗口实有 1 字符缺口，位置不足以排除遗漏限定 | gateway 提供顺序，但仅顺序不能证明缺口为空白；跨单元本已允许断开 | 单文档拒绝 assemble，回退其他文档；不新增字符容差或任意补原文 |
| 固定 run scope、ACL、typed identity | 读到非授权说明书或错误解析版 | 直接复用 resolve_retrieval_scope/gateway，不另造绑定或权限逻辑 | 权限/身份拒绝仍真实报错，不伪装成普通资料缺失 |
| 真实回执、字面片段、实际模型交付 | 预算丢掉或编造的依据仍被称为“已核对” | 复用 HostReceiptRegistry/DeliverySet/报告 gate，完全保留 | 拒绝无效引用；L7 既有未核实提示/局部未完成语义不改 |
| 既有输入容量和 package checksum/hash | 请求超过模型上下文；版本与实际提示不一致不可复现 | RunBudget 和 portable_method_package_contract 已覆盖，无新额度/服务 | 容量按现有语义处理；包一致性构建失败不能交付 READY |

删减：SKILL/输出合同中的“每药最多交两段”旧说明不再适用于小节片段，已替换为公平小节交付与软截断。没有新增小节数、字数、秒数、轮次硬限制，也没有新增“缺儿童说明书就不能报告”的规则。

## 包版本与验证

因 SKILL.md/合同变更，包升为 0.3.10；schema 标题与两个既有版本断言同步。使用 `portable_method_package_contract.build_checksums_manifest → compute_package_hash → validate_checksums_manifest` 重算并核验全部 7 个包文件，manifest 的 package_hash 字段沿原 owner 规范排除自身。

package_hash：`sha256:a9f0e4223b1fe9bbd8df14ba151b8a8387514f859fa0d00890801177334369a1`。

所有测试均在本 worktree 的 `backend/` 下使用用户指定解释器和专用库 `yxdp2_l7prio_20261005_test`。借用主目录 venv 依赖，不从主目录导入 app，不导出 main 对比，不安装依赖。没有前端改动，tsc：N/A。

- 早期聚焦 40 tests：0 failures/0 errors，1 可选冻结快照 skip。
- 新增 `test_l7_label_priority.py`：11 个合成回归，覆盖失败/成功/缺单节的剂型回退、跨药误匹配排除、同 chunk 不同节保留、重复片段、英文小数与句末、必需基础事实、可选扩展退出、冻结主要节、提醒去重、连续前缀与超公平份额首句重试。
- 聚焦 143 tests：0 failures/0 errors，1 skip（未指定 `L7_MEDICATION_SNAPSHOT`）；`.codex-out/focused-final.log`。
- 首轮全量 12,295 tests / 387.817s：0 failures/0 errors、114 skips，`.codex-out/full-tests.log`。随后改了局部预算边界并追加测试，因此另跑最终全量，不用首轮结果代替最终代码结果。
- 最终全量 **12,298 tests / 379.377s，0 failures / 0 errors，114 skips**；日志 `.codex-out/full-tests-final.log`。此轮在最终生产代码与包 hash 冻结后启动，未在测试期间修改生产代码。
- 六个真实 run 只读选择/分配重放完成；这与合成测试、真实模型运行是三种不同证据。
- `git diff --check` 通过；index 未暂存；没有改动无关 tracked 文件。

skip 不作为真实模型/外部环境通过证据。静态 skip/SkipTest 来源与理由索引保存于 `.codex-out/skip-sources.json`；这是代码位置索引，不冒充 114 个实际跳过用例的逐例运行清单。既有跳过涉及未启用的 opt-in PG/外部 sandbox 或 Node/Docker smoke、已退休 runtime、未提供的私有历史/真实模型录制、可选冻结患者快照等；没有增加 skip 或改 skip 条件来获得通过。本任务 11 个新增回归没有 skip。

## 风险与 Now / Later / Not needed

**Now**：本任务的两处输入优先级修复、小节去重、原容量内公平软截断、异剂型提示、UCB 位置诊断、0.3.10 包及只读真实材料重放已完成。最终全量已通过；已执行 `DROP DATABASE yxdp2_l7prio_20261005_test`，删除仅本任务创建的 `.codex-out/pycache`，保留小型验证日志与任务开始时的既有文件。

**Later**：Claude 使用本版本做真实模型运行，核对 actual delivered、剂量维度检查比例与问题临床正确性，并确认模型在理由中说明异剂型适用性。s5 独立儿童节缺失仍公开；不要将用法用量中存在儿童资料或材料匹配成功当成模型已完成检查。UCB 如需恢复，先在授权范围核实缺口内容或取得 canonical owner 的验证信息，再决定最小修正。剂量/儿童材料本身过大仍可能只能交付前缀，必须看 section_complete 和未交付清单。

**Not needed**：新增模型调用/benchmark、检索算法或证据规则放宽、模型/供应商政策修改、新服务、前端、发布/导入/部署、main 仓库副本、提交/推送/合并。不修改任何 MiniMax 配置。

真实患者内容没有写进报告或仓库；没有读取 `.env` 或密钥、修改主目录、启动/停止真实运行服务或写真实数据库。仅本 worktree 的生产文件/测试/包/报告，以及本任务专用测试库和本 worktree `.codex-out/` 验证日志发生写入；保留任务开始时已有 `.codex-out/prompt.md` 与 `.codex-out/codex.log`。

本轮已完成授权范围内实现、包核验、真实数据只读重放、最终全量与资源清理；真实模型验收由 Claude 后续执行。

READY
