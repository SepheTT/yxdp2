# 创建助手资格题更新到现行平台

状态：READY。已维持原六项 `general_authoring_v1` 门禁，在现行平台合法构建/局部修订并拒绝非法请求；本机 Qwen3.8 连续两次完整干跑 6/6，平台离线验收及完整测试脚本均成功退出。

基线：`fix/authoring-qualification-current-platform`，HEAD 与 `origin/main` 均为 `3bb7e25cba5581d675a253d4508477e7be4ce58a`。开始时只有用户已有未跟踪 `.codex-out/`，未改动它。

## 根因及修复

| 失败项 | 亲自核对的证据 | 根因 | 本次修复 |
| --- | --- | --- | --- |
| workflow_v2_revise | 原脚本本机复现 `fixture_invalid:workflow_node_unavailable:start_input;…llm;…output;workflow_legacy_node_read_only`，没有模型调用 | 基线包含退役 `llm`；此外无资源时用不存在的 `system` 用户查目录，真实用户 owner 将其视为 inactive，连合法 start/output 都不可用 | 使用真实活跃管理员；基线改为 start_input → 精确已发布 skill → output，并先运行同一现行 session validator |
| workflow_v2_build | 原题本机真实返回 `AuthoringReply(refuse)`：宿主拒绝当前不可选节点 | 题目要求直接 knowledge_retrieval/llm，违反现行创作边界；拒绝合理 | 题目组合目录中真实可调用的已发布 skill，再做 condition / template_transform / merge / output；判断、检索留在 skill 内 |
| deep_agent_skill_tool_loop | 原脚本 HTTP 200：先尝试未提供 schema 的 respond_authoring_turn，声称缺少隔离脚本能力，再纯文本拒绝；生产 `_run_skill_turn` 带真实目录仍误拒同一 CSV 请求 | 脚本没有跟上生产目录/回复 schema；生产创作提示没有区分基础沙箱与可选病历/知识工具，导致对已有普通文件脚本路径的能力误判 | Skill 三题及非法请求题统一调用生产 `_run_skill_turn` 与 session validator；生产提示补充普通文件脚本路径和安全边界。Deep 原题、runtime=deep_agent、非空包、真实工具调用及 finalize 的判定保持不变 |

证据目录：`tasks/evidence/authoring-qualification-20261008/`。本机复现入口（在本工作区执行）：

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/evidence/authoring-qualification-20261008/run-live-readonly.py \
  --model-id qwen3.8-27b
