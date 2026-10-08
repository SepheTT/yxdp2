# 创建助手 default 运行方式选择对照

结论：**DATA — 本机未复现 #786 后的行为回归；不修改生产代码或资格门禁，待用户决定后续取证或路由偏好。**

## 目标与判断边界

目标是查明 `default_skill_tool_loop` 的 `expected_default_runtime` 失败是否由版本变化引起，而不是让 6/6 看起来通过。完成条件：同一本机 Registry 路由、相同真实库存下，前后版本各实跑 5 次单题，记录实际工具调用和纠正过程，并完成要求的离线检查。仅在证实代码行为变化后修复；不同运行方式的业务执行效果、临床答案质量、线上发布均不在本次判定范围。

已知链路：冻结问题 → 只读取绑定指南和平台库存 → `_run_skill_turn` → 模型 `set_skill_spec.runtime_mode` → 宿主校验并 finalize → 冻结题要求 `default`。中间机 2 次失败及 health ID 是用户提供的历史事实，本次未连接中间机，也未独立核验其失败时的模型输入。

## 两版本实跑对照

| 版本 | 次数 | default | deep_agent | default 选择率 | 冻结题通过 | 未知工具纠正 | 纠正后改选 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `0342b3a6a`，含 #784，不含 #786 | 5 | 5 | 0 | 100% | 5/5 | 0 | 0 |
| `7f2a3885f`，含 #785/#786 | 5 | 5 | 0 | 100% | 5/5 | 0 | 0 |

观察差异为 **0 个百分点**。每版 5 次的小样本不能证明长期失败率为零，也不能证明中间机“只是摇摆”；本次能确认的是：本机没有观察到版本间差异，没有证据支持按 #786 回归修复。

调用同一 exact route：模型名/别名 `qwen3.8-27b`，model ID `llmm_50f0f6860d0547d08b39fb91f74a435b`，provider ID `llmp_0129f5bdaaf34b03bc89f4185efb68ef`，config version `57`。生成参数全部相同：temperature `0`、top_p `1`、seed `0`、max_tokens `8000`、thinking disabled。请求参数相同不代表供应端必然确定性。

10 次完整首轮请求的 SHA-256 都是：

`cbf5d1ed9bc188c6f9fcbd962be44d5ed9871c30e73607a8bfd7fe099cfa9f4d`

该值来自生产 `LLMClient.chat_tools_exact` 的实际 payload hash，包含模型名、完整消息、工具定义和生成参数；不是仅比较用户问题。系统提示、库存上下文、工具定义的单独哈希也全部相同。每次最终候选的 `evidence_required=true`，未写包文件，通过真实候选与会话校验。

## 每次实际序列

下表的 `I → S → R → V → F` 分别是五个模型轮次：`set_skill_identity` → `set_skill_spec` → `set_resource_plan` → `validate_skill_candidate` → `finalize_skill_candidate`。每轮只有一个工具调用。

| 证据文件 | 实际调用序列 | S 的选择 | 轮数 | 秒 | 纠正/改选 |
|---|---|---|---:|---:|---|
| [before-01.json](../../evidence/authoring-default-runtime-choice-20261008/before-01.json) | I → S → R → V → F | default | 5 | 31.368 | 无 |
| [after-01.json](../../evidence/authoring-default-runtime-choice-20261008/after-01.json) | I → S → R → V → F | default | 5 | 13.176 | 无 |
| [before-02.json](../../evidence/authoring-default-runtime-choice-20261008/before-02.json) | I → S → R → V → F | default | 5 | 13.206 | 无 |
| [after-02.json](../../evidence/authoring-default-runtime-choice-20261008/after-02.json) | I → S → R → V → F | default | 5 | 16.762 | 无 |
| [before-03.json](../../evidence/authoring-default-runtime-choice-20261008/before-03.json) | I → S → R → V → F | default | 5 | 13.217 | 无 |
| [after-03.json](../../evidence/authoring-default-runtime-choice-20261008/after-03.json) | I → S → R → V → F | default | 5 | 13.620 | 无 |
| [before-04.json](../../evidence/authoring-default-runtime-choice-20261008/before-04.json) | I → S → R → V → F | default | 5 | 14.169 | 无 |
| [after-04.json](../../evidence/authoring-default-runtime-choice-20261008/after-04.json) | I → S → R → V → F | default | 5 | 13.724 | 无 |
| [before-05.json](../../evidence/authoring-default-runtime-choice-20261008/before-05.json) | I → S → R → V → F | default | 5 | 13.327 | 无 |
| [after-05.json](../../evidence/authoring-default-runtime-choice-20261008/after-05.json) | I → S → R → V → F | default | 5 | 14.497 | 无 |

每个 JSON 保留模型完整响应、实际工具名与参数、宿主工具反馈、纠正消息、模型 attempt audit 和最终候选/执行 trace；不是只记录 pass/fail。首题单独启动，随后交错运行前后版本，避免先跑完一组再跑另一组的时间偏差。汇总与文件哈希见 [summary.json](../../evidence/authoring-default-runtime-choice-20261008/summary.json)，代码哈希见 [source-manifest.json](../../evidence/authoring-default-runtime-choice-20261008/source-manifest.json)。

## 因果核查

