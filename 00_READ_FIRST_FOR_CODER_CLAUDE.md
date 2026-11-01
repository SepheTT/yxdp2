# 00_READ_FIRST_FOR_CODER_CLAUDE

> **Priority: HIGHEST**
> 开始任何开发前先读本文件；与其他文档冲突时以本文件为准。决策与执行标准见 `AGENTS.md` 的 `## Decision and Execution Standard (Required)`。

## 平台是什么

通用 AI 智能体平台，医疗是应用场景，不是平台身份。

- **技能** = 一件事：用户写的要求、判断规则、输出格式。运行时由模型读技能，自己决定调用哪些通用工具（病历工具、知识检索、说明书/相互作用数据、表格、文件、沙箱代码执行），按技能要求的格式作答。
- **工作流** = 把多个步骤或技能串起来，包括“逐份/逐行跑，再汇总”。
- **创建助手** 帮用户把大白话需求写成技能或工作流，并试跑、发布。
- **平台只做通用薄外壳**（方向已定，部分外壳在 Now 开发中）：引用核对、批量执行、防漏（不静默跳过）、容量（大材料按需取）、输出格式容错、可追溯。业务判断写在技能内容里，不写进平台代码。

现行方向、验收标准与分期：`tasks/skill-framework-v2/goal-2026-10-16.md`。

## 不变量

标注：【现行】= 代码已落实；【目标】= 已定方向、在 Now 开发计划里，尚未全面落实，改动不得与之背道而驰。

- 【现行】每条结论都能追到原文或资料出处，不允许黑盒结论；各运行时有各自的引用核对器（见 `CLAUDE.md` Conventions）。
- 【目标】失败语义统一：引用核对不过的条目降为“待人工核对”，其余照常保留，不因一条坏引用丢弃整份结果。
- 【现行·仅表格检查器】【目标·全部检查类】结果只列有问题和需人工核对的条目（问题点、原因、出处、建议）；正常条目只计数；没检查到的要说明。执行过程内部仍完整记录覆盖情况。
- 【现行】运行与审计信息按各运行时实际落库字段核对，不假设存在一套统一的审计字段。

## 改动纪律

- **新旧不并存**：新功能取代了旧界面、旧接口、旧数据或旧产物，就在同一批里删除或迁移（或写明保留原因与退场时间）；不为旧产物保留旧能力。每份设计稿都要带“退场清单”。
- **说“已被取代”前先核对**：取代者要覆盖旧东西的所有入口（表格 / 病历 / 文档 / 批量）。
- **不扩展检查器**：表格逐格检查器（`backend/app/services/check_runner/`）停止加功能。【已落地】新建表格类技能默认编译成 `check_items/v1` 逐项台账、走“模型调工具”；检查器只在版本带 `check_runner` 标记时运行（新建需 `CHECK_RUNNER_AUTHORING=1`，默认关），作兼容与对照；检查器代码退场尚未做。
- **不在旧残留上建新东西**：2026-10-16 已退场 LangGraph 点评流水线、`medical_strict`、旧病历质控链、PPI 专用流程、临床包试跑沙箱、旧编辑器和种子样例技能；`backend/app/graph/` 只剩少量仍被现行代码引用的部件。
- 每次提交附变更清单、验证结果、未决风险与下一步。

## LLM Governance

- Chat/reasoning provider 配置走 DB model registry；`LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL_NAME` 仅保留为首次 bootstrap 和 mock fallback。
- `MODEL_REGISTRY_ENABLED=false|shadow|true` 控制灰度；`true` 后所有 v1 范围内 chat/reasoning 调用必须走 resolver + per-attempt audit。
- 非 mock 环境必须提供 32-byte base64 的 `SETTINGS_ENCRYPTION_KEY`，否则启动期 fail closed。生成命令：
  `python3 -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"`
- MiniMax-M2.7 与 MiniMax 供应商端点永久禁用；门禁单一真源 `backend/app/core/forbidden_models.py`。

## Agent Runtime

`agent-runtime/` 是基于受控 Pi 分支的 Node 运行时，仅监听本机回环地址，是普通对话的唯一运行时（`AGENT_RUNTIME_ENABLED`）；关闭或未就绪时普通对话直接失败，不回退旧路径。Node 侧只管通用的智能体控制流程（会话、队列、中止/恢复、事件投影）；模型路由与审计、权限、工具与业务写入、证据核对、完成回执、用户/科室/资源绑定仍由 Python 负责。细节见 `agent-runtime/README.md` 与 `backend/app/contracts/agent-runtime/v1/`。
