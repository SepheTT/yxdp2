# L7 逐维度检查与术语投影修复

## 目标与因果链

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7dim`；分支：`fix/l7-per-dimension`。
- 基线：`HEAD = origin/main = 88ee2248c340b6e79c88148650f2b2830e6d474d`，未更新远端引用。
- 完成条件：缺儿童剂量依据只阻断依赖该依据的维度；其余维度结论保留，药级标为部分检查；宿主汇总公开依据缺口；词库 unknown 不再表述为病历途径/频次缺失；每日量拒算和既有证据校验保持；0.3.5 结果可读；离线验证通过且全量相对 main 新增失败为零。
- 用户提供的 2026-10-05 真实运行是本次问题入口，未读取患者快照或重新核对这些真实运行。旧 skill 0.3.5 要求完成整药全部适用检查后才允许 no_concern，且台账只有药级状态；缺一项剂量依据导致整药 not_checked，已完成的其他检查没有结构化承载位置。
- `assembly.compact_medication` 保留宿主 terminology.status，模型材料直接暴露 unknown/ambiguous；这是词库覆盖/匹配状态，不是病历原文缺失。宿主 `compute.add_computations` 又确实依赖该状态拒绝每日量计算，因此不能在内部删除或伪造 matched。

## 现场合同与接线核验

按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和能力来源索引核对当前 owner。此次用户已明确指定现有 runtime、包、修复与验证范围，按此授权完成接线，不创建或发布新 skill。

- 主轨：`deep_agent + tool_runtime_v1 + encounter`。allowlist 在 `backend/app/schemas/skills.py` 与 `skill_service.py`；实际 dispatch 在 `deep_agent_tool_runtime_service.py`，进入 `material_blocks.runtime.run_record_agent`。
- 复用：既有 `check_one_record` medication_review material plan、完整用药枚举、host computation、五字段报告、宿主 ledger/evidence gate、salvage 与持久化返回对象。无需新 runtime、工具、顶层业务报告字段或存储迁移。
- 库存：现场读取指定 inpatient-medication-review 包的 SKILL.md、skill.pkg.json、kb-bindings.json 文件存在性及输出合同。知识检索继续消费当前宿主实际交付的回执。本次未查询线上 skill/KB 绑定库存，也不更改其绑定或发布状态；不声称某类儿童资料当前一定存在于知识库。
- 判断范围：已有八类用药提示拆成十个可独立记录的维度；临床硬判 N/A（此包本来就是待药师审核的提示）。系统只汇总模型提供的维度状态，不制造专业结论。
- 输出与证据：复用 `patient_record_result_contract.validate_report` 的冻结身份、原文回执、模型实际交付范围、KB 回执、正文引用校验。维度有问题必须引用现有 issues 编号，并检查该 issue 是否存在/被阻断。出院记录完整性规则的既有事实证据例外保持原样。

## 实现

### 1. 逐维度台账与公开依据缺口

在现有 ledger 行中增加可选 `dimensions`，保留 encounter_ref/facts/issues/ledger/gaps 五字段和历史药级字段。

十个键为 indication、dose、frequency、duration、route、solvent、duplication、interaction、contraindication、antimicrobial，分别对应适应证、剂量、频次、疗程/时长、途径、溶媒、重复用药、相互作用/配伍、禁忌/特殊人群、抗菌药专项。每项保留 verdict、非空 reason；状态为 checked / issue:Ix / not_applicable / not_checked。

宿主汇总规则：

| 维度状态 | 药级 verdict | 完成状态 |
| --- | --- | --- |
| 任一维度引用有效问题 | issue:Ix（保留各问题维度引用） | 若仍有未查维度，保持 partial |
| 至少一项 checked，其余均 checked 或有理由的不适用 | no_concern | 没有其他材料/预算缺口才 completed |
| 有 checked，也有 not_checked | partial_checked | partial |
| 无任何已查或问题结论 | not_checked | 不制造已检查结论 |

- 缺少的维度补为 not_checked，并说明“未报告检查结论”；不能静默算完整覆盖。全部维度不适用也不会自动给治疗药 no_concern；整药豁免继续走固定 category_code。
- 缺依据的 not_checked 可附 `basis_not_found` 字符串，描述缺失资料类型；宿主用交付清单中的 entry_id/name 汇总为公开 gaps，附 dimension/basis_type/detail。不信任模型另写药名，不增加顶层字段。缺体重属于事实缺口，不自动转为知识库依据缺口。
- 渲染显示“部分检查”、所有维度状态/理由和可用于补库的药品资料缺口；药级 reason 也列出维度理由。issue 优先不会掩盖尚未完成的维度。
- `annotate_report` 把 partial_checked 算作已经形成部分结论，但不算全部完成；issue 行里的未查维度也影响 ledger_status 和 analysis_completion。
- salvage 删除无效引用的问题时，只将对应问题维度降为未查，保留其他维度；保留的问题编号同时更新到维度引用。再走同一报告 gate。
- 历史无 dimensions 的 0.3.5 行走原有路径，不补造历史维度结论。shared schema 和包 schema 都支持旧行；新包指令要求逐维度交付。

### 2. 模型材料与宿主术语计算分离

新增 `assembly.model_medication`，在宿主计算完成后的 `select_materials` 副本中投影，之后才做输入预算裁剪和包哈希记录。

- 带术语状态的行：route/frequency 优先采用 route_raw/frequency_raw 的原文；保留 raw 字段与其他用药字段、原文引用、computed。
- 模型侧移除原始 terminology，改为 `system_normalization`：明确说明“未收录该写法”“该写法有多义匹配”“仅匹配到宽泛概念”，并说明原文所在字段、词库状态不代表病历缺失或未解析。
- 原始 terminology/status/timing 保留在宿主材料和来源记录中；`compute.py`、词库匹配、每日量计算和拒算逻辑没有改动。raw 临床信息不丢失，模型不再从技术状态推导患者事实缺失。
- 选择这种投影而非在内部删状态，是因为宿主计算需要状态；保留明确的标准化说明，也让模型知道未生成每日量是系统换算限制。无术语状态的旧行完全不变，避免改变原有预算裁剪边界。
- 同步 runtime 的报告/最终步骤提示，去掉“没检查完的药全部 not_checked”的旧指令，改为保留各维度结论。reason 的 30 字指令取消；既有整药不适用 reason 的 100 字格式上限改为超过时截断并标注，非空、category 和证据检查保持。

### 3. 包版本与完整性

- SKILL.md 与 skill.pkg.json 均为 **0.3.6**；同步包测试中的版本断言。
- 更新 output_contract.md/schema.json 和 authoring_contract 描述；JSON Schema 用一个共享 `$defs.medication_check`，避免重复十份规则。
- 使用 `portable_method_package_contract.build_checksums_manifest` 重建 checksums，再使用 `compute_package_hash` 重算 package_hash；manifest 的 package_hash 按该 owner 的规范化规则排除自身字段，核验全部 7 个包文件。
- 最终 package_hash：`sha256:cb6d3302c91cf8d720f8cbbe192152b6fcf60e4c6d5fa5d6e69962f816f72275`。

## 验证

### 离线合同与合成回放

新增 `backend/tests/unit/test_l7_per_dimension.py` 的 14 项回放/合同测试；另在 `test_patient_record_ledger_coverage.py` 增加长理由软截断测试，同步 0.3.6 版本断言。全部不调用真实模型。覆盖：

- 缺儿童剂量依据、其余九维度已查时，药级 partial_checked，analysis_completion=partial，其余结论保留；公开 gaps 同时带药品、dose 维度、缺失资料类型。
- 全适用维度完成、不适用维度有理由时 no_concern；遗漏维度补未查；全部未查/全部维度不适用不制造治疗药已查结论。
- 缺体重不伪造 basis_not_found；同药多个维度依据缺口分别公开；没有 dimensions 不能仅声称 partial_checked。
- 有问题优先，同时保留未查维度；实际交付 KB 的问题继续经过原证据门。未交付依据的问题在原 salvage 路径被删除，只有相关维度降为未查，其他维度不丢。
- 0.3.5 无 dimensions 结果可校验、渲染；新旧 JSON 同时符合 shared/package schemas。
- unknown/ambiguous/broader_only 的原文途径/频次保留；标准化说明在模型材料中可见；宿主状态不变，未知/多义频次仍无 daily_per_kg。unknown 途径的完整 material runtime 回放可保留 route/frequency 的 checked 结论。

最终集中运行七个相关模块（per_dimension、result_contract、material_blocks、json_constrained、ledger_coverage、medication_tool、compact_not_facts）：**152 项，0 failures，0 errors，1 skipped**，耗时 8.113 秒，退出码 0。使用新建的 `l7_per_dimension_focus_final_test`，仍从当前 backend 运行。原始记录：`/tmp/l7-per-dimension-focused-final.log`。跳过的是未提供真实患者快照的可选回放，不把它记为已运行。

### 全量与干净 main 逐 test id 对照

干净基线使用 `git archive origin/main` 导出到 `/tmp/l7-per-dimension-baseline`，内容对应上述固定 SHA。两侧均 cd 到各自 backend，显式 PYTHONPATH 指向各自 backend 和仓库根，使用用户指定的主目录虚拟环境 Python。首次连接干扰和复用库的试跑不作为最终比较结果；最终两边均新建空的任务专用测试库：

| 侧 | 测试库 | Ran | failures | errors | skipped |
| --- | --- | ---: | ---: | ---: | ---: |
| origin/main 干净导出 | l7_per_dimension_fresh_main_test | 12,094 | 100 | 281 | 66 |
| 当前 worktree | l7_per_dimension_fresh_work_test | 12,109 | 99 | 279 | 66 |

两侧执行相同 discovery：

```bash
cd <各自仓库>/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/<各自任务专用库> \
PYTHONPATH=<各自仓库>/backend:<各自仓库> \
PYTHONPYCACHEPREFIX=/tmp/pycache-l7-per-dimension[-main] \
TEST_ISOLATION_REPORT_DIR=/tmp/l7-per-dimension-isolation-<侧> \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

