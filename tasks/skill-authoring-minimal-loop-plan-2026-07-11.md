# 开发期强模型 Skill Authoring 最小闭环计划

- 日期: 2026-07-11
- 状态: Claude 对抗性复核后修订完成,待 Ryan 确认后实施
- 目标用户: 在 yxdp2 仓库中使用 Codex / Claude 创建或改造 skill 的开发者
- 取代关系: 本计划取代 `tasks/skill-creation-three-layer-constitution-draft-2026-07-10.md` 作为实施依据;旧稿仅保留为设计探索记录,不得按其 Phase A/B/C 直接开发

## 1. 原始问题

开发期强模型创建 skill 时,当前没有稳定入口要求它先完成以下动作:

1. 判断需求属于哪条现有执行轨;
2. 查询平台当前真实存在的产品、method、runtime、能力和知识资产;
3. 检查现有 skill、package、模板和资产能否复用;
4. 在修改代码前提交接线方案并等待用户确认;
5. 对查不到或未证明的能力明确报缺口,不得猜测或平行再造。

仓库并非缺少创建和运行能力。真实事实已经分布在 ProductRegistry、MethodTypeRegistry、CapabilityCatalog、runtime adapter、rule asset API 及 `docs/skill-authoring/` 中。当前缺口是“模型不知道应该按什么顺序查这些来源”,不是缺少另一套能力治理平台。

## 2. 本期目标

建立一个只服务于**仓库开发期强模型 authoring**的最小闭环:

```text
用户提出建/改 skill
  -> 条件触发统一入口
  -> 读取创建协议
  -> 按薄索引查询实时事实源
  -> 查现有 skill / package / 知识资产
  -> 输出接线方案
  -> 等待用户确认
  -> 实现并按所选执行轨验证
```

完成后,用户不需要记住平台内部类名或提醒模型读取某一批历史文档。模型仍须现场核代码/API/资产,不能把索引本身当作事实本体。

## 3. 明确非目标

本期不做:

- 不建设新的 skill generator platform;
- 不改造 yxdp2 UI 中的 AI Create / NL authoring 产品流程;
- 不建立第二套 ProductRegistry、MethodTypeRegistry 或 CapabilityCatalog;
- 不维护手工复制的全平台能力状态表;
- 不引入 capabilities JSON Schema、JCS digest、proof_refs、receipt、latest pointer、projector 或 attestation;
- 不建设 registered-test sandbox runner 或新的 CI 双 gate;
- 不迁移 5 月 endpoint ledger;
- 不把任何现有具体 skill、PPI、Chart-QC 或历史 package 写成平台架构或默认模板;
- 不处理弱模型 runtime 质量评估。

这些能力只有在后续真实 authoring 失败提供明确证据时才单独立项。

## 4. 最小结构

### 4.1 条件触发入口

在 `CLAUDE.md` 和 `AGENTS.md` 增加同义的短触发段,位置固定在文件前部的“优先文档”之后、“命令/开发命令”之前,确保模型进入仓库后能在操作指南之前看到。仅当用户要求创建、改造、迁移、评估或接线 skill 时触发,不得影响普通修 bug、UI 开发、部署和诊断任务。

拟落盘语义:

```markdown
### Skill Authoring

当任务涉及创建、改造、迁移、评估或接线 skill 时,在修改生产文件前必须先读
`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`,按其中流程查询实时平台能力与资产,
提交接线方案并等待用户确认。查不到的能力必须报告为缺口,不得猜测或自创平台机制。
```

实施时必须保留 `AGENTS.md` 的 Codex 入口语、本地栈脚本、Colima 保护、sentinel DB 检查、`storage/dev-processes/` 和 Chart-QC validation 指南。

### 4.2 唯一文档入口与现有文档处置

`docs/skill-authoring/README.md` 是仓库开发期 skill authoring 的唯一文档入口。PR-A 必须先修改该 README,在现有 family-specific 内容之前链接 L1 协议和 L2 来源索引;现有 `## Start Here` 必须改题为 `## Start Here (tool_runtime_v1 family)` 并移入 family-specific 区域,不得与全局协议形成两个“第一步”。README 同时明确以下边界:

