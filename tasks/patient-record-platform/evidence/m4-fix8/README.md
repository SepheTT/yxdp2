# M4 fix8 / patient_record_facts/17

目标：先建立可核验的离线录制回归，再将叙述抽取分成三组，并关闭零费用与重复费用汇总两处已知退步。工程通过不等于内容达到 95% / 98%。

起始分支 `feat/patient-record-center-phase1`；起始 HEAD `2b6d5cb86017342d45ba55d70f1ed9bf596eae02`（任务给出的 `28baf69ed` 之后是评分及继续开发决策提交）。未 commit、push 或切换分支。并行任务的页面、覆盖检测、前端及日志改动未修改。

## 录制与重放

- 开关 `PATIENT_RECORD_FACT_RECORD_CALLS=true`，默认 false。未读取或修改 `.env`，未修改当前运行环境。下一轮事实 worker 需由执行者在环境中启用。
- 每批写到 `<STORAGE_ROOT>/patient_record_facts/<generation_id>/calls.jsonl`，权限 0600，文件锁保护并发追加，每条 flush + fsync。无需表结构迁移。
- 请求哈希：对实际 context（包含模型入口添加的 `source_kind=patient_record` 和 `source_id=version_id`）执行 UTF-8 JSON、键排序、无多余空格、`ensure_ascii=False`、拒绝 NaN，然后 SHA-256。不包含提示词。
- 提示词哈希：相同规范化方式，对 system/base、任务提示词、templates/json_output 及返回 JSON schema 取 SHA-256。这是独立录制哈希，不是原有客户端混合 context 的 prompt_hash。
- JSONL 保存任务名、上述两项哈希、工作项编号、结构化返回值、校验必需的白名单模型元数据及整行校验哈希。不记录接口地址、密钥、任意异常文本。失败调用保存安全错误码，使截断分拆和失败路径也能重放。
- 同键多次调用按 JSONL 中该键的出现顺序消费；用尽后算缺失，不随意挑选答案。重放前校验全部行，损坏即拒绝。行 SHA-256 是完整性校验，不是抵御同时改写内容和校验值的数字签名。
- 重放只使用当前代码 `build_work → advance → revalidate_stored_fact → merge_identity_facts`，没有真实调用后备路径。输出事实格式与 system-facts-r16 相同。
- 缺失统计包括任务、请求/提示词哈希、工作项编号和原因；对应原子/单元列为 `unreplayed`，保留其他已校验事实。提示词变化、context 变化和录制次数不足均不能返回空成功。
- 评分原脚本会回写文件，因此一键脚本复制 gold、已有 adjudication、转录完整性输入到新的证据子目录，再调用原 `score_m4.py --system-dir ...`。原 evaluation 文件不改。
- 标准答案没有 unit_id，比较指标保守排除缺失单元涉及的“页＋维度”，两版用同一范围；排除名单、分子分母及百分点差写入 comparison.json。未排除缺失的完整报告仅供诊断，不用作验收。

命令（在项目根目录；`python` 指向项目虚拟环境解释器）：

```bash
export PYTHONPATH="$PWD/backend"
python -m app.services.patient_record_facts_replay \
  --snapshot /absolute/path/s1.snapshot.json \
  --recording /absolute/path/s1.calls.jsonl \
  --sample s1 --output-dir /absolute/path/replay-facts

python tasks/patient-record-platform/evaluation/regress_m4.py \
  --manifest /absolute/path/replay-manifest.json \
  --baseline-dir tasks/patient-record-platform/evaluation/system-facts-r16 \
  --output-dir tasks/patient-record-platform/evidence/m4-fix8/regression-next
```

`regression-next` 必须是尚不存在的目录。manifest 结构如下，路径也可以相对 manifest 文件：

```json
{
  "s1": {"snapshot": "s1.snapshot.json", "recording": "s1.calls.jsonl"},
  "s2": {"snapshot": "s2.snapshot.json", "recording": "s2.calls.jsonl"},
  "s3": {"snapshot": "s3.snapshot.json", "recording": "s3.calls.jsonl"}
}
```

snapshot 文件是对应 `encounter_fact_generations.snapshot_json` 的 JSON 对象（含原 version_id），或包含 snapshot_json 的导出行；录制必须属于同批。导出 SQL 为 `SELECT snapshot_json FROM encounter_fact_generations WHERE generation_id = <该批次 ID>`，由下一轮执行者对其授权的数据库导出。本次未连接开发库。

r16 没有这套原始录制，不能从已发布事实反造。先真实运行 r17 并录制；后续规则改动可重放该录制。修改提示词或请求本身仍需补录新请求。上一版对比可以指定另一版导出事实目录。

## 分组和覆盖

1. clinical：诊断、手术/操作、检查报告。
2. observations：医嘱/用药、检验、生命体征。
3. admin：基本信息、费用。

