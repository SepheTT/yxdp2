# PPI assertion gate 修复报告

目标：消除理由词法检查对正确 PPI 结论的误伤，保留可核查提示。验收：五轮 300 项只读重放，16 轮序号 37/44 恢复；全量后端独立库 0 failure/0 error，结束 drop。

起始 HEAD `8f70521132c050a5c7a5407f95dac79cc1dd8f02`，分支 `fix/ppi-assertion-gate`，worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-assertgate`。起始仅有用户已有 `.codex-out/`，未改其旧文件。该 HEAD 是当前 origin/main 的祖先；未 rebase、提交、推送、发布或重启服务。

## 两例触发证据

只列目录 token、原因码和子句位置，不展示患者原文。子句位置为旧实现按句号/分号/换行/逗号切分后的 **0-based** 索引，reason/recommendation 分别说明。证据来自数据库冻结处方、完整保存模型响应和最终结果；标签不是匹配正确性的证据。

|轮次/序号（item_index）|维度|触发子句|实际 token|原因码|因果链|
|---|---|---|---|---|---|
|16/44（43）|gastroprotection|reason #3；一般风险因素列举|`class:NSAID`|`asserted_drug_absent_from_prescription` / `risk_factor_list_not_assertion`|无主语“联用”在子句中间也可命中，后缀整段的类别列举被当成本处方事实。糖皮质激素类别本来已由宿主识别，并非触发 token；另一子句的否定既未触发，也不能修正这个跨范围断言。|
|16/37（36）|duration|reason #0；明确诊断陈述|`慢性胃炎`|`asserted_diagnosis_absent_from_prescription` / `uncertainty_modifier_shadow`|原诊断完整带修饰词被加入词典；“最长词优先”让完整原词遮住疾病身份。v7+ 宿主已将不确定诊断视为确诊，出口却仍比较原始词，造成两层事实不一致。没有“慢性病范畴”触发 token。|

## 五轮逐条人工分类

单位为 run × item_index × check_key，同一维度多个 token 计一次，共 25 次；token 对共 28 个。25 次均为误伤，命中内真编造 0，精度 **0/25 = 0%**。其中 7 个维度的原因码进入 gap_reasons，精度 **0/7 = 0%**；6 个维度原模型“合理”被实际降级，另 1 个原模型本就“需人工”。另外 18 次只进入宿主草案审计，结论未被降级。

五轮使用相同 60 张处方和各轮保存响应，并非 300 张独立处方。没有做未命中断言的全面漏检研究，不能据此计算召回率或声称所有理由都无编造。人工判定针对实际触发的每个 token，核对其是否为本处方肯定事实及宿主归一化事实是否已有该身份。

分类原因码：

- `uncertainty_modifier_shadow`：可疑/疑问修饰造成疾病身份被长词遮蔽；宿主 v7+ 视为确诊。
- `diagnosis_modifier_shadow`：并发症/分级修饰遮蔽目录疾病词。
- `avoidance_not_assertion`：“避免联用”的论述不是记录当前使用。
- `question_not_assertion`：“核实是否使用”的建议不是肯定事实。
- `risk_factor_list_not_assertion`：一般风险因素列举不是本处方事实。

|轮次|序号 / index|维度|旧触发 token|旧子句|人工判定 / 原因码|旧结论处理|
|---|---|---|---|---|---|---|
|12|6 / 5|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|12|31 / 30|indication|`胃食管反流病`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|12|37 / 36|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|13|6 / 5|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|13|11 / 10|drug_choice|`drug:奥美拉唑, drug:艾司奥美拉唑`|reason #1|误伤 / `avoidance_not_assertion`|合理→需人工|
|13|22 / 21|drug_choice|`drug:奥美拉唑, drug:艾司奥美拉唑`|reason #1|误伤 / `avoidance_not_assertion`|合理→需人工|
|13|31 / 30|indication|`胃食管反流病`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|13|37 / 36|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|13|45 / 44|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|14|6 / 5|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|14|19 / 18|duration|`糖尿病, 高血压`|reason #4|误伤 / `diagnosis_modifier_shadow`|合理→需人工|
|14|31 / 30|indication|`胃食管反流病`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|14|37 / 36|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|14|45 / 44|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|15|6 / 5|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|15|25 / 24|gastroprotection|`class:NSAID`|recommendation #13|误伤 / `question_not_assertion`|原模型已需人工；叠加原因码|
|15|31 / 30|indication|`胃食管反流病`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|15|37 / 36|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|15|37 / 36|duration|`慢性胃炎`|reason #4|误伤 / `uncertainty_modifier_shadow`|合理→需人工|
|16|6 / 5|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|16|31 / 30|indication|`胃食管反流病`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|16|37 / 36|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|
|16|37 / 36|duration|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|合理→需人工|
|16|44 / 43|gastroprotection|`class:NSAID`|reason #3|误伤 / `risk_factor_list_not_assertion`|合理→需人工|
|16|45 / 44|indication|`慢性胃炎`|reason #0|误伤 / `uncertainty_modifier_shadow`|宿主草案覆盖；未降级|

分类计数：`avoidance_not_assertion` 2；`diagnosis_modifier_shadow` 1；`question_not_assertion` 1；`risk_factor_list_not_assertion` 1；`uncertainty_modifier_shadow` 20。

## 修复与惩罚决定

`backend/app/services/ppi_io_control.py`：

1. 诊断比较使用本轮 `clinical_policy_facts` 的确定/疾病/症状事实，复用宿主对不确定和否定的处理；不再把完整原始诊断加入词典遮蔽疾病名。目录疾病身份仍按原有同义概念匹配，不把不同溃疡类型合为一个诊断。
2. 药物类别继续通过 `prescription_drug_classes` 映射具体处方药；具体药名用既有 PPI vocabulary、drug master 的通用名、同义名、商品名。统一匹配坐标，保留英文词边界并容忍中文词内空格。仅采用已收录别名，不新造药名/药物分类。
3. 只检查 reason 的当前处方事实断言；无主语“联用”必须在子句起始。避免、核实、是否和 recommendation 不作为肯定断言；转折/否定连接切开作用域，防止另一子句的否定吞掉前面的肯定事实。
4. 检查保留 `model_fact_conflicts` 和目录 token 明细 `fact_conflict_notes`，对仍命中的非宿主维度，在 reason 追加“附注提示（理由中提及处方未见的X）”。该检查不再写 gap_reasons，也不改变 verdict/assessability。可见提示用目录临床名称，不暴露内部疾病概念 ID。宿主已覆盖的模型理由只作审计，不把其未采用理由的提示加到宿主理由中。

决定：**把该词法检查改成附注提示，取消自动整维度降级**。25 次检测/7 个 gap 均不是真编造，修正匹配后五轮剩余命中 0；此时修后精度为 **不可计算（0/0）**，不能写 100%。没有证据证明这个检查能够高精度识别危险的肯定编造，不能拿关键词命中替代临床结论的证据。合成回归仍证明明确缺失药物/诊断能提示药师，但不会据此否决结论。

宿主确定性临床规则、宿主不适用判断、当前处方/当前 run 的交付来源校验、不合理结论的有效依据要求、模型本就需人工和缺失维度仍按原路径处理。v1/v2 不经过此 IO 出口。没有修改 skill 定义、机构内容版本、模型路由、全局规则、前端或数据库记录。

## 离线重放

原始保存输出及冻结输入来自 `workflow_v2_iteration_items`，对应 run 的冻结 document/parse scopes 来自 `general_runs.inputs_json`。数据库连接强制 `default_transaction_read_only=on`。全部 300 项有完整未截断响应；序号与 item_index + 1 的映射逐项核对 300/300 成立。

比较口径：同一当前依赖与内容版本，分别用冻结 HEAD 的整个 ppi_io_control 模块和修改后模块处理同一保存响应。引用身份优先复用保存 basis；未引用的交付段落必须在冻结 document/parse 内精确匹配唯一保留 chunk。全部交付身份均已解析，不进行新检索、mint 或写库。原文只在内存，不写重放产物。

|轮次|内容版本|run_id|维度命中 修前→修后|gap 维度 修前→修后|人工降级恢复维度|
|---|---|---|---|---|---|
|12|v7|`2c9a520a-0257-40ce-a794-c67aff90206e`|3→0|0→0|无|
|13|v8|`2c01e732-27b0-4e69-9f00-1835032dc01a`|6→0|2→0|11:drug_choice、22:drug_choice|
|14|v9|`45c977d7-4e62-4d4e-950a-05fc56b545a1`|5→0|1→0|19:duration|
|15|v10|`22681360-95af-4f41-aa06-5244226e1d4d`|5→0|2→0|37:duration|
|16|v10|`9d8064bd-b540-476b-b913-f1871be3b784`|6→0|2→0|37:duration、44:gastroprotection|

15/25 的 gastroprotection 仍保留原模型需人工；只删除错误原因码。18 个宿主覆盖的模型冲突审计也消失。

整处方分布（合理 / 不合理 / 需人工）：

|轮次|原数据库保存结果|当前基线重放（修前）|本次修后|本次整处方变化|
|---|---|---|---|---|
|12|32 / 22 / 6|32 / 22 / 6|32 / 22 / 6|无|
|13|29 / 21 / 10|29 / 21 / 10|29 / 21 / 10|无|
|14|30 / 21 / 9|30 / 21 / 9|30 / 21 / 9|无|
|15|31 / 19 / 10|31 / 21 / 8|32 / 21 / 7|37：需人工→合理|
|16|31 / 23 / 6|31 / 23 / 6|33 / 23 / 4|37、44：需人工→合理|

16/37：duration 需人工→合理，整处方需人工→合理；16/44：gastroprotection 需人工→合理，整处方需人工→合理。15/37 同样恢复。13/11、13/22 的 drug_choice 恢复，但其他维度使整处方仍为不合理；14/19 的 duration 恢复，但其他人工维度仍保留。

### 历史结果与基线差异单列

第 12/13/14/16 轮各 60/60 项复现保存的 verdict、assessability、gap 和 model_fact_conflicts。第 15 轮为 56/60：序号 14/34/36/46 的 indication 原保存 `依据未核实` / `invalid_basis_ignored`，当前基线用既有 #679 的 `ordered_fragments` 认可同 source 的摘引，重放为不合理。14/34 整处方本就不合理；36/46 整处方需人工→不合理。**这 4 维度和 2 整处方变化不是本次修复收益**，修前/修后对照固定同一摘引逻辑，不改动摘引匹配函数。

重放命令（只读，不需 .env 或模型）：
```bash
PYTHONDONTWRITEBYTECODE=1 \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/replay_ppi_assertion_gate.py \
  --base-sha 8f70521132c050a5c7a5407f95dac79cc1dd8f02 \
  --output .codex-out/assertion-gate/replay.json