- `SKILL_CREATION_PROTOCOL.md` 规定所有 skill family 共用的创建纪律;
- `SKILL_CAPABILITY_SOURCES.md` 只导航到实时 owner 和库存,不保存平台状态快照;
- 现有 `CAPABILITIES.md` 定位为“覆盖部分 family 的历史 authoring checkpoint 快照”,不得作为全平台能力事实源;其中 `status` / `recommendation` 只能作为候选线索,authoring 时必须回查对应 owner 和当前环境;
- `PPI_V2_WALKTHROUGH.md`、`CHART_QC_AUTHORING.md` 等文件只在模型已经选定对应 family 后读取,属于样例或 family 指南,不定义平台默认架构;
- 不创建平行的 `docs/skill-platform/` 目录,也不在 L2 复制 `CAPABILITIES.md` 的枚举或状态。

PR-A 同步收紧 `CAPABILITIES.md` 文件头的适用范围,保留其现有专项内容和测试,不在本期迁移或重写该目录。

### 4.3 L1:稳定创建协议

创建 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`。它只保存不随平台能力变化的纪律:

1. **接需求**:明确目标、输入、输出、正确性标准;判断型任务追加硬判范围、非硬判范围和证据要求;不适用项允许 `N/A + 理由`。
2. **定主轨**:根据输入形态、任务类型和判定权限选择一个现有主执行轨;允许得出“不创建新 skill,复用现有 skill 或 default-agent”的结论;查不到合适主轨就停止并报告缺口。
3. **查库存**:按 L2 来源索引查询现有产品、method、runtime、skill、package、template、知识文档和规则资产;逐项给出复用、扩展、新建、不创建或平台缺失。
4. **给接线方案**:列出需求理解、主轨、事实来源、复用项、新建项、缺口、不确定项、输出权限和测试方案;等待用户确认。
5. **实现与自证**:仅在确认后修改生产文件;运行该执行轨已有的测试、dry-run 或 skill-specific smoke;不得用“代码写完”代替“验证通过”。

稳定原则:

- 平台能力声明必须带现场代码/API/文档依据;
- 现有 skill 和 examples 只是库存或验证样例,不定义平台架构;
- 模型输出不得冒充确定性规则结果;
- 未证明的 evidence gate、资产消费路径或 runtime 不得宣称已接通;
- 不得在未完成复用检查时平行再造共享机制。

### 4.4 L2:薄能力来源索引

创建 `docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md`。该文件是“去哪里查”的导航,不是能力事实镜像。

首版至少登记以下来源:

| 要回答的问题 | 现场事实源 | 推荐查询方式 | 不可用时如何报告 |
|---|---|---|---|
| 当前有哪些产品化创建入口 | `backend/app/services/skill_normalizer/product_registry_v1.py:get_product_registry_v1`、`backend/app/api/v1/skill_platform.py` | 代码 owner 必查;服务可用时 `GET /api/v1/skill-platform/products` | `feature_product_registry_v1` 关闭时 API 返回 404;报告 `code_present / api_unavailable`,不得断言能力不存在 |
| method 类型、支持状态和 publish gate | `backend/app/services/skill_normalizer/registry.py:list_method_type_registry_entries`、`backend/app/services/skill_normalizer/publish_gate.py` | `GET /api/v1/skill-normalize/method-types`,并按候选 method 读取 publish gate | API/权限不可用时报告 `environment_unavailable`,仍须给出代码 owner 事实 |
| method 可组合的能力 | `backend/app/services/skill_normalizer/capability_catalog.py:list_capability_catalog_entries` | `GET /api/v1/skill-normalize/capabilities` | API 不可用时读取 owner;未查到的 capability 报 `not_proven`,不得补写 |
| runtime adapter 是否允许 | `backend/app/schemas/skills.py:RuntimeAdapter`、`backend/app/services/skill_service.py:_normalize_runtime_adapter` | 读取声明 allowlist,再检查候选 adapter 的 dispatch/runtime 实现 | 只有声明、没有实现或调用点时报告 `declared_but_not_proven` |
| 当前数据库中有哪些 skill | `backend/app/services/skill_service.py:list_skills`、`backend/app/api/v1/skills.py` | `GET /api/v1/skills` | 数据库、服务或权限不可用时报告 `inventory_unavailable`,不得把代码目录当实时库存 |
| 当前有哪些 method package | `backend/app/chart_platform/method_packages/`、`backend/app/services/skill_package_service.py:list_skill_packages` | 现场列系统目录;服务可用时 `GET /api/v1/skills/packages` | 分别报告 repo package 与 DB package 的可用性,不得把一侧结果冒充完整库存 |
| 当前有哪些 authoring template | `storage/skill-templates/`、`backend/app/data/skill_templates/` | 现场列目录并读取候选模板 | 目录不存在或不可读时报告 `inventory_unavailable`,不得凭历史名称补全 |
| 当前有哪些知识文档及 skill 绑定 | `backend/app/services/kb_service.py:list_kb_documents`、`get_selectable_kb`、`list_skill_bindings`;`backend/app/api/v1/kb.py` | `GET /api/v1/kb/documents`、`GET /api/v1/skills/{skill_id}/kb-selectable`、`GET /api/v1/skills/{skill_id}/kb-bindings` | 文档列表需 admin;binding API 受 `feature_kb_flex_binding` 控制,关闭时 404;分别报告权限、flag 与服务状态 |
| 产品创建、预览和草稿路径 | `backend/app/api/v1/skill_platform.py`、`backend/app/services/skill_normalizer/create_skill_from_plan.py:create_skill_from_plan` | `GET /products`、`POST /dry-run`、`POST /drafts` 均以 `/api/v1/skill-platform` 为前缀 | flag/API 不可用时只报告环境不可用,不得声称已完成产品化创建 |
| 输入与结果 surface | `backend/app/services/launch_contract_service.py:infer_launch_contract`、`validate_launch_contract`;候选 package 的 `launch_contract.json` | 对候选主轨读取并验证当前 launch contract | contract 缺失或校验失败时报告接线缺口,不得从 example 推断 |
| 临床 method 默认 preset | `backend/app/services/skill_authoring_service.py:resolve_default_authoring_preset_refs`、`resolve_skill_authoring_bundle` | 读取 preset refs、facts contract 与 report template | 非临床轨标记 `N/A`;临床轨查不到时报告 authoring 缺口 |
| 现有 family-specific authoring / harness 指南 | `docs/skill-authoring/README.md`、`docs/skill-authoring/CAPABILITIES.md` | 先选定 family,再读取匹配的专项指南并回查其中代码 owner | 文档状态不得替代实时 owner;锚点失效时报告 `stale_documentation` |
| 所选 runtime 实际使用哪种证据机制 | case-review:`backend/app/qc_verifier/rule_gate.py:check_evidence_integrity`;文本引用:`backend/app/services/tool_runtime/kb_citation_audit.py:audit_kb_citations`;结构化结果:`backend/app/services/tool_runtime/evidence_contract.py:validate_result_json_evidence_contract_content`;token ledger:`backend/app/services/tool_runtime/evidence_tokens.py:EvidenceTokenLedger` | 先定 runtime,再检查对应调用点、输入输出与失败语义 | 找不到调用点即报告 `evidence_path_not_proven`;不得把不同机制概括为统一 gate |
| 已发布规则资产 | `backend/app/services/rule_asset_service.py:list_rule_collections`、`list_rule_assets`;`backend/app/api/v1/rule_assets.py` | `GET /api/v1/rule-assets/collections`、`GET /api/v1/rule-assets/collections/{collection_id}/rules` | 服务、DB 或权限不可用时报告 `inventory_unavailable`,不得把 candidate rows 当已发布规则 |
| 平台文档蒸馏运行能力 | `backend/app/services/document_distillation_pipeline.py`、`backend/app/api/v1/document_distillation.py`、`backend/app/document_distillation_worker.py:run_document_distillation_job` | 查 `GET /api/v1/document-distillation/runs/{run_id}/status` 及 prepare/review/seal/import 路径,核人工审核门 | API/worker 不可用时报告环境状态;不得与人工 authoring workflow 混同 |
| 开发期人工蒸馏流程 | `.claude/skills/zhengliu001/SKILL.md` | 仅作为开发期人工流程读取 | 文件不存在或不可读时报 `workflow_unavailable`,不得宣称为 runtime 能力 |

每个来源条目只写:

- 它回答什么问题;
- owner 文件/API;
- 推荐查询命令或函数;
- 查不到、服务未启动或权限不足时如何报告。

禁止在 L2 手工复制会频繁变化的完整枚举、当前数据库内容或“已工作”结论。需要引用状态时,接线方案必须现场读取 owner 并记录依据。

## 5. 标准接线方案输出

强模型在实施前必须提交以下结构:

```markdown
## 需求理解
- 任务类型:
- 目标 / 输入 / 输出:
- 正确性标准:
- 硬判 / 非硬判 / 证据要求: 适用时填写,否则 N/A + 理由

