# 增强核验恢复动作修复（本机）

更新时间：2026-11-12T15:41:58.410185+00:00

恢复动作与持久化阅读状态的一致性已修复，引用签发、隔离核验、发布条件和额度均保持原样。相关后端单测 175/175、Node 隔离投影 65/65、输入计量 5/5 通过。35B 普通对话资格被停用的供应商挡在入口，尚未得到本轮临时启用供应商的授权，因此缺少要求的 35B main 基线与修复后真运行，不能宣布修复验收完成。

## 范围与现场

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-enhrecover`，分支 `fix/enhanced-verify-recovery`。
- main 与工作区的基准 HEAD 均为 `2f153de73e332aa508803062ec47e2f40a3fc5b5`；未 commit、未合并、未连接测试机、未部署；主仓服务保持运行。
- 目标：已有相关原文、尚未发布时，让普通正文完成预检返回仍可负担的 Explain / Revise 等动作；无阅读任务时仍从 Query 开始。普通正文不自动变成候选，更不会被直接发布。
- 退场：替换固定 `[query]` 和原有相关说明；没有新增运行时、额度、业务规则、引用近似匹配、全局路由或平台协议。
- 未修改另一个会话的 `agent_tool_gateway_service.py`、`agent_tool_result_projection_service.py`、`manual-drive-adapter.ts`。

## 改动与必要性

| 文件 | 改动 | 为什么需要 |
| --- | --- | --- |
| `backend/app/services/agent_controlled_excerpt_tool_service.py` | 完成预检复用 `controlled_no_tool_recovery_context` / `_expected_actions`；以当前轮次和已保存的阅读/字节预算推导动作；复用历史前只保留本资料工具；按 Explain / Revise 等动作给当前步骤说明 | 固定 Query 与已读证据、纠错回执、剩余额度矛盾；普通对话其他工具不能被误当阅读回执 |
| 同文件 `answer_guidance`、`protocol_error.instruction` | 修改现有说明，明确分段 text + 同一单元逐字复制的 evidence_refs、修正 invalid_refs 后重交同一候选、缺口为“本轮未核实” | 直接针对已观察到的跳过 Explain 和错误编号后重新 Query |
| `backend/app/services/agent_default_tool_spec_service.py` | 修改现有 composable 工具生成器说明 | 静态工具目录也要表达相同提交边界 |
| `agent-runtime/src/runtime/isolated-review-context.ts` | 同步修改 v24 实际生成器说明；完成预检回执不替代阅读工作集，动作取宿主恢复动作与阅读动作的交集 | Node 会重写 Python 的说明；而其原有压缩/投影把没有 units 的预检回执视为最新阅读结果，可能清空 Explain 的引用枚举。只改 Python 会留下不能提交的 Explain |
| 两个相关测试文件 | 新增 5 个后端回归、2 个 Node 回归 | 覆盖错误引用后的 Explain、空阅读 Query、被拒候选 Revise、预算/字节过滤、混合工具历史，以及模型输入中原文/ref 保留 |
| `agent-runtime/dist/` 对应四个受版本管理的产物 | TypeScript 编译同步 | 与源代码一致；未引入其他文件的生成差异 |

所有说明均不包含具体药名或业务判断。未签发 evidence_ref / read_ref 的拒绝、无证据不发布、同源绑定和 Review 宿主复核原文均未放宽；原文字节上限、工具和模型次数上限、读取次数、权限检查不变。

## 单测基线与结果

先在 main 跑以下六个模块，随后在工作区按相同模块重跑，未运行 test-affected 或全量：

    backend.tests.unit.test_agent_composable_completion_loop
    backend.tests.unit.test_agent_composable_qfo_integration
    backend.tests.unit.test_composable_candidate_reference_protocol
    backend.tests.unit.test_agent_controlled_excerpt_native_service
    backend.tests.unit.test_composable_delivery_boundary
    backend.tests.unit.test_document_source_limited_explanation_service

命令：从仓库根，用主仓 `backend/.venv/bin/python -m unittest <上述模块> -v`；工作区明确设置 `PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-enhrecover/backend`，使用隔离测试库。

| 检查 | main 基线 | 最终工作区 | 证据 |
| --- | --- | --- | --- |
| 上述后端模块 | `Ran 170 tests in 2.605s / OK` | `Ran 175 tests in 1.884s / OK` | `/Users/ryan/.yxdp2/ops/enhanced-recovery-20261112/unit-main.log`、`unit-worktree.log` |
| `isolated-review-context.test.js` | `tests 63 / pass 63 / fail 0` | `tests 65 / pass 65 / fail 0` | `node-main-22.log`、`node-worktree-22.log` |
| `controlled-input-measurement.test.js` | `tests 5 / pass 5 / fail 0` | `tests 5 / pass 5 / fail 0` | `node-measurement-main.log`、`node-measurement-worktree.log` |

Node 使用已安装的固定版本 22.19.0。输入计量的 PG 用例显式指定既有 `*_test` 数据库，main 与工作区串行执行；首次未设测试 DSN 的环境失败已纠正，没有改测试断言或隔离门禁。TypeScript 编译和 `git diff --check` 通过。

确定性安全边界：现有未签发引用拒绝、重复坏引用终止、引用纠正仍需原文散列复核、无证据不发布、完整/部分成功链等相关测试全过；新增回归也验证预检不产生 publication 或普通 output，不重置阅读/调用预算，不恢复已被字节测量剔除的动作。

## 冻结轨迹对比

从指定诊断 `remote-traces.json` 取第二题错误引用后的已脱敏阅读状态，只离线回放动作推导，不重新访问验证机，不修改历史回执或真实数据库。状态为 83 个单元、9454 个原文字节、12 次工具、11 次读取、局部起始轮次 0，错误引用发生在第 12 轮，完成预检为第 14 轮。

| 实现 | 完成预检动作 | 当前步骤说明 | 发布普通正文 |
| --- | --- | --- | --- |
| main | `[query]` | 无 | 否 |
| 工作区 | `[explain, stop]` | 修正同一候选的 invalid_refs，精确复制已签发引用后 Explain；缺口未核实 | 否 |

证据：`/Users/ryan/.yxdp2/ops/enhanced-recovery-20261112/replay-main.json`、`replay-worktree.json`。这是脱敏状态的动作反事实，不能证明修正后的医学内容一定通过语义核验。Node 回归另证：相同原文保留、引用枚举来自旧工作集、动作只收紧；空动作时工具保持不可用。

补充配对反事实 `projection-replay.json`：同一份合成 5 单元工作集加上宿主的新恢复回执，旧 Node 把 5 个单元和 5 个引用都压成 0；新 Node 保留 5/5，合法动作同为 Explain/Stop。这证实 Node 的小范围消费方修复是恢复链所必需，并非新增检索或额度。

## 普通对话资格与 35B 缺口

1. 对 PID 88754 的最初 `kill -0` 被运行沙箱以 `operation not permitted` 拒绝，期间没有动实验条目。之后 `kill -0` 明确返回 `no such process`，才按原授权接管；证据 `precondition-pid.txt`。
2. 用平台 `set_model_status` 临时启用 `llmm_f05d23c4b24840b0a9f15911cda1816f`，保持 99986/16384 容量和所有路由；证据 `experiment-enable.json`。
3. 执行主仓 `scripts/qualify_default_agent_model.py --model-id llmm_f05d23c4b24840b0a9f15911cda1816f --record-health`。脚本在 resolver 阶段报 `ProviderNotConfigured`，七题均未开始，供应商调用 0，无 health_id、未写资格收据。原始命令失败日志在 `qualification.log`；`qualification.json` 为空，不能当作资格通过。
4. 只读核对：模型属于 `aiapi-thinking-experiment`（`llmp_be7edf7697054c41a2d94617054a0a43`），供应商本身是 disabled；证据 `qualification-provider-preflight.json`。只启用模型不能解析该路由。原提示词只允许临时启用模型条目，因此未自行启用供应商，已发出异步澄清。
5. 模型立即恢复 disabled；业务字段全部恢复、路由不变，资格门禁未绕过。

| 要求的 35B 运行 | 要求次数 | 实际模型运行 | 阻塞 |
| --- | --- | --- | --- |
| main：适应症、给药注意事项 | 各 1 | 0 | 普通对话资格未能运行 |
| 工作区：适应症、给药注意事项 | 各 2 | 0 | 同上 |
| 工作区：医保、检查检验 | 各 1 | 0 | 同上 |

这些是未执行项目，不记成模型答错，也不能计算 35B 发布率。

## 本机真实验证与逐次结果

- 每次都显式 `source_qa_mode=enhanced`，独立新会话；不手工指定资料范围。模型明确选择 `qwen3.8-27b`。
- 独立后端 18180、Node 18191，Node gateway 指向 18180；单独的 schema `enhanced_recovery_20261112`、Redis DB 13（首次启用前确认空），专用工具 worker；不抢主仓任务。
- 验证载体省略已完成的共享数据库初始化、路由种子和后台维护，实际聊天路由、模型/工具网关、执行器、证据核验和发布器均运行工作区代码。最终源文件锚点 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-enhrecover/backend/app/services/agent_controlled_excerpt_tool_service.py`，散列 `2b63e1f5e920094969cdd17ae730b8e834e46c67ca1bef8f1bf8246679f46a99`；每次的 `isolated_operation_count` 核对私有 Node schema 内存在该 run。
- 用药资料：`0085b589-382d-49bf-926a-386bf7128c4c`。医保目录 2025 本机 parse/index 均 failed、可检索分块为 0，因此没有重建；医保题改选已存在且可用的《中国医疗机构药品评价与遴选快速指南(第三版)》国家医保收录/支付限制计分条款（`b9e16600-4ca7-4e80-b92d-e0ae58e9ff85`），检验题选《08_幼儿碘对比剂后甲状腺监测_多学会声明_2026》（`cda8b87e-f69e-4285-9a50-825187d95c7b`）。这检验的是医保规则和甲状腺检测建议的引用路径，不把混合指南冒充医保目录。

