# fix13 离线重放与最终轮交接

规则22。最终只保留横表日计数及字面日期摘录两项修复，未改模型prompt、输入分组、覆盖门禁或fix11否定/疑似规则。检验碎片实验在指定录制中无新增，已删除该实验生产代码。

## 离线结果

|样例|规则21事实|规则22事实|新增|原有事实/属性/来源减少或变化|录制命中|缺失请求/未重放单元|
|---|---:|---:|---:|---:|---:|---:|
|s1|630|630|0|0|196|0/0|
|s4|1362|1373|11|0|366|0/0|
|s5|527|546|19|0|218|0/0|

逐条比较完整事实（仅排除易变occurrence_id），不是只看总量。基线与fix12导出字段及来源多重集一致。三样例请求task及两个哈希的顺序完全一致。原有assertion事实19/8/9条完整保留；来源发布复验835/1714/745条，无错误。来源复验在跨文书身份合并前进行。

新增30条均能按页+维度+全部gold字段值精确匹配本批次missed，旧判定均gold_correct，详见 `selected-ledger.json` 和 `MISSED.md`。这不代替新的真实运行/判定，不将1–2个百分点的随机波动计为效果。

|页|新增维度|精确影响|
|---|---|---|
|s4 p64|basic_info 11|手术后天数5、住院天数6；日期逐格取原文，0保留，空白不填。|
|s5 p35|basic_info 7；vital_sign 5|住院天数1–7；大便次数在30/02/03/04四个日期；体重9.4 Kg在02。|
|s5 p36|basic_info 7|住院天数8–14；日期表头/小时轴错位，完整等宽日值行按唯一顺序绑定，保留needs_review。|
|s1全部；其余页|新增0|所有旧事实、属性、质量、来源不变。|

## 可复现命令（无模型/数据库/网络）

工作目录为本工作树；虚拟环境使用主工作树已安装依赖。offline.py和run_tests.py拒绝.env读取、网络连接/端口绑定及libpq数据库连接；测试脚本还拦截服务启动。原文重放中间数据仅在`/tmp/prp-fix13-{before,after}-{s1,s4,s5}.json`。

```bash
PYTHONPYCACHEPREFIX=/tmp/prp-fix13-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix13/offline.py before
PYTHONPYCACHEPREFIX=/tmp/prp-fix13-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix13/offline.py after
PYTHONPYCACHEPREFIX=/tmp/prp-fix13-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix13/compare.py
python3 tasks/patient-record-platform/evidence/m4-fix13/diagnose.py
python3 tasks/patient-record-platform/evidence/m4-fix13/selected.py
```

before固定加载`6096f03bf8ff93b95a42fd1b4b9ae17217490b08`的patient_record_facts.py和patient_record_fact_horizontal.py，不将当前规则冒充基线；其他生产依赖未修改。

## 测试证据

- `tests-before.log`：最初两类实验先运行5项，3失败、1错误、1通过。该日志包含后来删除的检验补充实验，不冒充最终保留测试。
- `tests-excerpt-before.log`：新增日期摘录回归在冻结规则21上运行1项，失败（30日期的大便次数缺失）。仅内存加载基线，没有回退工作区。
- `tests-targeted.log`：fix13、fix11、fix12共42项通过。最终保留5个fix13测试，含真实脱敏表、日计数、5条日期摘录、错误值/日期发布拒绝、0/空格/跨日/跨行/缺格/等宽约束。
- `tests-module.log`：336项，1个失败为旧RULESET=21断言；已随版本22更新该断言。
- `tests-module-final.log`：336项，`OK (skipped=26)`，125.107秒。跳过原因是任务禁止数据库连接；setUpClass跳过与单项跳过混合，不能据336-26推断精确通过方法数。
- 现有损坏PDF负例输出MuPDF告警，最终无失败/错误。`git diff --check`通过。

最终整模块命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/prp-fix13-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix13/run_tests.py discover -s backend/tests/unit -p 'test_patient_record*.py' -v
```

本环境禁止连接和绑定端口，没有将依赖数据库/服务/端口的集成验证算作通过。Claude须在后续获准的测试环境补跑日志中跳过的病历模块测试；本轮不启停服务。

## 真实最终验收交接（本轮未执行）

保留既有qwen3.8-27b病历路由及所有模型政策，不改模型或端点。先核对版本、ready状态、原parse_run_id及旧generation；规则应为22，不重做PDF/OCR。只有在后续真实运行获准时，按现有patient_record_facts_storage CLI对同一s1/s4/s5版本生成新批次，启用既有calls.jsonl录制。使用新的 `evaluation/system-facts-fix13/` 导出，保留fix12，并以既有score_m4.py电子版口径评分。

旧判定必须重新按页+维度+全部字段值关联，禁止复用跨版本id。记录原始及判定后分子/分母、字段错误数、generation、规则版本、调用数与耗时；保留未判定项，不直接当gold_correct。核对本轮30条的原文格子和日期，同时核对s4猫抓病“不排除”、PCIA“不用”、s5脑性瘫痪“暂排除”等否定/计划/疑似语义。

这是最后一轮。当前未调用真实模型，因此不声称真实召回率/字段准确率达标。即使把30条全部视为新增召回，按用户给出的旧分子分母仅算术投影为s1 486/529、s4 875/1101、s5 336/457，仍远低于95%；此算术不是正式重评分。**第三层内容验收 NOT READY；本轮后仍未达95%/98%，暂停验收，不自动进入第三轮。**