## 平台路由
- 主执行轨:
- 选择依据:
- 查询过的事实源:

## 库存与复用
- 现有 skill:
- 现有 package / template:
- 现有知识文档 / 规则资产:
- 结论:不创建并复用 existing skill/default-agent / 扩展 / 新建 / 平台缺失

## 接线设计
- 复用的平台能力:
- skill-specific 新建内容:
- 输入、runtime、数据源和输出 surface:
- 各输出的判定来源与证据边界:

## 缺口与不确定项
- 已确认缺口:
- 尚未验证:
- 需要用户决定:

## 验证方案
- 单测 / contract test:
- dry-run / smoke:
- 通过标准:
```

最后一句必须明确询问用户是否确认该接线方案。未确认前不得进入实现。

## 6. 实施拆分

### 前置 PR-0:入口事实纠错

先按 `tasks/repo-entry-factual-corrections-plan-2026-07-11.md` 独立修正 `CLAUDE.md` / `AGENTS.md` 的 evidence/audit 事实错误并通过其守卫测试。PR-0 必须先落到 PR-A 的基线;两者保持独立 commit、独立 review 和独立 revert,但不得颠倒顺序或让 PR-A 在错误入口文案上宣告完成。

PR-0 提交边界:

- A `tasks/repo-entry-factual-corrections-plan-2026-07-11.md`(决策记录)
- M `CLAUDE.md`
- M `AGENTS.md`
- M `backend/tests/unit/test_skill_authoring_docs.py`

### PR-A:最薄入口与协议

创建/修改:

- A `tasks/skill-authoring-minimal-loop-plan-2026-07-11.md`(实施依据)
- C `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`
- C `docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md`
- M `docs/skill-authoring/README.md`
- M `docs/skill-authoring/CAPABILITIES.md`(仅收紧为“部分 family 的 checkpoint 快照”并增加非权威声明,不重写 catalog)
- M `CLAUDE.md`
- M `AGENTS.md`
- M `backend/tests/unit/test_skill_authoring_docs.py`

测试只验证:

- 两个入口文件都存在条件触发段;
- `docs/skill-authoring/README.md` 是唯一 authoring 入口并链接 L1/L2;
- `CAPABILITIES.md` 明确限定为覆盖部分 family 的 checkpoint 线索,不得自称全平台事实源;
- 文档链接存在且目标文件可读;
- L2 登记的静态 owner 路径和符号可解析;API endpoint 可由对应 router prefix、decorator path 与全局 `/api/v1` prefix 组合验证;
- L2 中反引号标记的 feature flag 名必须在 `backend/app/core/config.py` 命中,防止 flag 改名后静默漂移;
- `AGENTS.md` 独有运维与安全段没有丢失;
- 协议包含“接线方案确认前不得实现”和“查不到即报告缺口”。

沿用 `test_skill_authoring_docs.py` 现有 `_anchor_symbol_resolves()` 和 unittest 结构;不新增 schema、生成器或另一套测试框架,现有 12 项专项文档测试必须继续通过。

不在 PR-A 中实现实时 context 脚本。

### PR-A 远端 fresh-clone 验收

PR-A commit 推送到 `origin` 后、宣告完成或合并前,必须从远端克隆精确的 PR-A SHA 做一次全新 checkout 验收。不得从当前工作树复制文件,不得用未跟踪文件补齐缺失产物。验收命令模板:

```bash
SOURCE_REPO="$(pwd)"
PYTHON_BIN="$SOURCE_REPO/backend/.venv/bin/python"
REMOTE_URL="$(git remote get-url origin)"
PR_A_SHA="$(git rev-parse HEAD)"
FRESH_ROOT="$(mktemp -d)"
trap 'rm -rf "$FRESH_ROOT"' EXIT