### 最终代码重启后的结果

| 本轮 | 发布 | 动作 | 失败原因 | 秒 | 会话 |
| --- | --- | --- | --- | --- | --- |
| worktree-27B-indication-4 | 完整 | query → read×3 → explain → review → completion_review | — | 60.415 | `5ac9e820-416c-4fe7-bdee-01fa82265e39` |
| worktree-27B-infusion-4 | 部分 | query → find → read → find×2 → read → find → read×2 → find → read → find×2 → read → explain → review → completion_review | — | 205.758 | `ec841d5d-7f31-4d23-a6f0-d43371c49a90` |
| worktree-27B-insurance-4 | 完整 | query → explain → review → revise → review → completion_review | — | 57.844 | `2c957218-8bcd-4ccc-81ce-1d88783447ce` |
| worktree-27B-lab-4 | 未发布 / source_invalid | query → find → read×9 → completion_review | agent_controlled_read_ref_not_issued | 111.989 | `a145a39e-a32a-4c92-8a3a-15daf87efc69` |

最终代码已完成 4/4 次 27B 请求，发布 3/4，完整 2、部分 1。只统计有来源核验的发布，不把 HTTP 200 或终结当成答案完成；本次没有冻结临床正确性参照，因此不报告医学准确率或临床自动结论率。

