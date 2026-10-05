# 用药检查样板 KB 接线修复

工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tplkb`；分支：`fix/medication-template-kb-lookup`；基线：`6e5493b1a`（含 #676）。未 commit、push、部署。

## 目标与现场因果链

唯一目标：新生成的 `template.check_one_record / medication_review` 草稿能由宿主查询已绑定且可读的参考资料，并正确显示实际运行限制。验收：新草稿有 `medication_kb_lookup=true`；合成绑定资料触发逐药和关注主题查询，实际交付后才能用于依据引用；后端全量零失败、tsc 通过。

没有改临床判定规则。硬判／非硬判新增范围为 N/A（本任务只修接线和展示）；既有病历事实核验、依据交付校验和药师审核边界保留。

本轮直接以 PostgreSQL `SET TRANSACTION READ ONLY` 核对了指定版本和原 run，未使用 `.env`；脱敏配置／绑定／预算摘要在 `.codex-out/observed-run-summary.json`：

- Skill：`6feb58a0-21d5-482d-bbfa-28fbc43f5f6f`；version：`209617f5-2996-438f-a491-c80b20f2ea66`。
- `deep_agent / tool_runtime_v1`；保存的 material_plan 有六个材料／计算块，没有 `medication_kb_lookup`，也没有 `knowledge.topic_search`。已保存 `tool_runtime_tools_json.enabled_tools` 只有 `patient_record_list_records / patient_record_medication_list / patient_record_read_original`，没有 `search_skill_kb`。
- 三份参考资料均 `enabled=true`、`binding_role=reference`、`is_searchable=true`、parse/index success：2015 指导原则、09 新生儿儿童腹部手术共识、10 新生儿儿童高风险手术共识。
- Run `ffa45787-57ac-4015-8658-8d4d4c1d5315` 为 success；预算 trace：`attempts=outer_attempts=1`，`host_kb_queries=kb_queries=supplement_rounds=0`，耗时 `70.638806s`，实际 `max_run_seconds=900`。
- 该版本的创建用途说明为 152 字，前 300 字包含围手术期和抗菌药主题；适合冻结为本次主题检索文本。
- 本轮只读确认五条问题的 basis_status 全部 not_found；原报告 issues 的 record_evidence_status 均为 partial。事实引用正确的人工核对来自用户提供的 Claude 真实验收，不能把它冒称原报告所有机械审计字段均为 verified；本轮未调用真实模型重新判断这些问题。

因果链：`Template.default_plan()` 原来只生成六块、profiles、ledger、limits → 没有逐药开关，也没有依赖 KB 工具的材料块 → `normalize_runtime_declarations()` 只由 blocks.dependencies 补工具，生成版本未声明 `search_skill_kb` → `deep_agent_tool_runtime_service._build_tool_runtime_tool_set()` 只在 enabled_tools 包含该名称时建立 executor，事后绑定文档不改变版本工具声明 → `run_record_agent()` 既不进入逐药 lookup，又因无 executor 令 `topics_left=0`，直接进入 report → KB 查找为零 → 没有交付依据。原 trace 的 `material_json_format.phase=report` 证实这里不是模型主动跳过 topics；不能用改绑定或放松引用校验解决。

另外，已有 topics 分支在有 executor 时也允许模型直接交报告而不检索。这是本次选择确定性主题预取、而不只恢复模型列主题阶段的原因，未将其冒称原 run 的直接原因。

## 平台库存、接线与范围

已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及其能力来源索引；复用用户本轮明确指定的接线范围，不扩展 runtime 或临床判断权限。

| 资产／能力 | 现场 owner 与本次选择 |
| --- | --- |
| 创建目录与样板 | `runtime_capability_catalog_service.py`、`material_blocks/templates.py`；扩展现有 medication_review 默认声明，仍为 trial/admin 可选 |
| L7 包 | `tasks/patient-record-platform/skills/inpatient-medication-review/skill.pkg.json`；核对其逐药开关和同一套预算，不修改包 |
| 生成草稿 | `schemas/general_authoring.py:SkillDraftSpec / GeneralAuthoringModelDraft`；生成阶段补遗漏默认值，对话创建将标准化计划写回可审阅候选 |
| 执行轨 | `deep_agent_tool_runtime_service.py` 的 patient_report 分支 → `material_blocks/runtime.py:run_record_agent`；复用，不增加 runtime adapter |
| 逐药查找 | `medication_lookup.py:lookup`；复用说明书章节读取及药名查询 fallback，宿主控制，不依赖模型工具调用 |
| 主题查找 | 既有 `knowledge.topic_search` 的 schema、executor 和 `focus_ref` query 构造；复用，不造新工具或计划字段 |
| KB 权限／绑定 | `search_skill_kb_tool.py:_resolve_bound_doc_ids` → `library_access_service.resolve_readable_doc_ids_for_skill`；只查启用且可读的绑定参考资料 |
| 依据消费 | `DeliverySet.activate/receive`、`patient_record_result_contract.validate_report(local_review=True)`；检索到不等于交付，交付不等于临床判断正确 |

**最终实现**：

1. 新用药样板默认 `medication_kb_lookup=true`；草稿模型即使复制旧六块计划而遗漏开关，也在 authoring 阶段补齐。显式 false 保留；通用病历样板不开启逐药查找。运行时读取旧显式计划不回填。
2. 逐药查询的现有 fallback 是“药名 + 儿童 + 用法用量 + 说明书 + 指南”，不足以可靠覆盖预防用药适应证、切皮前给药时机、疗程等跨药指南条款，所以需要主题查找。
3. 在新草稿中声明现有 `knowledge.topic_search` 材料块。未声明主题块时补一个：冻结草稿用途 description 为 query（现有 query 上限 300 字），追加本次 `focus_scope`，`max_queries=1 / top_k=3`；已有自定义主题查询保持不变。其既有 `dependencies=('search_skill_kb',)` 经同一 authority normalizer 补齐工具声明，解决第二个遗漏。计划在应用前可审阅，运行时不从患者输入猜查询，也不让模型决定要不要执行它。
4. 宿主先预取主题材料，再逐药 lookup，最后调用一次报告模型；使用原来的检索、prefetch、总时限、输入预算和证据交付机制。主题计入 `kb_queries`，逐药 fallback 计入 `host_kb_queries`；两者不能混作一个指标。没有 readable KB executor 时主题块保留 `lookup_unavailable` 缺口；真实权限／身份失败仍抛错。
5. L7 已保存的显式六块计划不增主题块，仍走其原有逐药＋一次报告路径。没有新服务、模型路由、平台工具、证据豁免或数据迁移。
6. `SkillResourcesOverviewPanel.tsx` 原先把所有 `SKILL.md` 映射成 PPI 说明；改成“技能运行说明，描述本技能的执行流程、输出要求和使用边界”。特定 PPI Agentic 包已有的专属说明保持。
7. `skill_service._hydrate_version()` 只读投影 `material_runtime_limits`，经与 runtime 相同的 material normalizer 解析实际预算；编辑器用它显示最长运行时间和最大模型请求。本例显示 `900 秒 / 12 次`。材料轨绕过通用 max_steps 循环，因此不再把 10 步当实际限制；其他轨继续显示其 agent policy。下调预算显示实际下调值，投影不可用显示未知，不回退为 120 秒。

**Now**：上述接线、展示、合成验证与复验步骤。**Later**：Claude 使用真实 qwen3.8-27b 复验主题召回、依据引用和药师判断。**Not needed**：改检索算法、强行补依据、数据库版本回填、扩预算、改变模型或部署策略。

## 已有草稿与版本

指定旧版本不变。仅绑定资料或改“运行限制”的通用 agent policy，不会开启 material_plan 逐药查找。当前编辑器没有 `medication_kb_lookup` 专用开关，也没有 material_plan 专用编辑面板；编辑器保存时会保留这些配置，普通重保存旧版本不会自动迁移。

推荐在修复代码运行后重新生成并应用草稿，再绑定这三份指南。新建助手产生新 skill ID，原助手的绑定不会自动转移。若必须保留原 skill ID，可由管理员显式创建新版本，保留旧配置、加入逐药开关及主题材料块；这是单独可审阅的版本编辑，不应改原版本或复用其旧试跑证明。本轮未执行任何存量写入。

## 验证结果与证据边界

最终离线结果如下；保留的临时脚本、日志、缓存、测试存储在 `.codex-out`，未导出仓库副本。依赖直接复用主 checkout 已安装的 Python/Node 包；未复制业务数据。

- 专项后端：58 tests / 0 failures / 0 errors / 0 skips，4.826s；`.codex-out/final-targeted-backend.log`。覆盖生成默认值／旧六块遗漏、自定义主题保留、旧配置不变、无绑定降级、权限阻断、合成 PG 绑定／宿主查询／来源交付／引用、实际预算与下调值，以及 L7 回归。
- 全量后端：12,455 tests / 0 failures / 0 errors / 114 skips，444.165s，exit 0；`.codex-out/final-full-backend.log`。最终独立库 `medication_tplkb_1791228210837897000_test` 已 finally DROP，并查 `pg_database` 确认不存在。测试 bootstrap 使用独立 Redis、mock model、禁止非 loopback 网络及应用 Redis/Qdrant 端口，忽略根／backend `.env`。命令：主 checkout 的 backend venv Python 执行 `.codex-out/run_backend_suite.py full`（内部为完整 unittest discover，不筛用例）。
- 前端 mapper：20 passed / 0 failed；新增材料预算覆盖 900/12、下调 300/7、投影缺失未知，保留其他轨显示。
- DOM：资源视图真实渲染 SKILL.md 通用描述与概览 900 秒/12 次，0 failed。
- tsc：exit 0，无诊断；`.codex-out/tsc.log`。使用 `.codex-out/tsconfig.json` 保留全部源文件、strict/noEmit 等选项，仅把依赖定位到已有 node_modules，build info 留在 `.codex-out`。
- 额外运行 `external-facade.test.ts`：22 passed / 1 failed。相关资源说明断言通过；唯一失败是未改动的 external-apis 页仍调用 `getExternalExposureReadiness`，旧测试禁止这一调用。HEAD 与当前该页同样在第 290 行调用，属既存无关断言冲突；未改外部 API 产品逻辑来迁就测试。

新增 PG 测试应用样板并真实保存配置／工具声明（preflight 用 fixture 替代）、插入合成文档／启用和禁用绑定，运行真实绑定 ACL resolver、KB tool builder/executor、宿主 query dispatch、receipt mint、材料交付和最终报告 gate。检索 gateway 的候选返回由合成 fixture 替代；证明宿主会按正确绑定 scope 查询并交付，不冒称验证了真实指南 hybrid/vector 召回或模型临床质量。合成主题片段交付后，问题的 `basis_status=source_verified`；这只核实来源。

缺口／边界：一条用途主题查询不保证三个指南的所有条款都召回；长用途 query 超过 300 字按原契约截短，运行关注范围过长有 `query_context_pending`。真实 query 质量、命中适用条款和报告对依据的使用须下面真实复验；找不到或因预算未交付仍保留明确缺口，不把所有问题强行改成已核实。试用状态不因本次离线测试提升为 accepted。

## Claude 真实复验步骤（未在本轮执行）

1. 确认运行后端和前端使用本分支代码，保存 git SHA／diff 标识；在本机以 admin、已有 qwen3.8-27b 路由操作。启动／切换服务是后续复验动作，本轮没有部署或重启。
2. 创建助手 → 一次住院 → 用药检查（试用）；输入与原例相同的围手术期抗菌药预防要求，生成草稿。记录新 draft ID，检查预览 `skill_spec.material_plan.medication_kb_lookup=true`；主题块 `knowledge.topic_search` 的 query 含围手术期抗菌预防要求，原六块和预算仍在；应用后 `tool_runtime_tools_json.enabled_tools` 含 `search_skill_kb`。
3. 应用草稿，记录新 skill/version ID；资源／参考文档绑定原三份指南，确认 enabled/reference、可搜索、parse/index success；勿复用原 skill ID 的绑定作为新 skill 已绑定的证明。
4. 检查资源视图 SKILL.md 通用说明，不出现 PPI 表格点评；概览最长运行时间为该版本实际 `900 秒`，最大模型请求 `12 次`，不显示通用 10 步作为材料轨上限。
5. 使用原病历、同一住院版本和围手术期关注范围试跑；记录新 run ID、耗时、状态、模型请求数。默认应仅需一次报告请求；运行前预取主题及逐药资料，无须模型先发工具调用。
6. 查看 trace：主题块准备与覆盖记录、`material_medication_lookup` 的 host_calls／结果／原因、`material_model_delivery` 的实际 basis_refs 和事实区间、`material_run_budget`。要求主题 `kb_queries>0`；药名 fallback 应有 `host_kb_queries>0`（若完整说明书章节直读满足而没有 fallback，需以章节交付 trace 证明，不能只凭该计数判断失败）。`supplement_rounds=0` 正常，主题预取不是模型补充轮。
7. 逐个核对新报告问题：病历出处正确；依据引用能定位到本 run 实际交付的绑定指南原文、文档和页；特别检查预防用药适应证、给药时机、时长条款及年龄／手术适用范围。`source_verified` 只代表引用来源，需药师判断临床适用性；不要求人为把五条都变成 verified，也不能只凭 run success 验收。
8. 若主题查找有返回但未进入 model delivery，查输入预算／材料缺口；若未命中，保存实际 query、返回文档／页和原因，先定位召回问题；若有交付却未引用，定位模型报告消费。本任务不授权顺带扩检索平台或改临床判定。旧版本再次查看应仍无逐药键／主题块，原 run 保持原状。

实现与离线验收完成；真实模型／真实指南召回及药师判断的复验仍按上述步骤进行，未冒称已完成。未改存量版本，未 commit/push/部署。

READY