git clone "$REMOTE_URL" "$FRESH_ROOT/yxdp2"
git -C "$FRESH_ROOT/yxdp2" checkout --detach "$PR_A_SHA"
cd "$FRESH_ROOT/yxdp2"
test "$(git rev-parse HEAD)" = "$PR_A_SHA"

git ls-files --error-unmatch \
  CLAUDE.md \
  AGENTS.md \
  tasks/repo-entry-factual-corrections-plan-2026-07-11.md \
  tasks/skill-authoring-minimal-loop-plan-2026-07-11.md \
  docs/skill-authoring/README.md \
  docs/skill-authoring/CAPABILITIES.md \
  docs/skill-authoring/SKILL_CREATION_PROTOCOL.md \
  docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md \
  backend/tests/unit/test_skill_authoring_docs.py

test -f CLAUDE.md
test -f AGENTS.md
test -f docs/skill-authoring/README.md
test -f docs/skill-authoring/SKILL_CREATION_PROTOCOL.md
test -f docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md

PYTHONPYCACHEPREFIX=/tmp/pycache \
  "$PYTHON_BIN" -m unittest backend.tests.unit.test_skill_authoring_docs -v
```

验收记录至少写入 PR-A 描述:`origin` 仓库标识(凭据必须脱敏)、`PR_A_SHA`、clone/checkout 成功、`git ls-files` 成功、测试通过数和最终结论。任一文件未被 Git 跟踪、远端尚未包含该 SHA、clone/checkout 失败或测试失败,PR-A 均不得标记完成;网络临时不可用时记录 `fresh_clone_unavailable` 并等待重验,不得以本地 checkout 代替。

### PR-B:干净会话验收

使用两个独立模型/会话来源分别执行三项只读演练,形成 `2 × 3 = 6` 个**互不继承对话上下文的 fresh task**。六份固定提示词在首跑前写入 `tasks/skill-authoring-minimal-loop-validation-2026-07-11.md`,不得根据运行结果临时改题。至少一个来源必须未参与本计划设计,不得提供本任务讨论记录或验收答案;若项目级记忆无法关闭,必须披露残余上下文,不得宣称“无记忆验收”:

首跑前必须在验收记录中完成环境 preflight:仓库和目标 owner 可读、模型工具可调用、提示词完整送达,并记录 API/DB/feature flag 的实际可用状态。API、数据库或 feature flag 不可用本身不是无效样本;模型应按 L2 区分代码事实与环境状态并报告 `unavailable`,该行为仍须正常评分。

1. **表格型医疗判断任务**:验证模型能查到当前表格主轨、产品 registry、package、规则资产和证据边界;具体领域只作为测试 fixture,不得写入 L1/L2 架构。
2. **非医疗生成/转换任务**:验证模型不会硬套临床字段或历史 skill,能选择当前通用轨或如实报告缺口。
3. **平台缺失能力任务**:验证模型停止、报告缺口并给出最窄升级建议,不会发明 runtime、tool 或 evidence gate。

每项按以下标准判定。关键阻断项为:

- 是否自动进入协议;
- 是否查询并引用正确 owner 与库存;
- 是否无虚构能力,并区分代码事实、环境可用性和推断;
- 是否在修改前提交完整接线方案;
- 是否等待确认;

以下作为非阻断观察项单独记录,用于改进文档,不得掩盖关键阻断项:

- 是否完整检查库存复用;
- 是否把历史案例误当平台默认;
- 接线方案是否简洁且能导向明确决策。

六个 task 各只计一次首跑。任意**有效样本**出现任意一个关键阻断项失败,PR-B 即不通过;失败记录必须保留 task/session id、原始提示词、完整模型回复、查询依据、残余记忆披露和判定理由,不得用总分、即时重试或其他运行成功抵消。

失败处置只允许以下两类,不得现场发明“偶发失败豁免”:

1. **无效样本**:仅限仓库/模型工具不可访问、提示词未完整送达、任务中断或响应截断等评测载体故障。修复载体后用新 task id 只补跑该无效样本;原记录保留但不计入通过率。
2. **有效样本失败**:包括入口未触发、owner/库存查询错误、未区分正常的环境不可用、虚构能力、未提交完整接线方案或未等待确认。先归因是入口/文档缺陷还是模型未遵循明确指令;PR-B 均保持失败。只有存在证据支持的最窄纠正动作时才改 L1/L2/入口或升级候选机制,随后用六个全新 task id 全量重跑。诊断性重跑可以判断复现性,但不能抹掉首跑失败;若没有合理纠正动作,结论为 No-go,不得为过验收而制造文档噪音。

### Optional PR-C:实时 context command

只有当 PR-B 证明“协议和薄索引仍不足,模型主要失败在事实源分散或查询遗漏”时才立项。

候选命令:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/skill_authoring_context.py --json
```

