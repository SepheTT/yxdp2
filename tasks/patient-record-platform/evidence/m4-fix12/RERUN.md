# fix12真实重跑交接（本轮未调用模型）

## 结论边界

实现规则21，仅补充**已通过模型覆盖与证据门禁的聚合事实**的原文子项。未改prompt、工作项、全局模型策略或原有门禁；矩阵增加更严格的阶段列绑定。原聚合事实保留，不能把聚合与子项都算成额外召回。

这是“再修两轮最大缺口”的第1轮。真实召回、字段准确率必须由以下真实新批次及重新对应的判定确定；两轮后仍未达电子版召回95%、字段准确98%，暂停第三层内容验收，不自动启动第3轮。

## 离线复现（不连接数据库/网络）

工作目录仍为本工作树，Python使用主工作树已安装的虚拟环境。脚本拒读.env、拒绝网络连接/绑定端口，并拦截libpq连接。原文中间文件仅存`/tmp/prp-fix12-{before,after}-{s1,s4,s5}.json`。

```bash
PYTHONPYCACHEPREFIX=/tmp/prp-fix12-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix12/offline.py before
PYTHONPYCACHEPREFIX=/tmp/prp-fix12-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix12/offline.py after
PYTHONPYCACHEPREFIX=/tmp/prp-fix12-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix12/compare.py
python3 tasks/patient-record-platform/evidence/m4-fix12/diagnose.py
```

before明确加载 `e53a9b1dd26aa65118a83727f7fa117e5d77d654` 的规则20入口，不把当前代码冒充基线。其余已有生产依赖在fix12中未修改。比较中：原有完整事实（除易变occurrence_id）逐条/逐源/逐属性不变；基线还与fix11导出进行字段及来源多重集核对；调用任务与两个哈希的**顺序**完全一致。源片段的发布重验在身份跨文书合并前逐条执行，不能拿已合并多文书身份当作单文书候选重验。

|样例|fix11离线事实|fix12离线事实|旧事实减少/变化|请求命中|请求缺失|
|---|---:|---:|---:|---:|---:|
|s1|642|642|0|211|0|
|s4|1259|1378|0|378|0|
|s5|455|455|0|237|0|

原有assertion事实19/11/9条全部完整保留，其余事实的quality、combination_unclear等也逐条比较。来源重验850/1713/651条（身份合并前，包含子项）全部通过；新增共119条，不宣称为新增119条召回。

## 预期影响页和维度

|样例/页|维度|可预期变化|核查重点|
|---|---|---|---|
|s4 p4、p6、p12|lab_result|每页新增9个列表成员，共27条|血生化/血沉/PCT/支原体抗体，以及痰液T-NGS/T-spot/凝血功能/免疫球蛋白/ANA。原文明确“均正常”；跨物理行的字段要保留所有片段，结果不能借用同段前面的另一个“正常”。|
|s4 p62|basic_info|23个项目×4个非空时点=92条子项；其中原missed69条对应3个后续时点|检查行号、值列、phase表头列；空的术中添加列不得填0。23个起始时点原评分已计入，不能再次算召回增益。组合名称是原行名+阶段的显示标签，不是凭空测量值；保留needs_review。|
|s1全部；s5全部|所有维度|本次录制中新增0、旧事实变化0|防止泛化规则误拆别的表；尤其否定、计划、疑似与来源不可退化。|

上述96条是**结构覆盖目标，不是预先认定96条评分转正**。例如p4痰液T-NGS等原聚合事实没有报告日期，本轮不从旁文补日期；评分若要求时间一致仍可能missed。s5基本信息本轮已逐条诊断，但没有归入96条最大确定性成因，预期不改善。

规则来源/适用范围：不使用器械名或检验项目词表。矩阵采用印刷行名与以“前/后”结尾的唯一时点标题，只接收整数且与原聚合值一致的完整组，支持单组和并排组；列映射随事实保存，并在发布重验时重新校验。检验只解析已接受lab_result的顿号成员及原文“均+正常/阴性/阳性/未见异常”四种共同定性谓词；这是闭合语言结构，不是医学同义词归一化。部分、分别、否定/疑似、重复冲突、例外句不拆；不把单位、参考区间或异常标记分发给各成员。既有combination_unclear和needs_review保留。

## Claude真实执行

仅在真实运行阶段执行下列数据库/模型命令。本轮没有执行。保留用户现有改动，不commit、不切换分支、不重做PDF/OCR。继续使用既有qwen3.8-27b合规病历路由；不更换模型、端点或默认策略。MiniMax-M2.7和MiniMax端点永久禁用。

先核对当前版本、目录ready、旧generation与parse_run_id。fix11版本参考：

- s1 `4f2d10ca-71a4-4c76-90a3-e3aae6fd8823`
- s4 `9f89575d-cac2-46bf-9f61-7c88a581281e`
- s5 `9542cb05-3e08-4009-be48-9bff945c23f6`

对每个版本运行既有CLI；不要加`--once`后将pending当完成：

```bash
PYTHONPATH=backend PATIENT_RECORD_FACT_RECORD_CALLS=true \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m app.services.patient_record_facts_storage --version <核对后的version_id>
```

记录新generation_id、ruleset必须为21、状态、失败/待核对单元、错误码、调用数和耗时，保存snapshot/work_items及calls.jsonl到既有私有存储。随后使用新的导出目录，保留fix11：

```bash
node tasks/patient-record-platform/evaluation/export_system_facts.mjs \
  tasks/patient-record-platform/evaluation/system-facts-fix12 \
  s1=<version_id> s4=<version_id> s5=<version_id>
python3 tasks/patient-record-platform/evaluation/score_m4.py \
  --samples s1 s4 s5 --system-dir system-facts-fix12 \
  --coverage-file tasks/patient-record-platform/evidence/m4-electronic-v2/transcript-coverage.json \
  --output-dir tasks/patient-record-platform/evidence/m4-fix12/real-score --electronic-v2
```

按页+维度+字段值重新对齐旧adjudication，剔除system_correct/not_countable；无法对应标未判定，禁止只按id复用。不能把未判定直接当gold_correct。保留原始评分和判定后评分，给出分子/分母、电子完整页范围、字段错误数与新旧差异。

真实核验保留fix11安全实例：s4 p7/p8猫抓病“不排除”、p78 PCIA“不用”，s5 p8脑性瘫痪“暂排除”，以及原有计划/停用/拒绝/疑似。检查API与消费端展示仍为限定语义，不能仅凭字段存在算正确。

## 测试补跑与验收状态

离线日志和统计见RESULTS.md。26个跳过记录与数据库限制有关；本环境阻止网络/端口绑定，未把依赖端口或数据库的验证冒充通过。Claude在获准环境用仓库标准入口补跑相应集成测试，保留实际统计。

实现及离线回归可审阅；**第三层内容验收 NOT READY**，等待真实重跑和判定，不预报达到95%/98%。
