# material_blocks 一致性与报告可读性修复

日期：2026-10-06。Worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7-consistency`；分支 `fix/material-consistency-readability`；基线 `03906f087b26a65d98ba414977d90d92c38c5c11`。未提交、推送、合并或部署。

## 目标与完成边界

Now：只读定位两次旧报告的差异；把现有需求中的算术与范围筛查交给宿主；提供只读对比工具；修复汇总、Excel、子报告的身份与出处展示；执行相关测试、tsc 和独立库全量后端测试。

Later：Claude 在服务本分支的验收环境截图；由药师确定严重问题清单后，对真实两次新运行逐项核对。Not needed：新增临床标准、改变模型/部署策略、增加服务、改写真实 Skill/版本/旧报告、扩大基准测试、调用真实生成模型。

验收标准已读取主 checkout 的 `tasks/acceptance-criteria-2026-10-05.md`（当前基线未跟踪该文件）：**严重问题两次都能发现**，最终以药师认可的结论为准；文字/编号一致不是临床验收。本轮受“禁止真实生成模型”约束，只能验证宿主计算与筛查的确定性、旧报告差异和展示，不能宣称真实模型两次严重问题验收已经通过。READY 表示代码与复验材料可交接，不表示临床验收或发布批准。

## 两次真实运行的只读结论

PostgreSQL 连接强制 `default_transaction_read_only=on`。未读 `.env`，未回写真实运行，未打印患者原文。

| 项目 | 批量试跑 | 正式批量 |
| --- | --- | --- |
| 父运行 | `71f417c5-58da-4ebb-bc25-728bba05dde3` | `073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd` |
| 1217263 子运行 | `1f658ac8-8cd7-400d-b8e3-3df7f08736f6` | `ea788f90-6d26-4151-851c-0ca783bbaa4c` |
| 就诊 / 病历版本 | 两次均 `92c20642-c4de-40d4-ad2b-a904c1d168d3` / `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` | 相同 |
| 输入 / Skill 版本快照 / 材料声明 | 相同 | 相同 |
| 实际交付用药 | 21/21 | 21/21 |
| 实际交付手术事实 | 4/25 | 4/25 |
| 实际交付基本信息 | 年龄 1 项 | 年龄、性别、体重、药物过敏 4 项 |
| 模型问题 | 0 | 2 |
| 台账 | 21 条全部不适用 | 同样 21 条全部不适用，分类差异 0 |
| 宿主删掉问题 | 0 | 0 |

以 `material_model_delivery.fact_bindings` 定位实际回执并计算子范围内容哈希：两次共同交付的 **26 个事实内容全部相同**；正式运行新增 `basics_0-4`、`basics_1-2`、`basics_90-14`。来源回执 UUID 与包哈希不同，不能仅凭包哈希认定患者内容不同。

因果链：同一声明在 45 秒预取上限下取得的基本信息不同 → 正式运行还得到体重等事实 → 模型原稿提出两条围手术期抗菌药的时机/疗程/剂量与切口相关提示 → 宿主保存为 2 问题。两份都把甲泼尼龙、奥美拉唑等药归入 `basic_infusion`，说明固定 category 枚举只校验形状，之前没有确定分类依据。

结论：**材料交付确有不同；模型对共同手术事实的提示也不同；台账分类没有变化；不是汇总投影或宿主删稿制造的差异。** 不能排除模型波动，也不能把正式报告的 2 条提示直接当作已确认的严重问题。两稿各只有一次保存稿，删除计数为 0；正式 I1/I2 的 `record_evidence_status=partial`、`basis_status=not_found`，文字含“无法/未记录”等缺信息信号，I2 还含“需人工”。因此它们不能仅按问题数归为已确认的严重用药错误。旧报告无结构化 severity/risk_level。

证据（均只保存元数据/哈希）：`.codex-out/validation/run-comparison.json`、`live-delivery.json`、`live-readability.json`。

## 宿主计算与范围筛查

- 新增 `material_blocks/consistency.py`；在已声明 `compute.medication_math` 的材料准备后、模型交付前执行。计算用药开始/停止、单条时长、同名药首尾跨度、单次/每日 mg/kg，以及首条医嘱与切皮/手术开始/麻醉开始、术后停止的时间差。
- 每个结果携带输入 `fact_ids`、数值/单位、时间事实口径和缺失输入。输入必须在该事实引用的原文子范围内按完整字面边界匹配；不能把 0.5 当成 10.5 的一部分，也不能把日期补为午夜。体重冲突、时间缺失/冲突、非质量单位、未知或不支持的日频次都不猜。
- **医嘱开始不证明实际首剂执行**。时间差明确标注“医嘱时间”，时机比较同时写明缺少实际首剂执行记录；麻醉开始不替代切皮时间，同名药首尾跨度不叫连续用药时长。手术与药的多个候选分别列出，不自行确定预防用途或配对。
- 只比较需求中明确出现的条件：切皮前 0.5–1 小时及明确写出的特殊药 1–2 小时、术后 24 小时及写明的心脏手术 48 小时例外、手术时间超过 3 小时、失血量大于 1500ml；单次/每日 mg/kg 上限仅在需求明确写出数值时激活。阈值比较保留 `requirement_excerpt`，适用条件仍需核对；不从知识或记忆补阈值。
- 正式入口原来没有把完整需求放进 `version_meta`；现在仅在绑定病历分支传递精确 Version 的 `record_check_requirements`。存在“用户已确认的专业要求”区段时优先使用该区段。PG 测试走真实启动入口验证需求到达材料运行时，避免仅用手工测试元数据证明接线。
- 范围规则来源为 `material_blocks.consistency:v1 literal drug-name map` + 当前需求的“抗菌药物”关键词。头孢、万古霉素等明确类别在范围内；本次观察到的甲泼尼龙、奥美拉唑、维生素等以 `outside_requirement` 预分；明确溶媒、造影、消毒剂有字面表。该表有限，未知药保持 `undetermined`，不能按“注射液”猜成基础输液。不对其他需求自动套抗菌药范围。
- 模型可对预分提出具体理由并保留检查/问题结论；宿主对采用“不适用”的行使用确定类别与理由。在范围内或未知的药不能仅靠模型类别枚举免查，会降为 `not_checked`；没有宿主规则不能使用新 `outside_requirement` 类别。范围筛查在紧凑投影后仍保留。
- 计算数字只有在真实交付的输入事实可引用时才进入数值核对集合，不能沿用预算裁剪前的数字授权。新报告附 `deterministic_checks` 与 `scope_screening`；模型只解释，不再自己计算。缺失输入不变成“无问题”。

输入压力复核发现：对 17 种已知范围外药、4 台手术重复生成时机缺口，会附加约 27,214 估算 token；旧正式请求已有 34,403 / 48,000 token，会挤掉原始事实。因此范围外药保留起止/剂量算术，但不做无关的手术时机配对；缺少的手术事件时间只列一次。这是计算输出的局部收紧，不改预算与分批。新增按当前实际专业需求的 21 条范围外医嘱测试，断言保留算术且不放大手术配对、附加输入低于 12,000 token。

本轮不改变 45 秒预取限制、不重排材料、不实现多批交付；共同事实的交付完整性仍需另一任务解决。

## 展示与出处

- 汇总与 Excel、子报告的主标识读取固定病历版本最后确认的病案号（保留前导零）、入院日期和医院。不从内部 UUID 回退为标题；缺项明确缺失。汇总版本/就诊 ID 和子报告事实/药品 ID 放悬停，链接继续使用真实内部身份。
- 子报告读取时新增 `patient_record_report_view`，保留原 `output_object` 与存储事实，不回写旧报告；前端优先显示该投影。
- 问题四字段只展示结论性文字，宿主不再将 `{fact:ID}` 展开成整段表格。剥离已知出处的原文片段和内部标记；原文集中在“原文出处”，保留页码、摘录及点击原页/物理表片段链接。未定位的粘贴表格单列且标“未核实”，不编页码、不静默删除。
- Excel 原有汇总列位置兼容，原内部就诊/版本列改为入院日期/医院；新增“原文出处”工作表，逐来源保留页码、原页链接、摘录与验证状态。超长摘录按 30,000 字符分行，保留公式注入防护。
- 运行时报告提示词同步禁止在问题字段粘贴原文、表格和内部引用标记。事实/依据回执与审计内容保留。

真实旧批次在内存投影并生成/重读 Excel：试跑 5 问题、16 条出处；正式 7 问题、24 条出处；所有问题四字段内部 `[m_…]` 标记和表格行计数均为 0。三份病历均可取得病案号/医院；第一份未确认入院日期，明确保留缺失，不补造。未导出含患者文本的 Excel 文件。

## 与大病历分批任务的文件边界

同文件局部改动：`material_blocks/runtime.py` 只在准备后加入确定计算/筛查、在报告附元数据、调整提示和数值引用授权；没有修改 `select_materials` / `select_medication_materials` / 分批、预算调度代码。`assembly.py` 仅保留 `scope_screen` 字段并在 `DeliverySet.activate` 限定计算数字可引用的输入；不改 `prepare_materials` 或枚举/组批逻辑。`general_task_service.py` 只在病历绑定分支传递需求 2 行。合并另一分支时需核对这三个局部接点与其新的交付对象，不能直接用旧的预准备计算值覆盖真实交付集合。

## 自动验证

- 最终相关后端：157 项，0 失败、0 错误、1 跳过（实际通过 156）；包含计算重复一致、原文数值边界、缺失/冲突/日期精度、范围内/外/未知分类、无宿主规则拒绝免查、输入裁剪后的数值授权、21 条范围外用药的输入增长、真实启动入口的精确需求传递、展示/出处保留和 Excel 链接。
- 最终前端：4 个相关测试文件全部通过；`tsc --noEmit` 通过。最终矩阵：`.codex-out/validation/frontend-final-results.json`。
- 最终全量后端：12561 项，0 失败、0 错误、114 跳过（实际通过 12447）；测试 552.832 秒，包含独立库创建/删除的外层耗时 571.599 秒。
- 独立库 `material_consistency_00b7f23ddcff_test` 已 drop；维护库只读查询确认本轮保存的所有测试库均不存在。连接审计只有该独立库；非本地网络尝试日志 0 字节。
- `git diff --check` 通过；冻结代码/测试 22 个文件哈希无漂移。基线 HEAD/分支未变化，未进行 git staging 或提交。

最终证据：`.codex-out/validation/{targeted,full}/tests.log`、对应 `result.json`、`final-proof.json`、`final-code-hashes.json`。

全量曾发现 1 项旧契约测试失败：`test_patient_record_ledger_coverage.VerdictTests.test_allowed_codes_and_separate_rendering` 遍历新枚举时，没有给 `outside_requirement` 配宿主范围规则却预期可免查。保留生产校验，测试正例补规则，同时新增“无宿主规则不可免查”的反例；该文件及扩大后的相关测试 157 项通过（1 跳过）。此失败全量日志保留在 `.codex-out/validation/full-contract-fixture-failure`；中途为了收紧计算输入而终止的一轮日志在 `full-interrupted`，没有算作通过，这两轮独立库均已删除。最终代码重新执行完整 discover。

所有测试使用主 checkout 的已安装依赖，代码从当前 worktree 导入；未导出仓库副本。临时目录、缓存、日志在 `.codex-out`；前端复用依赖 symlink。`YXDP2_TEST_MODE=1` 禁止 dotenv，测试 bootstrap 使用 mock、独立 Redis 和网络/数据库隔离。独立随机 `material_consistency_*_test` 库由外层创建，`finally` drop 并确认不存在。未调用真实生成模型，未启动/切换本机业务栈。

复跑命令：

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/run-validation.py targeted
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/run-validation.py full
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/run-frontend-validation.py
# 下列是该脚本执行的组件测试；脚本将 TMPDIR 指向 .codex-out/tmp。
cd frontend
node --import tsx src/components/skill-run/BatchCheckSummary.dom.test.tsx
node --import tsx src/components/skill-run/PatientRecordRun.dom.test.tsx
node --import tsx src/components/skill-run/ReportSources.dom.test.tsx
node --import tsx src/components/skill-run/UnifiedSkillRunPage.result-surface.test.ts
node node_modules/typescript/bin/tsc --noEmit --incremental --tsBuildInfoFile ../.codex-out/validation/tsconfig.tsbuildinfo
```