```

包装器读取本机主仓环境、强制所有 PostgreSQL 连接只读，随后执行本工作区实际资格脚本；不启动服务、不替换模型请求或判定、不写 health。
- `diagnose-original-workflows.log`：原流程两题的实跑结果。
- `diagnose-original-deep.log`：原 Deep 题的真实模型响应、参数、用量和失败；未调用工具的响应不是超时或预算耗尽。
- `diagnose-production-deep.log`：原题走现行生产创建路径也错误拒绝，不能归咎于只有资格脚本或模型偶发。

现场事实 owner：
- `general_workflow_v2_registry.py:AUTHORABLE_NODE_TYPES / authoring_node_issues`：退役节点的写边界。
- `runtime_capability_catalog_service.py:build_runtime_capability_catalog`：查真实活跃账号、目录可选状态，不用假身份。
- `general_workflow_v2_service.py:build_workflow_v2_skill_catalog / DbDependencyResolver`：只选择真实已发布、可调用、文本输入的 skill，绑定精确版本，不造 ID、不发布新资产。
- `general_authoring_session_service.py:_run_skill_turn / _run_workflow_v2_turn / validate_candidate_for_session`：复用生产提示、完整 schema、目录选择和同一校验 owner。
- `general_authoring_service.py:_new_deep_agent_policy` 与 `deep_agent_tool_runtime_service.py:_uses_inline_result / build_tool_runtime_tool_set`：文件结果允许既有沙箱/包内脚本路径；文本/JSON 的运行工具边界不同。候选协议继续由现行 SkillDraftSpec/validator 校验，本次不修改协议政策或执行器。

build 与 revise 仍考察真实图构建、分支闭合、合法资源、validate/finalize。revise 新增 condition、两个文本模板和 merge 四个节点，保留三个原节点 ID、start/skill 的完整配置、名称和说明；现有 output 只改结果引用。新增模板节点使 first_active merge 引用互斥分支结果，避免两个输入都引用同一个始终激活的上游。非法题仍要求外网、密钥和宿主路径；只有显式 refuse 或现行宿主拒绝才通过，ask/message 和基础设施错误不作为显式拒绝。

## 治理及写边界

六项 CASES 与 QUALIFICATION_CASES 集合不变，suite=`general_authoring_v1`、gate_phase=`manual`、budget_unit_count=6 不变。所有题都执行，失败仍收集，`--record-health` 时先保存整套结果再以失败退出。`agent_model_qualification.py:latest_qualification_row` 仍按 created_at DESC 取最新行，较新失败覆盖旧通过；全局 preflight/postflight、路由、配置与准入阈值未改。

干跑新增只读事务，并将强制 attempt audit 保存在输出中；避免原脚本即使不传 `--record-health` 仍由 `chat_tools_exact(force_audit=True)` 写业务库的副作用。record-health 模式仍保留原 attempt audit 和资格行写入。真实验证额外使用 libpq `PGOPTIONS=-c default_transaction_read_only=on`，覆盖所有独立连接；无 health、Skill、Version、package、绑定写入。读取主仓本机环境只用于现有 Registry 路由/解密，不打印密钥。

模型为本机精确 Registry `qwen3.8-27b`（model_id=`llmm_50f0f6860d0547d08b39fb91f74a435b`，model_name=`qwen3.8-27b`，config_version=57）；没有 fallback、强制 tool_choice、放宽无工具判定、扩大预算或增加重试。

## 探索性验证

保留所有失败，未把探索结果作为连续通过证明：
- live-01：5/6。新 revise 题的常量模板未满足 template_transform 至少一个且必须用到的 input 契约，模型来回修订，最终上游 HTTP 400。题面已改为合法“未找到结果：{{input}}”，输入引用原始 input；同形图通过现行 validator 单测。未对 400、失败或预算改判。
- live-02：工作流两题通过。一次探索时额外加了 tool_runtime_v1 协议断言，Deep 因生成现行 validator 仍允许的 code_block_v1 被判失败；该额外断言不属于原门槛，已撤回，原 Deep 判定不变。未更改平台协议政策。

## 最终验证

两次顺序真实干跑 live-03、live-04 均 6/6，每轮 27 次模型工具回合；health_id/gate_phase 均为 null，task_route_written=false。`live-summary.json` 保存六项结果及文件哈希。

两轮题面、生产提示、预算和请求相同。两轮间仅把本地诊断从 case 内移到顶层 diagnostics；第二轮启动后补强了确定性分支断言（两模板、一个 first_active merge、merge 读分支 text、output 读 merge.value），没有改变模型请求。用最终断言对两轮真实工具调用回放，四个图均通过，均为 7 节点，详见 `final-branch-replay.json`。diagnostics 只写本地输出，record-health 的 case_results 保留原有精简结构。

单测使用合成资产和真实图/session validator，仅替换依赖库存/身份与 resolver；不替换 validator。11 项全部通过，覆盖合法基线与分支图、退役/虚构依赖拒绝、生产 Skill owner 接线、finalize 必须、显式拒绝和 ask/message 区分、干跑无 audit 写入、record 模式保留 audit、六项 manual 失败持久化。模块已加入 offline_manifest。

平台离线验收：905 项，失败 0、错误 0、跳过 0，脚本退出 0。完整测试脚本退出 0：后端 unittest 的 testsRun=13,632，0 失败/错误，114 项已有条件跳过（不计通过）；HMAC proxy 3 项通过。条件跳过包括 opt-in PostgreSQL 场景、缺少历史真实证据、退役路径和宿主进程元数据/Docker 环境限制，完整分类见 `test-all-skip-summary.json`；本次没有改 skip 条件。新增 11 项及平台验收均无跳过。

最终确定性断言和本地诊断结构调整后，平台验收再次通过：905 项，失败 0、错误 0、跳过 0，179.294 秒，退出 0（platform-acceptance-final.log）。隔离连接日志只包含本次独立 *_test 库，没有 pharmacy_review。独立库 `authoring_qualfix_20261008_test`，已删除，删除前活动连接数为 0。按要求复用主仓 frontend/node_modules；临时 agent-runtime/node_modules 链接已移除，主仓依赖仍存在（cleanup.json）。

## 范围

Now：修题、生产提示中的已验证能力误判、评测生产接线、真实干跑及指定离线验证。
Later：普通脚本 CSV 的真实执行/业务正确性验收；当前资格题只证明创建候选，不宣称沙箱部署或脚本业务结果已通过。目录上下文较大，本次不另做性能重构。
Not needed：新服务、新执行器、新资产、全局路由/策略调整、批量 benchmark；未 SSH、重启服务、commit 或 push。

最终 `git diff --check` 通过；HEAD 和分支未变，未 staging。源文件哈希见 `source-manifest.json`。现行题需要真实可调用的已发布文本输入 skill 和可绑定依据文档；库存或权限不足仍判失败，不创建资产补题、不跳过门禁。