### 前一轮真实验证（后续补 Node 阅读上下文修复前）

| 本轮 | 发布 | 动作 | 失败原因 | 秒 |
| --- | --- | --- | --- | --- |
| worktree-27B-indication-3 | 完整 | query → read×3 → explain → review → completion_review | — | 48.153 |
| worktree-27B-infusion-3 | 部分 | query → find → read×3 → find → read×5 → explain → review → revise → review → completion_review | — | 206.029 |
| worktree-27B-insurance-3 | 完整 | query → explain → review → completion_review | — | 30.028 |
| worktree-27B-lab-3 | 部分 | query → find×3 → explain → review → completion_review | — | 52.115 |

该轮 27B 4/4 发布（完整 2、部分 2），均走 Explain/Review；随后因补 Node 原文保留与动作收紧，重启后按最终代码重做上表四题，没有拿旧进程当最终验证。

### 独立环境搭建时的失败（与产品模型结果分开）

| 请求 | 环境/终结原因 | 供应商审计次数 | 秒 |
| --- | --- | --- | --- |
| worktree-27B-indication-1 | agent_runtime_gateway_terminal_missing | 0 | 2.625 |
| worktree-27B-indication-2 | agent_controlled_input_measurement_unavailable | 3 | 24.110 |
| worktree-27B-infusion-1 | agent_runtime_gateway_terminal_missing | 0 | 0.665 |
| worktree-27B-infusion-2 | agent_controlled_action_not_offered | 2 | 15.578 |
| worktree-27B-insurance-1 | agent_runtime_gateway_terminal_missing | 0 | 0.639 |
| worktree-27B-insurance-2 | agent_finalizer_host_state_invalid | 7 | 26.152 |
| worktree-27B-lab-1 | agent_runtime_gateway_terminal_missing | 0 | 0.649 |
| worktree-27B-lab-2 | agent_controlled_action_not_offered | 2 | 11.510 |