## Claude 截图与真实一致性复验步骤（待执行）

1. 先确认前后端服务的是本分支及其宿主计算代码；遵守本地栈脚本，不能把别的 worktree 的服务当作本次修复。截图与下载放 `.codex-out/screenshots/` 并脱敏。
2. 管理员打开 `/skill-runs/71f417c5-58da-4ebb-bc25-728bba05dde3`，只读刷新，不点开始/继续。截图 `01-trial-summary.png`：病案号+医院/已有入院日期；第 2 份仍为旧 0 问题不适用；内部 encounter/version 不出现在正文。
3. 打开同批第一份问题，截图 `02-issue-and-sources.png`：结论四字段无大段表格、无 `[m_…]`；展开“原文出处”，页码、摘录保留。点击每一个物理来源链接，截图 `03-original-page.png`，核对固定版本、原页与表片段。
4. 下载 Excel，仅在批准的验收环境保存。截图 `04-excel-summary.png` 和 `05-excel-sources.png`：病案号/日期/医院、问题描述独立；原文出处表完整，原页链接可用；缺日期保持缺失。
5. 打开 `/skill-runs/073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd`，截图 `06-formal-summary.png`；第 2 份仍保留旧 2 问题，不能因展示修复回写为 0。打开子报告 `/skill-runs/ea788f90-6d26-4151-851c-0ca783bbaa4c`，截图 `07-child-report.png`：身份与问题/出处分离，事实/药品内部 ID 只在悬停，验证状态未被展示清洗升级。
6. 只读基线对比：

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/dev/compare-material-runs.py \
  71f417c5-58da-4ebb-bc25-728bba05dde3 073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review --allow-differences \
  > .codex-out/old-material-run-comparison.json
