# 评分/判断类技能路线 v3：院内模型判断 + 稳定性触发院外规则整理（2026-10-29 草案）

## 结论先行
- 院内不再让任何模型把标准“形式化”为规则（27b、DeepSeek、固定规则查问均已验证不可靠或会漏，见 route-review-2026-10-29/experiment/run-log.md）。
- 院内默认：模型按作者描述与绑定资料逐项判断，输出“逐项计分单”；平台负责出处核对与分数加总。
- 何时需要更严格的规则，不让作者判断：**试跑时同一案例跑两次，逐项比较**；不一致即提示“建议请开发人员整理规则”。作者也可主动申请。
- 院外开发人员用已验证的方法（强模型两次独立起草+交叉核对+作者答题+例子测试）产出规则包；规则包导入院内，按已合并的规则表运行能力由平台算分。

## 依据（实验数据）
- 结构简单、事实在资料里（病历质控模拟病历）：27b 两次全对且一致。
- 结构复杂、需外部事实（快速指南评托莱西单抗）：27b 两次 17/47 项不一致；加通用约束后一致性 46/48，但仍有推理错与结构关系错（指南推荐多算 11 分）。
- 强模型两次独立+仲裁+用户答 30 题：唯一做对过的组合。
- 盲测：换排版（两列“危险因素|分值”）或无格式的院内描述，按排版拆表即失效 → 不再走“院内自动拆表”。

## 够用标准（用户已确认）
平台保证：算分正确（加总由平台做）、事实有出处；作者负责规则理解；改规则不重跑模型（规则包落地后改分值秒级重算）。

## 流程
1. **院内创建（默认）**：作者写需求、绑定资料（书名匹配资料库已有）。不问规则问题；识别到评分类时不再进入 27b 起草（沿用 #1224“不需要规则表”出口作为默认）。
2. **运行：逐项计分单**：模型每项交一行（条目、判断/档位、分值、依据原文与出处）；平台核对出处（复用现有引用核对）、由平台重新加总（不采用模型自报合计）；结果页展示计分单。不含分值的判断类技能只做出处核对。
3. **试跑稳定性检查**：试跑时同一案例自动跑两次并逐项比较（条目判断、分值、结论）；不一致项列出，提示“规则理解不稳定，建议申请规则整理”。作者也可无条件主动申请。
4. **申请规则整理**：一键打包——需求描述、绑定的标准原文/资料清单、两次试跑的逐项差异（只含条目与判断，不含患者数据原文）、作者补充说明。导出为文件或经内容通道送达院外。
5. **院外整理（开发人员 + Claude/GPT 级模型）**：两次独立起草 → 交叉核对 → 原文没写清的问题清单（大白话、选项、答案不同的后果）交作者回答 → 生成规则包（rules/decision.json + 原文哈希 + 问答记录 + 例子 + 工具版本）→ 例子测试。
6. **规则包回院内**：上传/内容发布导入到该技能草稿；平台完整校验；作者看大白话规则；用已有试跑案例的冻结事实重算对比；确认后发布。运行时平台按规则表算分（已合并能力）。
7. **修改**：分值、上限等小改在院内直接改、秒级重算；结构性修改再走申请。

## 草稿续接
作者去申请/等待院外期间，草稿保存“等待规则包”状态与需求上下文；草稿列表可直达上传步骤（现有草稿能力需补此状态）。

## Now / Later / Not needed（待评审定稿）
- Now：逐项计分单输出外壳 + 平台加总 + 出处核对；试跑双跑比较与提示；申请打包；规则包导入校验；草稿“等待规则包”状态；撤院内 27b 起草链（保留通用 JSON 解析修补）。
- Later：院外整理工具化（把实验管线做成开发人员内部工具）；规则包改分值后的秒级重算与发布接受重算凭证（若首批规则包落地需要则提前）。
- Not needed：院内模型形式化规则、固定规则查问、院内自动拆表、公网工具、DeepSeek。

## 待评审问题
见 Codex 评审提示。

