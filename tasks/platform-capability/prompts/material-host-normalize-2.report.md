# #696 宿主规范化漏网补齐

工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-normalize2`；分支：`fix/material-host-normalize-2`；基线：`afcbd3109`（含 #696）。日期：2026-10-06。未提交、推送、合并、部署或重启服务。

## 冻结目标与原因链

只修复完整冻结用药清单中没有已确认范围内药物时，依赖用药对象的检查说明仍被计成问题，以及维生素 D 的类别漏判。验收：1223249 两轮均 0 问题，摘要保留无对象说明和待确认后重查提示；1238805 每轮原问题内容及问题台账不变；1217263 两轮完成；全量后端独立空库 0 failures/errors，结束 drop。

真实父批次：`be6fabf7-9c68-47d7-ad78-a5283d74df75`、`9f29212b-5582-4325-b7ec-4bc8f2727baf`。Skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`，版本：`fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`。从 `encounter_identifiers` 的确认身份记录核对病案号与冻结 encounter/version；同一病案两轮 generation 相同。

- #696 已允许类别待确认与无对象摘要并存。这次直接阻断转换的原因是：`_issue_drug_entries()` 将引用任何药物事实视为有检查对象，甚至一个 medication 维度事实会关联整个用药清单；因此范围外药物和待确认药物也阻止摘要转换。
- `_no_object_issue()` 对所有推理文本中的“但”分句保守拒绝，误把清单/类别解释当成复合临床问题；“未识别到”中的“到”、手术关键时间缺失、术中追加及疗程检查类型也未覆盖。
- 维生素 D 不只是大小写问题：现有 `drug_classes.json` / `drug_master.json` 没有其 vitamin 类别映射；药名表的 `Other` 不是药理类别，宿主正确地不据此排除。另外剂型剥离未覆盖“滴剂”。

## 修改与安全边界

### 无对象检查说明进入摘要

- 结构前提仍为明确需求类别、完整冻结全住院清单、台账 ID 集合与清单一致、宿主确定 `in_scope_count=0`。`class_confirmation_required` 不阻止转换。
- 同时要求全台账处置为不适用或类别待确认，且没有临床已查、未查或问题维度。类别资产是部分覆盖，不能把 `checked` / `partial_checked` / `issue:Ix` / 真实 `not_checked` 当成无检查对象。1238805 的真实用药判断由这一结构边界保留。
- 问题分类继续正向判定无需求药物对象，或“缺少某依赖事实 → 无法核对某用药检查项”的关系；新增手术时间信息与时机、追加、疗程关系，并记录 `reason_classification.check_types`。没有建立问题文本黑名单，不按描述相似性批量删除。原有漏用、有用药指征和复合临床指控保护保留；推理中的转折解释不再单独否决已经识别的问题类型。
- 引用关联按 `fact_ids`、正文 fact token、药物事实维度/药名字段、准确 `m_<entry_id>` 及既有分批重绑定 ID 解析。引用范围外或待确认药物不自动成为范围内对象；未解析事实、未知药物关联、真实临床台账或维度不能免掉。
- 完整 issue 连同四段文字、事实 ID、依据引用、证据状态进入 `summary_notes[].issue`；保留引用药物 IDs。既有报告渲染与 audit 同步仍执行，不增加问题数。剩余问题编号、依据状态和未核实计数继续由原规范化机制处理。
- 即使模型未生成问题，存在待确认药物时 `scope_summary.text` 也显示：**“若下列待确认药物属于抗菌药物/需求范围，需重新检查”**；结构中附待确认 entry IDs，报告随后列出待确认药物。提示不宣称这些药已经确定范围外。

### 维生素 D 与中成药