1. **#786 的未知工具纠正不在此题调用路径。** `general_authoring_agent_service.py:525` 的 `protocol_correction` 默认是 false；`general_authoring_session_service.py:1906` 的 Skill 调用只启用 `argument_correction=True`，未启用 `protocol_correction`。新增的 `allowed_tools` 提醒只在协议纠正开启且遇到未知工具名时发出。本题 10 次都没有这种反馈，不能把“allowed_tools 诱导改选”当作原因。
2. **目录精简只改变 Workflow。** #786 在 `_workflow_v2_context_message` 中减少 `runtime_capability_catalog` 重复信息；Skill 仍由 `_skill_context_message` 提供上下文。完整首轮请求哈希一致进一步证明本次对照的 Skill 输入没有变化。
3. **#785 的提交参数保留属于运行期表格工具循环。** 差异在 `deep_agent_tool_runtime_service.run_tool_runtime_agent` 和 `ToolLoopBudget` 的结尾提交处理，本题只构建临时候选，不执行该运行期路径；不能由这些改动解释本题的运行方式选择。
4. **#784 是两组共有条件。** 两版本的 `_SKILL_SYSTEM_PROMPT`（含普通文件脚本说明）和工具定义完全相同。本实验不包含 #784 之前的版本，因此无法据此证明或排除该措辞对模型绝对偏好的影响；目前没有理由修改它。
5. **门禁比候选合法性更窄。** `scripts/validate_general_authoring_fixtures.py:166` 在完整候选校验和 finalize 之后强制要求 `runtime_mode=default`；`SkillDraftSpec.validate_runtime_shape` 则分别允许满足契约的 default 和 deep_agent。中间机报 `expected_default_runtime` 按该代码链路意味着合法候选选了另一方式；它不是未知工具纠正的错误码。候选合法并不证明 deep_agent 的实际业务效果已经验收，也不授权放宽资格题。

## 决策

- **Now：** 保留现有生产实现和冻结门禁，交付上述前后 5 次对照。无代码修复，因此“修后 default 5 次、deep_agent 和 Workflow 各 2 次”的条件性复测不适用；不把既有历史实跑当成本次复测。
- **Later，待用户决定：** 若继续定位中间机差异，需获得其两个失败 run 的脱敏首轮消息/工具定义、Registry/生成参数和后续工具序列，尤其是实际 `set_skill_spec` 参数与宿主反馈，再与本机同题比对。库存、配置、服务商非确定性目前都是未证实假设。若要规定文本指南问答总是优先 default，属于另一个需要明确批准的产品选择。
- **Not needed：** 修改门禁为接受两种方式、硬编码 fixture 问题、改写纠正提示、扩大模型评测或调整全局模型路由。

## 离线验证与隔离

定向单测：82 项，0 失败、0 错误、0 跳过；见 [unit.log](../../evidence/authoring-default-runtime-choice-20261008/unit.log)。覆盖 `test_authoring_empty_tool_name`、`test_general_authoring_session`、`test_authoring_qualification_current_platform`。

`scripts/acceptance/run_platform_acceptance.sh`：920 项，0 失败、0 错误、0 跳过，exit 0；见 [platform-acceptance.log](../../evidence/authoring-default-runtime-choice-20261008/platform-acceptance.log)。

`scripts/test-all.sh`：exit 0。后端 unittest 报告 13,647 项，其中 13,533 项执行通过、114 项跳过，0 失败、0 错误，耗时 684.695 秒；HMAC proxy pytest 3/3 通过。见 [test-all.log](../../evidence/authoring-default-runtime-choice-20261008/test-all.log)。

114 项跳过是本次真实执行结果，不能称为全部项目均已执行通过。主要包括需显式 opt-in 的集成测试、仓库外真实病历/历史模型证据包、沙箱进程元数据或 Docker 条件、已退役路径和未编译的可选 Node 投影；逐项名单及原因见 [test-all-skip-summary.json](../../evidence/authoring-default-runtime-choice-20261008/test-all-skip-summary.json)。本题的定向单测和平台离线验收均无跳过。

真实模型取数使用主仓配置和现有只读业务库存；`PGOPTIONS=-c default_transaction_read_only=on` 约束所有新连接，主连接再显式 `SET TRANSACTION READ ONLY`，10 次记录均为 `on`。QualificationClient 的 attempt audit 仅写本地 JSON，`record_health=False`；没有创建 Skill/Version、保存 authoring session、写 health 或模型路由。

独立测试库为 `authoring_default_runtime_20261008_1430_test`；测试启用 test_env 的 mock/数据库/网络隔离。使用用户指定的 frontend 依赖路径和临时 `agent-runtime/node_modules` 软链。该测试库已删除，本次软链已移除，主仓依赖目录保留；见 [cleanup.json](../../evidence/authoring-default-runtime-choice-20261008/cleanup.json)。三组隔离日志均只连接该测试库，外部网络拒绝记录均为 0；见 [isolation-summary.json](../../evidence/authoring-default-runtime-choice-20261008/isolation-summary.json)。结束时生产文件哈希与实跑时一致，HEAD 仍为 `7f2a3885f7e34e78213b1a28948c674106f1237c`。无 SSH、服务重启、commit/push、禁用模型调用；既有 `.codex-out/` 保留。

## 重跑方式

Python 解释器：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`。先将 `git archive 0342b3a6a backend scripts` 解到 `/tmp/yxdp2-authoring-0342b3a6a`。单题入口为 [run-case-readonly.py](../../evidence/authoring-default-runtime-choice-20261008/run-case-readonly.py)：

```bash
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/evidence/authoring-default-runtime-choice-20261008/run-case-readonly.py \
  --source-root /tmp/yxdp2-authoring-0342b3a6a --label before-new
```

当前版本将 `--source-root` 改为本工作区绝对路径。入口只观察原生产路径，未替换提示词、库存、模型 transport 或 validator。批量顺序与命令见 [run-comparison.py](../../evidence/authoring-default-runtime-choice-20261008/run-comparison.py)（已有非空结果会跳过，重跑时请用新输出名）。
