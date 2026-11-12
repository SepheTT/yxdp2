# 工具结果超长：R2 根因、修复与本机 35B 验收

本轮完成了两次 completion_review 的具体错误定位、失败体积修复、成功体积核算、错误码保留及真实 35B 基线/改后验证。**仍不能交付 FIX_READY**：最终待办题 2/2 正确返回空列表；资料题 0/2 交付适应症和来源，一次仍整段失败，另一次仅返回资料校验失败说明。未出现原来的 `agent_runtime_model_request_invalid`，不代表完整目标已实现。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-toolcap`，分支 `fix/tool-result-size-cap`；工作区和 main 均为 `2f153de73e332aa508803062ec47e2f40a3fc5b5`。没有 commit、stage、合并、部署；未更换模型，未修改技能或界面；只按授权临时启停实验条目并登记资格收据。验证机只有既有轨迹、数据库和纯函数的只读检查，没有重问或新建对话。

## 1. completion_review 为什么失败

### 原始两次：具体码已通过只读原函数重放确认

| 会话 | 参数和前序状态 | 真实错误码 | 判断 |
| --- | --- | --- | --- |
| chat2 `9e9fc884-46e0-429f-ba90-dfbf7b4a07aa` | `action=completion_review, delivery_coverage=complete, evidence_requirement=publication_only`；Query + Read×3；尚无 Explain/Review 发布结果；模型提交的 46 字令牌与第 5 轮宿主预检匹配，第 6 轮执行 | `agent_composable_completion_publication_only_without_publication` | 模型把“读到资料”当成“已发布答案”；不应将可纠正判定变成资料读取失败 |
| chat3 `3b65c306-b78f-4ff2-b6f4-58cd13d0c938` | task_list 成功，85 字；`completion_review, complete, not_required`；第 2 轮预检令牌为 46 字，模型回传 49 字，第 3 轮执行 | `agent_composable_completion_review_binding_invalid` | 不是无资料任务不允许 not_required；模型抄错不透明签名，宿主绑定校验正确拒绝 |

只导出参数键、动作、枚举、长度和校验布尔值；没有导出令牌、正文或密钥。两次 candidate/publications 的哈希均正确，chat2 签名正确，chat3 签名不匹配，排除了“候选或发布哈希被改写”的推断。只读重放证据：`remote-readonly-replay.json`、`remote-completion-binding.json`。

代码路径 `_execute_composable_completion_review`：两种判定都先检查参数集合、delivery_coverage/action/requirement 枚举、持久化预检版本、run/attempt/session/actor/contract/轮次、候选与发布哈希及签名。相应错误为 `...args_invalid / ...delivery_coverage_invalid / ...action_invalid / ...verdict_invalid / ...binding_invalid`；旧令牌解码还有解码校验。通过绑定后，not_required 在没有服务端强制资料绑定时直接批准原候选；有服务端资料绑定则提升为 required。publication_only 还要求 v4 且已发布资料结果，否则报上述 without_publication。这里没有按药名或任务类别做特殊判断。

### 为什么失败回执变成 45 万字

执行器原来只保存异常类名 `AgentControlledExcerptToolError`。失败被转换为固定资料失败发布，`_fixed_terminal → _publication` 将 1007 份授权资料的完整身份目录放进 `publication_result.publication.documents`：**454,356 字**，导致模型工具文本 chat2 **456,816 字**、chat3 **456,668 字**。这不是正文读取超预算；失败发布绕过普通阅读结果的 `_budgeted_result`、已有 read_ref/next_cursor 和字数预算，目录本身没有阅读游标。Node 随后校验单个 text 最长 262,144 字，在发供应商请求前拒绝。

### 本轮修法

- 无发布结果却声明 publication_only：在同一完成预检函数内返回非终止纠错，保留安全具体码、说明“检索/读取不等于发布，沿用已读引用 Explain，再 Review”，复用已有 `_expected_actions` 和原工作集；不重置读取/字节预算，不产生 publication，不批准普通正文。已关闭任务仍不重新打开。
- 不透明令牌由宿主绑定：Node v4 独立完成预检工具 schema 不再让模型填写 completion_token；从**实际已派发**宿主预检中附加原签名，再进入现有 Pi 工具调用/哈希/执行链。判定和 coverage 仍由模型决定，Python 的签名、轮次、候选/发布哈希检查不变；旧版本和其他动作不变。省略令牌/误回 49 字令牌两种回归均通过。
- 执行器保留具体错误码：仅信任两种已知平台异常的 `.code`，限制为最长 160 字的小写码；其余只保留异常类名，不保存任意异常正文或内容。
- 失败发布超长：仅在 gateway 回执投影省略 `publication_result`，保留原控制状态、错误码及已有续读/缩小范围说明。完整 DB 回执、publication_hash、最终发布回读均不改；正常结果保持原对象。

本机 main 的待办题单次基线也通过，没有复现那次随机错抄；49 字错令牌由原验证机签名重放和确定性 Node 回归确认，不能声称本机真跑再次触发了同一 binding_invalid。

本机第一次改后资料题确实走到 publication_only_without_publication，收到 21,918 字的可纠正结果（替代原验证机的 456,816 字终止失败）；具体码不再丢失。但模型后来仍可能没有完成合法 Explain，不能把纠错回执当成答案。

## 2. 成功路径：目录是否随 1400/3000 份资料膨胀

指定 `diag-enhanced/compact-traces.json`、`remote-traces.json` 是脱敏导出：collect_remote.py 删除 documents 等目录字段，并把长字符串改成长度/散列/短片段。**不能用导出 JSON 大小直接当模型输入大小。** 本轮进一步在验证机 Node 容器内，只读获取原 committed messages，以现有部署的纯函数重放实际投影，输出长度和目录键检测。

| 既有轨迹 | 动作 | 原 canonical 工具 text | 投影后整个 context | 最大单段 text | 全量目录键 |
| --- | --- | ---: | ---: | ---: | --- |
| 27B-enhanced1 | Explain | 648367 | 31808 | 20769 | 无 |
| 同上 | Review 成功 | 544058 | 5635 | 2920 | 无 |
| 27B-repeat-enhanced1 | Explain | 648319 | 31782 | 20745 | 无 |
| 同上 | Review 成功 | 544010 | 5622 | 2908 | 无 |
| 27B-enhanced2 | Explain | 751828 | 55085 | 42304 | 无 |
| 同上 | Revise | 751917 | 55132 | 42343 | 无 |
| 同上 | Review 成功 | 665854 | 7512 | 4720 | 无 |
| 27B-repeat-enhanced2 | Explain | 715797 | 47046 | 34891 | 无 |

计数单位是 Unicode 字符，不是 token；整个 context 是 JSON 序列化字符数。原始大成功回执会先经过历史压缩、生成器投影、独立 Review/父边界/完成预检投影，因此没有触发原校验。证据 `remote-success-projection.json`，未导出正文。

现有 `agent_composable_delivery_service.py:31–79`：资料范围 >8 时只暴露**已读资料**的 availability；未读部分只给 source_count 及三个聚合单元数。独立 reviewer/父边界也没有携带全量 documents/document_scope/scope_identity。固定问题、固定已读工作集下，从 1007 到 1400 或 3000 不会按目录线性增长，最大单段仍约 **4.24 万**，远低于 262144；只有少量聚合数值的位数可能变化。

纯函数数量估算（每份 20 单元、固定读取 1 份 1 单元）：1007/1400/3000 份时可见资料始终为 1，source_coverage 都为 **1691 字**，未读计数分别 1006/1399/2999。另有 1400/3000 份大 canonical 目录的 Node 回归，证明先投影后限长时成功 Review 输入不被改成错误。证据 `source-count-estimate.json`。这不承诺任意增大的已读工作集都小于上限；工作集继续受现有阅读和输入预算约束。

因此**不另造成功回执目录投影**。完整回执和发布散列保持原样。上一轮在工具执行出口直接加兜底的位置已撤回：那里会错误改写尚未投影的成功大回执。

## 3. 任意工具兜底：防什么、有没有更简单办法

防的是任何工具将单段超 262144 字的结果交给模型，导致下一请求被 Node 自己拒绝，用户整轮失去回答。只修 document_source_quote 无法保护其他工具；放大 schema 上限只是把问题后移，也不能让模型缩小参数。

采用一处纯函数 `limitModelToolResults`，放在**已有投影之后、模型请求校验之前**。任一 toolResult 的某个 text 超现有 schema 上限时，模型视图改成短错误，明确正文未交付、不可引用，并提示使用该工具已有 max_chars/limit/page_size、已签发游标或缩小范围；写操作不重复执行。完整 canonical 工具结果仍留存。

严格沿用 schema 的**每个 text、Unicode 字符数**，不是工具多块之和或 UTF-16 长度；已可被现有校验接受的多块结果和 emoji 边界保持不变。凡实际触发兜底的视图，原来都会在这一校验失败。上限定义读取现有契约，不另建配置/续读协议。

同一 helper 同时用于实际派发、宿主 prepare 前计量、next-input 测量，防止宿主对未派发的大正文计费或散列。三处调用不代表三个独立策略。没有扩展为总上下文/token 管理。

## 4. diff 摘要与合并边界

| 文件 | 改动 |
| --- | --- |
| `backend/app/services/agent_controlled_excerpt_tool_service.py` | 仅 `_execute_composable_completion_review` 内新增无发布的 publication_only 纠错：原行 570 插入，现行 **570–600**；没有改另一会话负责的原 598–605 required 恢复分支（现约 628–635） |
| `agent_default_tool_executor_service.py:52,642` | 具体安全错误码保留 |
| `agent_tool_result_projection_service.py:17`、`agent_tool_gateway_service.py:112–126` | 超长失败回执投影；首次读取和回放一致 |
| `agent-runtime/src/runtime/tool-result-limit.ts` | 新增统一最终模型视图上限 helper |
| `providers/yxdp-python-gateway.ts:71,456,649` | 完成令牌由宿主绑定；最终投影后限长 |
| `runtime/agent-runtime.ts:774`、`controlled-input-measurement.ts:82` | 派发/宿主/下一输入计量共用同一边界 |
| `runtime/isolated-review-context.ts:872–887,966` | v4 不要求模型复制令牌；已完成预检后，按真实 toolCallId 区分后续 Explain 等错误，不将其误当旧预检失败 |
| 相关 Python/Node 测试 | 失败体积、正常不变、安全码、工作集与预算不变、宿主令牌、统一出口、成功目录投影与输入计量 |

真实运行还发现一个完成预检扫描问题：成功完成预检后，后续 Explain 的 Pi schema 失败没有进入 Python domain receipt，却被 activeCompletionPreflight 当成预检错误而终止。新增 action/toolCallId 范围检查及回归；真正的后续 completion_review 绑定错误仍按原方式失败，不重新激活旧预检。后一次真跑的失败是另一次非法 completion_review（判定误填 evidence_required），不属于该 Explain 修复。

## 5. 相关单测：先 main，再工作区

所有日志在 `~/.yxdp2/ops/toolcap-20261112/`。只跑下列相关模块；没有 test-affected 或全量。main 与工作区编译产物隔离；Node 22.19.0 / TypeScript 5.9.3，编译通过。

| 范围 | main 基线 | 最终工作区 | 结果日志 |
| --- | --- | --- | --- |
| 后端 `test_agent_composable_qfo_integration`、`test_composable_tool_execution_failure`、`test_agent_controlled_excerpt_native_service`，改后加 `test_tool_result_size_cap` | `Ran 77 tests in 0.807s / OK` | `Ran 82 tests in 0.932s / OK` | `evidence-r2/backend-main-baseline.log`、`backend-fixed.log` |
| 后端 `test_document_source_quote_publication_service`、`test_deep_retrieval_tool_deadline_closeout` | 上一轮同一 main 的 105+9 基线中已执行；合计 main 相关五模块 114 通过 | `Ran 37 tests in 0.665s / OK` | 前轮 `evidence/backend-main-baseline.log`、`backend-main-failure-baseline.log`；本轮 `evidence-r2/backend-other-related-fixed.log` |
| Node gateway-provider、isolated-review-context、terminal-input-budget、tool-argument-recovery；改后加 tool-result-limit | `tests 118 / pass 118 / fail 0 / skipped 0` | `tests 127 / pass 127 / fail 0 / skipped 0` | `evidence-r2/node-main-baseline.log`、`node-fixed.log` |
| Node controlled-input-measurement（真实临时测试库，非开发库） | `tests 5 / pass 5 / fail 0 / skipped 0` | `tests 6 / pass 6 / fail 0 / skipped 0` | `evidence-r2/node-measurement-main.log`、`node-measurement-fixed.log` |

最终相关后端 **119 通过**，Node **133 通过**。任意工具回归用真实 Node adapter→gateway 连续两轮和合成输出：用药/医保收费/检查检验三类内容、资料/待办/任意工具，原 456816 字的 canonical 内容保留，模型请求变成有界说明并正常完成第二轮；不出现 model_request_invalid。Unicode/多块已接受边界不改写；成功回执投影在兜底前，1400/3000 份成功不误报失败。

## 6. 本机真实 35B：基线与改后

严格等两个 PID 退出后才启用实验条目：authqual 88754、enhrecover 32596 最终 kill-0 都为 ESRCH。用平台 set_model_status 临时启用指定 `llmm_f05d23c4b24840b0a9f15911cda1816f`；未碰绑定 PPI v2 的另一个 35B 条目。原普通对话资格对当前 main 无效，按要求执行一次 qualify_default_agent_model.py --record-health：**7/7 通过**，健康收据 `llmh_bd9828e46d94469882f17e226926a47a`，task_route_written=false。

有效验证使用 API **18402** / Node **18493** / Redis **DB 6**（启用前确认空闲）。main 编译产物+main Python 和工作区编译产物+工作区 Python 分阶段使用，PG runtime schema 分别为 agent_runtime_toolcap_main_r2 / agent_runtime_toolcap_r2b。后端 lifespan=off、无 bootstrap/scheduler，worker 只注册 agent tool；显式 PYTHONPATH 和导入日志核对代码路径。主仓 8000/8091 等服务没有停止。所有模型审计 model_id 均为指定实验条目，均 HTTP 200，没有隐式回落。

原题：chat2“请调用资料检索工具查找艾沙妥昔单抗说明书，再说明其适应症并列出来源。”；chat3“请调用 task_list 工具列出我当前的待办任务，只读取，不创建或修改。”。本机此次授权目录 **59 份**，不能把本机真跑当成 1007/1400/3000 份大体积的实测。

| 实例 | 工具次数 | 总秒数 | 各次 canonical 工具结果字数（顺序） | 最终交付 |
| --- | ---: | ---: | --- | --- |
| main chat2 #1 | 13 | 54.956 | 16653, 21404, 33915, 33550, 32099, 622, 32098, 32097, 32099, 32099, 32099, 622, 622 | 无正文；agent_controlled_local_model_budget_exhausted |
| main chat3 #1 | 2 | 7.208 | 85, 609 | 待办为空，正确类型 |
| 工作区 chat2 #1 | 7 | 27.887 | 16653, 21400, 23494, 27099, 25644, 622, 331 | 无正文；agent_completion_preflight_tool_failure |
| 工作区 chat3 #1 | 2 | 7.811 | 85, 656 | 待办为空，正确类型 |
| 工作区 chat2 #2 | 7 | 27.186 | 16653, 21407, 25405, 29913, 622, 30680, 743 | 仅资料校验失败说明，无适应症/来源 |
| 工作区 chat3 #2 | 2 | 7.278 | 85, 656 | 待办为空，正确类型 |

调用时间明细：节点消息差是 assistant toolCall 到 toolResult 时间，包含排队/轮询，**不是纯函数耗时**；Python dispatch 是回执 `_host_execution.dispatch_elapsed_ms`，与 domain 调用顺序对应。task_list 为 Node 同步路径，Pi 拒绝的参数也没有 Python dispatch。

- `main-isolated chat2 #1`：会话 `1df073d2-9d62-40d9-8386-675875c902b3`；节点消息差 ms `[3103, 1099, 1093, 1067, 1087, 1077, 1121, 1093, 1143, 1126, 1144, 1079, 1095]`；Python dispatch ms `[1949, 94, 105, 206, 120, 32, 115, 135, 249, 214, 220, 45, 60]`。
- `main-isolated chat3 #1`：会话 `889e5e75-0730-41ab-bd54-1ed75e8e4f26`；节点消息差 ms `[28, 1054]`；Python dispatch ms `[8]`。
- `fixed chat2 #1`：会话 `3cbb2fd3-0d3b-437f-af97-029553830418`；节点消息差 ms `[4083, 1091, 1077, 1072, 1078, 1121, 17]`；Python dispatch ms `[2428, 105, 227, 361, 115, 25]`。
- `fixed chat3 #1`：会话 `7484efa6-134e-4545-892d-e527f0f38780`；节点消息差 ms `[26, 1069]`；Python dispatch ms `[11]`。
- `fixed chat2 #2`：会话 `83c57774-dc72-4ea5-bb26-578e79fcafb3`；节点消息差 ms `[2091, 1104, 1071, 1071, 1068, 1079, 1075]`；Python dispatch ms `[1199, 116, 239, 139, 31, 76, 20]`。
- `fixed chat3 #2`：会话 `2e9b6330-b0cd-4297-b165-6ad75c15875b`；节点消息差 ms `[29, 1057]`；Python dispatch ms `[12]`。