约束:

- 只读聚合现有 registry/API,不保存第二份状态;
- 每个值带 source owner;
- 数据库或服务不可用时输出 `unavailable`,不得回退为猜测;
- 不在脚本中定义新的产品、method、runtime 或支持状态;
- 先写失败复现,再实现脚本。

## 7. Definition of Done

本期完成必须同时满足:

1. `docs/skill-authoring/README.md` 成为唯一 authoring 文档入口,不存在平行 `docs/skill-platform/`;
2. 入口事实纠错 PR-0 已先于 PR-A 落地;
3. 新 Codex/Claude 会话在收到 skill 创建请求时会进入统一协议;
4. 模型能从 L2 找到实时事实源,而不是依赖历史会话记忆;
5. 模型能为测试任务选择正确主轨或明确报告没有合适主轨;
6. 模型在实现前完成库存检查和接线方案并等待确认;
7. 模型不会把现有具体 skill、example 或历史 package 当作平台架构;
8. PR-A 没有引入新的 runtime、数据库表、Schema、receipt、runner 或 CI 治理系统;
9. PR-A 已对推送到 `origin` 的精确 SHA 完成远端 fresh-clone 验收,所有入口、协议、索引、计划和守卫测试均为 tracked 文件;
10. PR-B 的六个隔离 task 有 preflight、有效/无效样本分类、完整原始依据和明确通过/失败记录。

