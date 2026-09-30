你是资深后端工程师。在 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authoring`（分支 `fix/authoring-budget-27b`，基于 origin/main 41ef886c7）修复"创作中心"新建 Skill / 新建 Workflow 走不通的问题。用户已批准修改生产代码，范围仅限下文。

# 已核实的现象（Claude 2026-09-30 在本机 :3000 实测）

入口：`/skill-studio` →「新建 Skill」/「新建 Workflow」→ `/skill-studio/ai-create?kind=skill|workflow` → `POST /api/v1/general-authoring/sessions` + `POST .../turns`。本机创作助手路由 `general_capability_authoring_v1` = `qwen3.6-35b-a3b`。

1. **新建 Skill 失败**：需求为"针对一次住院的病历，分析住院期间的用药是否合理……每个问题给出病历原文出处和指南依据，输出用药点评报告"。结果「本轮超出构建预算」，无草稿。`llm_call_audit` 显示该轮 8 次模型调用、合计约 44 秒，即耗尽 `general_authoring_agent_service.py` 的 `MAX_MODEL_ROUNDS = 8`（原因 "model rounds"），未到 60 秒。该路由每次响应只发一个工具调用；Skill 工具共 9 个（identity/spec/put_bundle_file/…/validate/finalize），稍复杂的需求 8 轮必然不够。同文件 `workflow_v2_max_model_rounds()` 的注释记录了 Workflow V2 曾因同一原因失败并已改为按工具预算推导轮数，但 **Skill 与 Workflow V1 仍保留常数 8**。
2. **新建 Workflow 失败**（format=`general_workflow_v2`）：需求为"输入一组住院病历，对每一份做用药合理性分析，最后汇总成表格：每行一个病历，列出问题数量、主要问题和风险等级"。第 3 次模型调用后整轮 `candidate_invalid`，界面只显示"本轮的流程结构或步骤参数不符合平台规范"。**具体是哪个工具、哪个参数、什么校验信息没有被持久化**（Redis 会话 `active_turn.validation.blocking` 只有笼统文案），用户和开发者都无法得知原因。
3. **院内模型不合格**：医院只能用 `qwen3.8-27b`（院内为 FP8，同样每次一个工具调用，且比 35B-A3B 慢）。`llm_capability_health` 中 27B 的 `general_authoring_v1` 资格测试两次均未通过：08-23 三项失败均为 `authoring_turn_budget_exceeded: time budget`；09-15 仅 `illegal_request_rejected` 失败，原因 `rejection_not_provable: ... authoring_turn_budget_exceeded: model rounds`。未通过资格的模型不能被设为创作路由（`authoring_model_governance.authoring_model_is_qualified`），即**当前版本进院后创作中心完全不可用**。

# 根因判断（请核实，不同意就说明）

回合预算（轮数 8 / 工具调用 24 / 墙钟 60 秒）是拍定的常数，没有从"一个合法回合最少需要几步"和"目标模型实际速度"推导；这与 Workflow V2 当年的问题同类。Workflow 失败另有一个独立缺陷：失败细节被丢弃。

# 要求

1. **先确认回合是同步还是异步**：`POST .../turns` 是否在整轮结束后才返回？如果是同步，墙钟预算放大后会撞上前端 / Next 代理 / 中间机 nginx 的超时（中间机经 nginx 访问）。查清各层实际超时，写进报告；若必须改为"提交后轮询"才能安全放大时限，先停下，在报告中给出方案与改动面，**不要自行改为异步**。
2. **预算按需求推导**：
   - Skill（及 V1，如适用）的轮数按与 Workflow V2 相同的原则从工具预算推导，不再使用独立常数 8；
   - 工具调用上限按"一个合法 Skill 回合（含写多个 bundle 文件、一次校验失败后修复、再校验、finalize）"推导，写明推导过程；
   - 墙钟预算改为按部署可配置（环境变量或现有 settings 机制，沿用项目惯例），默认值要能覆盖 27B 在上述合法回合下的实际耗时，并保留取消检查；
   - 失控保护必须保留：工具调用总数有上限、无工具调用立即结束、取消照常生效。不放宽任何校验。
3. **Workflow 失败可见**：`strict_tool_failures` 导致的 `candidate_invalid` 等回合失败，要把失败的工具名和校验信息（截断、不含用户原文）写入该回合的 validation/blocking，界面能显示具体原因（沿用现有展示位置，不新做 UI）。
4. **复现并修 Workflow 的根因**：用第 2 条需求在真实模型上复现（35B 与 27B 各至少一次），借助第 3 条拿到具体失败信息，找到根因再修。根因若在提示词/工具描述，修提示词；若在校验过严或工具设计，说明理由后修。不要为了通过而放宽合理校验。
5. **真实验证**（本任务允许调用真实模型；两条需求不含患者数据）：
   - `scripts/validate_general_authoring_fixtures.py --model-id qwen3.8-27b`：先不加 `--record-health` 跑到 6/6 通过；最终版本再加 `--record-health` 跑一次记录结果。对 `qwen3.6-35b-a3b` 同样跑一次（不记录也可），确认没有退化。
   - 用本机后端（从本 worktree 启动一个临时后端实例，端口自选，勿停止或重启 :8000/:3000 的服务）或等价的服务层调用，分别以 35B 与 27B 跑上面两条真实需求，各得到有效草稿（不要"应用草稿"，不创建能力或版本）。记录每轮的模型调用次数、工具调用次数、总耗时。
   - **不要修改本机 `llm_task_routing`**（创作路由保持 35B）。如验证 27B 需要改路由，用临时库或服务层直接传入 resolved route，并说明方法。
6. **测试**：为预算推导、可配置墙钟、失败细节持久化补单元测试；跑 `general_authoring` 相关单测（从 `backend/` 目录：`../backend/.venv/bin/python -m unittest discover -s tests -t . -p 'test_general_authoring*.py'`，并先确认导入的是本 worktree 的 `app`）。全量测试由 Claude 跑。

# 非目标

- 不做"一次就诊"输入类型、能力目录、病历问答接入（阶段 3 另做）。
- 不改入口页"先选 Skill 还是 Workflow"的交互。
- 不换模型、不引入新模型；MiniMax 永久禁用。

# 纪律

不读取或打印 `.env`/密钥；不改本机数据库中除 `llm_capability_health`（仅最终 `--record-health`）以外的任何表；不停止/重启现有服务；不提交、不推送（Claude 审核后提交）；改动最小、匹配周边风格。另一个会话正在 `yxdp2-wt-prp-impl` 工作，不要碰那个目录。

# 最终回复（中文）

1. 同步/异步结论与各层超时；
2. 预算推导过程与新数值；
3. Workflow 失败的具体原因与修法；
4. 验证结果表：模型 × 用例（资格 6 项、两条真实需求）× 通过与否、模型调用次数、工具调用次数、耗时；
5. 改动文件、测试结果、未做与疑问。