## 评审修订（gpt-6.1-sol xhigh，CHANGES REQUIRED；以下优先于上文）
1. **承诺改口**：平台保证“算术合计正确 + 事实有出处 + 不漏项（条目目录冻结时）”；互斥/封顶/次数/公式/等级等口径正确性来自技能口径或院外规则包，不是平台。有缺项只给部分合计并标明，不硬出等级。
2. **双跑只是提示信号之一**：另加缺证、漏项、非法分值、人工“结果不对”反馈。双跑条件：固定技能/资料/输入/模型参数、独立上下文、正式温度、不固定种子；按“对象 + 标准定位 + 冻结条目 ID”对齐比较判断、分值、缺失/重复，对不齐也算异常。只对首个试跑案例双跑，正式运行与批量不翻倍。复用通用 `preview-stream` 与 `trial_rounds`（`decision_trial_authoring_service` 需已有规则，不是通用双跑器）。
3. **逐项计分单外壳**：以 `TableRowAccumulator` 逐行提交为基础，借鉴 `check_items_contract` 的覆盖/降级；新增稳定条目 ID、数值、规则出处、事实出处、缺口状态与平台合计。`kb_citation_audit`（文字引用）与 `evidence_contract`（令牌）各管各的，都不证明推理成立。无分值技能同样要覆盖、身份与缺证降级。
4. **患者数据不出院**：申请包按白名单导出——需求描述、标准原文/资料清单、作者说明、出现不稳定的**条目名称**；不含判断结果与病历内容（判断本身会透露病情）。院外只用合成例子测试。
5. **规则包往返**：Now 用文件往返 + 小型导入适配（复用 `decision_rules_lifecycle` 校验/确认/编译/发布门禁，补原文哈希与草稿修订校验）；内容通道安装整项技能，不直接回填草稿，扩展放 Later。首次导入没有可复用的事实快照，须重新试跑；**发布仍要求按当前规则真实试跑一次**，不承诺“改完秒级再发布”（秒级重算只用于发布前看例子）。
6. **等待状态**：记在 `assist_json`（绑定修订），草稿列表摘要加标记，`FormPage` 恢复时优先进入上传；改需求使申请过期但保留上下文；等待期间仍可按普通路径试跑使用。
7. **退场清单（具体）**：identify/draft/proposal/answer 的模型接口与后台起草、重试轮询、专用提示词（identify/draft/outline/part/change）、`decision_authoring_chunks`、`decision_authoring_normalization`、输出预算、前端起草/建议对照入口、`IdentifyOutput`（仅本链使用）。保留：确定性 save/calculate、执行器、试跑 DTO、规则文件与版本、结果页、**llm/client.py 通用 JSON 修补**。#1224 出口：识别器退场后默认直接跳过识别。
8. **中间机**：两机 f08fcea7a 连 #1204 起规则核心都没有。先合入“起草链退场”，再升级上线（保留规则运行/导入）；不用“只藏按钮”，不设长期双开关；如需分批，临时开关须同时封住接口与后台任务。
9. **院外整理减负**：开发人员先消除技术问题，只把真实口径歧义交作者，避免 30 题级负担；“强模型做对”目前只有单标准证据，首批真实申请须当作验收。
10. **工期**：Claude + Codex 连续协作约 2–3 天（含跨入口与中间机验收）；院方答题另计。Now 补：首包真实试跑、隐私导出、失败恢复验收。Later：院外整理工具化、内容通道扩展。Not needed：院内自动拆表、院内模型形式化、公网工具。


## 最小版本交付说明（2026-10-29）

### 做了什么

- 目标：退场院内模型形式化规则，改为由开发人员提供 `decision/v1` JSON，作者上传、核对、试算和试跑后按现有门禁发布。本次仅实现用户批准的四项。
- 新增 `POST /api/v1/general-authoring/forms/{id}/decision/import`：通过当前 owner + revision 行锁，先用现有 `Decision` schema 规范化，再执行完整 `decision_rules.validate`；失败返回中文原因且不改规则；替换已有规则必须传 `confirmed_replace: true`。成功复用确定性 save，递增 revision，保留现有逐章核对/规则确认/真实试跑/发布门禁的失效语义。
- 文件内容就是 `rules/decision.json` 的 `decision/v1` 对象；可在对象根部添加可选 `metadata`，例如 `{"source_hash":"…","questions":[…],"tool_version":"…"}`。元数据原样保存在 `assist_json.decision_package.metadata`，记录导入 revision/时间，不做哈希、问答记录或工具版本的真实性强校验；不改变规则文件 schema。
- 创建页新增“上传规则包（由开发人员整理）”，不依赖评分识别器；普通材料、表格、病历、文档能力均能上传。保留导入技能的原编辑页面，并在其有规则时提供同一套确定性规则核对/编辑控件。成功后打开评分规则，重新上传已有规则前弹出确认，取消不发请求。
- 新增 `POST .../decision/wait`：“我已找开发人员整理，稍后上传”写入 `assist_json.decision_package_wait`，记录当时 revision/时间。列表摘要只增加等待/过期布尔标记，不暴露原文或元数据。恢复等待草稿优先进入上传位置；改需求/资料时保留记录并提示可能过期，纯规则编辑/核对不误标；成功上传清除等待。等待不阻断普通生成和试跑。
- 旧 POST identify/draft/proposal/proposal-cancel/questions-answer 路由已移除（HTTP 测试为 404），无后台起草或重试轮询。FormPage/ReviewStep 不再因历史识别结果卡住第③步。

