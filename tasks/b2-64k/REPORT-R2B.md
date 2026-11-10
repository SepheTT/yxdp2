# R2B：背景按作者要求挑相关记录

**R2B_READY：约定实现、定向回归与 MC00761 离线容量目标完成。后端最终全量相对 main 无新增失败；未调用真实模型、未提交、未重启服务。** main 既有失败仍在，下文逐项对照；本结论不代表真实模型选择质量或医院部署验收。

## 目标、范围与结果

唯一目标：在新版本显式确认 `author_relevant` 后，按冻结的作者要求扫描完整背景目录，形成一次共享集合，再由既有 reader/packet owner 交付原文；旧版本缺字段及 `all` 继续全读。完成条件为合同/持久恢复/组包/创建/UI 验证通过，MC00761 资料保持 21,423 token、原 10 对象×4 方面、5 页全部 U≤47,616，并完成后端全量与 main 对照。

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-64k`；分支 `feat/b2-64k-r2`；基线 `35af62fc1065cee51002074e66a0d8a51d438e02`。开始时只有既存未跟踪的 `tasks/b2-64k/`；没有暂存、commit、push、切分支或改旧 R0/R2A 文件。
- 因果链：完整背景类别成为每对象必需集合 → 大病例在每页重复送达全部背景 → 超出 64K → 新模式只改变背景送达投影，未知保留，目标/计算/实际关联依赖保留。
- MC00761：391 候选全部核读，离线标注共享保留并集 53 条、排除 338 条；运行合同最终 `kept_unresolved=2`，有效原文集合 53 条。原 5 页均通过，最大 U=46,826，最小余量 790。
- 本轮为代码、隔离 PG/stub 和离线容量验收；不是临床人员签核金标准、真实选择质量、医院参数效果、部署或发布验收。

## C1–C5 落实

| 项 | 实际实现 |
| --- | --- |
| C1 | 没有原文复核阶段。need_original、漏答、重复/冲突、非法状态/理由、目录不足均保留；非法编号、重复 JSON 键、非有限数、截断/工具/非法整页使整页排除无效。计 `kept_unresolved`。没有扩展计划或 original_review。 |
| C2 | 模型回复只有 `decisions`；每候选一个 keep/exclude/need_original，exclude 非空理由≤40字。指令要求作者要全程看的那类全部保留。无 full_read_scopes、无 unresolved_author_scope。 |
| C3 | 目录固定最终消息 token 分页，≤16 页、每页≤48条且 U≤24,576/冻结路由上限的较小者。超限未审候选保留并记录原因。`runtime_limits.py` 零修改，无专用计数器；发送仍走原父/祖先原子预留、四槽运输和 unknown 不重发语义。 |
| C4 | 确认卡片为“背景记录”，两选项、原样 C4 facts/limit、“修改原来的要求”；预览称候选、进行中称正在挑选；结果仅 N/M、两栏记录明细、全部保留退化和真实未送达 R 的指定文案。旧版/全读摘要保持全读语义。 |
| C5 | 只对 MC00761 全部 391 条完整候选原文做现场离线核读标注；10对象×4方面共享并集。其他8单元只沿用R0名称区间，未扩人工全集或模型评测。 |

目录只是导航；选择及理由不带 E 号、不进入判断证据。判断页只带保留原文及短范围说明。`required_sources`、page_scope 和 manifest 仍证明每个必需区间；补问复用冻结的 preparation/同一集合。结果 N 从已验证的判断回执计算，目录看过不算原文已参考；只保留未送达材料的相关判断继续未完成。

## 改动文件与目的

文件均相对仓库根。既存任务文件没有被覆盖。

| 文件 | 目的 |
| --- | --- |
| `backend/app/services/packet_material_selection.py`（新） | 纯合同、完整候选投影、按最终 token 分页、三态校验、共享保留集合、硬依赖及送达覆盖/摘要；不读库、不调模型、不调度。 |
| `backend/app/services/packet_narrative_runtime.py` | 同一逐段控制循环按 kind 调用不同纯语义；选择 kind 进入计划/签名/键/阶段审计，复用锁、CAS、raw-response封存、缓存、恢复。 |
| `backend/app/services/packet_v2_contract.py` | 可选选择参数审批与独立阶段快照、选择声明校验和条件 bound 投影；旧审批必填集合不扩张。 |
| `backend/app/services/per_check_packet_contract.py` | CONTENT_FIELDS 贯通；仅新模式且有背景类别冻结选择 profile，缺字段不投影。 |
| `backend/app/services/packet_fact_preparation.py` | SourceSet 增可选展示名称；缺字段不序列化。prepare_sets/calculate/related_members 逻辑零修改。 |
| `backend/app/services/packet_v2_required_sources.py` | 新模式消费同一冻结选择，仅投影送达集合；本对象原行、计算全集和实际关联/形态依赖覆盖 exclude。缺选择参数仍走原全读分支。 |
| `backend/app/services/packet_v2_input.py` | 选择后沿原 reader 读取所需集合；计算继续用未缩的 sets；父停止时只形成缺口、不读源；请求及补问校验同一必需集合。 |
| `backend/app/services/per_check_packet_service.py` | 在原准备阶段串联一次共享选择→读源→病程→判断；保存选择回执；从已验证判断回执统计实际送达。 |
| `backend/app/services/packet_layered_evidence.py` | 保存/重建校验背景送达摘要；文本结果输出指定 N/M/R 文案。 |
| `backend/app/services/packet_v2_progress.py` | 按持久 kind 区分选择与病程；没有背景类别不显示虚构选择阶段。 |
| `backend/app/schemas/authoring_form.py` | 可选 background_mode；旧确认缺字段仍不输出，不改变旧确认形状。 |
| `backend/app/schemas/general_authoring.py` | SkillDraftSpec 接受/校验 background_selection，缺值不输出，交共享配置投影。 |
| `backend/app/services/authoring_runtime_bridge.py` | 新提案推荐相关选择、保存/刷新、服务端 checkpoint C4 原话冻结、确认 hash/生成键、候选背景文案、历史版本模式。 |
| `backend/app/services/skill_service.py` | 无 skill_config 的版本重存保留选择声明，防止静默回全读。 |
| `backend/app/services/runtime_capability_catalog_service.py` | 把新纯模块和 required_sources/background owner 纳入现 dependency fingerprint。 |
| `frontend/src/lib/api.ts` | 两模式 DTO、版本摘要模式、选择阶段类型。 |
| `frontend/src/components/skill-studio/authoring-v3/bridge-model.ts` | 背景摘要和重开确认的模式兼容/保留。 |
| `frontend/src/components/skill-studio/authoring-v3/BridgeGeneratePanel.tsx` | 指定卡片、两选项、原话引用、修改要求、候选数预览。 |
| `frontend/src/components/skill-studio/authoring-v3/BridgeWorkspace.tsx` | 修改 C4 接原入口；已保存版本按实际模式展示。 |
| `frontend/src/components/skill-studio/authoring-v3/BridgeTrialPanel.tsx` | 持久回执驱动“正在挑选参考记录”。 |
| `frontend/src/components/skill-run/CheckItemsReport.tsx` | 背景送达摘要类型。 |
| `frontend/src/components/skill-run/PacketCheckItemsReport.tsx` | 指定 N/M/R、保守全留提示、“本次参考/本次没用上”两栏。 |
| `backend/tests/support/packet_material_selection.py`（新） | 合成来源、独立批准快照和 stub。 |
| `backend/tests/unit/test_packet_material_selection.py`（新） | 分页覆盖、坏回复保留、硬依赖、计算不变、manifest/补问、参数审批/键隔离。 |
| `backend/tests/unit/test_packet_material_selection_pg.py`（新） | 原执行器真实 PG账本/封存/缓存/unknown/取消/漂移；选择→判断→补问→回读；无背景类别无调用。 |
| `backend/tests/unit/test_authoring_runtime_bridge.py` | 原话、模式/原话变更换键、旧确认兼容、缺审批和草稿字段贯通。旧用例显式 all 保持其原验收目的。 |
| `backend/tests/unit/test_authoring_runtime_bridge_pg.py` | 选择模式保存/刷新/应用/版本 baseline 回读；旧用例明确 all。 |
| `backend/tests/unit/test_b2_junction1.py` | 旧审批负例只遍历历史实际字段，并明确断言新增选择配置缺席时保持原形状。 |
| `backend/tests/unit/test_b2_junction1_pg.py` | J1/J2旧验收明确选all，保持全背景/原阶段/旧批准合同；其member子类共同复用。 |
| `frontend/src/components/skill-studio/authoring-v3/BridgeWorkspace.dom.test.tsx` | 两选项、原话、模式保存刷新、C4入口、预览/进行中文案。旧“没有目标默认选择”断言收窄到目标单选组。 |
| `frontend/src/components/skill-run/PacketCheckItemsReport.dom.test.tsx` | N/M、两栏、保守全留、真实未读 R。 |
| `tasks/b2-64k/inspect_r2_originals.py`（新） | 内存核读，显示片段≤40字，隐藏直接身份字段，不落原文文件。 |
| `tasks/b2-64k/measure_r2_simulated.py`（新） | 绑定完整原文 hash 的逐行标注；真实纯 selection→required_sources→request/manifest 离线回放。没有名称正则筛选。 |
| `tasks/b2-64k/verify_r2_simulated.py`（新） | 独立复核候选/对象/方面覆盖、五块加总、U算式、目录上限和目标。 |

新增数据证据：`R2-MC00761-annotations.json`（391条编号/hash/理由代码，无患者正文）、`R2-MC00761-counts.json`、`R2-legacy-compatibility.json`、`R2-capability-fingerprints.json`、`R2-static-check.json`、本报告。完整测试计数、失败对照与31个已测代码文件哈希见 `R2-test-results.json`。确认 hash 补测另有30项通过（61.289s），C4 facts/limit/overview 显式进入新模式确认身份；旧缺字段哈希不变。

## 复用核对与实施中的因果修正

| owner | 本轮核实/边界 |
| --- | --- |
| narrative runtime/store | 一份执行循环；原 record_narrative_preparations、narrative_prepare/v1 物理账本、advisory lock、CAS 和响应签名。store 无需改表/改 profile/加新执行器，kind 在现自由 JSON 和签名输入隔离。旧 narrative 分支的恢复/坏缓存/未知费用语义受既有 PG测试保护。 |
| transport/runtime_limits | 原 JSON 运输、路由准入、共享槽位、父/祖先原子预留与审计；这两个 owner 无选择专用副本，runtime_limits 零改。 |
| snapshots/bound reader | 复用原 all_rows 枚举和绑定快照/续读/权限/回执。未改 patient_record_runtime_source 问答会话。 |
| fact preparation/required_sources | 计算全集与 source-set 成员完全保留；仅 required_sources 是送达投影。硬依赖从原 calculation/scope/related_members 结果取得。 |
| B6b/capacity | 原文先发；装不下沿原 B6b 无损回退，再按最终消息计数/manifest核验，没有新编码器。 |
| authoring/catalog | 已读创建协议并现场查询库存与来源/目录，按已获批准的 R2A+C1–C5接线。69 skills、174 versions、141 packages、73 KB documents、7 collections、102 rule assets；没有新建业务资产。5个 v2绑定重新计算指纹并保存；仍为 dev/trial，不改写历史 real-data approval 或自行升级验收。 |

一次有意义的实施修正：首轮把所有不确定关联都扩为整类硬依赖，实际保留了391条，最大U=57,561。只读追因显示该版本无计算、无scope_annotation，related_members 对目标实际只返回本对象一条；自动生成的 detail_id 关联在 normalized fields 中为空。新增逻辑因而虚构了一个没有消费者的整类硬依赖。已改为：已知/潜在关联成员沿原 owner 保留；计算保留全集；实际形态证明的不确定依赖才扩大保守超集。没有改 prepare_sets/related_members 语义，没有改人工标注。补充了对应反例，最终有效集合53条、容量达标。

旧版证明分两层：合成 frozen fixture 与基线的 runtime_config、capacity_contract、extract_profile、packet_spec_hash、snapshot_hash 全部相同（见 legacy JSON）；MC00761 5份真实旧请求先逐字重建一致，再做R2投影。R0独立验证器仍通过7份保存控制与9单元/170页/1636对。

## MC00761 离线复测

读取冻结 checkpoint 的原话及全部391条候选完整原文；原文只在内存核读，直接身份字段隐藏。标注来自本次 Codex逐条现场阅读，未调用另一个模型，也未经外部临床人员签核。保留所有10对象跨全程原行、作者指定背景、进食/给药途径及耐受线索、摘要和拿不准记录；53条是四方面共享并集，不随当前页再缩。理由只存代码，不含患者内容。

锁定来源hash `914ec1fc2c0beabf2be1c2d06934e50a1bcbd803450a31e483c67c1d89342aa1`；tokenizer hash `5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`。每条原文hash与标注重新核对，候选并集=391且无重复，全部40对仍在原5页，未调用模型。

下表使用**本地测试冻结的** W=64,000、O=16,384、U=ceil(1.02L)+2048；不是实际医院批准。首问都使用现有 B6b 无损回退，manifest均验证通过。

| 页（每页8对） | 资料 | 作者规则 | 背景 | 病程 | 目标与合同 | L | U | 对47,616余量 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 21,423 | 7,736 | 3,538 | 6,449 | 4,724 | 43,870 | 46,796 | 820 |
| 2 | 21,423 | 7,736 | 3,556 | 6,449 | 4,706 | 43,870 | 46,796 | 820 |
| 3 | 21,423 | 7,736 | 3,558 | 6,449 | 4,722 | 43,888 | 46,814 | 802 |
| 4 | 21,423 | 7,736 | 3,571 | 6,449 | 4,715 | 43,894 | 46,820 | 796 |
| 5 | 21,423 | 7,736 | 3,538 | 6,449 | 4,754 | 43,900 | 46,826 | 790 |

选择目录14页（12页29条、1页28条、1页15条），共391条，无未审候选。每页U=21,758–24,520，均≤24,576。输入L合计304,963、U合计339,741；以每页8,192输出预留算选择阶段454,429 token。五页首轮判断含16,384输出预留共315,972；两者合计770,401。保存版本父池为3,000,000，仍须为病程、补问和运输重试预留；没有测真实用量/延迟，不宣称新增准备阶段更快。

## R2-only 九单元容量表

其余8单元来自既存 `R0-continued-counts.json:maximum.R2_only_lower/upper`，只是名称粗估区间，未人工重标、未当作本轮实际选择结果。

| 单元 | R2-only 最大U | 与47,616比较 | 证据口径 |
| --- | ---: | --- | --- |
| 用药 MC01674 | 47,837–48,882 | 不通过 | R0名称区间；需R1 |
| 用药 MC00761 | **46,826** | **通过，余790** | 本轮完整原文核读、真实纯组包/manifest离线回放 |
| 用药 MC03844 | 51,433–53,792 | 不通过 | R0名称区间；需R1 |
| 检验 MC03463 | 17,227–17,992 | 容量有空间 | R0名称区间 |
| 检验 MC01674 | 16,758–16,899 | 容量有空间 | R0名称区间 |
| 检验 MC03844 | 16,709–18,867 | 容量有空间 | R0名称区间 |
| 治疗 MC01674 | 17,086 | 容量有空间 | R0粗估 |
| 治疗 MC00761 | 50,548 | 不通过 | R0全文上界，主要是病程 |
| 治疗 MC03844 | 16,883 | 容量有空间 | R0粗估 |

## 验证

统一Python：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`，仓库根运行并设 `PYTHONPYCACHEPREFIX=/tmp/pycache`。所有PG写测试由既有test_env强制仅loopback `*_test`库、独立schema/私有Redis，模型为stub/mock。