```

7. 真实生成由 Claude 在另行授权的验收环境执行，本轮未执行。先由药师对一份新病历冻结严重问题清单、需求/版本、病历版本、每条对应的检查条件；然后使用同一固定版本跑两次，不据第一次输出修改预先登记的条件。分别截图报告和原文页。
8. 对两个新单运行 ID 执行同一脚本；也可传两个批量 ID，会按 encounter+version 配对子报告。显式 `--serious-keyword '药师事先确定的条件词'` 可多次传入；工具同时输出每条提示哈希、严重条件命中集合/数、问题/阻断数、台账类别/维度差异、真实交付事实 ID 和子范围内容哈希差异。未指定词且历史无 severity 时严重数为 null（未知）。关键词仅是辅助定位，不替代药师确认“同一个严重问题成立”。
9. 默认任何差异返回 exit 2；`--allow-differences` 仅便于保存旧基线，不表示通过。即使正文哈希变化，只要每个预登记严重问题两次都被药师确认发现，才达到临床一致性条件；缺材料、无体重等需人工项必须明确给原因。若严重问题遗漏，保留两次报告与交付证据，不能把“同为 0”当合格。


## 合并后

本节覆盖 merge commit `8455e2445`（合入 `origin/main` 的 #686 大病历按药分批）；前文为合并前验证记录，以本节的合并后代码与复验结果为准。

Now：闭合全程同药跨度与分批来源绑定计算/筛查的交互，复验原失败测试、相关定向与全量后端，独立库结束删除；允许本分支本地提交，不 push。Later：另行授权的真实生成与药师临床验收。Not needed：扩大到预算调度、模型政策、前端或真实 Skill 资产。

### 根因与冲突解决核对

1. `prepare_materials` 先通过 `registry.py` 的 `compute.medication_math → compute.add_computations` 对整次住院清单构造 `items[].computed`，#686 在分批时依赖它携带全程同药跨度。新增 `prepare_consistency` 却无条件 `pop('computed')`，把该跨度一起删除；原测试在模型输入读取 `i['computed']['same_drug_span']` 因而报 KeyError。已在修改前独立库重现：1 项，1 error；不是模型或测试断言的问题。
2. 大病历父准备使用 `defer_medication_evidence`，清单有全程起止字段但暂未交付药品原文。父级来源绑定计算因此多数为 missing。`run_batches` 随后重新执行用药材料 executor 才取得批内原文，但原来的 `_prepared` 入口只复用材料、预算和检索结果，没有对新材料执行一致性计算或范围筛查；父级药品 item 上的筛查也未随重建自动复制。
3. 最终 `merge → annotate_report` 原来从父级延期取证材料重新构造 `deterministic_checks`，不能代表每批实际交付的计算结果。

Claude 将父级计算放在新准备 `else` 内、`supplements.prepare` 之后，**对正常准备路径的顺序正确，但分批接线不完整**。没有把整段直接搬到 `_prepared` 分支外：那会对复用材料重复执行，并可能按本批误算全程药组。

### 最小修正与证据边界

- 保留在分批前对整次住院清单算出的 `computed.same_drug_span`，每批拷贝同一个全程值；其他旧的无来源算术不再保留。材料说明明确它是首尾跨度导航，不是连续用药时长，也不直接授权数字引用。来源绑定算术仍由 `computed_facts` 和实际交付输入控制；原回归中 100 条同名医嘱的每批导航值均为 2400.0 小时。
- 抽出 `consistency.prepare_checks`，统一提取已确认需求；父级在 supplements 后调用，各批在原文重建后、实际输入拟合前调用。`_prepared` 继续只复用已经准备的结果。自适应拆分的新材料重新准备一次，不在子 runtime 再算一遍，`computed_facts` 每次替换，不累加旧结果。
- 批内单条起止/时长、mg/kg 与筛查使用该批可绑定的原文和共享背景。同名药组计算以整次住院药品集合为范围，再叠加批内已绑定 item；不会把一批 24 条的首尾当成 100 条的全程。跨批输入未交付时，来源绑定跨度标 missing（携带 whole_encounter 与条数），不生成局部跨度或手术时机数值冒充全程。整组原文都在本批时，来源绑定跨度可计算并获得现有交付授权。
- 最终报告合并各批实际交付后的 `deterministic_checks`，随既有事实冲突处理映射 fact_id，再按完整内容去重；不使用父级延期取证的 missing 结果覆盖子批结果。范围筛查来自实际药品交付并保留。

修改生产文件仅 `material_blocks/{consistency,medication_batches,runtime}.py`。`assembly.py` 的真实交付输入授权、`registry.py` 的计算 executor 和整次住院预计算顺序无需改动。

### 验证

- 修改前原复现：1 项，1 error，`KeyError: computed`；原测试方法体与 merge HEAD 完全一致，保存了 `original-test-proof.json`。
- 最终相关定向：177 项，0 失败、0 错误、1 跳过（实际通过 176），29.810 秒；含原失败测试、既有大病历全部回归及 4 个新用例：逐批来源绑定计算只执行一次/正确合并、预算再次拆分后仍保留全程跨度且只授权实际可见输入、无逐药检索的完整药组可引用跨度、没有计算块时的范围筛查及确认需求优先。
- 最终全量后端：12581 项，0 失败、0 错误、114 跳过（实际通过 12467），测试 593.500 秒；包含创建、结束清理与 drop 的外层耗时 610.815 秒。
- 最终定向独立库 `material_consistency_a4c88711836c_test`、全量独立库 `material_consistency_7994e99efd94_test` 均已 drop。维护库只读查询再次确认本轮 6 个独立测试库全部不存在。最终两轮连接审计各只有对应独立库；非本地网络尝试日志均为 0 字节。
- `git diff --check` 通过；冻结生产/测试 4 文件哈希、merge HEAD 与分支无漂移。仅补本节报告。代码从本 worktree 导入，复用主 checkout 已安装 Python 依赖；临时文件、日志、缓存与测试存储全部放 `.codex-out`，未导出仓库副本。`YXDP2_TEST_MODE=1` 阻止 dotenv，使用 mock 和独立 Redis；未读 `.env`、未调用真实生成模型、未 push 或部署。

证据与复跑入口在 `.codex-out/postmerge/`：`reproduce/` 为修改前原失败，`targeted/` 与 `full/` 为最终复验；`frozen-code.json`、`original-test-proof.json` 与 `final-proof.json` 保存冻结和清理核对。中间新增用例的夹具/断言调试保留在 `targeted-fixture-error/`、`targeted-input-authority/`、`targeted-span-assertion/`，均未计为通过；分别涉及新夹具未授权列表工具、预算裁剪体重后的引用授权，以及把最后单条 2400 小时误当全程跨度的过宽字符串断言。原失败测试完全未改。

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/postmerge/run-validation.py targeted
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/postmerge/run-validation.py full
```

READY 仅表示本次合并交互修复与离线复验完成；真实生成与药师对严重问题的两次运行临床验收仍未执行。