最终失败链：

- main chat2：多次 Explain 参数错误/完成预检 required 循环，`agent_controlled_local_model_budget_exhausted`，没有正文。
- 工作区 chat2 #1：Explain 参数错误，完成预检 required 成功后模型又交 completion_review，`evidence_requirement=evidence_required` 不在枚举；Pi 校验拒绝，宿主最终 `agent_completion_preflight_tool_failure`，没有正文。不是长度错误，也没有 Python domain receipt，所以执行器无法给这一条补具体 Python 码。
- 工作区 chat2 #2：Query/Read 后预检 required，再 Read 收到 `publication.status=source_invalid`，父边界 deliver，用户仅见“资料身份或原文校验失败，本轮未生成摘录。”；这不是医学答案成功。
- 工作区 chat3 两次：task_list 确认为空，not_required 批准，最终空待办说明正确；不是“查证未完成”。

前一次改后四次（增加旧预检/后续错误区分前）也保留为 `real-fixed-before-parser-*.json`：chat2 #1 为 44.276s / 9 次（16653,21399,25397,29905,622,28773,21918,21918,21911），仅核验未完成说明；#2 为 17.476s / 5 次（16402,8646,15504,622,122），完成预检工具错误；chat3 为 7.798s、7.249s，均正确空列表。不是只挑通过的运行。