| 验证 | 命令/范围 | 结果 |
| --- | --- | --- |
| 第1步 | `-m unittest backend.tests.unit.test_packet_material_selection backend.tests.unit.test_packet_v2_capacity backend.tests.unit.test_packet_v2 -q` | 39通过 |
| 第2步 | selection_pg + packet_narrative + narrative_policy + narrative_pg | 58通过 |
| 第3步 | b6b_background*、bound_snapshot_session、packet_v2/pg/fixes及新纯模块 | 77通过；新增测试漏传version_ref的1项测试调用错误已修正，之后集成重跑通过 |
| 选择/组包集成 | 新纯模块 + selection_pg | 17通过；硬依赖反例修正后18通过 |
| 第4步 | authoring_runtime_bridge/pg + 新选择模块/pg | 47通过 |
| 指定回归 | b6b_background*、bound_snapshot_session、packet_v2_capacity、packet_v2/pg/fixes、packet_narrative/policy/pg、packet_v2_transport_pg、authoring_runtime_bridge/pg、新选择模块/pg、catalog_packet_v2 | 200通过（186.409s） |
| 最后补充 | selection_pg + packet_v2_pg（含无背景类别无选择调用/阶段） | 23通过（44.853s） |
| 确认身份 | authoring_runtime_bridge + authoring_runtime_bridge_pg | 30通过（61.289s）；新模式C4原话换确认hash/生成键，旧缺字段不变 |
| 旧夹具兼容 | test_b2_junction1 + test_b2_junction1_pg + test_b2_j2prep_pg | 29通过（112.477s）；明确旧全读验收，不放松审批 |
| 前端最小DOM/API | `cd frontend && npm run test:b2-bridge` | 68通过，0失败 |
| 前端类型 | `cd frontend && npx tsc --noEmit` | 通过 |
| 离线复测 | `PYTHONPATH=backend:tasks/b2-64k <python> tasks/b2-64k/measure_r2_simulated.py` | PASS，0模型调用；5页最大U46,826 |
| 独立复核 | `python3 tasks/b2-64k/verify_r2_simulated.py`；`python3 tasks/b2-64k/verify_r0_continued.py` | 两者通过 |
| 静态 | 新增生产行及新文件词扫描＋逐条件人工检查；`git diff --check` | 22个生产文件，业务词/固定业务名称列表零命中；新增阈值仅目录/理由schema与预算。四个既有owner零修改见static JSON |
| 后端全量 | 见下 | 16,140项，10 failures、3 errors、108 skipped；相对main新增失败0 |