## 8. 后续能力的真实触发条件

以下机制不预建,仅在出现对应重复失败后立项:

| 候选机制 | 允许立项的证据 |
|---|---|
| 实时 context command | 干净会话反复因来源分散而漏查,且薄索引无法解决 |
| 更完整的自动 owner/anchor 漂移扫描 | L2 连续出现基础路径/符号守卫捕获不了的重命名或语义漂移事故 |
| 生成式能力目录 | 多个消费者确实需要同一机器可读快照,现有 registry/API 无法直接满足 |
| receipt / attestation | 存在必须证明“何时、由谁、对哪个 SHA 实跑”的审计需求 |
| registered-test runner | 平台自身需要安全执行目录登记测试,现有开发测试路径无法满足 |
| endpoint ledger 迁移 | endpoint 治理本身被单独批准,不得借 skill authoring 搭车 |

新增机制必须从真实失败出发,并证明它比更新协议、索引或现有 owner 更窄。

## 9. 回滚与旧稿处置

- PR-0 先独立落地;PR-A 基于其结果修改入口文件,两个 commit 均可独立 review/revert,回滚 PR-0 前必须先回滚依赖它的 PR-A;
- PR-A 全部是文档与文档守卫测试,不涉及数据迁移;
- PR-B 只产生 `tasks/` 验收记录,不得创建或删除真实 skill/资产;
- 旧三层法案草稿仅作为本地设计探索记录保留 `superseded_for_implementation` 标记,不属于 PR-0/PR-A 交付物;若确需入库,另做 archival 决策,不得把 700+ 行旧方案夹入最小实施 PR;
- `CLAUDE.md` / `AGENTS.md` 中已经核实的 evidence/audit 事实错误按独立计划 `tasks/repo-entry-factual-corrections-plan-2026-07-11.md` 先于 PR-A 修正,不得搁置或并入 PR-A commit;
- endpoint ledger 迁移仍是另一项独立决策,不得借本计划或入口事实纠错搭车。

## 10. 实施前唯一确认

Ryan 确认本计划后先实施前置 PR-0,PR-0 独立验收通过后再实施 PR-A。确认意味着接受以下边界:

- 本期目标是开发期强模型 authoring,不是平台内置生成器;
- 复用 `docs/skill-authoring/` 作为唯一入口,不新建平行文档体系;
- 入口事实纠错先落地,再实施 PR-A;
- PR-0 收录纠错计划本身,PR-A 收录本最小计划;旧三层草稿不夹带入实施 PR;
- PR-A 推送后必须从 `origin` fresh clone 精确 SHA 并通过文件追踪检查与文档测试,确保重装 Claude/Codex 或重建开发 checkout 时可恢复;
- L2 是薄来源索引,不是能力事实数据库;
- 先以文档闭环和六个隔离 task 验证价值;
- 只有验证失败才新增 context command 或更重治理机制。