保留原分组提议，分别聚焦临床判断、治疗/测量事件和带标签的行政/费用信息。三个新任务继续固定 qwen3.8-27b、关闭 thinking、原输出上限与截断检测；未改变全局模型政策。提示词字符数从 3962 分为 1410 / 1675 / 1237，保留原值、短 ref、每单元覆盖声明，仅列本组字段及规则。

每组独立进行一次漏答补问与递归对半截断拆分，并对每条事实运行原门禁。最终按原 atom_id 合并成一个状态：有事实则 extracted/needs_review，三组均 no_fact 才为 no_fact；失败组记录 dimension_gaps 及错误原因，其他组通过门禁的事实保留；已有事实时不再整工作项重试，以免后续失败覆盖已验证结果，仅发布明确缺口。没有事实时仍保留原工作项重试上限。纯质量待核对不冒充覆盖缺失。可靠表格的逐行取值及表格语义后备路径不改。

旧测试夹具描述一次八维度回复，因此将其门禁/单次拆分测试显式固定到单次提取入口；新 fix8 测试负责三组联合调用、组内补问拆分、失败隔离与录制重放。没有降低原门禁断言。

## 两处费用修复

零本身从来不是占位符；问题是首页叙述费用仍依赖模型召回。对病案首页明确的费用标签＋冒号＋原始金额添加确定性抽取，0 与非零一视同仁，仍经过原字段和来源校验。不填空占位，不计算金额。真实 s1 第 2 页夹具的 12 个零费用项全部生成并通过发布前复验。

发布汇总复用身份信息合并路径：对 `费用合计`、`费用总计`、`总费用` 按名称＋金额（NFKC、忽略空白）合并，保留全部来源和首条事实 ID；金额不同、普通收费明细不合并。实际 r16 导出中的 5 条费用合计（37、39、40、41、43 页）合为 1 条并保留 5 个来源，见 billing-regressions.json。合并只发生在各事实独立通过来源门禁之后。

## 调用量和时间

`offline-smoke.json` 保存固定回复估算；s1 为 49 页，s2 为 17 页，s3 为抽样 42 页，不是 s3 全 119 页。

| 样例 | 叙述工作项 | 单次旧路径等价调用 | 三组调用 | 倍数 |
|---|---:|---:|---:|---:|
| s1 | 51 | 61 | 163 | 2.672 |
| s2 | 13 | 14 | 40 | 2.857 |
| s3 | 42 | 52 | 136 | 2.615 |

这些是明确回复每单元、无补问/截断、表格返回固定映射结果的估算，不是真实 r16/r17 观测调用量。公式为旧调用数 + 2×叙述工作项数。纯叙述基础调用变为三倍；不能承诺全批只有两倍。

每批并发上限保持 4，同一工作项三组顺序执行，避免把共享 GPU 并发隐式放大到 12。12 个合成工作项、每次固定等待 20ms 的模拟：单次路径 12 调用 / 0.0797 秒；三组路径 36 调用 / 0.2577 秒；峰值均为 4。真实耗时取决于组内输出长度、GPU 吞吐、补问拆分和 worker 截止时间，须下一轮实测，不能从固定延迟模拟宣称真实耗时。

## 验证与边界

- 先写 4 项测试，原实现 2 failure + 2 error，见 tests-before.log。
- 定向门禁、模型路由及录制测试通过 27 项，见 tests-focused.log；后续新增并发追加和三组传输截断用例纳入最终病历模块测试。
- CLI 连续执行两次，事实和统计 JSON 均逐字节一致，见 cli-determinism.json。
- 一键重放 → 原评分脚本 → 同范围差异，完整录制与缺失录制两种合成冒烟均通过；网络及 `.env` 访问钩子禁止外部访问。指标不用于内容验收。
- 最终全部病历模块：304 项全部通过，188.717 秒，见 tests-patient-record.log；未跑后端全量。首轮 303 项通过后补充覆盖语义断言并重跑最终版本。tests-facts-intermediate.log 是旧夹具尚未适配三组时的中间失败记录，不是最终结果。
- 测试只使用 pharmacy_review_prp_test。测试命令额外设 `TEST_REDIS_URL=redis://127.0.0.1:16379/15`，避免测试 bootstrap 自行启动 Redis。
- 操作偏离：早期独立冒烟误导入 tests 包，框架启动了一个临时 Redis；禁网钩子随后报错，框架异常清理关闭该临时进程。未涉及现有运行服务。之后改用直接文件导入夹具，离线冒烟不再导入测试 bootstrap。
- 未发送真实模型请求。未连接 pharmacy_review_prp_dev，未读取 `.env`，未修改已有 evaluation 文件。

Now：本次录制、重放、分组和两项费用修复。Later：Claude 启用录制跑 r17，检查实际调用/耗时与内容指标，再执行已约定的 2–3 轮内容修复。Not needed：新服务、数据库迁移、前端修改、全后端测试、模型切换。
