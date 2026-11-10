# 创建入口分流修复

实现和相关自动化验证已完成。尚未完成 Claude 独立审查与真实浏览器复核，不能合并。未提交、未推送。

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-createfix`
- 分支：`fix/create-entry-routing`
- 基线与当前 HEAD：`a34565ef70384fd177d48717c314dec4e256ac18`；开始时工作树干净。
- 日期：2026-11-11；用时小于 4 小时。
- 完成条件：仅“入口选择病历逐条检查 + 原批准函数成功”的普通新建进入 v3；其他新建恢复旧创建通路；未批准的已有 v3 草稿首屏即说明原因。合并前还须 Claude 审查和浏览器复核。

## 根因与现场核对

已读原始回归报告 `/Users/ryan/.yxdp2/ppi-small-model-exp/create-regress/REPORT.md`，并直接对比 `3778cac80` 与当前代码。旧 DescribeFirst、四种 processing、prepare/generate 与各自试跑代码仍完整，不需要重写。

问题在前端两处接线：FormPage 把所有普通新建无条件送入 LightQuestionnaireWorkspace；旧描述页又通过 onQuestions 转入问卷。v3 完成后固定进入病历 Bridge，而它读取批准配置失败时返回 503。表格、问答、文档既遭同一道门禁，又不属于该 Bridge 的输入范围。

批准 owner 是 `backend/app/services/packet_v2_contract.py:95` 的 `authoring_bridge_runtime`；它通过 `llm_registry_service.py:1294` 读取精确任务路由并验证完整 authoring_defaults、容量与 tokenizer。此查询链只读，不发模型请求。后端拒绝缺失批准是正确边界，本次不修改。

本任务修平台入口，不创建/改造具体 skill 内容。已读创建协议；资产、业务判断、输出证据内容为 N/A，原因是这些内容及运行轨均不变。接线采用用户本次已明确确认的方案。

## 改法

1. 新增 `GET /api/v1/general-authoring/forms/bridge-availability`，member 权限，直接调用同一个批准 owner。只返回 available 与缺失批准原因码，不返回运行参数、模型身份、密钥、端点。不新增持久化开关，不写草稿或注册表。
2. 普通新建先选“逐条检查病历 / 逐行检查表格 / 问答或处理资料/文档”。批准成功的病历选项进入轻问卷；其余进入 DescribeFirst。旧 DescribeFirst 的按钮与材料选择恢复原行为，不再转入 v2 问卷。
3. 新病历问卷预选并锁定“病历资料”，避免从该入口改选其他材料后仍进入病历 Bridge。该限制只针对本次新建会话，默认不改变已有草稿的材料字段。
4. 选择新病历入口时不立即修改空表单，避免 1.5 秒自动保存先创建旧草稿、挤掉新流程。保存时仍由原轻问卷写入 v3 标记。
5. 已有 v3 草稿在批准查询完成前不挂载问卷/Bridge。未批准时首屏给出保留说明和 `/skill-studio/create?creation=legacy` 新建入口；不会转换或覆盖旧草稿。查询失败可重试，也可用原方式新建。
6. 工作流、流程内子技能、已有旧草稿、已发布版本、后端生成门禁均保持原处理。新流程源码保留。

入口查询成功只说明进入当时的批准状态；后续保存、生成、试跑仍接受原后端门禁。若期间批准被管理员撤回，后端继续按原逻辑拒绝，不放宽规则。

## 分流表

| 场景 | 本机已批准 | 本机未批准 | 批准查询失败 |
|---|---|---|---|
| 普通新建：选择逐条检查病历 | v3 轻问卷 → 原 Bridge | DescribeFirst → 旧表单，encounter | 说明查询失败 → 原创建路径，encounter |
| 普通新建：选择逐行检查表格 | 原创建路径，table | 原创建路径，table | 原创建路径，table |
| 普通新建：选择问答或处理资料/文档 | 原创建路径，material，可再选 document | 同左 | 同左 |
| 已有 v3 草稿，未完成问卷 | 原问卷继续填写 | 首屏说明并给原方式新建入口，草稿保留 | 首屏说明、重试和原方式入口 |
| 已有 v3 草稿，已有 checkpoint | 原 Bridge | 同上；不请求草稿 bridge | 同上；不请求草稿 bridge |
| 无问卷标记的既有草稿/既有版本 | 原编辑/试跑路径 | 同左 | 不查询此状态 |
| 工作流新建、流程内创建子技能 | 原工作流路径 | 同左 | 不查询此状态 |
| 显式“用原来的方式新建” | DescribeFirst → 旧表单 | 同左 | 不查询此状态 |

问卷查询过程中，病历选项等待查询结果，表格和资料/文档可直接进入原路径。

## 改动文件

| 文件 | 改动 |
|---|---|
| `backend/app/api/v1/general_authoring.py` | 新增只读批准可用性接口，静态路由放在 UUID 草稿路由之前 |
| `frontend/src/lib/api.ts` | 增加无缓存的只读客户端函数 |
| `frontend/src/components/skill-studio/authoring-v3/CreateEntryRouting.tsx` | 新首屏类型选择、批准加载/错误提示、已有 v3 草稿阻断提示 |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.tsx` | 接入分流；撤掉旧 DescribeFirst → v2 问卷的分支，恢复旧按钮/材料选择 |
| `frontend/src/components/skill-studio/authoring-v3/LightQuestionnaireWorkspace.tsx` | 仅三个局部修改：可选 recordOnly 参数、该会话预选 record、该会话禁用材料下拉框 |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx` | 增加分流矩阵、v3 首屏保护、批准等待/失败重试、工作流隔离、批准后仍进入 Bridge 的真实组件测试 |
| `frontend/src/components/skill-studio/authoring-v3/Questionnaire.dom.test.tsx` | 两条原有新建测试改为先选已批准的病历入口；保留原文与离页保护断言 |
| `frontend/src/lib/authoring-form-api.test.ts` | 验证只读、无缓存、无草稿/模型/批准覆盖参数的传输 |
| `backend/tests/unit/test_creation_entry_routing.py` | 复用真实批准 owner；测试成员/管理员、缺失/不完整批准、原门禁、异常不误报、禁止模型异常不吞掉 |
| `tasks/create-entry-routing/` | 本报告、Claude 审查交接和本次验证证据 |

## 新增文案清单

- 标题：“你想让它做什么？”；说明：“按以后要处理的材料选择；接下来再写具体要求。”
- 类型：“逐条检查病历”“逐行检查表格”“问答或处理资料/文档”。
- 查询中：“正在查看病历检查可用的创建方式…”；已有草稿为“正在查看这台机器可用的创建方式…”。
- 已批准：“病历逐条检查使用逐题填写；表格和资料/文档使用原来的创建方式。”
- 未批准：“这台机器暂未开放新的逐条检查创建方式，管理员尚未批准所需设置。三类工作都可以用原来的方式新建。”
- 新建查询失败：“暂时无法确认新的创建方式是否可用。现在选择任一类型，都会使用原来的方式。”
- 草稿标题：“继续填写草稿”。
- 草稿未批准：“这台机器暂未开放这种创建方式，草稿已保留；可以用原来的方式新建。”；原因：“管理员尚未开放新的逐条检查创建方式。”
- 草稿查询失败：“暂时无法确认这台机器是否已开放这种创建方式。草稿已保留，请重新查看，也可以用原来的方式新建。”
- 操作：“用原来的方式新建”“重新查看”“返回”。

## 已执行验证

完整汇总见 [test-summary.json](evidence/test-summary.json)。以下均为实际完成的测试，不包含浏览器验收或真实模型生成。

| 检查 | 结果 | 证据 |
|---|---|---|
| `npm run test:authoring-forms` | 398/398，通过，含创建页 172 项及问卷相关脚本 | [authoring-forms.log](evidence/authoring-forms.log) |
| `npm run test:b2-bridge` | 79/79，通过 | [b2-bridge.log](evidence/b2-bridge.log) |
| `npm run test:workflow-cards-runs` | 23/23，通过 | [workflow-cards.log](evidence/workflow-cards.log) |
| 单独复跑 `npm run test:authoring-questions` | 61/61，通过；已包含在 398 项中，不重复累加 | [authoring-questions.log](evidence/authoring-questions.log) |
| `npx tsc --noEmit --incremental false` | exit 0，无诊断 | [tsc.log](evidence/tsc.log) |
| 相关后端模块，通过 xargs 串行运行 | 27 模块、569 项、27 个 OK、零失败 | [模块列表](evidence/backend-modules.txt)、[日志](evidence/backend-related.log) |
| `git diff --check` | 通过 | 收尾已执行 |

后端只运行 authoring_form*、general_authoring*、authoring_runtime_bridge*，另加直接相关的 b2_junction1 与新接口模块。未跑全量。工作树没有 `.venv`，使用主仓现有 venv 解释器，显式 `PYTHONPATH=backend`；新接口测试另断言 app 来自当前工作树。

隔离连接记录仅含 `create_entry_routing_test`，网络隔离记录为 0 次非本机访问。测试使用独立测试 schema/私有测试 Redis，不写业务库。模型调用全部为测试 mock，无真实模型请求。

DOM 验证包含：未批准时三类新建均进旧路径且不请求草稿 bridge；批准时只有病历进 v3；文档仍能在旧表单选择；已保存 v3 在有/无 checkpoint 时都在首屏拦截且不写草稿；新建工作流不查询批准；已有获批 checkpoint 仍挂载原 Bridge；病历类型选择等待超过自动保存时间也不会被旧草稿挤掉。

## 浏览器阻断与未完成项

真实浏览器复核**未完成**。独立 Next 预览已在 `127.0.0.1:3017` 编译并返回 HTTP 200；这仅证明页面可编译，不能证明页面交互或视觉通过。

- Playwright CLI 的缓存已放入 `/tmp` 后，Chrome 仍在启动阶段遭 macOS 沙箱拒绝（Crashpad / bootstrap_check_in Permission denied，SIGABRT）。
- 内置浏览器返回 `The browser access host is unavailable`。
- 未取得浏览器截图或完整网络捕获，没有“浏览器通过”“无 4xx/5xx”的结论。见 [browser-blocker.txt](evidence/browser-blocker.txt)。
- 本次独立预览进程已停止；生成的 `.next-create-entry` 与 Next 自动加入的 tsconfig include 已精确清理；没有重启既有服务。
- Claude 独立审查尚未执行。本轮按“不调用模型、Claude 提交”约束保留完整未提交改动，未自行启动 Claude 模型进程、提交或合并。

## 合并冲突交接与后续

**Now：** Claude 在当前工作树只读审查本次 diff；在可启动浏览器的环境，用合成接口响应复核批准/未批准两套分流和已有 v3 草稿提示。完成后按用户授权由 Claude 提交、合并。具体范围见 [CLAUDE_REVIEW_PROMPT.md](CLAUDE_REVIEW_PROMPT.md)。不需要调整产品方案。

**Later：** 无本次必需的额外增强。

**Not needed：** 批准配置修复、模型替换、运行协议改造、草稿迁移、新增服务、全量测试、远端部署或数据修复。

与 R1 的直接潜在冲突仅 `LightQuestionnaireWorkspace.tsx` 的三个局部修改，保留默认参数 false 即保留既有草稿行为。`frontend/src/lib/api.ts` 为共享大文件，新增函数只占 Bridge API 前四行，合并时保留双方即可。未改 `BridgeWorkspace.tsx`、`BridgeWorkspace.dom.test.tsx`、`BridgeGeneratePanel`、`authoring_runtime_bridge.py`、`per_check_packet_retrieval`、`read_skill_kb_section_tool`。未改病程段分支的 `packet_narrative_*`。

本次未访问两台测试机、未改主仓文件、未改本机批准/注册表；未提交、未推送、未合并。

verdict: NEEDS_DECISION
