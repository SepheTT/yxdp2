你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `28baf69ed`，规则版本 `patient_record_facts/16`）。

# 背景

M4 事实整理已经修了 7 轮。以"转录完整"的页面计算，r16 的结果是：

- s1：召回率 88%，字段准确率 97%
- s2：召回率 80%，字段准确率 93%
- s3：召回率 81%，字段准确率 92%

验收线是召回率 ≥95%、字段准确率 ≥98%。

表格类内容已经比较稳定，但**叙述文字的召回率在各轮之间来回波动**，而且每轮修复都可能在别处引入退步。例如 r16 相对 r14：

- s1 诊断召回率从 78% 降到 68%，漏掉的都是病程记录里的叙述诊断，比如"考虑血管瘤"；
- s2 医嘱召回率从 72% 降到 48%，漏掉的是叙述里的用药；
- s1 费用召回率从 99% 降到 91%，病案首页第 2 页中金额为"0"的 12 个费用项没有抽出来，同时第 39–41 页重复印刷的"费用合计"被抽了多次。

用户决定：先做下面 A、B 两项方法改进，再修 2–3 轮；如果仍达不到验收线，就暂停 M4 内容验收。

# 必读

- `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md`（第 4–7 节）
- `tasks/patient-record-platform/evaluation/`：`score_m4.py`、`transcript-coverage.json`、`disagreements/*.json`（r16）、`system-facts-r16/`
- `backend/app/services/patient_record_facts*.py`、`patient_record_models.py`，以及两份任务提示词

# A. 回归保护：录制模型输出，离线重放，再评分

1. **录制**。新增配置项，例如 `PATIENT_RECORD_FACT_RECORD_CALLS`，默认关闭；开发环境打开。打开后，每一次事实相关的模型调用都要记录：
   - 任务名；
   - 请求内容的规范化哈希：对 context 做稳定序列化后取哈希，不含提示词文本；
   - 提示词哈希；
   - 模型返回的结构化结果。

   记录写到该批次在存储目录下的一个 JSONL 文件里，需要时也可以写到批次表中。**不记录密钥，也不记录接口地址。**

2. **重放**。新增离线工具，例如 `python -m app.services.patient_record_facts_replay`：
   - **输入**：某个批次保存的输入快照（generation 的 `snapshot_json`，可以导出成文件），以及录制文件；
   - **处理**：用**当前代码**重新构建工作项并执行 advance，模型调用改为按"任务名 + 请求哈希 + 提示词哈希"从录制中取结果；
   - **输出**：与 `evaluation/system-facts-*` 同格式的事实 JSON，以及一份统计，写明录制中缺失、需要真实调用的请求数和涉及的工作项；
   - **缺失处理**：录制里找不到的请求**不能**当成空结果，要单独列出，对应的单元标为"未重放"。评分时这些单元要能单独统计或排除。

3. **一键回归**。给出一个脚本或命令：重放 → 调用 `evaluation/score_m4.py --system-dir <输出目录>`，得到与上一版对比的指标差异。这样以后规则层面的改动，不用调用真实模型就能先看有没有退步。

4. **测试**：同一份录制重放两次，结果完全一致；录制缺失时正确列出；录制内容被篡改或提示词哈希不一致时，不允许使用。

# B. 叙述文字改为按维度分次抽取

当前，一个叙述工作项用一次调用抽取全部 8 个维度，提示词很长，召回率不稳定。改为对同一批叙述单元**分几次聚焦调用**，建议分组如下（如有更好的分组请说明理由）：

- ① 诊断、手术／操作、检查报告
- ② 医嘱／用药、检验、生命体征
- ③ 基本信息、费用

要求：

- **提示词**：每组使用只含本组维度规则的精简提示词。通用规则（原值照抄、短引用、覆盖声明）保留。
- **覆盖语义**：每组都要对每个单元给出结论。合并规则：
  - 任一组抽出事实 → extracted 或 needs_review；
  - 所有组都判 no_fact → no_fact；
  - 某组失败 → 该组的维度记为缺口，登记原因，不影响其他组已经抽出的事实；
  - 最终每个单元仍然恰好有一个状态。
- **门禁**：门禁不变，对每条事实单独校验。
- **表格规则路径不受影响**，仍然由规则逐行取值。
- **补问和截断拆分**：原有的"漏答补问一次"和"截断时对半拆分"，按组各自执行。
- **调用量**：调用次数大约增加一倍。请估算，并确认并行下的耗时。

# C. 顺手修复 r16 的两处退步

- 病案首页中金额为"0"的费用项（s1 第 2 页）必须能抽出。金额"0"是有效值，不是空占位。
- 同一份病历中，每页重复印刷的汇总行（例如"费用合计"，名称和金额都相同）按身份信息合并的方式合并为一条事实，并保留全部来源。

# 测试与纪律

- `RULESET` 升到 `patient_record_facts/17`。
- 先写测试。开发时只跑改动涉及的测试，**不跑后端全量**。结束前跑全部病历模块：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

- 不要 commit、push、切换分支；不要启停服务；不要连接 `pharmacy_review_prp_dev`；不要发送真实模型请求；不要读取 `.env`；不要改前端；不要改 `evaluation/` 下已有的文件（可以新增脚本）。另有任务正在修改 `patient_record_pages.py` 和覆盖检测相关代码，**不要碰**。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix8/`。

# 最终回复

用中文写明：

1. 录制与重放的设计，包括哈希怎么算、缺失怎么处理，以及操作命令；
2. 分组方案、提示词的变化、覆盖合并规则；
3. C 的修法；
4. 预计调用量；
5. 测试统计；
6. Claude 用真实模型跑下一轮时需要设置什么（例如开启录制的配置项）。