最终四次正确回答类型完成率 **2/4=50%**（资料 0/2，待办 2/2）；均无原长度拒绝，但一轮仍无回答，不能说“用户不再整段失败”。资料发布/参数纠错与 required 恢复仍需主会话结合另一工作区独立修复后再验收，本轮没有复制其原 598–605 分支或工具说明改动，没有放宽证据/发布条件。

### 排除的环境失败与限制

第一次直接用主仓基线时，我错误地为独立 worker 选了主仓正在使用的 Redis DB 14，可能消费并拒绝主仓任务；chat2/chat3 因 deadline 失败，**不计有效基线**。另一次隔离启动继承了 main 的旧 AGENT_MODEL_EVALUATION_CAPTURE_DIR，因路径不可写在供应商调用前失败；清空本验证进程的该可选设置后才得到上表有效结果。验证脚本另修正了一次读取不存在的 result_json 列，直接读回原会话，没有因此重复调用该原题。

最终四次完成后，统一 helper 还做了 schema 等价边界收紧（Unicode/每段判断），相关测试重跑通过；没有因此追加 35B 原题，因为四次观测的工具文本均远小于上限，在该边界调整前后投影一致，且整体已明确不满足验收。不能据此宣称最终原题通过。

## 7. 条目与服务收尾；用户失败提示

