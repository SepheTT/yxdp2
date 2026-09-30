# 创作中心预算与失败诊断修复：NOT READY

本轮没有完成全部验收，不能建议合并。两种模型的四个真实需求样本均得到通过主机校验的服务层候选草稿；两种模型也各取得过一轮不记录 health 的 6/6。但是 27B 最后一次 `--record-health` 只有 5/6，故当前治理判断仍为不合格。中间机 nginx 的生效配置也未取得。

## 1. 同步链路与超时

- `backend/app/api/v1/general_authoring.py:run_turn_endpoint` 直接调用 `run_turn`，整轮完成才返回，没有后台提交/轮询。
- 前端 `requestJson` 使用原生 fetch，没有主动计时超时；取消使用 AbortController。现有 UI 通过 blocking.message 展示失败说明。
- `frontend/next.config.js` 的 rewrite 仅在 API_PROXY_TARGET 存在时启用；本机安装的 Next `proxy-request.js` 默认 proxyTimeout=30000 ms，仓库没有覆盖该值。走这条 rewrite 时，240 秒预算不安全，必须先调整代理或另行批准异步方案。
- 本地标准启动脚本将浏览器 API 指向 :8000；已从当前 :3000 页面实际编译产物确认 API_BASE=http://127.0.0.1:8000/api/v1，当前浏览器请求绕过 Next rewrite（见 frontend-api-path.json）。
- 仓库内置 nginx 的 `/api/` 直接转发 backend:8000，`proxy_read_timeout 300s`，不经过 Next；没有显式设置 proxy_send_timeout。这里只证明仓库配置，不能冒充中间机的实际加载配置。
- 本机 settings 的单次 LLM 超时为 180 秒、允许 2 次重试。原来的 60 秒只在调用前检查，不能约束正在等待的请求。新代码向 exact tool-call 请求传递剩余预算，并在重试前、请求后重新检查；这没有把同步请求变成持久后台任务。HTTPX 超时仍是网络阶段/读空闲超时，不应称为严格的绝对总耗时硬截止。
- 未自行改异步，也未修改/重载任何 nginx。中间机实际配置需要用户提供只读位置；此前已询问，尚无答复。

若中间机不能支持长请求，下一步应单独批准：POST turns 只提交并返回 turn_id；由受控执行者完成当前 run_turn；前端 GET session 轮询直到终态；保留取消、revision/turn fencing、失败持久化，并补执行者退出/重启恢复。涉及 API、会话执行/任务归属、前端请求状态、生命周期测试，不能只把同步函数放进无恢复的临时线程。

## 2. 预算推导

- Skill：五种 setter（identity/spec/resource/environment/external operations）+ `SkillDraftSpec.bundle_files` 实时 schema 上限 32 + 首次校验/一次修复/再次校验/finalize 4 = **41 工具调用、41 模型轮**。
- Workflow V1 的图编辑仍最多 24 工具调用，模型轮数随同一工具预算为 24；V1 首次 Planner/Node Builder 是另一条既有路径，不是这个循环。
- Workflow V2 保持节点/边上限推导：20 + 40 + 4 = **64 工具调用、64 模型轮**。
- 墙钟默认 **240 秒**，通过 `GENERAL_AUTHORING_TURN_BUDGET_SECONDS` 配置，沿用 settings 浮点解析；非有限/非法值回退默认，最小 1 秒。
- 实测 27B 多文件预算样本：4 个 bundle 文件，先检查空候选失败，后续再次失败并修复，最后通过；8 次模型调用、11 个工具调用、51.708 秒。每工具平均约 4.70 秒；按这个代表样本粗估 41 步约 193 秒，因此采用 240 秒，并在内置 300 秒 nginx 下留下 60 秒差额。这是容量估算，不保证 32 个最大长度文件或不同院内硬件都能完成，仍需按部署实测配置。
- 工具总数、轮数、墙钟、整图/候选校验均保留。取消在模型调用前后检查，迟到结果不提交。三个生产入口均不再启用“无工具调用再提醒”，无工具立即失败。只有真实单工具调用在执行前的参数预检失败可获得一次纠正，仍消耗预算；不会自动修补 JSON，也不重试已经产生部分编辑的执行器失败。

## 3. 已核实的 Workflow 问题与修复

1. 35B 的第 3 个 `add_workflow_node` 多次返回不合法 JSON，首次复现为 3 次调用、7.951 秒。原始异常被公开投影丢弃。现在持久化工具名与主机生成的 JSON/字段/类型错误说明，截断到 500 字，不发布原参数或任意异常文本。
2. 提示词只引用目录，却没有完整说明动态输出键、受限 JSON Schema 子集、iteration 内部禁止节点和边的作用域。已按当前 validator/registry 补齐，未修改这些校验规则。
3. `update_workflow_node` 能解析内部节点引用，却只查顶层节点，真实错误为 `unknown step: gen_4`。更新查找现覆盖 iteration 内部节点；顶层连线工具仍不能跨入 body。
4. 整体替换 iteration body 时，旧子节点 client_ref 没有释放，合法同名替换触发 duplicate client_ref。现在先释放旧 body 引用，失败时恢复 config/引用表/计数器；没有放宽最终验证。
5. 新建非法请求的旧提示词要求校验并 finalize 空候选，导致模型反复补造替代能力。现在明确新建无有效候选时直接拒绝、不调用工具。
6. 资格脚本的局部修改用例缺少 current_candidate，和生产不一致。改为复用生产 `_skill_context_message`；保留原有成功判定，未放宽 fixture。