按 unittest 的测试标识及类级错误标识提取结果，并逐 ID 对比完整 FAIL/ERROR 明细：**新增失败 ID = 0**；新增 15 个测试，没有基线 ID 缺失。两侧原有失败未在此任务修复；全量均返回非零，因此不称“全量通过”。main 独有三个失败（文档蒸馏 scope、无 .git 的目录审计、authoring 引用拼写），只记录为运行环境/原有差异，不归功于本次修复。

原始证据：`/tmp/l7-per-dimension-main-fresh.log`、`/tmp/l7-per-dimension-worktree-fresh.log`、`/tmp/l7-per-dimension-comparison.json`。最终比较的数据库连接/网络隔离日志在 `/tmp/l7-per-dimension-isolation-main/` 和 `/tmp/l7-per-dimension-isolation-work/`。

### 完整性与范围检查

- compute_package_hash 与 checksums 全部再核验通过；SKILL.md、manifest 和版本测试均为 0.3.6。
- `git diff --check` 通过；HEAD/origin/main 保持原 SHA；已有 `.codex-out/` 未修改。
- 测试前冻结 12 个源码/测试/包文件的 SHA256，结束时核对无漂移（包含未修改的包参考文件）；冻结记录位于 `/tmp/l7-per-dimension-final-hashes.json`。
- 没有读取 .env 或密钥、调用真实模型、变更患者数据库或运行栈、修改主 checkout、提交/推送/合并；数据库写入仅限本任务新建的专用测试库。
- 未修改前端，tsc 为 N/A；发现的现有 UI 兼容缺口见下节，已单独请求范围确认。