第一组四次：继承的评测记录目录在沙箱可写范围外，供应商调用 0，网关在发出请求前中断。仅将独立进程的评测输出指向本次可写证据目录后重启。第二组：worker 的输入计量回调最初仍指向主仓 8000，Query 计量失败，后续还可出现 action_not_offered / finalizer 终结；修正独立进程的 `AGENT_RUNTIME_PYTHON_GATEWAY_URL=18180` 后重启。未改全局环境文件、计量门禁或主仓服务。搭建失败不计入正常环境发布率，但逐次原始 JSON/流/审计保留。

main 同提交的历史 27B 对照（来自本次指定诊断，不是本轮新跑）：适应症 53.908 秒、完整；给药注意事项 148.424 秒、部分。修复前后问题相同，但样本很小、导航随机，不据此宣称提速或质量提升；35B 要求的 main 新基线仍缺。

## 对 27B 的影响与通用性

27B 最终 3/4 发布（完整 2、部分 1），检查检验题未发布。该负例路径为 Query → Find → 多次 Read（含一次 repeated_read_request 反馈）→ 再 Read 提交未签发 read_ref → source_invalid → parent deliver；没有进入 Explain，也没有触发本次修复的“普通正文完成预检 required”恢复分支。原文身份/读取引用拦截仍照常生效，本次按明确非目标不补一次 read_ref 纠错机会。前一轮同题发布过部分答案，说明仍有随机导航/编号遵循失败，不能声称对 27B 零影响或已稳定，也不能仅凭这一次结果归因于恢复代码回归。

真实验证三类对象仍按同一发布标准，正常 Explain/Review 和部分答案边界保留。最终小样只证明上表路径；35B 三类对象验证未完成，通用性验收尚未闭合。

## 收尾与回退

- 实验模型最终 disabled：`disabled`；`all_model_fields_restored=True`、`routes_unchanged=True`。业务字段快照不含 updated_at；平台函数正常递增配置版本（启用 91、停用 92），没有为回退而改旧版本号。供应商从未改动。
- 最终再次读回 `experiment-read.json`：模型 `disabled`，供应商 `disabled`。
- 已有资格收据均保留；本次因 resolver 阻塞没有新资格收据，不能声称有一份 pass/fail 七题收据。
- 本机测试对话、审计、私有 schema 和证据目录保留。服务收尾记录：`services-stopped.json`；最终状态需与该文件及端口读回一并核对。
- `cleanup-ports.json` 最终证明本次 18180/18191 均已关闭，主仓后端 `/health` 与 Node `/readyz` 仍返回 200。
- 回退代码只需撤回本报告列明的任务 diff（含对应 dist），无需改路由、数据或主仓服务；没有 commit 可回退，也没有清理其他人的脏文件。

## Later / Not needed

**Later，未实施：未签发 read_ref 单独分类及一次有界纠错。** 当前从精确未签发错误到 source_invalid 的既有链未改。预计 3–5 小时实现与单测，再加约 1–2 小时本机小样：在现有 `_recoverable_protocol_result` 内带精确错误字段和当前已签发导航编号，计数一次纠错；保留相同工作集/额度，重复错误和真实身份漂移仍关闭；最终提示区分协议错误与原文漂移。涉及当前工具执行器的读取校验/恢复/失败映射、既有固定失败状态的对应展示文本及约 8–12 个安全回归；若要求新增公共状态枚举，要先核对发布器、finalizer 和前端全消费方，工作量上浮到 1–2 个工作日。本轮不新建状态、不近似匹配、不自动补编号。

另两项 Later（错误引用的段号/字段路径、超长工具回执）均未开展；后者仍由另一个会话负责。Not needed：换模型、加额度、跳过 Review、普通正文自动发布、修改任何业务规则或重建本机资料。

## 用量与剩余验收

本轮本目录保存的供应商审计去重后 91 次，输入 1,664,762 tokens、输出 14,005 tokens，全部为 27B 运行；35B 0，资格入口 0。Codex 会话额度未由工具提供，不虚报。测试/回放与历史诊断不混入新增模型调用。

剩余必做只有：获得临时启用该实验供应商的明确授权后，重跑原资格脚本并保留收据；通过后做 35B main 两题各一次、工作区两题各两次、医保/检验各一次，随后恢复模型与供应商原状态并读回。不得拿当前确定性动作回放、27B 成功或空资格输出替代这些结果。

NOT_READY
