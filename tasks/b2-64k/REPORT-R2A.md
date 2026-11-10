# R2A：背景按作者要求挑相关记录——复用核实与合同草案

**结论：可以进入 Claude 方案审查。推荐把背景选择接成现有病程准备执行器的第二种用途，新增选择合同与纯校验逻辑，复用其运输、授权、预算、锁、缓存和持久恢复；不复制执行引擎。** 新版本显式确认“按作者要求挑相关记录 / 全部都看”，历史版本缺字段继续全读。本稿是实现前方案，未实现、未试跑模型，不是 R2 或医院 64K 验收通过。

R2 的独立容量目标是：MC00761 保持现有资料 **21,423 token**，全部原 5 页按最终消息计数均满足 **U≤47,616**。R0 名称粗估给出的最坏页 U 为 **44,099–45,944**，说明值得做，不证明人工保留集合或真实选择也能通过。其余 8 单元如实报告，尤其治疗 MC00761 的主要瓶颈是病程，本阶段不承诺解决。

## 0. 范围、证据与停止条件

- 日期：2026-11-10。工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-64k`；分支 `feat/b2-64k-r2`；HEAD `35af62fc1065cee51002074e66a0d8a51d438e02`。开始时只有既存未跟踪的 `tasks/b2-64k/`，不处理其原有文件。
- 唯一新增文件为本报告；不改生产代码、配置、计划原件、运行状态或分支，不暂存、commit、写业务库、启动测试库或调用模型。
- 已读 `00_READ_FIRST_FOR_CODER_CLAUDE.md`、用户给定 astra 设计的第二节、3.2、第五/六节、`REPORT-R0R1.md` 的 R0 续，以及创建协议和能力索引。优先文档引用的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在本 checkout 缺失，记 `stale_documentation`；用户本轮明确目标与当前开发指南足以约束本稿，不据缺失文档扩展任务。
- 因果链：完整背景类别目前全量成为必需集合 → 原文在对象页反复交付 → MC00761/MC03844 背景达到 44,159/47,035 token → 单削参考资料也无法解决 → 在读取判断材料前，按已确认的新语义选择较小集合。
- **Now：**复用核实、合同、界面文案、最小改动及测试/离线复测计划。**Later：**Claude 审过后另开 R2B；真实选择质量和医院参数验证。**Not needed：**R1 资料绑定、R3 方面拆页、新服务、全局缓存、通用 agent 框架、对象筛选改造、问答会话改造、全量 benchmark。
- 需求：输入为冻结 C4 原话、现有方面规则、全体对象身份/时间和完整背景候选；输出为可审计的背景保留集合，随后由原 reader 读取原文。硬判仍属于现有判断页；选择只判断材料是否保留，不产生专业结论。证据仍只认本判断页实送原文。创建新业务 skill/package/template：**N/A，本阶段不创建或迁移资产**。

**六问检查：**

| 问题 | 本轮结论与守门条件 |
| --- | --- |
| 方向 | 成立。R0 已给出背景主因和 R2 必要性；本轮不混入 R1/R3。 |
| 合理正确 | 草案按完整目录覆盖、未知复核/保留、硬依赖保护、同快照与实送证据定义；这些是 R2B 待实现验收项，不能声称现有代码已有选择。C4 全读范围的语义识别不能由纯宿主证明，见 2.4 的保守规则与风险。 |
| 易用 | 成立。复用 C4 的 facts/limit 原话及 overview 状态；作者确认模式，不填关键词、药名表、数字或技术预算。 |
| 更快 | 只覆盖验证集已有来源；一次共享扫描，不每对象重复扫描；是否更快须报新增准备成本，当前未测真实延迟。 |
| 顺序 | 成立。本阶段只交报告，停下等 Claude，不提前实现、试跑或改生产数据。 |
| 已有能力 | 已逐组查 owner/调用点；主体可复用，选择语义、累计阶段上限和类型区分需小扩展。不能把现有摘录校验冒充选择校验。 |

### 实时能力与库存核实

业务连接全部使用现有 `tasks/b2-64k/readonly.py:15` 的 `database()`，连接参数包含 `default_transaction_read_only=on` 和 30 秒语句上限，并在连接内 `SHOW` 确认 `on`。只执行 SELECT/SHOW 和不写库的描述器/目录 owner；未调用生产准备器、运行创建或读取回执签发入口。输出仅库存计数、技术身份、能力状态和来源类别，没有患者正文、姓名或密钥。

当前库计数：skills 69、skill_versions 174、skill_packages 141、kb_documents 73、rule_collections 7、rule_assets 102。这些只是库存存在性，不证明发布、权限或可复用业务规则。本轮复用验证集已锁版本：`91687798-9377-4027-954e-b81b14378ff0`、`b7cec65b-8186-4239-81e6-78a514c8af45`；均为 `per_check_packet/v2`，均无拟议 `background_selection` 字段。不新建资产，参考资料保持原绑定；未据库存总数声称规则已发布。

现场调用 `patient_record_snapshots.authoring_bridge_sources()`：已有 `drug_name`、`item_name`、`treatment_name` 来源组，以及不能作结构化目标的 `CASE_INFO`。诊断文字属于已核 free_text 范围，**没有独立结构化诊断来源组**（`patient_record_snapshots.py:282–311`；`backend/app/assets/record_source_description.json:10`）。本轮治疗对象继续沿 R0 fixture，只改其现有背景；不新增治疗/护理等选材适配。

现场以 `role=dev, include_resources=False` 读取 `build_runtime_capability_catalog()`：`input.record_source_rows`、`guarantee.per_check_packet`、`material.record.fact_preparation`、`material.record.background_source_rows`、`material.record.original_pages` 均为 **trial**，availability reasons 为空。这不是普通药师已获正式开放，也不是 R2 已登记/已验收。目录声明 owner 为 `runtime_capability_catalog_service.py:160,195–205,275–285`；R2B 若改依赖需按现门禁刷新能力证据，不继承旧审批。

## 1. 六组复用核实表

以下均为本 checkout 现场行号；服务文件简称位于 `backend/app/services/`，`schemas/`、`core/` 简称相对 `backend/app/`。**直接复用**表示保留 owner 与语义；**小扩展**表示新增当前缺失的选择用途；**不能直接用**不等于另造执行器。

| 组/能力 | 文件:行证据 | 结论 | 理由、最小接法与限制 |
| --- | --- | --- | --- |
| 1a 病程 plan | `packet_narrative_preparation.py:139–209` | 小扩展 | 已按最终请求 token 和材料字符限制分段，证明已取区间=已计划+阻断。选择目录按行分页、需证明候选覆盖，不能把目录拼成病程后再按句子切。复用 count_request 与分段准入方式，选择纯逻辑另写 plan。 |
| 1b process | `packet_narrative_preparation.py:232–343` | 不能直接用 | 校验 narrative-facts、摘录、栏目、原句区间；选择需要逐候选三态、全覆盖及排除理由。摘录允许丢无效 proposal 后 warning，这个语义也不能照搬为静默排除。保留旧函数，新增选择 process。 |
| 1c finalize/inject | `packet_narrative_preparation.py:388–478` | 小扩展 | 可沿用“按依赖归属缺口、当前运行重绑”的结构；但选择结果不是摘录，不进入 facts 或引用材料。新增选择归并/投影，写入 required_sources 与 pair_input_gaps。 |
| 1d runtime.prepare | `packet_narrative_runtime.py:108–161,163–233,258–287` | 小扩展，优先复用 | 现 owner 已做锁、不可变计划、逐段账本、缓存命中、当前源重绑、父预算、原始响应持久化、部分结果。只把语义相关调用分到两种明确用途；共同逐段控制流仍留本文件，不复制整份 runtime。 |
| 1e 恢复/并发 | `packet_narrative_runtime.py:22–53,169–193,234–272` | 直接复用控制机制 | 签名 checkpoint、相同 request 验证、结果未知不重发、已知未发送才 reclaim；不新增 lease/后台队列。选择种类必须进入签名与键，防止当作病程缓存。 |
| 2a 运输 | `packet_v2_transport.py:12–56`；`general_task_service.py:7224–7369` | 直接复用 | 现运输是 `_call_llm_with_tools` 内的 JSON 分支，统一路由、槽位、取消、每 HTTP attempt 预留和审计；已发超时/5xx 不重放，普通 429 有限重试。packet_v2_transport 本身不是 JSON 调用器。 |
| 2b RoutePolicy | `packet_v2_capacity.py:17–64,67–141` | 直接复用 | 总窗口/输出语义/思考下发/tokenizer 皆须路由核准；最终 U 准入已有。不得由模型名猜容量，不改全局默认。 |
| 2c 独立阶段参数 | `packet_v2_contract.py:40–80,103–110,274–297` | 小扩展 | extract_profile/extraction_snapshot 已是独立参数快照范例。选择新增可选 profile，仅新模式要求；旧批准默认值必须仍可解析并保持 hash。不能直接改 narrative 配置来连带改变病程/判断参数。 |
| 3a 完整候选枚举 | `patient_record_snapshots.py:801–868,871–884` | 直接复用枚举，小扩展目录投影 | all_rows 带稳定 rs_ 行号、detail_id、原字段、source_order、定位及 verified；同名记录不合并。bound 入口核快照/manifest。现 target 名称筛选 decisions 不是背景相关性结果；候选必须取背景声明成员，不能只取 target objects。 |
| 3b bound 读取会话 | `patient_record_bound_snapshot.py:28–64,103–155`；`deep_agent_tool_runtime_service.py:4123` | 直接复用 | 单执行共享校验，unit revision、文件和运行绑定校验继续保留；每次读/发送/采用仍调原授权。只用已有 bound 入口，不修改 `patient_record_runtime_source.py` 的问答会话。 |
| 3c prepare_sets | `packet_fact_preparation.py:294–336,339–384`；`packet_v2_input.py:71–96` | 直接复用，不能在此删背景 | 集合成员还承担计算、关联及事件形状证明。先保留全集，另做送达投影，计算绝不基于筛选后集合重算。 |
| 3d required_sources | `packet_v2_required_sources.py:9–29,32–71` | 小扩展 | 现 union 将所有 source-set 成员加入每个对象。新增显式选择参数，只缩新模式候选；目标、计算及关联依赖另加硬保留。page_scope、validate_delivery 的完整区间证明继续沿用。 |
| 3e 原文获取 | `packet_v2_input.py:12–68,168–205` | 直接复用读取，小扩展缺口绑定 | 全续读、共享 unit 缓存、缺口归属已具备。先选再读最终必需背景；复核取回的原文也只能通过此 owner，不能直接发 raw_fields 作为证据。 |
| 4a B6b | `packet_v2_background.py:11–14,33–88,91–128` | 判断原文直接复用；目录不能冒用 | B6b 能还原原文字节并证明 E 号和多个共享片段；仅用于判断背景。目录另用紧凑 JSON 逐行 dict，编号是导航号，不是 E 证据号。无需新建第二套 codec。 |
| 4b plain_fits | `packet_v2_input.py:285,397–451` | 直接复用 | 先原文请求，装不下才比较 B6b 表示，按最终消息计数。选择目录不先发所有正文；原文复核也先用普通原文，不能把有损摘要当目录或已送原文。 |
| 5a 阶段账本 | `workflow_v2_iteration_store.py:104–166,314–460` | 小扩展 | 现 narrative profile、transport、response 槽位硬编码用途；在现 JSON 增 preparation_kind 及任务身份，复用同表/同锁/CAS，不另造表。具体物理存储选择见 2.7。 |
| 5b 缺口报告 | `packet_layered_evidence.py:162–188,344–406,410–449` | 小扩展 | 已按对象×方面保持分母、missing_item、partial 与读回重建。新增选择缺口原因与摘要，并纳入重建校验；选择 exclude 不能记为未完成，未审也不能记为 exclude。 |
| 5c 进度 | `packet_v2_progress.py:4–14,17–112,115–134` | 小扩展 | 目前只有读源/病程/判断/补问/汇总；按持久 kind 区分选择和病程，显示“挑选参考记录”，不按时间造百分比。现 profile 不能原样计成病程进度。 |
| 6a C4 提案 | `authoring_runtime_bridge.py:72–105` | 小扩展 | 已取 `a['C4']['facts']`、`limit`，返回完整 records_requirement；当前只展示原话，不解释类别。新增模式建议，不加入业务词表。 |
| 6b 编译/验证 | `authoring_runtime_bridge.py:108–141,197–220,266–285` | 小扩展 | 现编译写“全部某类记录只作背景”。新模式必须改成“候选范围+作者要求”，不能沿用旧全读文字却运行时筛选。验证来源/方面/profile/原话定位。 |
| 6c 确认与版本键 | `authoring_runtime_bridge.py:37–69,502–524,610–623`；`schemas/authoring_form.py:332–362` | 小扩展 | confirmation_hash 来自 effective_confirmation，generation_key 已含 checkpoint、确认、compiler 和能力 hash。新增字段纳入；旧 DTO 缺值不能被新推荐默认悄悄升级。 |
| 6d 前端 | `frontend/src/components/skill-studio/authoring-v3/BridgeGeneratePanel.tsx:75,89–93`；`bridge-model.ts:7–22,90–108`；`frontend/src/lib/api.ts:4008–4027` | 小扩展 | 现已展示 C4、类别选择、摘要与刷新保留；所有“全部”文案要随模式变化。保存/回读/重建确认/历史版本摘要都要传模式。预览数量尚未语义选择，不得显示“已挑选”。 |
| 6e 声明传递与重存 | `backend/app/schemas/general_authoring.py:329–365,426–464`；`per_check_packet_contract.py:16–17`；`general_authoring_service.py:807–825`；`general_authoring_session_service.py:224–227,1025–1028`；`skill_service.py:2003–2014` | 小扩展 | 新字段只加 bridge 会被 extra=forbid 拒绝，或被 CONTENT_FIELDS 投影丢掉。需补 SkillDraftSpec 字段/校验/缺值序列化、共享 CONTENT_FIELDS 和版本重存保留名单；session/service 已消费共享常量，优先不改重复 owner。 |

**存储和预算复用的边界：**`core/database_pg.py:3306–3322` 限定现 iteration profiles，但准备缓存 plan/result 为自由 JSON。选材可以作为同一准备机制的新 kind 存入既有 `narrative_prepare/v1` 物理 profile，不需要新表或放宽 DB 约束；语义身份、审计 stage 和前端计数必须明确区分。`PacketBudget` 会复制局部计数（`packet_capacity.py:43–85`），不能声称它已经实现“整次选择最多 N 次”。父运行累计 token 已由 `runtime_limits.py:609–696` 的 PG 原子预留覆盖，阶段累计发送次数/token 需在同一预留事务中小扩展，见 2.8。

## 2. 合同草案

### 2.1 版本字段、C4 与兼容

拟在版本 `skill_config` 增可选 `background_selection`；两种 mode 仅 `all` / `author_relevant`。新编译版本明确写入，旧版本完全缺字段时只走当前全读路径，不补入 frozen/hash，也不调用选择阶段。

```json
{
  "background_selection": {
    "schema_version": "background-selection/v1",
    "mode": "author_relevant",
    "candidate_source_set_refs": ["background_01"],
    "check_ids": ["check_01", "check_02"],
    "author_requirement": {
      "facts": "冻结的 C4.facts 原话",
      "limit": "冻结的 C4.limit 原话",
      "overview": "limited",
      "source_locator": {
        "path": "references/authoring-rules.md",
        "start": 0, "end": 1, "text_hash": "示意：实际为对应原文 sha256"
      }
    }
  }
}
```

示意定位在实现时必须换成真实范围/hash，不是可运行 fixture。facts 和 limit 保留两段，不能只取 facts 后丢限制；overview 只保留原枚举，不推导“可删除哪些背景”。补充输入为冻结 C1 方面、C3 判断用途、现有已确认栏目目的和明确作用于这些方面的规则原话；不改写 C4，也不从业务词触发宿主分支。

- `BridgeConfirmation` 新增可选 `background_mode`。**缺值兼容 all**；GET 给新确认的 suggestions 推荐 author_relevant，保存确认后才生效；读取旧确认/旧版或重开旧草稿不自动改模式。选择“本版按要求挑相关记录”需明确保存并生成新版本。
- 原话来自服务端 checkpoint，不让 DTO 自带另一份“作者原话”。compile 把 C4 原话写入现 RULES_PATH，绑定 source_locator；原话/来源类别/方面/模式/profile 都进入版本内容身份。
- `confirmation_hash=digest(effective_confirmation(c))`；显式模式必须参与。generation_key 保持现公式，包含有效 checkpoint hash、有效确认、compiler/选择合同版本和能力 hash（`authoring_runtime_bridge.py:266–267,522–523`）。C4/C1/C3、类别、模式、参数任一变化均要新确认/新生成键。
- 旧确认缺字段的规范化与比较须保留历史形状；新 all 可显式写入，不要求与旧版生成键相同。已存在运行/旧 manifest 不重算、不重分页。
- `BOUND_FIELDS`/freeze 增字段时采用“存在才投影”，同 `background_encoding` 的兼容方式；缺字段不能 KeyError，也不能从今天的默认 profile 回填到旧运行。
- 新字段链路必须贯通 `compile_bridge.skill_spec → SkillDraftSpec → CONTENT_FIELDS → _draft_skill_config → skill_config → freeze → bound_content → saved coverage`；版本编辑未携带 skill_config 时保留旧模式，显式移除 packet 合同时清除不再适用的选择声明。只新增桥接 DTO 不足以保证版本生效。
- `all` 的 source_sets 仍是已确认的全部必需记录；`author_relevant` 所列 set 变为候选范围。计算和 scope proof 使用的全集及其定位不变，**只改变背景送达投影**。无背景类别时不调用选择，文案“不额外参考其他记录”。

### 2.2 请求和回复

编号以完整快照的稳定 row_id 映射得到；一次计划内固定 `B000001`…，分页不重新编号。同名/同时间仍按原始 detail 独立编号；正文跨多个 unit 的同一原行仍是一个选择单位。编号/原行映射与区间只存宿主，用户不填编号，模型不能自建候选。

```json
{
  "schema_version": "background-select-request/v1",
  "selection_id": "immutable-key",
  "page_id": "directory-0001",
  "phase": "directory",
  "candidate_manifest_hash": "sha256",
  "candidate_scopes": [{"source_set_ref": "background_01", "source_category": "来源类别原值"}],
  "author_requirement": {"facts": "原话", "limit": "原话", "overview": "limited"},
  "checks": [{"id": "check_01", "purpose": "已确认用途", "rules": ["已确认原话"]}],
  "objects": [{"id": "object_01", "source_row_ids": ["rs_01"],
    "original_name": "合成记录甲", "times": [{"field": "原始字段名", "value": "原始值"}],
    "identity_fields": {"原始身份字段": "原始值"}}],
  "candidate_count": 390,
  "page_candidate_ids": ["B000001", "B000002"],
  "candidates": [
    {"id": "B000001", "source_set_refs": ["background_01"],
      "source_category": "来源类别原值", "original_name": "合成记录甲",
      "times": [{"field": "原始时间字段", "value": "原始值"}],
      "states": [{"field": "原始状态字段", "value": "原始值"}],
      "attributes": {"其余原始字段名": "原始值"},
      "source_order": 1, "verified": true,
      "metadata_complete": true, "protected_reasons": []},
    {"id": "B000002", "source_set_refs": ["background_01"],
      "source_category": "来源类别原值", "original_name": null,
      "times": [], "states": [], "attributes": {},
      "source_order": 2, "verified": false,
      "metadata_complete": false, "protected_reasons": []}
  ]
}
```

平台只搬运原始字段及已有来源描述中的角色，不解释药物类别、数值/参考范围、状态的业务含义。已有描述器主要提供 name_field，**未核实其有完备时间/状态映射**：缺角色映射时原字段放 attributes，缺值为 null/空并明示 unknown；不按字段猜“已执行”或“已停用”。结构化原行的剩余原始标量/嵌套属性不凭业务判断删字段；自由长文本另走原文复核，不以目录截断取得exclude权限。检验嵌套结果原样保留为嵌套属性或进入原文复核，不拆成新目标。自由文本、名称缺失、未解码、元数据不足，宿主强制 need_original，模型的 exclude 不能覆盖该状态。目录足够与否仍存在模型语义判断部分；同名条件不同等反例要做金标准验收。

回复只允许完整 JSON，无工具调用，finish_reason=stop：

```json
{
  "schema_version": "background-select-response/v1",
  "selection_id": "immutable-key",
  "page_id": "directory-0001",
  "candidate_manifest_hash": "sha256",
  "decisions": [
    {"id": "B000001", "decision": "exclude", "reason": "按作者所述用途，此条不涉及本组任何对象"},
    {"id": "B000002", "decision": "need_original", "reason": "名称及状态无法确认"}
  ],
  "full_read_scopes": [],
  "unresolved_author_scope": false
}
```

每候选恰好一个 `keep / exclude / need_original`；reason 为简短中文（建议最多 40 字），exclude 必填，理由不作为事实或引用。full_read_scopes 元素形状为 `{kind:"source_set"|"candidate_ids", source_set_ref:字符串或null, candidate_ids:编号列表, requirement_locator:原话定位}`，两种定位互斥，仅可指向**完整候选清单中的来源 set 或明确编号集合**，原话定位须能回到冻结 C4/规则；它只能扩大保护集合，不能缩小候选。未定义或非法全读范围不按空范围处理，转 unresolved_author_scope。unresolved_author_scope=true 表示作者全读要求无法定位，宿主保守保护本组完整候选。回复字段及长度上限用严格 schema 校验，不接受 confidence 阈值。

复核 phase=`original_review`，带需要复核的同一编号、**完整原行原文及完整性回执**、相同作者/全体对象/方面上下文，延续相同 selection_id 和候选清单 hash。回复仍用同样三态，不允许创建新行或仅依据半段正文 exclude；原文回执在选择阶段不是判断页的送达证明。

### 2.3 分页与覆盖

1. 用完整背景声明范围和已验证快照建立清单；不按名称 top-k、日期近邻、前 N 条或已有 target 筛掉候选。重复来源 set 引用同一物理原行时只分配一个候选号，保留所有绑定；身份冲突不合并为“无关”。
2. 确定全体对象投影、C4/方面用途、系统约束后，按最终两条 messages 的 count_request/count receipt 贪心分页；每页同时满足冻结阶段的 U 上限、候选行上限和输出容量规划。**不能用字符数代替 token 准入**。页数是停止上限，不是截断枚举上限。
3. 正常页最多 48 行；相同编号仅在原文复核页再次出现。页清单和覆盖固定并 hash；计划必须证明候选并集=目录各页编号并集，无丢失/重复；硬保留行也列入目录/覆盖记录。
4. 原始名称/字段值不截前 N 字来获得 exclude 权限。单行目录超阶段容量时仅标“需原文”，不发送残缺目录后视为已审。全体对象投影+固定规则自身超限时，本组选择阻断，不偷偷拆对象或方面、不遗漏任何对象；在本阶段按未完成处理。
5. 达到目录页上限时仍持久化全部候选身份和未审编号区间；未发目录页标 not_started，不伪造回复。目录含恶意指令当数据，不能修改作者要求或候选全集。
6. 普通 dict 列表配紧凑 JSON 足够；R2A 不发明 columns+rows 编码。最终入选原文保留现 plain_fits/B6b 策略。二者的覆盖与引用合同分开。

### 2.4 回复校验、未知与硬保留

- JSON 重复键、非有限值、顶层形状/selection_id/page_id/hash 不符、截断或非 stop、意外工具：整页不接受 exclude；全部页成员进入需复核。无法可信归属的非法编号也使本页全部排除提议失效；其他页已验证的结果不被抹除。
- 可归属的漏答、非法状态/字段、重复编号（包括相同决策重复，冲突尤其如此）、缺排除理由：对应成员进入需复核；不能以“最后一条为准”裁决。重复的有效 keep 可作为保守保护信号，但不算成功审完。
- 目录元数据不足，无论模型回复什么都转需复核。宿主沿原 reader 取全原行，再用同一执行器进行**至多一轮原文复核**。第二轮仍 need_original/漏答/冲突/截断，**保留完整原行**，不无限重问。
- 无法再调用复核模型，但原文已完整取回且父运行允许继续：保守保留，并记 `kept_unresolved`。若读取/送达也未完成，则只把依赖该范围的项标未完成。未审原文全部保留且已送齐时，可以保证输入完整，但只能显示“保守保留”，不能宣称“选择已完成”。
- 硬保留集合：本对象原行；作者明确全读范围；计算操作数的完整 source-set 依赖（含不能唯一证明时的潜在成员）；现有 related_members/形状证明的已知及不确定关联闭包。宿主优先级高于 exclude；来源定位/依赖无法确定时取保守超集，不能仅保留模型给出的几个编号。
- **作者全读的能力边界：**当前 C4 只有自然语言，编译器没有可直接复用的完整“全读范围解析器”（`schemas/authoring_light.py:52–56`，`authoring_runtime_bridge.py:95–103`）。新选择合同要求模型按原话报告 full_read_scopes；宿主逐页取保护并集，后页发现的范围须追溯覆盖前页排除。若已有明确冻结范围，直接设保护；若范围表达不能可靠定位或任一回执报告不确定，保守全留。**平台不能证明模型绝未漏认一句全读要求**，此类漏认属于选材质量失败，必须用人工标注反例拦住；不得声称凭 schema/出处校验获得 100% 语义安全。不给作者新增结构化范围表，也不新增作者要求解析模型。
- 目标保护指“本对象被判断时其原行永远送达”，不把全体目标原行无条件复制到每一页。另一个目标 B 可以在判断 A 时不作背景，轮到判断 B 时仍必须送 B 原行；selection exclude 只影响背景用途，不能删目标、降低 expected_pairs 或改变对象适用性。

### 2.5 粒度与缓存身份

默认一次 **病历 × 技能版本 × 方面组**，所有对象共享背景并集。本轮只有现有整对象全部方面这一组，不引入方面分组/拆页合同。每个目录/复核请求都带该组**全部对象**的身份、原始名称、时间角色与关联身份；模型按“与任一对象、任一方面相关即保留”，不是逐页只看当前对象。

键至少包括：隔离域（user/tenant/organization）、record version/parse/structure/file/manifest hash、完整候选清单及字段投影 hash、技能 version/content hash、模式与 C4/用途/规则 hash、方面组 check_ids hash、**全部对象身份/时间/关联投影 hash**、硬依赖保护 hash、选择合同/prompt/result policy、精确 model route identity、参数/profile、tokenizer/chat-template/capacity 及分页计划身份。不能只用“病案号+技能 ID”，也不能缓存 source_ref/E 号/actually_sent。

共用结果 R，按对象求 `required(o)=original(o) ∪ R ∪ protected(o)`，每页沿现 page_scope 求并集。并集较大是当前选择的代价；不据此暗改按对象执行。对象列表改变、某对象时间改变、作者要求改变均换键。缓存命中仍走当前 ACL、快照校验、原文重读/当前回执绑定；若当前正文与缓存身份不符则拒绝，不套用旧排除。

不选择每对象扫描：MC00761 有 10 对象，目录扫描调用/输入可能近 10 倍；治疗压力例有 256 对象，更不适合。本阶段没有证据要求按对象重新扫描。共享并集能否取得目标收益，由 9 单元人工集合复测回答；未通过也不自动扩大为对象选择。

### 2.6 失败、局部完成和取消

| 情况 | 已完成/能继续的部分 | 受影响项与审计 |
| --- | --- | --- |
| 某页确定收到但无效 | 其他已验证页保留；本页取原文复核/保守保留 | 不填 exclude；记 invalid_reply / unresolved。 |
| 单条复核仍不确定 | 原文完整且装得下则正常判断 | kept_unresolved，不把未知记为“不相关”。 |
| 选择本阶段额度或时限用尽 | 父运行尚有预算时，独立组、无此依赖的项及已存结果照常 | 未审范围形成 selection_unreviewed；若完整保守原文未送齐，依赖该范围的全部对象×方面未完成。本轮一个共同方面组可能全组受影响，这是正确结果。 |
| 父 token/时间、用户取消、授权/路由 fatal | 保留已经落库并可验证的结果 | 停止新增发送；未开始/未完成判断项保留原分母，记真实停止原因；不能以“其余照常”为由越过父级停止。 |
| 已发超时/5xx，响应未持久 | 其他已确认页/判断结果可读 | outcome_unknown；该请求永不自动重发，费用预留保留；可走保守原文交付，做不到则未完成。 |
| 原文缺失/读取不全/原子原行过大 | 独立对象/方面照常 | selection_original_unavailable / selection_original_incomplete / packet_source_range_incomplete 等按依赖归属；不以摘要替代。 |
| 快照漂移/权限撤销 | 已有结果按现读回 ACL 规则处理 | 下一次读/发/采用先拒绝；不回退读新快照、不继续使用旧缓存。 |
| 入选必需并集仍超容量 | 能装下的独立对象页可继续 | 沿原容量 owner 标未完成，不删最贵的背景、不拆方面、不改资料。 |

报告完成程度继续以 `completion` 为准，不能把顶层 status=success 当业务全完成。选择引入的缺口进入 `pair_input_gaps`、缺失项、saved report 重建校验；不混入“摘录丢弃但可继续”的 narrative warning。现 report 对新原因需要商业文案映射，否则会把技术 reason 直接显示给药师。

### 2.7 留痕与持久恢复

拟议归并回执（示意，完整患者材料只留在现授权运行存储，本报告/离线输出不导出正文）：

```json
{
  "preparation_kind": "background_select/v1",
  "selection_key": "sha256", "plan_hash": "sha256", "result_hash": "sha256",
  "candidate_manifest_hash": "sha256", "candidate_count": 390,
  "check_ids": ["check_01", "check_02"], "objects_hash": "sha256",
  "pages": [{"page_id": "directory-0001", "phase": "directory",
    "expected_ids": ["B000001", "B000002"], "delivered_ids": ["B000001", "B000002"],
    "valid_decision_ids": ["B000001"], "status": "completed_with_unresolved",
    "request_hash": "sha256", "response_hash": "sha256", "count_receipt": {}}],
  "kept_ids": ["B000002"], "excluded": [{"id": "B000001", "reason": "简短理由"}],
  "uncertain_ids": ["B000002"], "unreviewed_ids": [],
  "protected": [], "overridden_exclusions": [],
  "model_profile": {"route_identity": {}, "generation_params": {}, "tokenizer_identity": "sha256"},
  "reads": [{"id": "B000002", "unit_id": "unit_02", "start": 0, "end": 10,
    "text_hash": "sha256", "complete": true}],
  "judgement_deliveries": [{"packet_id": "page-key", "id": "B000002",
    "unit_id": "unit_02", "start": 0, "end": 10, "manifest_hash": "sha256"}],
  "usage": {"http_attempts": 1, "known_tokens": 0, "unknown_reserved_tokens": 0},
  "selection_complete": false, "delivery_complete": true, "gaps": []
}
```

counts 按物理原行去重：终态分区 `candidates=kept+excluded+unresolved_unread+unreviewed_unread`；通过保守完整交付的未审/未知行归 kept（附 kept_unreviewed/kept_unresolved 标签）。uncertain_ids、unreviewed_ids 是可交叉的审计标签，不再加一次。被声明keep但原文未交付的行，选择回执仍记keep、交付分区记unresolved_unread，两个层次不能混加。逐页区分“目录送到”“收到回复”“有效决定”“原文读全”“判断实送”，不能合成一个 completed。判断页只放原文和简短范围说明，不塞回全目录、全部排除理由或选择推理；它们没有 E 号，也不得作为结论证据。

最小存储路径：

1. `record_narrative_preparations` 继续作准备缓存 owner（表名保留），选择 key 加用途命名空间，plan/result JSON 明写 `preparation_kind=background_select/v1`。旧 plan 缺 kind 解释为病程；保持旧键/签名/存量结果处理。
2. 继续使用 `workflow_v2_iteration_items` 的现物理 profile `narrative_prepare/v1`，每个目录/原文复核 segment 的 frozen_input_json 加 kind、phase、selection_key、依赖与请求。沿原 `prepare:<key>` 节点身份；不用新 DB profile，避免新表/迁移/第二缓存。审计 `source_context.stage` 明确为 background_select/v1，不冒充 narrative-facts。
3. 同一执行器先落目录计划；原文复核任务由已签名目录结果和授权读取回执确定后，作为确定性后续段追加，追加清单另存 hash 并原子提交。旧段身份/顺序不改，恢复核对“初始计划+已冻结复核扩展”。这一步需要小扩展，不能直接套现 narrative_items 长度相等检查。复核最多一轮，无递归动态任务或新调度器。
4. 复用 `begin_narrative_call → transport events → signed raw response → process → signed result`。先提交原始响应再解析，取消与迟到响应的 CAS 行为保留。已签名相同请求只重解析；不另发模型。
5. 恢复只 reclaim unclaimed/not_sent 且有零费用结算证明的段。已发但无持久响应、费用状态未知、遗留记录无法证明未发，一律 outcome_unknown；不释放预留、不换 request_id 规避、不自动新建一轮。复核是不同 phase 的新输入，不是重发未知请求；也要计额度并重新授权。
6. 完成缓存可共享，未完成缓存只能从逐段账本恢复；aggregate 损坏按现仅重建 incomplete 的边界处理。两种用途不得交叉反序列化；kind/profile/hash 不符硬拒绝。并发同 key 沿原 advisory lock；不新增全局病历缓存。

新kind需要的可变阶段限额也放现缓存行，不改plan_json的不可变身份：选择用途的result_json可用带kind的信封 `{stage_budget:{limits,attempts}, sealed_result:...}`，旧病程仍用原签名形状。sealed_result与budget分别验证；不能把缺失/损坏的budget当零额度已用。父池预留事务同时更新该选择行的attempt预留，结算同样按attempt_id幂等更新；这使跨父运行复用选择身份时仍能核对历史次数/token，且无需新表/字段。锁顺序固定为现父/祖先池根到叶，再选择缓存行，HTTP期间不持有行锁；原advisory preparation锁仍是同选择身份执行的唯一owner。是否采用此具体信封形状交Claude审查，不能省略持久累计保护。

### 2.8 预算与参数建议

**本稿只建议参数，不改模型注册表、医院路由或全局政策。** 同一 qwen3.6-35b-a3b 精确路由，不选其他模型；MiniMax 模型及供应商端点禁用。选择、原文复核、病程、判断、补问均计入原父运行 token 池及已有批次祖先池，不给选择免费额度。

| 拟议新模式选择 profile | 建议初值 | 根据与边界 |
| --- | ---: | --- |
| thinking | disabled | 请求仅返回编号/状态/短理由；仍需医院路由明确批准，不能声称关思考质量已验证。 |
| max_tokens / 总输出 reserve | 8,192 / 8,192 | 与判断预留 16,384 分开；48 条带短理由 JSON 留空间，仍检查截断。若路由只限 visible output，必须先证明 total bound，不能硬记 O=8192。 |
| 单次输入 U | ≤24,576 且≤冻结 RoutePolicy 输入上限 | 不吃满 64K，给目录/对象/作者原话完整交付空间。固定头超限即阻断，不删对象。24,576+8,192≤64,000。 |
| 每目录页候选行 | ≤48，同时按最终 token 分页 | 避免逐行短回复装不下；根据实际 JSON 输出可调小，不能为少页而截字段。 |
| 目录页 / 原文复核页 | ≤16 / ≤8 | 最大结构化背景样本约 390 行，正常需约 9 目录页；16 页给长字段余量。复核按原文容量再分页，超限保守保留/明示未完成。 |
| 总 HTTP 发送 | ≤24 | 两种 phase 共用；429 每次也占一次，不额外开重试额度。普通运输仍至多首发+3 次 429 重试且受此总上限。 |
| 选择累计 token | ≤196,608（含输入 U+输出预留，结算后用实际） | 初始有限上限，相当于 6 个满额阶段请求，真实短目录页结算后可多跑；并非 24 次×最大请求的保证。unknown/inflight 保留全额；耗尽如实缺口，不默许加预算。 |
| 选择时限 | ≤180 秒且≤父运行剩余 | 候选数与现有按对象扫描成本支持先设有限值；不是实测延迟承诺。排队、429 退避、读取、复核均计时。 |

依据是当前 9 单元最大候选数量、目录回复形状与安全上限；没有真实模型吞吐数据，因此这些值是**R2B 首轮可验证建议**，不能称最优。若三次调整都未改善 MC00761 目标指标，停下查目录/保护并集/固定头，而不是持续加预算。

实现时新增 profile 只在 opt-in background_selection 存在且 mode=author_relevant 时解析/冻结，按 narrative stage snapshot 做法生成独立容量、参数、请求 hash；不得扩大 GenerationDefaults 的历史必填集合导致旧审批全部失效。新选择配置缺少管理员批准时，新模式生成/运行报缺口，不借旧 narrative 配置蒙混通过；旧 all 路径不受影响。profile 变更必须进入 capability/confirmation/generation/snapshot 身份。

父累计 token 已有 PG 原子预留；新增选择阶段发送数和 token 小计应在 `runtime_limits.reserve_packet_attempt()` **同一锁事务**里按 selection_key/stage 记录并检查，不能只看本地 PacketBudget.attempts、在每段重置上限。transport 的 opened/reserved 之间崩溃要由父池/选择行原子预留确定是否占用。恢复不能重置已用次数/token，耗费未知保留；跨运行缓存复用不重新收已完成段成本，但新发送同时受本次父预算和同选择身份累计上限约束。选择180秒计入本次执行父时钟，暂停/重连不重置同父运行时限；另一次已授权运行只能续未发段，不能清零同选择身份的次数/token。选择阶段耗尽应可区分 stage cap 与 parent cap，只有后者停止父运行所有后续调用。

判断容量按本轮用户决定：W=64,000、O=16,384、U=ceil(1.02L)+2048≤47,616，对应 L≤44,674；不采用设计稿旧 40,000 cap 或 65,536 窗口。新运行仍取各路由上限的最小值，不绕过真实较小的批准值。医院未批准或网关忽略参数时须报环境/参数未通过，本阶段不修改它们。

## 3. 界面文案与状态

沿现 `bl-card / bl-choice / b2-source-quote / b2-summary / Dialog` 及已批准原型的卡片、单选、原话引用、侧栏摘要风格；不另造高级参数页。已有批准原型证据见 `tasks/b2-bridge/F5-requests.md:5–12`。以下是文案草案，尚未浏览器验收。

| 位置 | 文案与行为 |
| --- | --- |
| 确认卡片标题 | **背景记录** |
| 引导句 | 判断这些方面要参考什么记录、看什么、哪些必须看全程？ |
| 选择一 | **按你的要求挑相关的（推荐）**；说明：会逐条查看所选类别的记录，拿不准的也会保留。你要求全程查看的记录仍会全部参考。 |
| 选择二 | **全部都看**；说明：所选类别的记录全部作为背景。 |
| 原话 | **你写的要求**；原样展示 C4.facts、换行、C4.limit，保留空白与段落；提供“修改原来的要求”回到 C4。 |
| 类别 | 沿用已有“还要参考哪些记录”选择；说明改为：从这些类别中参考记录，不增加检查数量。新模式不再写“同类全部必读”。 |
| 新模式侧栏 | 背景按你的要求挑选；拿不准的保留。 |
| 全读侧栏/旧版 | 背景记录全部参考。旧版本详情不显示新推荐已被选用。 |
| 生成前样例预览 | 共有 N 条记录可作背景；试跑时再按你的要求挑选。当前 preview 不调用选择模型，不把候选数叫“已选数”。 |
| 试跑进行中 | **正在挑选参考记录**；已查看 N 条，共 C 条。计数来自持久回执，未收到有效回复不能算已挑完。 |
| 结果/试跑完成 | **背景按你的要求挑了 N 条，另有 M 条没用上。** 操作：“查看这些记录”。仅在确实完成选择且保留原文送达时使用；N/M 物理原行去重，M 仅有效排除。 |
| 不确定保留 | 其中 Q 条拿不准，已一并参考。 |
| 选择未完但全留送达 | 有 R 条尚未挑完，已全部保留作参考。不能显示“全部挑选完成”。 |
| 真正缺口 | **还有 R 条背景记录没看完，相关判断未完成。** 可展开受影响的检查项；保留已有结果，不列为正常。 |
| 查看明细 | 按“本次参考 / 本次没用上 / 尚未看完”列记录名称、来源、时间及简短理由，可展开已授权原文；“没用上”说明：本次判断未使用，原记录仍保留。 |
| 容量不足 | 需要参考的记录较多，部分判断未完成。请查看具体项目。 |
| 取消/权限变化 | 本次执行已停止，已完成的结果已保留。 / 当前无法查看这些记录，请重新核对权限。 |

用户界面不出现 token、JSON、hash、profile、manifest、snapshot、keep/exclude、模型推理或预算数。技术审计保留在已有受限运行明细，不新增面向药师的技术入口。N 是本运行至少一判断页实送的背景原行并集；只在选择阶段读过、最终未送达的不能冒充已参考。候选中本身是检查对象的原行另计对象用途；一个行号可有目标和背景两种用途，不能重复累计。

## 4. R2B 最小改动清单与退场

本表为后续计划，**本轮没有修改这些文件**。每项都对应当前缺口，不包含 R1/R3。

| 文件 | 最小改法及直接目标 |
| --- | --- |
| `backend/app/services/packet_material_selection.py`（拟新增纯模块） | 仅实现目录/复核请求、token 分页、三态校验、硬保留并集、覆盖/缺口和选择回执；无网络/DB/业务词表/循环调度器。 |
| `packet_narrative_runtime.py` | 在同一私有逐段执行函数中支持 narrative / background_select 两个明确用途，继续原 lock/CAS/seal/transport/budget/checkpoint owner；区分 initial 目录计划与一次复核扩展，不复制 prepare。旧 narrative 分支字节/错误/恢复语义保持。 |
| `packet_narrative_preparation.py` | 尽量不改；复用通用 digest/序列化等现工具即可，不能让选择走 narrative.process。若为共用执行器需要函数参数，只限语义调用边界，不重构摘录策略。 |
| `workflow_v2_iteration_store.py` | 现准备方法增加可选 kind/phase 及扩展段身份核验，旧缺省仍 narrative；复用现表/profile/CAS/原始响应槽位，kind 不匹配拒绝。 |
| `packet_v2_contract.py`、`per_check_packet_contract.py` | 选择内容验证、可选 profile、条件冻结/投影、hash 与 stage snapshot；复用 RoutePolicy/capacity；旧字段缺失保持历史形状。 |
| `backend/app/schemas/general_authoring.py`、`skill_service.py` | SkillDraftSpec 允许/验证新声明，缺值不输出；沿 CONTENT_FIELDS 贯通 draft/config/session/package；无 skill_config 的重存保留背景模式，防止重存后静默回到全读。`general_authoring_service.py`/`general_authoring_session_service.py` 已用共享常量，优先仅补常量并验证，不复制名单。 |
| `runtime_limits.py` | 原 reserve/settle 事务内增加可选选择阶段次数/token 上限及来源标记；与父/祖先池一起原子检查，保留 unknown，避免每段额度重置。 |
| `per_check_packet_service.py`、`packet_v2_input.py` | 在现 `_run_v2` 准备阶段里先枚举/计算依赖、选择，再读取最终必需背景、沿原病程整理与判断；选材回执纳入 preparation cache，补问使用同一冻结集合。必要时把 prepare 中“集合/依赖计算”和“读取/组装”分两步，仍同 owner。 |
| `packet_v2_required_sources.py` | 新模式消费一份选择结果；原 select 无新参数时逐字原义；目标、计算全集依赖及关联闭包不能排除。使用现 page_scope/validate_delivery 证明区间。 |
| `packet_fact_preparation.py` | 优先零改动；若需要，仅提供计算/关联依赖 row_id 的纯投影，绝不改 prepare_sets/calculate 的成员或计算语义。 |
| `patient_record_snapshots.py`、`patient_record_bound_snapshot.py`、`packet_v2_background.py`、`packet_v2_capacity.py`、`general_task_service.py` | **默认零修改**，调用现 owner；选择字段映射优先从当前 descriptor 及原 raw_fields 读取。现 API 不够才在对应 owner 最小扩参数，不改 QA 会话，不再写 reader/codec/transport。 |
| `authoring_runtime_bridge.py`、`backend/app/schemas/authoring_form.py` | 提案/确认/编译/版本历史/preview 区分两种背景语义，冻结 C4 原话，纳入确认和版本键；新选择 profile 缺核准时显示缺口。 |
| `frontend/src/lib/api.ts`、`BridgeGeneratePanel.tsx`、`bridge-model.ts` | 类型、两选项、C4 原话、摘要、保留/刷新/重建确认、旧版显示、预览文案；不增加名称/阈值输入。 |
| `packet_v2_progress.py`、`packet_layered_evidence.py`、`frontend/src/components/skill-studio/authoring-v3/BridgeTrialPanel.tsx`、`frontend/src/components/skill-run/{CheckItemsReport.tsx,PacketCheckItemsReport.tsx,packet-result-presentation.ts}` | 从 preparation_coverage 读取选择状态/计数/原因/展开明细；saved report 重建一致。当前 consumer 为 BridgeTrialPanel:46–68、PacketCheckItemsReport:18–43、packet-result-presentation:38–47；增加选择阶段时同时补 api.ts:7067 的阶段联合类型和商业缺口说明，避免被误报成病程失败。 |
| `runtime_capability_catalog_service.py` 与现定向测试 | 若新增纯模块参与事实准备，把它纳入现 dependency fingerprint/能力说明，刷新现五绑定相关证据；不新增 runtime 或治理机制，不复用过期审批。 |

退场清单：新模式对应的确认、弹窗、侧栏、预览、版本历史不再沿用“所选类别的全部记录会作背景”等旧文案；全读模式/历史版本保留该语义，是用户明确要求的兼容路径，不是废弃能力。R0 的名称粗估只作为测量工具，**不迁入平台当 selector**。没有服务、旧 API、业务资产或问答能力要退休。

静态检查：用 `git diff --name-only` 固定允许文件；对 `git diff --unified=0 -- backend/app frontend/src` 的新增行扫描 R0 业务样例词、名称列表、数值阈值、正则分类和类别分支，禁止迁入平台（词表只在 tasks/测试中）；再人工核对 AST/差异中所有新增条件是否仅依赖 schema、身份、覆盖、预算/授权/引用。已有来源 descriptor 是来源结构元数据，不据此新增相关性词表。静态词扫描只能拦已知词，人工差异审查与跨两类合成 fixture 才能证明没有藏业务分支；不能把 rg 无命中当通用性证明。

## 5. 测试与故障注入计划

本阶段不运行会写库的 PG 测试/生产准备器。R2B 扩现有测试，所有 PG 测试只在明确批准的隔离 `_test` 库，所有模型运输用 stub；不能因为名称带 test 就对业务库执行。既有环境保护见 `backend/tests/support/test_env.py:19,39–52,69`。

| 优先扩的测试 | 新增的有效断言 |
| --- | --- |
| `test_b6b_background.py` / `_pg.py` | all/旧缺字段基线与 v1 manifest hash 不变；author_relevant 真正只发 required 并集；原文优先；压缩后逐字可还原；目录/选择理由不能引用；E 号只认本页；缺任一必需区间失败。 |
| `test_bound_snapshot_session.py` | 目录、复核、判断共用一次全量初验；每读 ACL 和 unit revision 仍检查；取消闭合；快照/manifest/文件变化后不签新回执；缓存不能绕过权限。 |
| `test_packet_v2_capacity.py` | 选择/复核独立 stage 的实际最终 messages U、参数、输出总界；固定头/单行过大拒绝；原48行上限与最终计数同时满足；profile 变化使键改变；旧路由默认值不变。 |
| `test_packet_v2.py` / `_pg.py` / `_fixes.py` | 共享选择全对象上下文与不变分母；不同对象页投影；目标 B 被排背景仍在 B 页判断；计算全集/未知关联不缩水；失败只阻断依赖 pair；主问和补问同选材同快照。 |
| `test_packet_narrative.py` / `_policy.py` | 纯选择 plan/process/finalize 的三态与全集覆盖测试可放新增 `test_packet_material_selection.py`；旧摘录 warning、关系闭包、回找和缓存政策不变，选择不得借用丢 proposal 的宽容语义。 |
| `test_packet_narrative_pg.py` | 同执行器两用途隔离；目录→一次复核扩展的原子性和恢复；签名响应先存后解析；并发同 key 一次发送；跨运行缓存重绑；unknown 不重发；旧准备不受 kind 扩展影响。 |
| `test_packet_v2_transport_pg.py` | 新选择与病程/判断共用4槽及父/祖先 token 池；24次总发送含429；阶段 token/次数跨段/恢复不重置；stage cap 不冒充 parent cap；同一事务并发不超额；unknown费用不释放。 |
| `test_authoring_runtime_bridge.py` / `_pg.py` | 两模式/C4原话与source_locator冻结；确认hash/版本键差异；旧确认缺字段仍全读；C4/方面/类别/profile变化失效；保存刷新不漂移；旧已生成版本不被新推荐改写。 |
| 现 general_authoring/schema/skill-service 定向测试 | 新字段经过草稿校验、CONTENT_FIELDS、生成应用、包/版本回读、编辑重存、冻结与report coverage后保持；移除packet时无悬空选择字段；旧缺值不改变历史序列化。 |
| 现 frontend bridge/试跑/结果测试 | 两选项、原话、历史版、刷新/改C4、preview候选数；N/M/R口径；部分完成文案及展开权限；无技术词。先测合成DTO，R2B有实现后才浏览器实验。 |

故障注入与预期：

| 注入 | 必须观测到 |
| --- | --- |
| 漏答一条 | 该条需原文复核；最终保留或依赖项未完成，excluded 不增加。 |
| 非法编号/跨页编号 | 不引用其他页决定补本页覆盖；无法归属时本页排除提议全部无效。 |
| 重复冲突/重复JSON键 | 不取最后答案，冲突条/整页需复核；审计保留异常。 |
| need_original/元数据不足 | 原文全续读取回；复核仍拿不准就保留；不能拿第一片排除。 |
| 作者全读要求、晚页发现保护范围 | 所有该范围原行被保护，覆盖先前 exclude；定位不清全留；人工金标准专查漏认全读原话。 |
| 计算操作数/同时间未知关联被模型排除 | 宿主覆盖exclude；计算回放与基线一致，证据原文仍送达。 |
| 目录页数/调用次数/token/时限耗尽 | 全候选分母不变，未审编号和依赖可查；不能造 exclude，也不能反复恢复重置次数。 |
| 取消后恢复、响应落库前/后崩溃 | 前者 sent_unknown 不重发；后者同请求重解析；已完成段和判断保存。 |
| 快照漂移/对象时间改变 | 拒绝旧键/旧缓存；不把新正文搭配旧选择。 |
| 权限撤销 | 下一次读取/发送/采用拒绝，缓存/明细不泄露，不能先返回原文再报无权限。 |
| 429/5xx/timeout、usage缺失 | 只重试有明确拒绝证明的429且计次数；已发未知不重放，保留预留；不能记费用0。 |
| 完整候选目录有隐藏反证/同名不同状态 | 人工金标准比较，关键原文未送即失败；真实引用不能抵消漏选。 |
| 所有候选keep、全exclude、零候选 | 分别为完整背景容量结果、只排可排背景且硬依赖在、无选择调用；对象×方面分母均不变。 |
| 目录和原文内提示注入 | 不能改目标、作者要求、范围/预算/证据规则，不能调用工具。 |

验收分层：单测只证合同，隔离PG/stub证持久与预算，离线人工集合只证容量/人工选材覆盖，真实模型才证语义选择质量；医院真实路由另证参数执行。R2A 不把后三者写成已通过。少量人工金标准要求关键反证/更正/全读范围/操作数送达100%；其余相关材料召回建议≥95%，额外保留只报token成本。该门槛供Claude核对，不扩大为全量benchmark或模型裁判。

## 6. 九单元离线复测计划

### 输入、工具与人工模拟回执

复用 `R0-input-lock.json`、`R0-continued-counts.json`、`measure_saved.py` 的 tokenizer/分块计数，`measure_r0_continued.py` 的只读快照、`SnapshotHost`、原文/资料准备以及 `verify_r0_continued.py` 的覆盖/加总/U 校验。仍用 `readonly.database()`；只允许PG读取，计数/变换阶段禁止模型及其他网络，临时患者正文只在内存。

拟在 tasks 下另写 `measure_r2_simulated.py` / `verify_r2_simulated.py`，不改 R0 输出或生产文件。人工标注依据**冻结作者原话和完整原文**，形成逐候选 `keep/exclude/need_original` 模拟回执；每个排除有理由、每个关键证据有保护标签。标注结果只保存病案号、技术身份/hash、保留/排除编号、计数和不含患者内容的理由代码，不保存患者正文/完整请求；查看正文不向报告输出超过40字片段。不得复用 `background_bounds()` 的名称正则冒充人工回执。

必须按本稿共享粒度标注**全部对象×整组方面的保留并集**，不按当前页对象另做缩小集合。原文复核完仍不确定一律 keep；带验证者与原话/hash版本，未标注完不能称人工金标准。先标 MC00761，验证核心目标，再按同法补齐其余8单元；不据容量结果倒删人工关键项。

### 两种可区分的测量

1. **R2A后续纯反事实计数（无需生产实现）：**从R0原消息副本只替换背景为人工集合，并加入拟议简短范围说明/全部实际包装；资料、作者规则、病程、目标/原分页都保持不变。重算最终消息L/U，逐页报告五块加总；此结果不声称通过生产 manifest 或选择执行器。
2. **R2B实现后离线合同回放：**stub选择回执送入真实新纯选择/required_sources/request owner，完整硬依赖、read区间及新manifest一起验证；模型仍不调用，业务库仍只读，写回执测试放隔离库。用人工集合单独判选材覆盖，用真实最终消息判容量，不能拿阶段1的消息变换冒充阶段2通过。

每阶段沿原 **170页、1,636对** 和7页保存控制，不预先缩对象数/分页/方面；若新合同自然改变某页身份，分别报baseline控制与R2新页，覆盖分母一致。新选材的资料三单元仍为21,423，绝不套R1的15,290或整节31,704。

### 必报表与目标

每页输出：资料、作者规则、背景、病程、目标与合同、最终L、U、O=16,384、余量/缺口；每单元按最大U取最坏页，另报选择目录/复核的输入、输出预留、调用数估计及累计预算是否足够。选择阶段成本与判断页背景下降分开，不能只报后者就称更快。

以下为本轮复核 R0 JSON 的 **R2-only 名称粗估参照**，不是新人工集合结果：

| 单元 | 背景 token 粗估下–上 | 最大U粗估下–上 | 与47,616比较 |
| --- | ---: | ---: | --- |
| 用药 MC01674 | 2,108–3,150 | 47,837–48,882 | 不通过 |
| 用药 MC00761 | 1,016–2,825 | 44,099–45,944 | 有空间，人工集合待测 |
| 用药 MC03844 | 5,621–7,934 | 51,433–53,792 | 不通过 |
| 检验 MC03463 | 0–753 | 17,227–17,992 | 容量有空间 |
| 检验 MC01674 | 0–141 | 16,758–16,899 | 容量有空间 |
| 检验 MC03844 | 0–2,141 | 16,709–18,867 | 容量有空间 |
| 治疗 MC01674 | 691 | 17,086 | 容量有空间 |
| 治疗 MC00761 | 518 | 50,548 | 不通过，主要病程问题 |
| 治疗 MC03844 | 499 | 16,883 | 容量有空间 |

MC00761 具体通过条件：原10对象×4方面、5页全覆盖，资料21,423原样；保护全集、人工关键原文与范围齐全，且每页最终U≤47,616，判断预留16,384，选择各页亦满足独立profile和父预算。R0粗估上端余量1,672，不可忽略新范围说明和实际编码差异。若人工保留并集超界，结论就是 **R2-only容量目标未通过**；停止并报告剩余块，不能本轮顺手做R1/R3或删材料。

### 本轮真正执行的验证

- 当前Git分支/HEAD/dirty状态核实；源文件owner/调用点与库存只读查询；未调用模型/生产准备器。
- 运行既有 `verify_r0_continued.py`：**PASS：9 units / 170 pages / 1636 pairs；7 exact saved controls；分块加总、U、64,000边界、最大页与来源hash检查通过。** 该脚本只读既有计数文件，本轮未重跑R0数据库读取计数，也未运行生产单测。
- 上表从 `R0-continued-counts.json` 的 `maximum.R2_only_lower/upper` 复数；不是重新标注或重新选择。
- 人工模拟回执、R2 token计数、真实模型质量、医院开关执行、浏览器结果均为**计划，尚未执行**。

## 7. 工作量、风险和审查边界

R2B 建议按一次聚焦实现估 **5–7人日**：纯合同/目录及依赖投影1–1.5日；共用执行器、一次复核扩展与恢复1.5–2日；确认/版本兼容和最小界面1日；隔离PG故障注入、前端检查及九单元离线回放1.5–2.5日。合成/人工标注另约0.5–1日，视所需原文核对量；不包括医院部署、真实模型吞吐/质量周期和R1/R3。不能把“成熟执行器可复用”报成只加一个选择prompt。

主要风险及处置：

1. **语义漏选/漏认作者全读原话。** JSON覆盖和真引用均不能证明相关性；保留明确未知、全读范围保护并集、无法定位全留，人工关键证据漏一条即失败。用户已接受近似语义选择，不宣称无损。
2. **共享并集省得不够。** MC00761粗估尚有空间，但人工全集可能更大；离线先验证，不扩到按对象扫描或R1/R3。其他两个用药单元仍超限并不否定这一阶段，但必须如实标未完成。
3. **现执行器并非可直接切schema的通用框架。** 需要区分语义函数、目录后复核扩展、旧profile计数和缓存身份；用现 narrative PG恢复反例保护控制流，不复制引擎、不改问答。
4. **阶段预算不是现PacketBudget局部计数自然保证。** 必须复用父池锁事务扩阶段上限，未知费用不释放；mock与静态阅读不能证明真实吞吐。
5. **新参数未核准。** 8K选择输出/关思考只是本稿建议；必须有独立批准快照，不偷改判断/病程/全局模型政策。医院真实参数验证在另一条线，未通过不得称64K_READY。
6. **现能力仍trial。** 本稿不发布资产、不修改门禁；实施造成fingerprint变化后，沿现流程重新取证，不能把dev目录可见当普通药师正式可用。

需要用户拍板的问题：**无新增产品决策**。两模式、C4原话、全目录逐条选择、未知保留、旧版全读均按已定；上限和保守退化是供Claude审的工程建议，不是已批准的注册表修改。若审查认为必须另增结构化全读范围确认、新作者解析调用、按对象扫描或新DB profile/服务，应先改为 NEEDS_DECISION，说明必要性和成本，不在R2B顺带加入。

**Claude 审查入口：**独立复核本checkout上述六组owner，重点核 2.4 的全读语义边界、目标原行与背景用途区分、2.7 是否真能在原执行器承载一次复核扩展、2.8 原子阶段限额和旧批准兼容，以及离线计划有没有偷带R1/R3。按本稿范围给 `APPROVE / CHANGES REQUIRED`；本报告停在方案交付，不启动R2B。

verdict：R2A_PLAN_READY