```

产物 `.codex-out/assertion-gate/audit-before.json`、`replay.json`、`replay-summary.json`：仅 run/index/维度、目录 token、原因码、分类与计数。人工判定表是上述逐条核对的结果，不是自动模型打分。

## 测试和清理

定向回归实际执行 **43 项，0 failure / 0 error**（`.codex-out/assertion-gate/focused.log`）。新增 13 个合成用例覆盖类别/具体药区分、目录同义名/商品名、英文边界与空格、风险列表、避免/是否/建议、v7+ 不确定及否定诊断、分级/并发症、多个诊断、跨子句作用域、附注不改两类 verdict、依据门保留、模型不能伪造宿主提示、宿主草案/不适用优先及原模型人工保留。旧 IO 测试仅调整该检查的预期惩罚方式。

首轮全量实际执行 12,506 项，484.249 秒：1 failure / 0 error / 114 skip（`full.log`）。唯一失败是既有 `PatientReportSavingPG.test_queued_save_reopen_success_and_failed`：`assertNotIn('999', output)` 把随机版本 UUID 中的 `999` 当作未核实药物剂量泄漏，实际命中只在页面 URL 的 UUID 内。测试文件与本任务生产代码无关联，未修改测试、固定 UUID、过滤用例或绕过断言。该用例单独复核 1 项、1.654 秒通过（`flaky-recheck.log`）；因有明确随机失败原因，随后对冻结文件重新完整 discover，最终全量实际执行 **12,506 项，483.356 秒，0 failure / 0 error / 114 既有 skip**（`full-final.log`），进程退出码 0。没有为变绿增加 skip 或缩小 discover 范围。

独立库 `ppi_assertion_gate_20261006_test`，复用现有测试隔离的私有 Redis、mock 路由和网络/数据库 guard。临时文件全部位于本 worktree `.codex-out/assertion-gate/`。早期依据旧报告询问仓库外目录例外；实际本轮全量的路径安全测试已支持 worktree 临时目录，无需该例外，也没有使用仓库外临时目录。

全量命令（从本 worktree 的 `backend/`）：
```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_assertion_gate_20261006_test \
TMPDIR="$PWD/../.codex-out/assertion-gate/tmp" \
PYTHONDONTWRITEBYTECODE=1 YXDP2_TEST_MODE=1 \
JWT_SECRET=offline-assertion ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_ISOLATION_REPORT_DIR="$PWD/../.codex-out/assertion-gate/full-final-isolation" \
PYTHONPATH="$PWD" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py'
```
`ALLOW_UNSAFE_REPO_STORAGE=true` 仅允许本任务可删除的合成测试 storage 在指定临时目录，不改变产品配置。

清理已完成：确认 0 活动连接后 drop 独立库 `ppi_assertion_gate_20261006_test`，再次查询 pg_database 确认不存在；本任务合成 `tmp/` 和临时诊断脚本已删除，保留无患者原文的重放统计、人工分类、日志和隔离证据。最终全量 6900 次数据库连接记录仅指向本任务独立库，所有实现/测试/重放脚本 hash 与全量启动前一致（`code-hashes.json`、`cleanup.json`）。没有读取本地 .env、调用真实生成模型、打印患者原文或导出仓库副本。

## 范围

Now：本词法检测和惩罚修复、五轮重放、比例适当回归、全量验收。
Later：若有明确危险编造样本，再在独立任务中评估“高置信肯定事实冲突”的拦截精度；既有随机 UUID 子串断言可另行改为针对实际未核实事实值的检查。
Not needed：再加事实编号/摘引格式门、泛化语义验证平台、新模型/新服务、重跑真实生成、修改历史结果。

原完成条件均已达成：25 个误伤维度命中消除；37/44 维度与整处方恢复；全量 0 failure/0 error；独立库已 drop。

READY
