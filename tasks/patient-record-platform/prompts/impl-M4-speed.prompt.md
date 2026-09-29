你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `bb52e07b7`）。本任务要提高 M4 第三层事实整理的速度，**核查标准不得降低**。

# 背景：实测数据（规则第 10 版，云端 qwen3.8-27b）

- 三份病历共 185 页，整理事实用了 39 分钟（从开始到发布）。
- 共 274 次模型调用，模型累计耗时 50.7 分钟，输出约 21 万个 token，平均每页约 1100 个 token。
- 单路输出速度约 69 token/秒；整体只有约 90 token/秒，基本没有并行起来。

原因：

1. 病历 worker（`backend/app/patient_record_worker.py`）的 `max_jobs=1`，并且和 OCR 页面批次共用同一条队列，所以同一时间只能推进一份病历的一步。
2. `patient_record_facts_storage.process_step` 每一步取 `PARALLEL=4` 个工作项并行调用，但要等最慢的那个结束，才能写回并释放这一步。
3. 模型要逐字抄写 `excerpt`（约占输出的两成）。

正式部署在医院内网，模型服务由院内提供（例如 vLLM），能力未知，所以并发参数必须**可配置**。

# 要求

## 1. 提高并行度

- 事实整理使用**独立的 arq 队列**（例如 `arq:patient_record_facts`）和独立的 worker 设置类，`max_jobs` 由配置项决定。OCR 批次和文书整理继续使用原队列，`max_jobs=1` 不变，不能改变它们的资源控制方式。
  - 同步更新 `scripts/dev/lib-local-stack.sh`；
  - 同步更新 `tasks/patient-record-platform/dev-env.sh`，新增一个进程；
  - README 中"上线前必须做"的 docker-compose 条目要提到这个新 worker（只改文档，不改 compose 文件）。
- 每份病历内同时进行的模型请求数由配置项决定（例如 `PATIENT_RECORD_FACT_CONCURRENCY`，默认 8）。
  - 改成**流水线**方式：某个请求一完成就补发下一个待处理的工作项，不要按批等待最慢的那个；
  - 结果写回必须持有当前批次的租约，并受租约保护。可以每完成一个就写一次，也可以小批写回，但**不能提前释放租约导致其他结果丢失**；
  - 一次运行的时长受租约和任务超时限制，超时前要主动收尾，把未完成的工作项留给下一次运行。
- 多份病历可以同时整理，每份病历的批次各自持有租约，互不影响。
- 所有配置项都加到 `backend/app/core/config.py`，并写明默认值和含义。

## 2. 减少模型输出

- 抽取任务的模型输出**不再包含 excerpt**：模型只返回 ref、dimension、fields（以及现有的 uncertain、combination_unclear 和可选的 additional_sources）。
- 由程序生成摘录：在来源单元原文中，取包含本条全部字段值的**最短连续片段**（按现有的空白规范化方式匹配，结果使用原文字符）。
- 门禁语义不变：每个非空字段值必须逐字出现在来源单元原文中，否则按现有规则处理，即核心字段不合格就拒绝整条事实，次要字段不合格就只删去该字段并标为待核对。
- 字段分散在多个单元时，照旧使用 additional_sources，每个来源只写 ref，由程序为每个来源生成摘录。
- 发布时的重新校验（`publish` 调用的 `revalidate_stored_fact`）必须能处理程序生成的摘录，并写测试证明。
- 同步更新抽取提示词：删去与 excerpt 有关的要求，给出新的输出示例。
- 如果还有其他能确定减少输出、并且不降低核查的办法，可以一并实施，但要说明依据。

## 3. 其他

- `RULESET` 升到 `patient_record_facts/12`。
- 更新预计调用次数和输出量的估算。

# 测试

先写测试。开发过程中只跑改动涉及的测试文件，**不要跑后端全量测试**。至少覆盖：

- 流水线：同时进行的请求数不超过配置值；一个请求完成后立即补发；结果不丢失；租约失效后不能再写回；超时收尾后，剩余工作项在下一次运行中完成；
- 独立队列：事实整理任务进入新队列；OCR 批次仍在原队列，并且 `max_jobs=1`；各 worker 登记的任务名不重复；
- 程序生成的摘录：是最短覆盖片段；字段值不在原文中时按规则拒绝或删去字段；多来源情况；发布时重新校验通过；
- 两份病历并发处理时互不干扰。

结束前跑一次全部病历模块：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

# 纪律

- 不要 commit、push 或切换分支；不启动或停止服务。
- 不连接 `pharmacy_review_prp_dev`；不发送真实模型请求；不读取 `.env`；不引入 MiniMax；不改前端。
- 证据放到 `tasks/patient-record-platform/evidence/m4-speed/`。

# 最终回复

用中文写明：

1. 队列和 worker 的结构、各配置项及默认值；
2. 流水线的租约与收尾语义；
3. 新的模型输出契约示例，以及摘录的生成规则；
4. 估计能减少多少输出量；
5. 测试统计；
6. 部署时需要注意的事项。