- 在 `scope.py` 的宿主范围词典 `SCOPE_CLASS_NAMES` 中补充唯一明确映射 `vitamin → 维生素D`，沿用 `assets()` 的准确名称匹配，保存来源 `material_blocks.scope:SCOPE_CLASS_NAMES.vitamin`；不把 `Other` 整组映射成 vitamin，也不凭名称前缀推断类别。共享临床词典、导航药名资产及 Skill 包均保持原样。
- 药名与词典键统一 NFKC、空白和大小写规范化；剂型剥离增加“滴剂”。`维生素D`、`维生素 D`、`维生素Ｄ`、`维生素D滴剂` 对抗菌药物需求判范围外，对维生素需求判范围内。复方、括号内其他成分及未知类似物仍不自动排除。
- 当前 scope vocabulary 有 `traditional`（中成药/中药制剂），但两份现有临床类别词典均没有痰热清注射液、金振口服液、槐杞黄颗粒（还尔金）的可用类别映射。前两种在药名表中的收录不证明类别；后者也未取得可用类别映射。本次不凭药名新增中成药类别断言，继续保留冻结第二轮的待确认条目。
- 痰热清涉及药师是否将清热解毒中成药纳入抗感染检查的范围解释争议，保守保留“需确认类别”，不强制改成不适用。若已确认需求严格只含抗菌药物，药师确认其为中成药后可排除；若药师确认纳入实际需求范围，按摘要提示重新检查。
- 1223249 第一轮待确认仍只有天可；第二轮由 5 条变为 4 条：金振口服液、痰热清注射液、槐杞黄颗粒（还尔金）、天可。只有维生素 D 转为宿主确定范围外。

## 两轮冻结离线重放

| 病案号 / 轮次 | 子 run | 修前 | 修后 |
|---|---|---|---|
| 1238805 / 1 | `a05fa8b8-5fc0-4292-b06b-dd8fe9ad531a` | 4 问题，partial | 4 问题，完整问题对象及问题台账哈希不变 |
| 1217263 / 1 | `a8ffd739-cc0e-4f1c-8d9d-07e0e6ddb7b5` | 0 问题，completed | 同前；3 条类别待确认 |
| 1223249 / 1 | `0acbeb50-8214-4a35-9fed-940b000d5608` | 0 问题，completed | 同前；摘要显示 0 已确认对象及确认后重查提示，1 条待确认 |
| 1238805 / 2 | `24e68c84-d86f-441e-90e2-2c3b8203f3f2` | 5 问题，partial | 5 问题，完整问题对象及问题台账哈希不变 |
| 1217263 / 2 | `90d6312c-377f-4c64-8b84-79443919d83e` | 0 问题，completed | 同前；21 条不适用 |
| 1223249 / 2 | `42c0a298-f9d4-4755-be68-f3c34ffe4fa9` | 4 问题，completed；5 条待确认 | 0 问题 + 4 完整摘要说明，completed；4 条待确认 |

第二轮 1223249 的 4 条摘要分类为 2 条无对象、2 条依赖检查缺口。摘要 issue 列表的 SHA-256 为 `294bd8e37562332f79081972f0339736220797eb1056245f162aa3acc7492503`，与修前重放完整 issues 列表完全相同，证明未丢失问题内容、引用及证据元数据。摘要与 audit 相同、报告可见，待确认后重查提示可见。

1238805 第二轮冻结结果本来就是 5 个问题，不能以先前批次的 4 个问题为本轮验收。两轮分别保持 4、5 个；修前/修后完整 `issues` 和问题台账/维度 SHA-256 相同，与生产保存对象的四段临床内容及事实 IDs 一致。重新执行引用 gate 所生成的宿主元数据不宣称与生产保存对象逐字节相同。

使用既有 `scripts/dev/replay-material-scope.py`：只读 `REPEATABLE READ READ ONLY` 冻结生产输入，重放恢复录制草稿、事实 generation、药物投影、交付事实和原文 ranges、KB receipts，继续执行实际引用/交付 gate、L7 修复、宿主注解和分批合并。6 个子 run 共 10 次录制交付。重放时网络与数据库连接均被拒绝，不调用真实生成模型。所有冻结文件 hash 修前/修后相同，6 项验收全部通过。

