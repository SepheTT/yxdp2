# 两类创建入口草稿修复

状态：READY。两类入口的草稿、应用与 mock 试跑验收通过，最终全量通过；真实模型质量和现场耗时留给 Claude 按末尾步骤复验。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tableauthor`，分支 `fix/table-authoring-draft`，起点 `93936468b8f1b3dece9f5f16daab522149ad6397`。原有未跟踪 `.codex-out/` 未改动。

## 目标与范围

目标：独立表格、资料问答的已确认需求可以生成草稿、应用成未发布版本，并在 mock 模型下试跑。无模型路由时给出可读错误，不出现 `AttributeError`。仅移除这两类明确组合中不需要的构建模型调用，不优化正常模型推理。

按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和能力来源索引查过当前 owner、目录和资产；用户本次明确要求“直接修”，沿用其执行授权，不再次等待接线确认。此任务修创建平台，不新增专业 PPI skill；临床硬判范围与阈值 N/A，由用户需求原文和实际绑定资料提供，平台不补专业规则。

Now：修草稿保存、复用可选的资料问答运行轨、验证应用及 mock 运行。Later：Claude 使用原始长需求做真实质量和耗时复验。Not needed：新 runtime、新服务、全局模型策略、放宽目录或证据门、前端改版。

## 根因与改动

### 1. 独立表格 `None.provider_id`

修复前实际复现调用链：

1. `general_authoring_session_service.py:2315`，表格需求使用平台固定构图，因此 `resolved=None`。
2. 原 `general_authoring_session_service.py:2467`，保存成功候选时只对 batch 保留会话 provenance，对 table 仍调用 `route_provenance(conn, resolved)`。该调用在原 try/except 外，直接泄漏异常。
3. `authoring_model_governance.py:105` → 原 `:80` 读取 `resolved.provider_id`，抛出和现场完全一致的 `AttributeError: 'NoneType' object has no attribute 'provider_id'`。

这不是 iteration 节点取不到模型，也不是 PPI 发布证明资格校验导致。本路线没有本轮构建模型。

修复：`general_authoring_session_service.py:2316-2338,2369-2372,2481` 统一识别固定构图，保留创建会话已有 provenance；有模型调用的路径仍记录本轮路由，路由取值放入错误处理范围，只在 diff 非空时执行。零改动回合仍为 candidate_unchanged，保持原 revision/候选/可应用性。`authoring_model_governance.py:78` 对 None 给出稳定 `ProviderNotConfigured('route_unavailable')`；`general_authoring_session_service.py:115-125` 对 resolver 返回 None 给出“未配置可用的创建助手模型，请管理员检查模型路由”。没有擅自切换模型。

`test_table_authoring_draft.ConfirmedDraftPG.test_table_long_requirement_to_applied_skill_and_mock_trial` 使用真实 provenance 函数、mock registry 身份和真实隔离 PG，修复前复现上述 AttributeError，修复后覆盖需求→草稿→应用→两对象 mock 试跑。原 `test_user_table_review` 同类测试把 `route_provenance` 整体 mock 掉，遮蔽了这个故障；新测试不 mock 该函数。

继续使用 `user_table_review/v1` 的受控图、普通 workflow 模型路由及既有依据交付/核验。`test_user_table_review` 的发布证明反例仍检查普通路由、full-workflow 和当前模型快照；未改 `general_workflow_v2_service.py` 的 PPI 专用逻辑。

### 2. 资料问答草稿不合规

可确认的代码事实：

- `skill_brief.py:12` 的 question 输入是 text；`choice_errors` 要求 required text 输入、用户所选 text 结果。这个组合本身受支持，并不要求临床病历样板。
- 通用构建模型可以生成形状有效但不符合已确认选择的草稿。例如 JSON findings 输出虽然通过 `validate_skill_candidate`，对“页面文字”仍会被 `choice_errors` 拒绝为 `brief_result_not_connected`。新增反例验证此区别；不放宽校验器。
- 实际应用测试额外发现：`general_authoring_service.py:677-692` 的 default 草稿会写入 adapter=prompt，而 `runtime_capability_catalog_policy.json:5150-5164` 已退役该 adapter；真实 `create_skill_version` 会拒绝 `runtime_adapter_unavailable:prompt`。因此简单退回旧 Prompt 轨仍不能交付。
- 既有 `deep_agent + tool_runtime_v1` 和宿主 `search_skill_kb` 可选；实际 owner 为 `tool_runtime/tool_authority.py:8`、`deep_agent_tool_runtime_service.py:2349`。调用只检索本 skill 的绑定资料，保留 ACL 和宿主引用审计。

修复：`skill_brief.py:276-304` 仅为 create + question + 来源 runtime/bound + text 结果 + 非多步骤组合确定性生成最简可选 skill：一个必填文字输入、文字结果、原文专业要求、`search_skill_kb`、一个 references/method.md。不生成图、不添加脚本，不让模型重写业务要求。`general_authoring_session_service.py:2336` 接入。操作取数、文件/JSON 交付、多步骤、revise 继续原路线，新增反例约束这条边界。

必要的预检修复：`skill_service.py:3118-3154` 沿现有“工具在宿主执行、沙箱按需启动”的判定，把已实现的 `search_skill_kb` 纳入无脚本的宿主预检。现有 scripts/code_execution/node_runtime 检查原样保留。若不改，资料问答在应用阶段仍会无故要求 sandbox image；新增正反测试证明只检索能通过、增加 scripts/check.py 后仍失败。

所有固定草稿仍经过 `validate_candidate_for_session` 的实时目录、需求确认/覆盖、绑定 ACL、结果形状等校验；Apply 仍通过现有 package、version 与资源绑定 owner。草稿只是未发布版本，专业正确性仍需人工核对。

限制：原真实失败的模型候选和日志均不可恢复，本次 Redis 只读查询未找到带 brief 的原会话。因此不能断言原那轮究竟是哪一个 shape/choice 错误；确定修复的是已观测到的入口无法交付和实测的退役 adapter/预检阻塞，新增固定构建免去该组合的模型形状漂移。

### 3. 约 20 分钟耗时

只读查了现有 `llm_call_audit`，只输出会话 ID、次数、时间与错误分类，不读取提示词、凭据或 error_text：

- 2026-10-07（Asia/Shanghai）现存 authoring 审计只有 `gas_15ca807edc1b427d9736e105fef0bdf9`：4 次不同 logical call，retry_index 最大 0，全为 HTTP 200，无错误，累计模型 transport 79.804 秒；记录区间 01:39:55.344426～01:40:55.864478（审计时间是每次完成时间，不能当作首调用开始时间）。无法证明它就是 Claude 原两次失败中的一轮。
- 现存全部 authoring 会话的 transport 累计最大为 238.762 秒；该旧会话包含一次 ReadTimeout 重试。近期其他样本多为 6 次调用、约 53～216 秒。没有找到 1200 秒固定 authoring 超时证据。
- 当前代码的 authoring 默认预算为 240 秒（`core/config.py:925`）；每轮把剩余预算交给 transport（`general_authoring_agent_service.py:570-576`），transport 重试共享截止时间，并限定请求 timeout（`llm/client.py:583-595`）。聚焦测试继续覆盖剩余预算/超时/单次参数纠正。HTTP timeout 是传输超时约束，不是可抢占任意同步工作的严格总耗时保证。
- 固定表格原本不调用构建模型；这次资料问答明确组合也不再调用。新测试对两个入口的构建模型设为“若调用即失败”，确认→草稿均通过，因此不会在这两条生成路线产生多轮模型调用或无效修图重试。真正试跑仍使用原运行模型、预算和证据约束。

结论：现存审计支持通用 authoring 的主要可计量耗时在多轮模型 transport，但无法还原或确认报告中的 20 分钟。没有据此更改全局超时、重试或模型策略。

## 验证

- 新增 `backend/tests/unit/test_table_authoring_draft.py`：8 项，含 None 路由/身份错误、形状有效但结果选择不匹配、固定构建边界、长表格需求应用与 mock 运行、文字问答应用与 mock 运行、绑定资料落库与实际宿主检索调度、无脚本与有脚本预检反例。
- 聚焦最终：159 tests，OK，5.525 秒。日志 `/private/tmp/table-authoring-focused-final2.log`。包括完整 authoring session/service 回归及零改动回合。使用 `table_authoring_draft_20261007_focused_test`；应用落库及绑定写入真实测试 PG，只有模型/检索返回使用 mock，知识型预检函数未 mock。新建的未发布表格版本以 version_is_published=false 进行 Studio mock 运行。
- 修复前新测试首次 5 项：2 failures / 3 errors。其中两项明确复现 None.provider_id，另外包含早期合成文件 fixture 列名错误；不把 fixture 错误当生产根因。日志 `/private/tmp/table-authoring-before.log`。
- 第一轮全量：12895 tests，549.686 秒，1 failure / 0 errors / 114 skipped，退出码 1。`TestZeroDiffTurn.test_zero_diff_turn_does_not_advance_the_revision` 检出来源解析前移后对零改动回合做了不必要工作；修正为只对非空 diff 解析来源，保留原行为。没有修改这条旧回归的断言。日志 `/private/tmp/table-authoring-full.log`。
- 最终全量：12895 tests，OK (skipped=114)，540.395 秒，退出码 0。即 12781 项执行通过，114 项跳过，0 failures / 0 errors；新增 8 项均进入全量。日志 `/private/tmp/table-authoring-full-final.log`。使用新建 `table_authoring_draft_full2_20261007_test`；连接审计只有该库，`nonlocal-attempts.log` 为 0 字节。没有把跳过的真实模型/外部服务/sandbox 用例算作已验证。
- 没有前端改动，不适用前端类型检查/测试。`git diff --check` 已通过。

仓库根全量命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/table_authoring_draft_full2_20261007_test \
TEST_ISOLATION_REPORT_DIR=/private/tmp/table-authoring-full2-isolation \
YXDP2_TEST_MODE=1 \
PYTHONPYCACHEPREFIX=/private/tmp/table-authoring-pycache \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tableauthor/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v \
  > /private/tmp/table-authoring-full-final.log 2>&1
```