首次前端回归的2个旧断言把背景单选混入“目标不能默认选中”，已收窄到原目标单选组后68项通过；不是改掉目标不默认选中的产品约束。一次补充命令误写不存在的progress测试模块，仅为命令错误，已改用实际packet_v2_pg并23项通过。两次较早全量分别在补齐无背景阶段反例、确认hash检查后主动中断，不算通过。随后一次完整执行16,140项（15 failures、4 errors、108 skipped）；相对有效main多6项，均为旧J1/J2夹具默认模式/新可选字段断言未同步：5项被新模式缺审批503正确阻断，1项KeyError。显式全读/历史字段断言更新后，相关29项全部通过（112.477s），生产门禁没有放松；最终集合再次全量执行结束：16,140项，2227.230s，10 failures、3 errors、108 skipped。6项夹具差异已全部消失，新增失败为0。

全量命令：

```sh
PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

首次archive基线因缺Git元数据/Node依赖而无比较效力（16,117项，29 failures、140 errors、109 skipped）。已在独立临时clone `/tmp/r2b-main-git-baseline` 固定35af62fc1，保留Git元数据并链接同一Node依赖，使用全新 `yxdp2_r2b_baseline_git_test`。最终分支在补齐确认hash后重启完整测试，使用全新 `yxdp2_r2b_final_verified_test`；两边同一Python、相同测试命令，用户分支未切换。有效日志 `/tmp/r2b-baseline-git-full.log` 和 `/tmp/r2b-final-full.log`。实际结果：

| 对照 | 项数 | 秒 | failures | errors | skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| main 35af62fc1，独立clone全量 | 16,117 | 2246.313 | 10 | 4 | 108 |
| 本分支最终全量 | 16,140 | 2227.230 | 10 | 3 | 108 |

main全量多出的1个error来自临时clone的detached HEAD：`LocalApprovalCatalogTests.test_snapshot_contains_five_v2_and_two_unchanged_shared_bindings`调用`git symbolic-ref`失败。只将该临时clone在同一commit附着到本地main，再单独复跑该项，1项通过（0.970s）；用户分支未切换。去掉这个已复现并消除的环境错误，两边共同10 failures、3 errors，共13条失败记录（含同一测试的2个子例）。新增0、其他基线消失0。全量**没有全绿**。

12条共同失败的末层文本一致（仅规范化对象内存地址）；另1条host snapshot失败的截断repr长度相差18字。为避免只按名称认定同因，在两个checkout分别以maxDiff=None复跑该单项，两边均失败（0.762/0.763s）。展开的字段差异在规范化checkout根路径后逐字相同：两边actual method_compile_hash同为`228b7a40…151bb0f`，expected同为`f44d4f7e…faf1a18`；原报错长度差只来自bundle_root_path。原始差异保存在JSON，没有抹去。

| 两边共同失败/错误（完整ID） | 原因摘要 |
| --- | --- |
| `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | AttributeError: 'types.SimpleNamespace' object has no attribute 'parent_run_id' |
| `unit.test_document_partial_ingest.DocumentPartialIngestTests.test_canonical_ir_projection_and_persisted_raw_keep_exclusion_boundary` | AttributeError: 'NoneType' object has no attribute 'execute' |
| `unit.test_kb_page_coverage.PageCoverageTests.test_legacy_alignment_quarantine_is_detected_after_filtering` | AttributeError: 'NoneType' object has no attribute 'execute' |
| `integration.test_agent_runtime_phase6_pg.AgentRuntimePhase6PostgresTests.test_default_host_snapshot_is_database_independent_and_preserves_structured_target` | AssertionError: {'ski[41 chars]kill_name': 'Default Agent Chat', 'runtime_mod[943 chars]v1'}} != {'ski[41 chars]kill_version_id': 'platform-default-agent-chat[943 chars]a18'} |
| `integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` | AssertionError: Lists differ: ['label_unconfirmed'] != ['label_catalog_identity_incomplete'] |
| `integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool [子例2]` | AssertionError: Lists differ: ['label_unconfirmed'] != ['label_catalog_identity_incomplete'] |
| `unit.test_check_runner_label_package.PackageTest.test_no_configuration_and_environment_path` | AssertionError: <app.services.label_library.Package object at 0xADDRESS> is not <app.services.label_library.Package object at 0xADDRESS> |
| `unit.test_patient_record_material_blocks.DeclarationTests.test_catalog_generated_and_save_validation_uses_same_definition` | AssertionError: True is not false |
| `unit.test_pinned_chat_first_send_frontend.PinnedChatFirstSendFrontendTests.test_entry_handoff_and_unsent_draft_dom` | AssertionError: 0 != 1 : AssertionError [ERR_ASSERTION]: Expected values to be strictly equal: |
| `unit.test_pinned_skill_stream_frontend.PinnedSkillStreamFrontendTests.test_captured_stream_dom_and_accepted_attachment_cleanup` | AssertionError: 0 != 1 : AssertionError [ERR_ASSERTION]: Expected values to be strictly equal: |
| `unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | AssertionError: 12 != 8 |
| `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | AssertionError: Lists differ: ['services/batch_report_service.py:85'] != [] |
| `unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local` | AssertionError: 'citation_rejected' not found in ['object_original_not_for_object'] |

