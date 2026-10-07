# 文字 Skill 文件工具泄漏修复

## 目标与范围

将文字结果直接交付为最终回复，阻止无文件交付要求的 Skill 使用沙箱文件工具；后端不可用时不暴露这些工具，后端错误不进入模型答案上下文；资料判断遵守本次检索原文。完成标准是新回归、平台离线验收与仓库全量测试零失败/错误。

Worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-textleak`；分支：`fix/text-skill-file-tool-leak`；初始 HEAD 与本地 `origin/main` 均为 `c0a7f62e578cd568d7d3015e37937b2a6fdbcd49`。原有未跟踪 `.codex-out/` 保留。

已读最高优先级指南、架构文档和 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`。此次复用已有 runtime、结果声明、工具 registry 与证据路径，只修平台通用层；不创建、改造具体 Skill 或接线新资产。用户已明确授权直接修复，无新增确认步骤。

## 原始证据与因果链

业务库连接后首先执行 `SET default_transaction_read_only=on`，随后只读查询指定运行和版本。

- Skill：`b9bcda5c-c45a-4539-9432-723b37e8368c`；版本：`69afd94a-c2f1-4254-ad77-77e9168c5062`；运行：`d47c5473-cc0a-4d14-812e-eeefc8a43a34`。
- 版本 `output_schema_json.result_contract` 为 `kind=text`、描述“页面文字回答”；`tool_runtime_tools_json.enabled_tools` 只有 `search_skill_kb`；具体 `logic_notes` 要求仅依据绑定指南和共识回答，没有结果文件交付要求。
- `skill_runs_view.trace_json.agent_trace` 确认 5 次检索后两次 `write_file` 写 `/output/result.json`，两次均返回 `No sandbox backend available (neither nsjail nor Docker)`。检索工具结果含 `evidence_token_id`，支持此次确实启用 token ledger 提示路径；`general_runs.output` 的首尾均复述环境/写入失败。
- 同一答案用个人记忆中的“多数说明书为 75mg”质疑检索原文的 `>23~40kg: 60mg/次`。本任务修的是证据边界，不增加临床剂量规则。
- `completion_contract.status=missing` 且 `enforced=false`；这是独立的旧版本完成契约事实，本次没有推断、补写或迁移契约。

实际根因依次为：

1. `general_task_service._execute_deep_agent` 构造 `version_meta` 时遗漏结果 schema，内层不知这是文字交付。
2. `deep_agent_tool_runtime_service._build_tool_runtime_tool_set` 无条件加入四个沙箱工具；声明的检索工具是额外工具，不是替代集合。
3. `_build_evidence_token_contract_prompt` 在证据 ledger 开启后提示“最终 `/output/result.json`”；`_build_tool_runtime_prompt` 又给出工作目录、结果目录和写大文件指令。平台提示将文字答案导向文件交付。
4. 沙箱按首次工具调用惰性创建，之前没有按可用性过滤工具；两次失败被原样序列化到下一轮模型上下文，模型据此将平台错误写进正文。
5. 通用资料提示缺少禁止以个人知识质疑原文的明确边界；Default Agent 的资料提示还允许无片段时用模型知识续答，与本次要求冲突。

## 修复

- 将精确版本的 `output_schema_json` 传至工具运行层。已有 `result_contract.kind=text/json` 走最终回复；没有该声明的普通版本可依据已解析的有效 v3 文字完成声明选择文字交付。未声明类型的旧文件包保留原执行方式；Default Agent 的可生成文件/委派行为保留。
- 文字交付工具集合去掉 `Realm.SANDBOX`，包括文件、命令、SQLite/文件验证等依赖沙箱的工具；宿主检索和上下文读取继续使用原权限与证据门禁。未暴露的文件工具即使被模型调用也不能执行。
- 无沙箱工具时生成独立的宿主工具提示，不展示 `/output`、文件写入要求、结果 JSON 文件证据契约或沙箱环境；明确直接用最终回复交付。修复空工具列表错误回落到四个默认文件工具的问题。
- 需要沙箱的运行在模型调用前复用 `resolve_effective_backend` 只读检查；不可用时移除沙箱工具，跳过文件预热，在运行详情发出“当前文件处理暂不可用，请稍后重试。”，不把提示拼入答案。文字运行不探测或启动沙箱。
- 后端在工具公布后失效时，原始实现错误留在 trace，模型工具结果改为通用中文，运行事件 detail 同样使用通用说明。参数/结果契约的可修正提示和能力发现控制转移保持原语义。
- 平台通用 `_SOURCE_JUDGMENT_PROMPT` 明确判断只依据本次检索原文；资料未写或与资料矛盾的个人知识不得成为结论或质疑依据；确有疑问写“资料未提及，需人工核实”。不修改具体 Skill、不新增规则引擎。

## 验证

新增 `backend/tests/unit/test_text_skill_delivery.py`，登记至 `scripts/acceptance/offline_manifest.json`，覆盖 9 项：文字运行在后端有/无时的工具和提示；文件交付产物保持；无后端工具移除；公布后失效的内部错误隔离；空工具集合；通用资料边界；未暴露工具拒绝执行；外层传递结果 schema；v3 文字类型工具限制。

修复前的初版 7 项回归确认现有缺陷（5 个失败、2 个错误；其中一个错误是新测试构造上下文不完整，已纠正）。修复后的相邻回归执行 118 项通过。最终平台验收：**330 项，失败 0、错误 0、跳过 0**。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/textleak_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

全量测试结果：**退出码 0；后端 unittest 共 13,092 项，失败 0、错误 0、跳过 114（耗时 555.317 秒）；HMAC 代理 pytest 3 项通过**。跳过项按仓库原有条件执行，不计为通过。全量启动后对上述随机 UUID 误报断言的最终修改，另由最终平台验收执行并通过。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/textleak_full_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/test-all.sh
```

旧离线测试的沙箱会话本已模拟，本次同步模拟后端发现，避免测试依赖本机 Docker 状态。旧提示优先级断言继续检查原始 Skill 提示前缀，新回归单独验证平台追加指令。验收还发现已有病历测试的随机 UUID 含 `999` 引发误报：仅在虚构数值断言中排除该已知版本 ID，继续禁止正文虚构数值，不改变生产代码。

日志：`/tmp/textleak-acceptance.log`、`/tmp/textleak-full.log`；测试隔离记录分别位于 `/tmp/textleak-acceptance-isolation/`、`/tmp/textleak-full-isolation/`。

隔离连接日志仅出现 `textleak_acc_test`、`textleak_full_test`，未出现业务库；两份脚本均退出 0。最终 `git diff --check` 通过，HEAD/分支保持不变，暂存区为空。

## 边界

Now：关闭已验证的平台工具/交付引导根因及资料判断提示缺口。

Later：用户另行授权后，可对真实运行复试或迁移旧版本完成契约；本次离线验证不声称真实模型的临床答案准确性已获验证。

Not needed：具体 Skill 修改、规则引擎、基础设施变更、模型政策调整和大规模 benchmark。

未调用真实模型、未读/打印 `.env`、未重启服务、未写业务库、未启动或改动 Colima/Docker、未 commit/push。修改仍在本 worktree，尚未发布或部署。

结论：**READY**。