实验条目已用平台函数停用，并在后续独立连接只读读回：status=disabled，is_default_chat=false，99986/16384 原容量未动；停用后 resolver 拒绝选用是预期。完整安全读回在 `model-final-readback.json`。没有改全局路由或默认项；已有 7/7 健康收据保留。

有效验证的父进程在 finally 关闭所有自己持有的子进程，main-isolated 75894/75895/75896、第一改后 81608/81609/81610、最后改后 91250/91251/91252 均确认退出，18402/18493 验证服务结束。

**尚未完成的清理：最早脱离父进程启动的验证 backend 8039 / Node 8040 / worker 8041（18400/18491，Redis 14）停止请求被工具层拒绝，SIGTERM 返回 PermissionError，kill-0 仍无法确认退出。已请求主会话停止这三个确切 PID，不能绕过工具层拒绝。worker 8041 尤其需停止，避免继续干扰主仓队列。** 这不是部署审批或业务判断。最早的 .toolcap-r2-dist 仍被该 Node 引用，编译目录没有删；main 的编译目录已移除；剩余 `.toolcap-r2-dist/` 是本次未跟踪验证产物，不是交付代码，主会话停止上述进程后可移除。证据 `process-readback.json`。

现在整段失败时，用户看到 **“生成回复时出错，请重试”**。代码：agent_runtime_chat_adapter.py:1127 未取得合格完成回执时 final_text=''；chat.py:4063–4072 只发送非空正文并 finish error；frontend/src/components/chat/streamFinish.ts:9 给通用提示。本轮没有改界面，也没有浏览器验收；本机原题通过真实 HTTP Chat 入口与持久化结果核对。

本条目本轮时间窗 2026-11-12 23:45:52–23:58:42 的审计共 **79 次模型调用，786620 输入 token、9390 输出 token**，包括资格、环境排查和两批改后运行，不只上表六次；供应商费用和助手会话额度没有可用计数。证据 `usage-summary.json`。

报告证据根 `~/.yxdp2/ops/toolcap-20261112/evidence-r2/`：remote-readonly-replay / remote-success-projection / source-count-estimate / real-final-summary / real-*-*.json / supervised-*.log / model-final-readback / process-readback；只读原始验证证据仍在用户指定验证机目录。回退是由主会话排除本报告列出的未提交补丁；不要整树 reset，避免覆盖其他工作。无需数据回退或远程回退。

NOT_READY
