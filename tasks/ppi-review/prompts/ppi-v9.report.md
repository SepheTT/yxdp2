# PPI 内容 v9：处方导出途径注释对匹配

## 结论与边界

已修复真实处方给药途径整格不被识别的根因。新增 `whole-cell-pair/v2`，仅 PPI content v9 显式选择；v9 的机构口径、表3-1资产及来源、证据门、模型输出契约、检索策略和默认六并发沿用 v8。旧内容资产及公共词表/release 均未修改。

完成条件：真实60张输入摸底；通用注释对规则；v9版本隔离和冻结恢复；实际写法回归；只读60张宿主重算及影响统计；v9导入/编译；独立PG全量后端0失败并删除测试库。本次未生成真实模型结果，Claude第14轮负责真实模型与药师复核。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiv9`，分支 `fix/ppi-v9-route-forms`，基线 `1bba6eaf2`（origin/main，含 v8 #674）。初始 index/跟踪文件干净，仅原有 `.codex-out/` 未跟踪；原文件保留。未 commit/push/导入生产/发布/重启。

## 真实数据摸底（先于生产代码修改）

仅通过 psycopg 连接本地 `pharmacy_review`，连接参数 `default_transaction_read_only=on`。读取 run `2c01e732-27b0-4e69-9f00-1835032dc01a` 的 `workflow_v2_iteration_items.frozen_input_json`，按 `parent_run_id` 过滤、`item_index` 排序。共60张、122行药品。原始单元格来自 `cell_refs[dimension].raw_text`，缺失时回退字段值；不将多行/多格拼接。

使用每张处方冻结的 public release `34ca596d-d599-5c80-8bbc-6f67cab8866b`，校验 payload SHA-256 与冻结 ref；当前 v1 重匹配与冻结匹配的 status/concept_id 差异为0。没有改用当前 active release，也没有重新读取病人文件。仅写出写法与计数、汇总影响、用户指定编号的验收布尔值；未写出病人信息、处方原文或逐人结果。

| 维度 | 原始写法 | 数量 | v1 当前/冻结状态 | v9 状态/概念 |
| --- | --- | ---: | --- | --- |
| route | `口服(口服)` | 115 | unknown | matched / oral |
| route | `静脉滴注(静脉滴注)` | 3 | unknown | matched / iv_drip |
| route | `吸入(吸入)` | 1 | unknown | matched / inhalation |
| route | `嚼服(嚼服)` | 2 | unknown | unknown |
| route | `口含(口含)` | 1 | unknown | unknown |
| frequency | `qd` | 66 | matched / qd | 不变 |
| frequency | `tid` | 28 | matched / tid | 不变 |
| frequency | `bid` | 19 | matched / bid | 不变 |
| frequency | `qn` | 4 | matched / qn | 不变 |
| frequency | `st` | 2 | matched / st | 不变，事件频次不折算每日剂量 |
| frequency | `q4h` | 1 | matched / q4h | 不变 |
| frequency | `qid` | 1 | matched / qid | 不变 |
| frequency | `qw` | 1 | matched / qw | 不变 |

全部 unknown 已列出；ambiguous=0。不存在本批次其他不同类写法。`嚼服`、`口含` 在固定词表中均不识别，不能仅因左右相同就认可；对应3行继续 unknown，交 Claude 决定是否另行审核扩词表，本次未添加别名。

## 根因与最小接线

观察链：诊断反流/食管炎命中 → PPI品种在表3-1、固定频次和质量剂量可算10mg/d → `supply_days.terminology.route` 的整格 `口服(口服)` 为 unknown → `reflux_dose_policy_facts` 要求 matched/oral，直接返回 → `ppi_daily_doses=[]` → v8宿主低剂量规则未生效。v8合成用例只有单独`口服`，未覆盖真实导出格式。

旧 PPI `host_not_applicable_checks` 自带局部 route 括号解析，只服务溶媒不适用判断；该局部逻辑没有更改 supply 的术语事实，因而不能救活剂量口径。v9改为直接消费新版 matcher 冻结后的 supply route；旧内容继续保留原局部兼容行为。

依用户已明确批准的接线范围执行：已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 与能力索引、现有 owner。沿用 `ppi_review_workflow.fixed_definition` / `table_review_service` / V2 scheduler 的现有 `ppi_table_review/v1` 主轨；临床结果由 `table_review_result_contract` → `ppi_io_control.validate_io_result` 的现有本项delivery/引用校验和宿主规则产生。没有新建skill、package、规则资产或运行轨。

实时只读库存：原 skill `15a7c79a-31ae-470b-b104-13457c23c210`（PPI处方表点评，workflow），原版本 `08315622-ddac-4a20-abb6-66964d64c8cf` / `ppi-v8-20261006`，冻结来源8份、现有KB绑定8份。复用内容v8、表3-1、八文档绑定；扩展 matcher 与 v9 内容选择，不存在需要自创的平台能力。

新版匹配顺序：

1. 原整格 v1 匹配优先，已有 matched/ambiguous/broader_only/missing 结果保持语义。
2. 无整格识别时，只接受一个完整、非嵌套的 `A(B)` 或 `A（B）`，括号必须配套；两侧分别整格匹配，沿用既有大小写/宽度/空白规范化。
3. 两侧均 matched 且 concept_id 与参数timing相同，合并该概念、timing、标准映射、注射属性与来源；保留整个原始 raw_text、match_key、span。
4. 两侧均 matched 但概念或参数timing不同，返回 ambiguous（concept_id=None、recognized=False）。任一侧不匹配/仅上位/歧义，保留 unknown。尾缀、混合/嵌套括号不提取子串。

补充语义验证发现 `5/day(6/day)` 的动态grammar共用 `count_per_day` ID，次数参数不同；仅比较ID会静默采用左侧。已以新增负例实际复现 matched 错判（1 test / 1 failure，`semantic-before.log`），新规则同时核对timing参数；术前不同事件偏移同样不能合并。这是同一参数概念身份的必要判断，并未扩词表。

`match_term(..., matcher_version=...)` 将执行算法版本与词表来源分开。v2结果和供药事实的顶层 `matcher_version=whole-cell-pair/v2`；`terminology_ref` 仍是实际冻结的 v1 vocabulary ref/hash。没有伪造新的词表release/hash，也没有让旧release宣称采用新算法。未知算法版本 fail closed。

新 v9 run 在核对原结构预览 material_hash 后、写 iteration ledger 前重算所有药品供药事实，使用该材料已经选中的固定 snapshot。保存 v2 material_hash、matcher_version 和原 preview_material_hash；恢复/访问重建由 marker 选择同一算法与原词表，revalidate 校验算法与 content选择、材料hash、逐项冻结输入。模型输入、宿主判定和账本因此使用同一份结果。通用结构预览仍为原算法，v9派生发生在正式冻结边界，保留原预览一致性校验。

v9内容仅修改 content/checklist版本并增加 `terminology_matcher_version`。固定workflow prompt加入算法版本标记，确保 v9定义不会被 `definition_content_version` 错认成 v8；这不是让模型做术语归一化，术语匹配仍由宿主完成。

## 使用方与隔离影响面

| 使用方/调用 owner | 本次选择 | 影响 |
| --- | --- | --- |
| PPI v9：`ppi_review_content.apply_content_matcher` → `table_supply_days.compute_supply_days` | 显式 v2 | 仅新v9材料与该版本恢复 |
| PPI v1–v8、普通表材料：`table_prescription_material` → `compute_supply_days`；旧PPI局部route判断 | 默认 v1/原legacy | 原输入、输出形状与算法保留 |
| L7/material_blocks：`patient_record_terminology.annotate/restore`，调用链 `patient_record_facts`、`patient_record_medication_projection`、`patient_record_facts_storage` | 默认 v1 | 未迁移；固定snapshot语义保留 |
| 处方review engine：`facts.py` 的frequency/route normalization及材料匹配；`engine.py`的每日频次投影 | 默认 v1 | 未迁移 |
| 术语收集：`terminology_collection`匹配/候选检查 | 默认 v1 | 未迁移 |
| 术语管理预览：`vocabulary_admin` | 默认 v1 | 未迁移 |
| 术语发布一致性：`terminology_store._effective_payload` | 默认 v1 | release schema、hash和active pointer未改 |

未主张其他使用方应同时升级，故不需要扩展本次影响面；若要使L7或术语管理采用v2，须另行审核与版本迁移。

## 60张只读重算结果

对每张冻结输入做内存副本，使用原release与v9 matcher重算；旧对象逐张断言未改变。通过实际 `clinical_policy_facts`、`host_not_applicable_checks` 和 `validate_table_review_result` 比较宿主行为。结果校验比较使用空的合成模型checks、空deliveries及独立receipt registry，以隔离宿主确定性变化；不是第13轮真实模型结果重放，更不是第14轮模型验收。

| 指标 | 数量 |
| --- | ---: |
| route unknown → matched（全部药品） | 119行 / 60张 |
| PPI route unknown → matched | 60行 / 60张 |
| route仍unknown | 3行 |
| frequency匹配/投影变化 | 0 |
| 新增注射途径 is_injection=true | 3行 |
| 供药 gap → computed、天数由空变可算 | 11行 / 10张 |
| 剂量宿主规则 None → 合理 | 11张 |
| 其余机构policy facts变化 | 0张 |
| 溶媒等不适用维度集合变化 | 0张 |
| 离线宿主check变化 | 仅dose，11张；其他维度0张 |

供药变化属于已有route选分支解锁：支/瓶容器依据确认途径才可计算，并沿用已有注射一次性整容器向上取整规则；没有更改数学规则。新注射标记不自动判合理，也不自动跳过溶媒检查。本批次这些供药变化未传导为其他宿主结论变化。

用户指定的1/35/44/60形态：v9真实输入重算均有1个每日剂量组，实际宿主dose=合理、来源 `host_institution_reflux_dose_policy`，且有初始治疗低于标准剂量提示。42：daily dose组=0，未被宿主该规则判合理，无初始治疗提示；st虽然术语matched，timing是event，不能伪装成每日固定频次。以上只保存编号与验收布尔值，不导出处方。

## 回归与全量验证

修改前的新matcher用例实际运行：5 tests / 10 errors，均为原接口不接受 `matcher_version`，记录 `.codex-out/v9/baseline-matcher.log`。首次测试bootstrap尝试连接尚不存在的专用库返回OperationalError（未进入断言）；随后手动创建独立库再运行上述红灯，不改测试bootstrap。

最终定向：**67 tests / 21.754s，0 failures、0 errors、0 skips**，日志 `.codex-out/v9/targeted-final2.log`。覆盖真实route全部5类及全8种frequency字符串、全角括号、别名同概念、异概念、任一侧未知/歧义/仅上位、整格别名优先、混合/嵌套/尾缀边界；真实写法放入合成处方的宿主dose提示、st/注射/未知排除；旧v8/S1/run3；v9实际PG导入编译、预览hash→冻结→原算法来源重建→恢复、算法漂移拒绝；既有六并发、取消、额度与持久化隔离回归。

参数冲突修正后，主动中止此前已加载旧代码的全量进程（`full.log`，KeyboardInterrupt）；其结果不计入最终成绩。重新创建同一专用库，从最终代码重跑全量。

最终全量：**12,446 tests / 458.429s，0 failures、0 errors、114 skips（12,332执行通过）**。日志 `.codex-out/v9/full-final.log`，精确汇总 `.codex-out/v9/full-final-summary.json`。本次新增25项测试；v9定向与PG用例均实际执行、无新增skip。最终source/test哈希与全量启动前一致，证据 `.codex-out/v9/code-hashes.json`。

| 既有跳过原因组 | 数量 |
| --- | ---: |
| 专项PG/DB opt-in、temp-table或专用fixture未启用 | 61 |
| 仓库外真实/历史样本、模型capture或可选L7快照缺失 | 37 |
| 已退役Python Default Agent / 直接Skill工具契约 | 12 |
| 沙箱不能读取OS ps lstart | 2 |
| Docker sandbox smoke未启用 | 1 |
| 未提供编译后的Node review projector | 1 |

隔离报告记录6721次数据库连接，目标全部为 `ppi_v9_20261006_test`；network guard拒绝记录0。已执行 `DROP DATABASE ppi_v9_20261006_test`，再查 `pg_database` 剩余数量0；删除前连接数量0。清理证据 `.codex-out/v9/cleanup.json`。本任务pycache/tmp已删除；保留聚合审计、日志、元数据及原 `.codex-out/codex.log`、`prompt.md`。最终 `git diff --check` 通过，index未改。

执行命令（backend cwd）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TMPDIR="$PWD/../.codex-out/v9/tmp" \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_v9_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/../.codex-out/v9/isolation-full-final" \
PYTHONPYCACHEPREFIX="$PWD/../.codex-out/v9/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

测试bootstrap在应用导入前设置测试模式，跳过 `.env`，mock模型、私有Redis与网络/DB隔离。`ALLOW_UNSAFE_REPO_STORAGE` 仅用于本次测试的仓库内 `.codex-out` 临时目录，未改生产配置。只读审计在应用导入前设置 `YXDP2_TEST_MODE` / builtins测试标记，避免配置模块读取 `.env`；没有启动测试bootstrap到生产库。

证据均在 `.codex-out/v9/`：`baseline-forms.json`、`inventory.json`、`real-impact.json`、`full-final-summary.json`、`cleanup.json`、只读聚合审计脚本 `audit_real.py`、测试日志与隔离报告。无仓库副本，无PHI回归fixture。旧v8测试仅将“未知未来版本”断言从v9调整到v10，没有删旧行为断言。

## Claude第14轮交接

导入脚本支持显式 `--content-version v9`，新标签 `ppi-v9-20261006`，默认仍为v7；必须显式选择v9。使用原workflow ID `15a7c79a-31ae-470b-b104-13457c23c210` 的 `--skill-id` 与原八文档 `--doc-id` 创建新版本，默认六并发。独立测试库的v9草稿导入/编译已验证；本次未在生产导入或发布。

Claude需核对第14轮正式冻结输入中的matcher_version=v2、route matched、dose命中与提示，并复核新增注射标记/供药计算的临床输出。`嚼服(嚼服)`2行和`口含(口含)`1行继续unknown，由Claude决定是否需要另立审核词表任务。

Now：根因matcher、v9限定选用与冻结恢复、真实摸底/重算、回归、导入支持、独立库全量与清理。

Later：第14轮真实生成模型/药师验收；未识别基础词的人工术语审核；生产导入/发布按既有授权。

Not needed：扩词特判、L7迁移、公共release变更、新服务/规则平台/DB表、UI改造、全局模型变更、额外大基准。

READY