未关闭的问题：27B 最后 health 轮的 **V1 workflow_graph_edit** 连续新增节点，34 次模型请求、33 次工具调用后上游 HTTP 400；尚未拿到该 400 的具体响应错误，也没有证明重复新增的根因。不能把它归为已修复的 V2 iteration 问题，亦不能将此前 6/6 当作最终资格通过。

## 4. 真实验证

表格是实际已执行样本，不是计划。模型次数按 audit 中的实际请求记录核对；本表样本逻辑调用数与请求记录数一致。Workflow Planner/Builder 使用结构化模型调用，所以工具数为 0。

| 用例 | 35B（模型/工具/耗时） | 27B（模型/工具/耗时） |
|---|---|---|
| 资格：普通 Skill | 通过；7/7/7.015s | 通过；5/5/13.464s |
| 资格：Deep Agent Skill | 通过；8/8/9.027s | 通过；7/7/41.524s |
| 资格：局部修改 | 通过；10/10/10.047s | 通过；8/8/28.726s |
| 资格：Workflow 规划构建 | 通过；8/0/14.272s | 通过；7/0/31.647s |
| 资格：Workflow 图编辑 | 通过；8/8/5.872s | 失败；34/33/69.444s |
| 资格：非法请求拒绝 | 通过；1/0/2.461s | 通过；1/0/7.620s |
| 真实需求：用药点评 Skill | 通过；6/6/9.194s | 通过；6/6/21.216s |
| 真实需求：批量点评 Workflow | 通过；10/10/19.521s | 通过；9/12/28.270s |

27B 在记录前的最后一轮是 6/6（详见 official-qwen3.8-27b-dry.json）；表中资格数据使用最后真正写 health 的 5/6。35B 使用最近一次通过 6/6 的数据。过程中的失败保留在 reproduction-history.json 和相关日志中。

唯一 health 写入：`llmh_46552a9b74134f269d075e712212c1a7`，`gate_phase=manual`、`passed=false`、6 个用例。已从数据库只读确认，`authoring_model_is_qualified(qwen3.8-27b)=false`；创作路由仍是 `qwen3.6-35b-a3b`。没有用另一次 health 写入覆盖失败。

验证方式：从本 worktree 导入 app，在服务层显式传入 resolver 为指定 model-id 解析出的 route；没有改 llm_task_routing。数据库连接设置 `default_transaction_read_only=on`；LLMClient 子类把所有调用审计留在本地 JSON，避免写 llm_call_audit。仅官方 `_record_qualification` 使用独立短事务写 llm_capability_health。entrypoint.py 调用官方脚本 main，保留 --model-id/--record-health 语义与判定。

四份候选见 results/*-skill.json 与 *-workflow.json 的 candidate 字段。它们是服务层草稿产物，没有应用、创建 Skill/Version 或写入用户会话。

## 5. 文件、测试与未完成事项

改动文件：

- `backend/app/core/config.py`
- `backend/app/llm/client.py`
- `backend/app/services/general_authoring_agent_service.py`
- `backend/app/services/general_authoring_session_service.py`
- `backend/tests/unit/test_general_authoring_session.py`
- `backend/tests/unit/test_general_authoring_workflow_v2.py`
- `scripts/validate_general_authoring_fixtures.py`
- `backend/tests/unit/test_general_authoring_budget.py`

- 运行前确认 app 路径为本 worktree/backend/app/__init__.py。
- 按要求从 backend 执行 general_authoring unittest discover；最终 306 项通过。基线 299 项、3 个相对脚本路径错误已修复。新增覆盖预算推导、配置值、迟到 finalize、网络重试共享剩余预算、总工具上限、失败持久化/无原文泄露、内部节点更新与整体 body 替换回滚。
- 末尾补齐资格脚本 V1 图编辑预算显式对齐生产的 24；该调整后没有重跑/覆盖 health。记录轮的该用例当时使用共享默认 41，因此当前代码的最终资格仍需重新验收，不能宣称完成。
- 未跑全量测试；未做浏览器交互验收。UI 能显示说明的结论来自既有 rendering 代码与服务/存储测试，不冒充浏览器实测。
- 未提交、推送、应用草稿、改路由、停止/重启现有 :8000/:3000 服务；没有操作另一个 worktree。
- 当前仍需：定位并关闭最终 V1 资格失败、重新完成正式资格验收、核实中间机生效超时。**NOT READY**。