### 修改文件

- `backend/app/api/v1/general_authoring.py`
- `backend/app/llm/client.py`
- `backend/app/schemas/decision_authoring.py`
- `backend/app/services/authoring_form_service.py`
- `backend/app/services/decision_authoring_service.py`
- `backend/tests/unit/test_authoring_form_pg.py`
- `backend/tests/unit/test_decision_authoring.py`
- `backend/tests/unit/test_decision_authoring_repair.py`
- `backend/tests/unit/test_decision_batch4.py`
- `frontend/src/components/decision-rules/presentation.test.ts`
- `frontend/src/components/decision-rules/presentation.ts`
- `frontend/src/components/skill-studio/authoring-v3/DecisionRules.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring-v3/DecisionRules.tsx`
- `frontend/src/components/skill-studio/authoring-v3/DecisionSource.tsx`
- `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring-v3/FormPage.tsx`
- `frontend/src/components/skill-studio/authoring-v3/ResumeFormsDialog.tsx`
- `frontend/src/components/skill-studio/authoring-v3/ReviewStep.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/decision-authoring-api.test.ts`

### 删除文件

- `backend/app/llm/prompts/decision_authoring/change.md`
- `backend/app/llm/prompts/decision_authoring/draft.md`
- `backend/app/llm/prompts/decision_authoring/identify.md`
- `backend/app/llm/prompts/decision_authoring/outline.md`
- `backend/app/llm/prompts/decision_authoring/part.md`
- `backend/app/schemas/decision_authoring_normalization.py`
- `backend/app/services/decision_authoring_chunks.py`
- `backend/app/services/decision_authoring_policy.py`
- `backend/tests/fixtures/decision_authoring/qwen38_full_replay.json`
- `backend/tests/fixtures/decision_authoring/qwen38_outline_excerpt.json`
- `backend/tests/unit/test_decision_authoring_chunks.py`
- `backend/tests/unit/test_decision_authoring_normalization.py`

### 新增文档与证据

- `tasks/skill-framework-v2/rule-route-v3-2026-10-29.md`
- `tasks/skill-framework-v2/rule-package-minimal-2026-10-29-tests.txt`

### 保留什么

- 确定性 save/calculate、规则 schema/validator/执行器、`decision_rules_lifecycle` 规则文件与版本、逐章核对、原地改分值/条件/缺资料口径、试算、例子、试跑 DTO、结果页与发布门禁。
- 确定性的 questions 状态记录 PUT 接口保留，前端明确“填写答案不会自动修改规则”；需要先把口径落实在规则里。新规则包不生成院内模型问题，问答元数据只存档。
- `llm/client.py` 通用 `_loads_jsonish_object`、`_fix_mismatched_closers` 等 JSON 修补完整保留。删除前后均通过 rg 核对：它们仍被通用 structured-output 解析调用；`test_llm_client_determinism` 的通用修补回归通过。仅删除 decision-authoring 输出模型登记、专用 token 预算/超时/重试设置。

### 测试结果（最终运行原样摘录）

完整 stdout/stderr 与命令原样保存在 [rule-package-minimal-2026-10-29-tests.txt](rule-package-minimal-2026-10-29-tests.txt)，全部退出码为 0。后端通过现有隔离测试库与私有 Redis harness 运行，无真实模型调用；没有读取 .env 或 secrets，没有启动/切换业务服务。

**规则相关后端单测**

```text
$ PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_decision*.py'
----------------------------------------------------------------------
Ran 154 tests in 26.542s

OK
```

**受影响后端回归**

```text
$ PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_form_service backend.tests.unit.test_authoring_form_pg backend.tests.unit.test_authoring_form_compile_pg backend.tests.unit.test_general_authoring_api backend.tests.unit.test_llm_client_determinism
----------------------------------------------------------------------
Ran 103 tests in 23.324s

OK
```