测试 bootstrap 禁止加载 `.env`，使用新的 loopback `*_test` 库、私有 Redis 和临时 storage，禁真实模型/非本机网络。未读或打印 `.env`，未调用真实模型、未配置被禁止的模型/供应商、未重启应用服务、未 commit/push。只读生产审计查询通过显式连接和 `default_transaction_read_only=on`，未修改生产数据库或 Redis。

最终改动共 7 个文件：4 个生产 owner（`authoring_model_governance.py`、`general_authoring_session_service.py`、`skill_brief.py`、`skill_service.py`），新增 `test_table_authoring_draft.py`，更新 `test_skill_brief.py` 的固定生成预期，以及本报告。最终 HEAD 未变化，所有改动未暂存。最终 `git diff --check` 通过。

## Claude 真实复验

前置：本次 `lsof` 证明当前 8000 后端 PID 21050 的 cwd 是主 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`，3000 前端 PID 21521 的 cwd 是其 frontend。用户要求不重启，本次没有部署或切换服务；先由获准负责本机运行的人员使后端加载这次补丁，并确认运行源码路径/版本，再复验。不要把主 checkout 的结果当作本 worktree 的结果。

1. admin 打开 `http://127.0.0.1:3000/skill-studio/ai-create?kind=skill`，重新创建会话，选择独立表格、运行时上传，粘贴原来的完整 PPI 长需求，保留逐对象结构化结果。点“整理需求，先核对”→“确认这些要求并生成草稿”。应出现可核对草稿、应用按钮，无 provider_id 异常；专业原文完整保留。应用后版本未发布，图为 `user_table_review/v1`。
2. 在同版本 Studio 试跑中上传含两张处方的 CSV/XLSX，确认列对应及处方分组键，启动。应逐处方得到结果和 Excel；无实际返回依据的问题结论应降为需人工。核对没有走 PPI 专用模型资格路线，不能把 mock 的通过当临床正确性证明。
3. 新会话选择资料问答、运行时上传、页面文字，不勾多步骤，贴入原需求。确认后应直接出现 skill 草稿，必填输入为文字、结果为文字，runtime 为 `deep_agent/tool_runtime_v1`，只有宿主绑定资料检索声明。核对原文后应用；不应要求 sandbox image。
4. 试跑时每次输入一张处方文字。未绑定资料时应明确缺口/需人工，不虚构依据；另建同组合、绑定可检索指南后应用并试跑，确认实际 search_skill_kb 调用限制在绑定范围，答案引用真实返回的出处，仍由药师审核。
5. 分别计时需求核对、确认→草稿、应用、试跑，不把运行模型耗时混入草稿生成；两条目标生成路线应无 general_capability_authoring_v1 新模型调用。若仍有长等待，保留会话 ID、请求起止与 llm_call_audit 的 logical call/retry/elapsed_ms 再定位，不重复无证据地调大预算。