上述失败已在main同条件出现，未改无关模块去追平。原始日志留在`/tmp`，可复制的失败列表、日志哈希和原因对照在`R2-test-results.json`。最终隔离连接日志只含`*_test`库，非本地连接拦截日志为空。测试没有连接业务库执行写入；离线业务读取显式设置并检查`default_transaction_read_only=on`。


## 已知未解决与边界

- Now已做：R2声明与确认、纯选择、共用执行器、投影送达、最小UI、离线容量和上述验证。没有新服务、表、全局缓存或业务选择器。
- Later：MC01674/MC03844 用药需R1；治疗MC00761的病程/精确准备容量仍未解决，本轮不做R3。
- Later：真实模型选择质量/吞吐与医院路由参数验证。当前保存路由仅批准开启思考、max_tokens为visible_output、总输出预留32,768；本轮16K只作本地测试合同，未修改注册表/医院/全局政策。
- 新模式有背景类别却缺独立管理员批准时明确报`background_selection_approval_required`；不会借病程profile。无背景类别不调用选择，也不要求无意义的选择profile。历史版本/全读不受此新门禁影响。
- 5个能力绑定刷新后仍为trial，未伪造real-data approval；本轮不做发布或部署。需要后续按原流程重新核准实际能力证据。
- Not needed：original_review、作者全读范围结构化解析、选择阶段专用预算计数器、R1/R3顺带改造、每对象重扫、问答会话改造、全量患者/模型benchmark。

verdict：R2B_READY