**通用创建助手与结构化输出回归**

```text
$ PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_form_describe backend.tests.unit.test_authoring_assist_service
----------------------------------------------------------------------
Ran 41 tests in 0.115s

OK
```

**前端创建流程**

```text
$ cd frontend && npm run test:authoring-forms
ℹ tests 16
ℹ suites 0
ℹ pass 16
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 1214.286292

ℹ tests 6
ℹ suites 0
ℹ pass 6
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 229.558875

ℹ tests 6
ℹ suites 0
ℹ pass 6
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 24.845709

ℹ tests 8
ℹ suites 0
ℹ pass 8
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 25.2825

ℹ tests 152
ℹ suites 0
ℹ pass 152
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 5712.904041

ℹ tests 56
ℹ suites 0
ℹ pass 56
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 7143.421833

ℹ tests 6
ℹ suites 0
ℹ pass 6
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 8.300834

ℹ tests 2
ℹ suites 0
ℹ pass 2
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 72.066125

ℹ tests 4
ℹ suites 0
ℹ pass 4
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 39.248125

ℹ tests 28
ℹ suites 0
ℹ pass 28
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 520.186583

ℹ tests 4
ℹ suites 0
ℹ pass 4
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 27.989291

ℹ tests 9
ℹ suites 0
ℹ pass 9
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 236.310916
```

**前端结果可见性**

```text
$ cd frontend && npm run test:result-visibility
ℹ tests 168
ℹ suites 0
ℹ pass 168
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 7707.8605

ℹ tests 13
ℹ suites 0
ℹ pass 13
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 183.126375

ℹ tests 12
ℹ suites 0
ℹ pass 12
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 10.465208
```

**TypeScript**

```text
$ cd frontend && npx tsc --noEmit
exit_code=0
```

另：`git diff --check` 通过；`frontend/node_modules` 仍为原绝对路径符号链接，未修改。首轮修正了空 questions 字段省略、列表新增摘要字段和旧前端提示语的测试断言，并修复无效 JSON 被通用错误文案遮住的问题。后端两组并发运行曾发生测试库迁移锁竞争，最终改为串行复跑并全部通过；迁移锁延后和测试故意触发的失败路径日志保留在原样输出中，不视作业务验收。

### Claude 浏览器重点验收路径

浏览器尚未验证；先确认页面与 API 实际使用本工作区代码，不能把主仓仍在运行的旧代码当成本分支。本轮未提交、推送、部署，也未执行真实模型试跑或发布。

1. `/skill-studio/create`：普通材料/表格/病历/文档草稿，保存后都能看到“上传规则包（由开发人员整理）”，不再出现自动识别/选择起草来源/起草进度。可用 `backend/tests/fixtures/decision_rules/a_drug_selection.json` 作为合成规则包检查导入。
2. 上传正确包 → 第③步“评分规则”；展开章节、对照原文勾选、直接编辑分值/条件、试算。第④步沿用现有试跑和发布门禁，导入/试算本身不能充当当前规则的真实试跑。
3. 无效 JSON、非法 schema、引用缺失或有冲突的规则：中文原因，原规则/草稿 revision/等待记录不变；已有规则上传时取消替换不发请求，确认替换才写入，旧试跑失效。
4. 点“我已找开发人员整理，稍后上传” → 离开 → “继续填写”列表显示“等待规则包” → 恢复后直达上传；即使已有生成版本或 URL 指向第④步，也优先上传。修改需求后提示“可能过期”，上传成功后清除，等待期间仍能走普通创建/试跑路径。
5. `/skill-studio/create?skill_id=<id>&version_id=<version>` 的导入技能编辑页：上传入口、已有规则替换与确定性核对控件可见；保留原编辑页面。网络面板核对旧 POST 接口为 404，前端无旧起草/建议请求和轮询。

真实模型试跑和实际发布未执行；在继续沿用本轮“禁止调用任何模型”的约束下，浏览器仅验证上传/等待/规则编辑/试算和门禁，不触发助手整理、真实试跑或发布。

### 未做项

逐项计分单、双跑比较、申请打包、院外整理工具化、内容通道扩展，以及任何其他运行时/全局模型策略/基础设施扩展，均未实现。原方案上文中的完整路线与中间机上线安排不属于本次授权；本次交付仅以上述最小范围为准。