## 风险与边界

- 离线回放只证明材料投影、报告结构、宿主汇总、兼容性与证据失败处理；不能证明真实模型一定完成其他维度，也不能证明临床结论正确。真实试跑由 Claude 完成。
- dimensions 为兼容历史而是宿主合同可选扩展；当前 0.3.6 指令要求填写。宿主不从旧药级 no_concern 反推十项已经完成。
- 知识库可能确实缺少其他维度的依据；这种维度仍应单独 not_checked。部分检查不会自动变成全药合理，也不会为了提高问题数放松证据门。
- 输出增加了逐维度内容，实际输出 token/耗时可能增加；没有扩大模型预算、检索次数或运行边界。真实运行需检查是否出现截断和格式修复。
- **已有前端兼容缺口**：`frontend/src/components/skill-run/PatientRecordReport.tsx` 的分组只显示 no_concern/issue/not_checked，会隐藏 partial_checked 行；公共 JSON 和宿主文本报告完整，gaps 仍显示资料缺口，但产品页面需要将 `['partial_checked', '部分检查']` 加入分组。此 UI 一行改动已给出具体方案并请求确认（AGENTS.md 第 5 条跨 UI 许可），尚未得到授权，因此本次保持原 runtime + skill 范围。READY 仅表示该范围的离线代码交付可用，不表示产品页面或真实临床运行已完成验收。

## Now / Later / Not needed

- **Now**：完成现有 runtime 和 0.3.6 包的两处修复、离线回放、包哈希核验与全量 main 对照；不提交。
- **Later**：范围确认后补上述一行 UI 兼容并执行 tsc；Claude 按原有 s1/s4/s5 各两次的同样本口径验证真实行为；核对剂量缺口是否只影响依赖它的维度、原文途径/频次是否仍被误读为缺失，并依据公开 basis_not_found 补齐知识资料。这是后续真实验收，不冒充本次已完成。
- **Not needed**：新平台协议、额外 runtime、词库扩容、患者数据修补、数据库迁移、前端重构、全局模型/部署策略改变、扩大基准循环。

READY