私有证据：`.codex-out/normalize2/frozen/`、`identity.json`、`before.json`、`after-final.json`、`receipts.json`、`acceptance.json`。输入文件权限 0600，未把患者原文写入报告或打印到工具输出。没有读取 `.env`，没有导出仓库副本；私有输入、脚本、缓存、日志与临时存储均位于本次 `.codex-out/normalize2/`，未改动原有 `.codex-out` 内容。

```bash
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
PYTHONPYCACHEPREFIX="$PWD/.codex-out/normalize2/pycache" "$PY" \
  scripts/dev/replay-material-scope.py --folder .codex-out/normalize2/frozen \
  > .codex-out/normalize2/recheck.json
```

## 后端验证

生产修改前执行新增回归：17 项，20 个失败断言/子用例，独立库已 drop。首次测试启动因仓库内临时存储保护拒绝而失败，不计为功能复现；随后只对明确一次性测试目录设置 `ALLOW_UNSAFE_REPO_STORAGE=true`，未修改生产配置。定向回归 41 项、0 failures/errors；随后增加未知 raw 药物字段的保守边界，由最终全量覆盖。

首轮全量 12,712 项，2 failures、0 errors、114 skipped，534.950 秒。失败均为 PPI 包的共享临床词典与内置 fallback 必须一致；新增 vitamin 项触发了资产一致性约束。撤回本任务的共享词典改动；另核实药名导航资产的内容 hash 参与冻结用药 ID，修改分类分组也会使冻结投影漂移，未采用。因此最终唯一明确分类映射限定在宿主范围词典，既不改变包也不改变用药 ID。首轮库已 drop；失败证据保留在 `full/`，不算作最终通过证据。

最终定向回归（`targeted_frozen/`）：72 项、0 failures/errors，2.307 秒，覆盖本次范围/引用边界以及首轮失败的两个 PPI 包一致性套件；独立库已 drop。最终分类映射与导航资产恢复后，6 个冻结子 run 再次重放并通过完整验收，记录在 `after-final.json`、`receipts.json`、`acceptance.json`。

**最终全量后端：12,712 项，0 failures、0 errors、114 skipped（实际执行 12,598 项），543.674 秒，退出码 0。** 从全新空库 `normalize2_full_final_1791276577776747000_test` 初始化执行，结束已 drop。维护库只读查询确认本任务创建的全部 7 个测试库均不存在。测试前、测试后和交付时的 6 个逻辑/测试/资产/重放文件 hash 相同；包含保持原样的共享临床词典和药名导航资产。连接日志只有最终独立库，非本地网络尝试日志 0 字节；`git diff --check` 通过。

最终测试证据：`.codex-out/normalize2/full_final/suite.log`、`full_final/verification.json`、`full_final/isolation/`、`final-verification.json`。首轮失败结果完整保留，不拼接为最终通过证据。所有生产逻辑在最终全量期间保持冻结；交付只有 `scope.py`、`test_material_host_normalize.py` 和本报告，未改动 Skill 文件或持久化运行数据。

```bash
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
PYTHONPYCACHEPREFIX="$PWD/.codex-out/normalize2/pycache" "$PY" \
  .codex-out/normalize2/validate-replay.py
# 新标签必须尚不存在；wrapper 新建独立空库并在 finally 中 drop。
PYTHONPYCACHEPREFIX="$PWD/.codex-out/normalize2/pycache" "$PY" \
  .codex-out/normalize2/run-suite.py full_recheck \
  discover -s backend/tests -p 'test_*.py'
```

离线验证只证明这些冻结输出及后端测试的宿主行为，不证明新的模型输出或药师临床认可。Now：本次规范化、最小类别映射、冻结重放与独立库测试。Later：另行授权后的部署和真实生成复验、药师类别确认。Not needed：修改 Skill、模型路由、预算、并发、服务、UI 或扩充整套药品词典。

READY
