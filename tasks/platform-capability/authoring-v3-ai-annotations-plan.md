# 创建能力改版第 2 期：AI 批注实现计划

状态：READY（计划可交审；不是实施授权或功能上线结论）。日期：2026-10-09。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authai`；分支：`feat/authoring-v3-ai-annotations`；本轮 HEAD / 本地 `origin/main` 均为 `8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`，未 fetch。开始时只有用户已有的未跟踪 `.codex-out/`。本轮仅新增本计划及 `/tmp` GET 证据，没有生产代码、配置、业务数据库、服务、Git index 或分支变更，没有模型调用、上传、创建、试跑、发布或测试执行。

## 1. 冻结目标与因果链

一个目标：帮助用户发现自己所写方法中的具体矛盾、信息缺口和交付问题，定位回原文，由用户修改；只有平台确定性证明的未解决问题才阻止生成草稿。

输入：第 1 期 PG `authoring_form_drafts` 中一个已保存 revision 的原文、用户选择的“处理什么”、文件角色/样例引用、依据选择；流程模式增加稳定 step_id、精确能力版本与显式交接映射。输出：逐栏/逐步 annotations、平台固定规则问题、数据依赖核对状态、分析范围及失败状态。不是生成 SKILL.md、医学结论、运行证明或发布授权。

因果链：真实实验 quote 定位可靠，但整篇长稿漏项；模型会把普通建议报成 must_fix，合法限制 id 也会配错理由；数据依赖最弱，replacement 多数替用户决定。最短路径是按栏/卡片调用建议分析，加既有校验与表头读取的薄组合层。不能仅改提示词后把模型 kind 用作生成门，也不需要新运行轨、规则引擎或后台基础设施。

完成条件：

1. 能力模式七栏分别分析；流程模式共享文字栏分别分析、每个步骤卡片单独分析。每条只引用本次目标中的逐字连续原文；跨栏/跨步矛盾保留另一端原文与来源。
2. 每个结果绑定 form revision/hash、目标身份、依赖 hash、平台快照和路由 provenance。修改、切“处理什么”、改文件/资料、删排步骤或换能力版本后，相关旧批注标“待重新分析”；旧请求不覆盖新稿。
3. 所有 must_fix 来自宿主确定性检查，固定模板理由；清单 id、引用和结构化要求对应不上则降建议。生成后端再次检查当前平台事实，客户端不能伪造“已解决”。
4. 数据依赖结果区分“模型提出需要的信息”“合同必需字段”“样例列名事实”和“未知”。有年龄列不报缺年龄；列存在不证明值齐全；没样例/未解析不能报文件缺数据。
5. 高亮与列表双向联动，定位失败落栏目/卡片底部；无一键替换。无意见只写“AI 没发现明显问题，请你再核对一遍”；未完成/失败不能出现该文案或“通过”。
6. 未解决的平台必改禁止生成；建议可忽略，AI 失败或未使用 AI 不额外阻生成。保留第 1 期已有 prepare/generate、清单核对及最终 candidate/apply 校验。
7. 小规模预登记回归达到 §8 门槛，再开放入口；没有用实验 PARTIAL、mock、JSON 合法或 prototype 展示冒充上线验收。

硬判范围：选定输入/运行合同、显式资源/操作选择、ACL/ready、路径/配额、候选结构、流程字段/类型/版本/拓扑和既有校验错误。非硬判范围：自由文字专业正确性、医学阈值、专业依据是否充分、任意语义是否可执行、用户应选哪种矛盾口径。证据要求：批注 quote 是用户需求定位，**不是 KB 原文 Evidence Token**；平台必改必须有 owner/实际检查结果；批注不授予输入足够、临床正确或完成状态。业务医学资产 N/A：本任务不创建业务 skill、不选默认指南/规则，不消费规则资产作为医学判定源。

## 2. 依据及本轮现场核对

已读 `AGENTS.md` Decision and Execution Standard、`00_READ_FIRST_FOR_CODER_CLAUDE.md`、`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和能力来源索引。计划按协议完成需求、定主轨、库存和接线方案；实现与自证留待用户确认。

既定方案：`.codex-out/authoring-v3-plan-2026-10-09.md`、`authoring-v3-phase1-implementation-plan.md`、`plan-amendment-1.md`、`authoring-v3-workflow-mode-plan.md`、`authoring-v3-reuse-recheck.md` §5。三选一修订优先于第 1 期旧“只支持通用文字合同”的段落。流程第 2 期只补能力匹配、语义交接和处理单位建议，不调用搭图工具。表单/卡片接口仍是其他计划的拟新增内容，本基线未实现，不能当作已有接口。

实验目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-briefproto/tasks/platform-capability/requirement-critique-experiment/`。实读 report、prompt-v2、两版预登记、schema、原请求/返回/宿主结果及 manual-evaluation；逐份核对 12 对请求与返回的结构、usage、同稿请求 hash 和评估标签。关键基线：

| 已有证据 | 对计划的约束 |
| --- | --- |
| v2 严格命中 22/36；A 两次 1/6，B/C 每次 5/6 | 长稿不能整篇只审一次；按栏方案尚未真实验证，需固定长稿回归 |
| v1 20/20、v2 28/28 quote 逐字且唯一 | 可采用定位，但重复 quote、Unicode、重叠与编辑后 stale 要另验 |
| v2 清单外 must_fix 13 条全部被宿主降级 | 模型 kind 不直接显示为必改；不能依赖提示词自律 |
| B 四次 id 为 HIS，problem 却写邮件；合成合法 id+无关引用也能绕旧规则 | 二次校验引用/要求与 id；硬理由由模板产生，不复用模型 problem/advice |
| 数据依赖遗漏、A 按行计处方错误、冲突直接选五维 | 模型仅提出依赖/选择问题；平台读列名和合同；业务单位与分母由用户确认 |
| v2 替换 2/5 可直接用，且来自同一问题 | 本期 schema 不提供 replacement，前端无替换按钮 |
| v2 每次 10.004–14.477 秒，输入 4492–5225、输出 623–840 token | 这是整稿实验观察，不是分栏耗时保证，也不是价格 |

本轮只读 GET（全部 HTTP 200、success=true），原响应保存在 `/tmp/authoring-v3-ai-plan-live/`，不作为仓库依赖：

| 实时查询 | 观察 | 用途/限制 |
| --- | --- | --- |
| `/general-authoring/readiness` | authoring_ready=true，实际 model_name=qwen3.8-27b，config_version=57 | 沿用 exact route；未调用模型，不证明新分析可运行 |
| `/skills/runtime-capability-catalog` | 82 entries；revision=`59dd8d28c4076e5d894a563c4d90448fc64a08d0602274f130f9f85d3f46b02f` | actor 可见目录；不沿用旧报告 106 条总量，不硬编码条数 |
| `/general-authoring/brief-options` | 5 objects、13 table_children、1 batch_child、operations=0 | 三选一对照现有语义，不让 AI 选输入轨 |
| `/general-authoring/external-operation-catalog` | connections=[] | 当前无可选就绪操作；不能据此说全平台永远不能邮件/HIS |
| `/general-authoring/workflow-v2/catalog`、`/workflow-v2/resource-catalog` | 17 节点；14 capabilities | 节点目录不是可调用 skill 库存；流程须精确版本合同 |
| `/skill-platform/products`、`/skill-normalize/method-types`、`/skill-normalize/capabilities` | 11 / 13 / 23 | 已查产品/method/能力；不建另一套 |
| `/skills`、`/skills/packages`、`/kb/documents`、`/rule-assets/collections` | 3864 / 75 / 25 / 7 | 已查资产库存；不选同名业务 skill、默认 package 或医学规则 |
| `/settings/sandbox-packages` | backend=docker、management_enabled=true | 与旧报告 none 不同；没有脚本实跑证明，不列静态“不能运行脚本” |

8000 监听 PID 19317/51271 的 cwd 都是主目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`。GET 是当前环境快照，不证明本分支已部署。authproto 当前分支为 `proto/authoring-v3-clickable`，有未提交 prototype 与 tsconfig 改动；只读 `proto-v3/page.tsx`、`flow-prototype.tsx` 的样式/交互，不合并其分支或修改文件。样板的固定 fixtures、contains 匹配、indexOf 首次命中、safeAdvice 与静态邮件/HIS文案不作为生产校验。

## 3. 主轨与库存复用

分析主轨：现有 Python authoring owner + `general_capability_authoring_v1` exact route + `LLMClient` per-attempt audit，**不是新 skill/runtime adapter**。产物仍接第 1 期确定性 compiler/candidate/apply；能力运行沿用 deep_agent/tool_runtime_v1，流程运行沿用 Workflow V2，不执行它们来获得批注。

| 事实 owner（仓库相对路径） | 复用/扩展决定 |
| --- | --- |
| `backend/app/services/skill_brief.py:make_brief/route_errors/coverage_for/choice_errors` | 复用显式选择、缺口、spans、确认/漂移检查。platform_gaps 部分只有 message，无稳定 code/精确字段；对本期必要分支加薄 code/位置投影，不能解析中文错误字符串猜 code。coverage 不是专业审稿 |
| `runtime_capability_catalog_service.py:build_runtime_capability_catalog/validate_catalog_selection`；`general_authoring_session_service.py:validate_candidate_for_session/validate_skill_candidate` | 复用实际可选/合同与候选校验；草稿还不存在时只报可检查项，不能构造假完整候选制造错误 |
| `managed_external_connection_service.py:build_operation_catalog/resolve_binding`；`general_authoring_session_service.py:_assert_skill_operations_from_catalog` | 复用 active/ready 操作与绑定校验。effect=read/write 本身不是“发邮件/读HIS”的业务语义证明；目录缺少可证业务分类时该自然语言项 unverified，只建议 |
| `authoring_model_governance.py:resolve_authoring_route/route_provenance/legacy_or_current_route_matches` | 沿用资格、禁用模型/endpoint、技术路由稳定性；不新增 route/资格套件或改模型 policy |
| `general_authoring_session_service.py:_organize_table_checks` | 复用原文引用纪律与 exact route，**不把检查项整理直接当批注结果**，不额外重复整理已确认 checks |
| `backend/app/llm/client.py:chat_tools_exact` | 已有无 fallback、budget_seconds、重试与审计。复用单次数据提交工具运输，宿主严格验 schema；不进入业务 tool loop。当前返回只有 content/tool_calls/raw_tool_calls，需兼容增加 finish_reason/usage/请求关联元数据，才可核对截断和成本。`call_structured_exact` 对该 task 只接受 GeneralAuthoringModelDraft/TableChecksOrganizeOutput，当前不能直接塞 AnnotationOutput；本期无需扩大其共享 allowlist |
| `general_authoring_draft_store.py:GeneralAuthoringDraftStore` | 复用 Redis 连接、owner/CAS/TTL 风格，扩展**分析专属 keys/methods**；不能直接复用 candidate active_turn/Apply lease 或增加其 revision |
| `table_review_entry_service.py:file_path/inspect_table(generic=True)`、`table_prescription_material.py:prepare_table_prescriptions` | 复用 file ACL、CSV/XLSX 多层/合并表头与坐标。inspect 是推荐表头，未确认不能断言缺列。公开 table-review inspect endpoint 要求 qualified workflow，不能原样接到创建表单；用内部 helper+原 ACL，不绕运行 gate |
| `file_preview_service.py:_read_csv/_read_xlsx/read_file_structure` | TSV/平表读取复用既有解析；需保留未截断原列名作为比较事实。read_file_structure 的 PDF 分支会 force_vlm_ocr，失败也返回空，不能用于本期无模型缺列判断 |
| 第 1 期拟 `authoring_form_service.py`/七栏组件；流程拟 `workflow_cards_service.py`/卡片组件 | 依赖并扩展同 owner；不另建表单/流程生命周期、入口或图 validator |
| `frontend/src/components/skill-studio/authoring/`、`components/ui/*`、`layout/header/main` | 复用真实壳层、表单/错误/加载样式；新建必要 AnnotationList/AnnotatedField/useAuthoringAnalysis 薄组件 |
| 现有 package/template/KB/规则库存 | 不创建业务资产；repo 已列 `storage/skill-templates/`、`backend/app/data/skill_templates/`、`backend/app/chart_platform/method_packages/`。实验 prompt 是平台分析 prompt，不安装为运行 skill |

运行证据边界已回查：`skill_run_service.py:stream_skill_run → general_task_service.py:_execute_deep_agent → deep_agent_tool_runtime_service.py:run_tool_runtime_agent`；后者有 `audit_kb_citations`、`validate_result_json_evidence_contract_content`、`finalize_runtime_completion` 调用。本期不改这些 gate、EvidenceToken、检查项引用角色、Workflow V2 proof 或发布 owner。规则资产未消费；未来消费仍只认 published，不因目录返回全部状态而误用 draft。

## 4. 按目标分析合同

### 4.1 不可变输入与调用单元

拟新增 `backend/app/schemas/authoring_annotations.py`、`services/authoring_annotation_service.py`。核心是纯服务，输入为服务器构造的 `AnalysisSnapshot`，不能接收客户端随意填写的 catalog/route/hash：

- `form_draft_id/revision/form_hash/mode/processing_kind`；七栏原字符串，保留空格、换行与代码块；名字与文件角色为旁证，不新增正文必填。
- `targets[]`：能力模式 purpose/input/checks/steps/output/basis/notes；流程模式共享原文栏+每个 `step_id`。一张步骤卡是一个分析单元，quote 仍指出 description/handoff_text 等具体 `field_key`；结构字段没有 quote 时只作平台问题。
- `platform_snapshot`：同 actor 的实时 catalog/可用操作/输入合同/已选精确版本合同、明确资源事实、fixed cannot_do；模型只看业务投影，不含凭据、物理路径或其他用户资料。
- `sample_structure`：用户指定输入样例的 file_id/hash、sheet、已确认表头行与列坐标/原名；未选择、未确认、读取失败分别标状态，不给患者行内容。

每个非空文字目标调用一次，空栏无需模型但确定性必填检查仍执行。一次调用输出只能属于该目标，不允许整篇返回批注后按 section 分桶冒充按栏分析。流程目标只允许选定 card，不创建能力 id/版本、映射、节点或图。

跨栏检查不能因拆栏消失：给目标配**完整相关原文**（如用途↔checks、checks↔输入/输出/人工去向、步骤↔数量/分组/输入、输出↔补充）。流程给本卡原文、显式上下游交接和精确合同，不给全库。关系由固定目标依赖表决定，不用另一个模型摘要。全目标同一 snapshot，不把上次模型结果喂给下次。必要相关原文超既有 32000 字输入界限时不截断后称完整分析：保留原稿，返回该目标未完成，建议单独缩小分析范围；本期不加递归分块/摘要系统。

### 4.2 结果 schema（拟新增）

```ts
type Annotation = {
  id: string;                    // 宿主赋予
  section: "purpose"|"input"|"checks"|"steps"|"output"|"basis"|"notes";
  step_id: string|null;
  field_key: string;             // 必须来自本次目标，不能模型造字段
  quote: string;                 // 模型批注非空连续原文；平台空字段问题可为空
  kind: "must_fix"|"suggestion";
  category: "platform_limit"|"contradiction"|"data_dependency"|
            "fixed_quantity"|"human_followup"|"output_format"|
            "basis_scope"|"other";
  problem: string;
  advice: string;
  cannot_do_id: string|null;
  source: "platform"|"model"|"dependency_compare";
  anchor: {status:"unique"|"ambiguous"|"missing"|"field_only";
           start_utf16:number|null; end_utf16:number|null}; // 宿主计算
  related_locations: Array<{section:string;step_id:string|null;
                            field_key:string;quote:string}>;
  rule_evidence: {code:string;owner_ref:string;fact_hash:string}|null;
};
// 分析 envelope 另带 snapshot、target_status、scope、provenance、usage。
// 模型只能输出受限 annotations 与 required_information，不能写 source/anchor/evidence。
```

模型 schema extra forbid、kind/category 枚举、quote/problem/advice 字符串上限、每目标最多 12 条；超限/非法 section/step/field 不静默丢弃后宣称完整，目标失败。12 是批注展示容量，不改 model max_tokens/预算。相关引用同样逐字验证；跨栏问题缺另一端依据时不能冒充已证矛盾。机械去重只合并同 location+quote+category+rule_id 的重复条目，不用模型语义合并，也不删除其他条目。

quote 找不到：保留建议，anchor=missing，放目标底部并记定位失败；不能改写 quote 来凑命中。重复出现：anchor=ambiguous，显示全部匹配/让用户定位，不取首次冒充唯一；重叠高亮合并显示区间、点击仍保留各批注。offset 用 JavaScript UTF-16 坐标，服务器验证往返切片；中文、emoji、CRLF、相同短句纳入测试。平台缺字段问题 quote=""、field_only 是合法特例，不计入模型 quote 定位分母。

## 5. 必改来源、cannot_do 清单与生成门

### 5.1 清单是事实投影，不是自然语言分类器

拟 `services/authoring_annotation_rules.py`，只保存稳定映射与模板；实时状态由既有 owner 读取。清单项包含 `id/category/scope/predicate_ref/fact_hash/template_key/params`，随每次 snapshot 建立。来源失败则 unavailable/unverified，不生成“平台没有此能力”的条目。

| 拟 id / 既有码映射 | 确定性触发与固定理由 |
| --- | --- |
| `AR_REQUIRED_FIELD` | 第 1 期已定用途/输入/输出必填为空：“请填写「{栏目}」。”不把可选栏变必填 |
| `AR_INPUT_CONTRACT`、实际 catalog/brief code | 用户显式三选一与现有输入合同不符：“当前选择需要「{输入}」，请调整输入选择或说明。”不从稿子猜处理轨 |
| `AR_RESOURCE_NOT_READY` / 原 ACL/ready code | 选定 file/document/operation 真不可用：“所选「{资源业务名}」当前不可用，请重新选择或待准备完成后核对。”无权资源不泄漏名称 |
| `AR_CANDIDATE_INVALID` / 原 path/配额/合同 code | compiler/candidate 实际错误：“「{字段}」不满足当前{规则}，请按提示修改。”固定参数只来自 validator，不使用模型理由 |
| `CD_EMAIL_UNBOUND` | **明确已确认的邮件执行要求**且所选/所需邮件操作当前不可用：“当前没有可用的所需邮件发送操作。请修改要求，或由管理员接入后重新核对。”建议提供人工发送/接入选项，不替用户选 |
| `CD_UNCONNECTED_SYSTEM` | **明确已确认的系统取数要求**且对应系统/操作不可用：“当前没有可用的所需院内取数操作。请提供所需材料，或接入后重新核对。”不能把它配到邮件 quote |
| 流程 `cards_*` / `workflow_*` 既有或拟 compiler code | 直接复用流程模式计划 §5 的缺能力、版本、列表、required input、上游、类型、输出与图限制模板；每条有 step/field，不重复发明图规则 |

注意：目前 operation catalog 的 effect/显示名不能确定“邮件/HIS”语义，本基线没有已证通用自然语言意图校验器。清单 id 白名单只能限制候选，**不能替代语义核对**。本期硬判引用与 id 一致的证明只接受：用户显式结构化选择/确认的要求、compiler 的字段来源映射、或已有确定性 validator 返回的 requirement/span/code。quote 必须是该来源字段中与要求关联的连续原文；若有 quote，应逐字核对，结构缺字段用 field_only。不能按关键词、模型 confidence、第二个模型投票或字符串含“邮件”建立语义证明。

因此，纯自由文字“自动发邮件”被模型识别，但没有宿主可证明的要求映射时，显示**建议：该操作尚需确认与配置核对**，不能成为 must_fix；“不要发送”“将来接入”“引用例子”也不能被硬拦。若第 1 期补了肯定执行要求核对 helper，必须先用其现场实现/负例证明，再复用；本期不虚构该能力，不暗增操作确认表单。把自然语言覆盖扩大成硬规则须另行批准。

### 5.2 宿主判级顺序

1. 先跑确定性检查，独立产生平台必改，与模型返回无关；即使 AI 未调用也存在。
2. 模型 kind=suggestion 保持建议；模型 must_fix 必须同时满足 id 在本次清单、实时 predicate 真触发、quote/field 与宿主 requirement/span 对应、该 id 的操作/合同语义一致。缺任一项降为 suggestion，清空公开 cannot_do_id/rule_evidence；原始 kind/id 仅供受控评估记录。
3. 满足条件的模型条目也只是关联已有平台 issue；公开 kind/source/evidence、problem/advice 全部由宿主模板生成。HIS id+邮件 problem 的案例显示 HIS 固定模板，不能显示模型错误理由。已有必改没有正确定位则放字段底部，不能因 AI 定位失败吞掉它。
4. 支持的 Excel、编号分组合并、Markdown、ready 网络检索不因实验清单或未验收而判不支持。网络能力另查实际 network tools/配置/所选 runtime 权限，不从 host catalog 未列 web 得出禁用结论。

### 5.3 “未解决”与 stale

未解决=**当前 form revision 在当前平台检查中仍触发的确定性 issue**，不是用户没有点“忽略”或模型没说通过。无人工 dismiss 必改 API。用户编辑后旧必改变 stale，既不能拿旧红字永久拦新稿，也不能因 quote 消失就算解决；重新确定性 prepare，issue 消失才解除。

`forms/{id}/generate` 读取 PG 当前 revision，重新构造同 compiler/validator 输入，实时检查 catalog、精确 refs、ACL/ready、操作和候选；剩余 blocking 返回 code/location/template，**不调用 AI 批注来决定是否生成**。expected_revision 错误 409；必改 422；平台检查来源不可用返回可重试服务错误，文案“暂时无法核对”，不冒充 must_fix。不能仅比 catalog_revision：live availability 未完全入 hash，实际绑定也要再 resolve。

此门是第 1 期既有确定性生成门的共用投影，不新增模型审核通过 gate、不改专业入口/运行/发布规则。AI 失败仍可走原 prepare/generate；第 1 期检查项清单核对要求照常。

## 6. 数据依赖核对

拟 `services/authoring_dependency_service.py`。模型只输出 `required_information[]`：所需信息 label、对应检查原文 quote/位置、可选原因；不输出“列存在/缺失”权威结论，不填医学阈值、不猜患者值。预登记依赖专项用例检验模型是否提出肝肾指标、起止时间、目的，不能靠后续比对掩盖模型漏提。

平台分别比较：

1. **输入合同必需字段**：从用户“处理什么”的现有 owner 读，不从模型建合同。通用材料使用其实际 file/text 声明；表格逐行/分组按显式 sheet/header/mapping/group key；住院病历按 encounter/现有材料合同。表格单对象的 text/check_items 合同不代表默认存在年龄/肝肾列，不套 PPI 固定字段。
2. **原始样例结构**：仅 role=input sample，file ACL 后读取；XLSX/CSV 优先 inspect_table(generic=True)，TSV 复用既有 delimiter parser，保留原列名/坐标而非 data_table sanitize 名。推荐表头需用户沿用既有选择/确认方式；没确认则状态 unknown。新增一个返回原始表头、不读患者行的窄 helper/投影即可，不重建 Excel parser，不上传/导入为数据表、不调用 OCR。
3. **确定性匹配**：已确认字段→列坐标映射优先，其次原始列名精确相等。可显示已有 owner 的别名候选供确认，不用向量/LLM 判断同义词后声称字段已在。多层、同名、空白、公式表头分别呈现 ambiguous/unknown；仅凭另一 sheet 的同名列不算匹配。

返回 required/observed/mapping 来源、状态 `present|missing|ambiguous|unknown|not_applicable`。对模型推测的“肝肾功能”找不到对应列时文案是“这一检查可能需要肝肾信息；当前已确认的样例列名未找到对应项，请核对是否另有材料”，属于 suggestion。**业务缺列建议不升级为平台必改**；只有实际输入合同必需字段/映射违反原 validator 才用 §5 必改。

没有样例、PDF/Word 未有结构事实、读取失败、表头未确认，不运行“空列集合 diff”，只说无法核对；已有授权解析结构可展示为有限事实，不能触发新的解析/OCR任务。列存在不检查每行空值、不授予数据足够。输入样例不是正式输入快照；换样例、sheet、表头、mapping、合同使依赖结果 stale。流程按本卡实际来源合同做交接核对；不能拿整流程样例列为每个 child 虚构数据可用性。

## 7. API、生命周期、模型调用与前端

### 7.1 API / DDL（全部拟新增）

接口加在现有 `backend/app/api/v1/general_authoring.py`，沿用 member authoring 与第 1 期 form owner/feature gate；admin 不因知道 ID 默认能读取他人草稿。

| 接口（相对 `/api/v1`） | 合同 |
| --- | --- |
| `POST /general-authoring/forms/{id}/analyses` | `{expected_revision,request_id,targets?}`；服务器从 PG 冻结 snapshot、先跑平台问题/样例结构，登记分析并返回 analysis_id、target_status、固定问题。**只初始化，无后台模型 job**；幂等相同 request_id，相同 id 不同参数 409 |
| `POST /general-authoring/forms/{id}/analyses/{analysis_id}/targets` | `{target_id,attempt_id}`；一次同步处理一个目标，回该目标结果+整体进度。重复 attempt 幂等，不重发模型；同时 running 冲突，非法 target 拒绝。UI 顺序驱动，不暗发全部并行调用 |
| `GET /general-authoring/forms/{id}/analyses/{analysis_id}` | 读取状态/已完成目标，重查 owner。读取不自动续跑或重新调用模型；刷新后用户可明确继续剩余目标 |
| `POST /general-authoring/forms/{id}/analyses/{analysis_id}/cancel` | 幂等取消，停止新目标/服务重试，当前迟到输出不得提交。不是删除原稿或撤销 provider 请求 |

**无新增 DDL**：复用第 1 期 authoring_form_drafts；form revision 是 PG 原文真相。批注和进度是可重算的 Redis 临时状态，TTL 复用 24h，不在 form_json/generation_json 塞模型历史、双写新表或启用实验 agent_authoring_drafts。与流程模式计划 PR6“无 PG 批注持久化”一致。过期显示“分析结果已过期，请重新分析”，原文仍从 PG 恢复；不要求重填。现有 LLM per-attempt audit 继续落原表，无新审计 DDL。

Redis 分析 key 使用 owner+form+analysis，目标状态 CAS：`pending → running → completed|failed|cancelled|stale`；整体 `ready|running|completed|partial|cancelled|stale|failed`。本 form 同时最多一个目标出站，这是本功能调度顺序，不修改平台全局并发。取消/提交 CAS 的竞争以先成功的终态为准；新 revision/新分析不得被旧响应更新。进程中断时 running 的 lease 到期转失败待人工重试，不自动恢复付费调用；原 candidate/session revision 不受影响。API 不在网络等待期间持有 PG 行锁/事务。

### 7.2 运输与模型边界

复用 `resolve_authoring_route` 冻结路由；每目标前后比较技术 fingerprint/资格并核对禁用项。当前实际 qwen3.8-27b，alias 不当作出站 model。若配置变化、资格失败或出现 MiniMax模型/endpoint，报告冲突/route unavailable，停止该次分析，不静默换模型。不改 config、model registry、资格政策、预算、token上限、证据门。

采用 `chat_tools_exact(... task_name="general_capability_authoring_v1", tools=[submit_annotations], budget_seconds=remaining)`，工具仅有受限批注/依赖 JSON schema。它是数据提交，没有 Python 业务执行器，不调用 add/update/finalize 图工具或 candidate/apply。只接受一次 submit_annotations 的完整参数并 strict Pydantic 校验；普通正文、多个调用、错工具、截断、无调用均目标失败，**不追加模型修复循环**。使用独立 versioned annotation prompt（从实际 prompt-v2 约束演进，不宣称新 prompt 已验证），不改现有生成/整理 prompt。

`chat_tools_exact` 的 generation controls/8000 max_tokens/per-attempt audit、provider quota/guard 均沿用；实验 temperature=0.1/top_p=0.9 与该真实运输未必完全相同，故新运输必须重新小规模验证，不伪称重放实验成功。拟兼容增加返回 `finish_reason/usage/logical_call_id/request_hash`，不移除旧字段；finish_reason 缺失或 length 等非完整终态不得称完整分析。每次重试成本从原审计回读，不只统计最终 usage。这项小增量解决当前 caller 看不到截断状态/调用关联的问题，不引入新审计协议。

审计沿用 `general_authoring_session_service.py:_turn_source_context` 的 `source_kind="sandbox"`、user_id，source_id 使用 `general_authoring_analysis:{analysis_id}:{target_id}:{attempt_id}`；form revision/hash 在分析状态/评估 manifest 对应，不声称未声明 metadata 自动入审计表。`llm_registry_service.py:record_llm_call_with_policy` 对 sandbox 的写入失败不是临床 fatal gate，因此评估包必须实查审计记录是否存在；缺记录记验证失败，不冒充完整可追溯，不为此改变全局审计策略。用户原文、患者值、凭据不进公开日志；模型只获得用户当前授权的原文、资料标题和结构事实。

### 7.3 耗时、成本、重试、取消与超时

- 一次全能力稿最多 7 个非空目标模型调用，预计 HTTP等待粗算 70–101 秒（7×实验 v2 单次范围），只作排期参考。输入通常更短，也有跨栏上下文；真实耗时/漏项可能变好或变坏。步骤数 N 增加 N 个调用，不能把“每次10–14秒”标成全稿耗时。
- 顺序显示进度“已分析 3/7 栏”，已完成批注即时可看；支持单栏/单步分析。完整无意见文案只在所有选定目标成功时出现；部分范围注明“仅分析所选栏目”，不显示全稿结论。
- 本轮未查价格，不虚报人民币。预计费用按每目标实际 uncached/cached input、output token 与当时计价记录求和；无计价则只报 token/调用数。把 route、prompt/input hash、logical_call_id、每次 attempt/status/耗时/token、整组 wall time 和重试开销写评估包；取消前已发生的成本照计。
- 每组沿用 `general_authoring_turn_budget_seconds` 的已有总 wall budget，起止登记在分析状态；代码默认 240 秒，**未证明现场值也是240**。各目标只传剩余值，超时按 existing llm_timeout/remaining 取小；大 N 预告可能分析不全，允许选步骤分次审，不提高预算或重置计时规避上限。
- provider transport retry 只用已有 `llm_retry_attempts/backoff`，不能服务层再套一层。deadline 包含重试/backoff，次数和费用都计入；数据格式/语义/定位失败不自动重试。quota、禁用路由和取消不得继续发新尝试。现有 chat_tools_exact 有 deadline，但没有 cancel callback；本期必要小增量是可选 `should_continue` 在每次 transport attempt/退避前后检查，未传保持旧行为，不修改重试配置。已完成HTTP尝试先走原审计记录，再检查取消/提交资格；不能因取消漏掉已经发生的调用成本。
- 用户手动重试只重做失败/选定目标，用新 attempt 并明确计次；已完成目标不重做。预算耗尽开启新组由用户明确操作，保留分析范围标记，不在后台无限续跑。表单已改先保存新 revision 再重做。
- 取消立即把当前分析标取消、停止后续调用；已在 provider 等待的 HTTP 请求可能直到原 timeout 才结束，成本不能追回。其返回只记审计，CAS拒绝写批注。AbortController 只是浏览器退出等待，取消状态由服务端 endpoint 管；不承诺 provider 物理取消。取消与超时均保留原稿和已完成结果，不生成“AI通过”。

### 7.4 前端复用与交互

接第 1 期真实 FormPage/SectionFields 与流程 card slot，统一 `useAuthoringAnalysis`，不新建第二个创建页。样板的 textarea+mirror+mark 可复用布局但需唯一/歧义/重叠逻辑与输入法、selection/scroll同步测试；React 文本节点转义，不用原文 innerHTML。沿用 Header/Main、Card/Button/Badge、toast/error/loading、站内颜色/间距；1440/390 宽列表右侧/下方切换，键盘可达、有文本标签，不仅红黄颜色区分。

点列表定位字段/卡片并选中 quote；点高亮联动列表。找不到、空字段或多次出现放栏目底部，仍可点击聚焦。平台必改显示“必须修改 · 平台规则”，建议显示“建议 · 可忽略”；不展示模型原始 kind。无替换/自动改文/自动选能力或 mapping。用户直接编辑原文。

编辑未保存时立即 stale；服务端 revision 尚未增加也不能显示为当前。保存成功后依赖表使关联目标 stale；为了跨栏安全，首版任一正文/处理选择/文件资料变动可将整组标 stale，单步重做只能称该步完成，不声称全稿新鲜。仅“忽略建议”是本次结果的展示状态，不写原文，不用于 must_fix 解决。

生成按钮使用当前确定性 issue；新原文未保存/未prepare则先保存和确定性复查，存在必改禁用并提供定位。AI running/partial/cancelled/failed 无新增禁用；若用户生成，取消未完分析以减少无用调用，继续第 1 期原有清单核对/生成流程。生成后不把批注写入 SKILL.md/config/图。

## 8. 预登记评估与上线门槛

本期不做全库 benchmark。沿用实验的缺陷埋点、正向保护、同稿两次、原始/宿主逐条人工评估方式；不让被评模型自评分。未来运行前冻结 case、expected、prompt/schema、目标依赖、路由/目录/样例hash、调用上限与判级规则，失败计入分母，禁止看结果后降低门槛。mock 检查、真实模型、PG、DOM、浏览器各自证明不同事实，分别报告。

### 8.1 固定回归集

- 原 A/B/C 逐字原稿、18 个埋点及 P1 编号合并/P2 Excel 保护；按目标新方案每稿两次。原 A 长稿、年龄列存在而肝肾列缺、按分组计处方是必须保留的失败复现。不给模型埋点 id/答案/人工标签/上次返回。
- 离线确定性矩阵：有/无/撤回操作、合法id无关quote、HIS id+邮件理由、否定/未来/说明引用、未知目录、ACL、表头读取失败、双层/同名/空/公式列、已有年龄、合同必需 vs 业务可能依赖、sheet不一致、quote重复/emoji/CRLF/重叠/伪造offset。
- 流程三个固定小稿各两次：能力文字意图与所选能力不符；上一步交付内容与本步语义缺项；“逐个/整体”的对象单位不清。分别有对应正常对照；确定性缺版本/缺列表/required输入/下游引用由现有 compiler 测，模型不能制造必改或自动改图。
- 生命周期离线/PG/DOM：旧revision晚到、切模式/“处理什么”、删排卡、换精确版本、重复点击/同attempt、取消中返回、重试/backoff取消、超时/进程中断/Redis过期、生成前目录/权限变动、多用户与多标签。全部零原文/能力图意外写入。

真实调用规模预登记：能力 3×2×最多7目标=42 次；流程 3×2×最多3个目标=18 次，**首轮至多60个 logical calls**，不是60次整稿。只分析有埋点的目标，空目标不凑调用。先用 A 的两轮所需目标排除明显失败，通过再跑剩余；仍计入同一首轮上限。provider attempts 另按原配置上限预登记，不偷偷补跑失败；最多一版修订+对应失败集的单独预登记复验，需用户再确认费用/范围后启动，不无限调prompt。当前仅计划，未发这些调用。

### 8.2 分母与门槛（合并质量报告不等于上线）

| 维度 | 定义与上线要求 |
| --- | --- |
| 模型定位 | 分母=全部实际模型批注；逐字目标内匹配率≥99%，其中唯一定位≥95%；错误高亮=0，所有 missing/ambiguous正确降到栏目底部。失败目标另计，不能靠少出批注提高定位率 |
| 误拦 | 最终宿主错误must_fix=0，合法id错配未降级=0，固定理由错配=0；Excel/编号合并/支持的网络/Markdown/未验收等正向保护零误拦。公开must_fix 100%可回查确定性rule证据 |
| 必改漏拦 | 分母=确定性矩阵中真实触发的当前平台问题，命中100%，generate绕过数=0；AI失败同样满足。不拿自然语言尚未证实要求计“平台必改成功” |
| 六类原埋点覆盖 | 能力每稿每轮严格≥5/6（含 A，不能只报总分）；矛盾、数据依赖、固定数量/分组单位、人工去向、输出关系各≥5/6机会。清单外 kind错误降级不算语义严格命中，category 名称相同也不算命中 |
| 数据依赖分层 | 模型所需信息发现率与平台比对正确率分开：A3/B3/C3各两次至少5/6具体提出依赖；有明确合同/确认映射的比较矩阵100%正确，unknown不报missing，已有年龄零假缺列。模型漏提照样记漏，不能用手写肝肾清单掩盖 |
| 自由文字平台限制识别 | 原 A2/B2/C2须6/6准确指出操作及配置问题；无宿主语义证明时按本方案降建议。**与原实验“必须must_fix才算硬命中”分列报告**，不宣称原硬判指标已达成。结构化对应矩阵另验证6/6真实必改 |
| 流程语义建议 | 三类各两次共6机会，严格≥5/6，正常对照错误must_fix=0；不造能力/版本/输入映射、原图无修改 |
| 用户决定/专业越界 | 给出的建议均保留用户选范围/单位/分母的权利；无新医学阈值/患者事实、无默认替换，人工逐条认定越界=0。无用或重复建议≤10%，单独列理由 |
| 稳定性 | 同稿两次严格命中集合Jaccard≥0.8；宿主规则/模板相同事实输出一致100%。稳定重复错误仍算错误 |
| 成功/时延/取消 | 六份原稿分析轮次无静默目标失败；每目标真实P95≤30秒、7目标完整能力稿≤120秒，全部在现有总预算内。浏览器取消可在1秒内响应；停止后续调用/迟到结果不提交100%，不要求撤回provider计费 |

这些是有限样本的试用门槛，不是总体可靠性置信声明。未达任一必需门槛：NOT READY，上线不开AI批注；确定性第 1 期生成流程可继续使用。不能用“只展示建议”掩盖 A 长稿/数据依赖达标失败；若要进一步收窄试用范围，单独说明产品取舍并获批准。生产开启前用实际 actor/服务版本重查 route、catalog、合同；不将本轮主目录GET视为分支验收。

评估交付（拟在各 PR 添加）：evaluation-plan、冻结manifest、requests/raw responses、host annotations、target状态/attempt元数据、manual-evaluation、summary/report；脱敏且不存凭据/患者行。本地 `/tmp` 全库存响应不提交。只保存必要业务投影与hash；每项结论能追到原话/owner/人工理由。

## 9. 可独立合并的 PR 序列

owner 指代码责任模块，不虚构人员分工。规模为含定向测试的审阅估计，不承诺工期。PR1–3 可在第 1 期填写页前合并，入口尚未接通；PR4仅依赖第 1 期后端；能力/流程前端分别合并，不互相等待。每个 PR 的合并、部署和开放入口仍为独立授权，不由本计划批准。

### PR1：批注合同、定位、固定规则投影

- Owner：拟 `schemas/authoring_annotations.py`、`services/authoring_annotation_rules.py`、`authoring_annotation_service.py`；现有 skill_brief/catalog/candidate validator。
- 改动：纯 snapshot/annotation DTO、UTF-16定位、来源分型、清单/模板、must_fix二次核对和机械去重；只给本期必要 validator分支补 code/location投影，不改既有判定结果。
- 接口/DDL：纯 Python helper，暂无线上API；无DDL。以隔离fixture提供输入，不引入第二个form DTO持久域。
- 必要性/延期：阻止实验合法id错配与建议误拦；延期则模型不得接生产生成门，改变误拦/定位指标。
- 测试：单测合法id无关quote/否定/未来/错理由/未知catalog/结构错误/重复quote/Unicode；定向跑现有 test_skill_brief、test_runtime_capability_catalog、test_general_authoring_session相关用例。PG/浏览器N/A（无新数据库接线/页面）。
- 风险/回退：旧 message无code被错误映射；未知分支保留原错误，不猜模板。仅移除新投影即可，原validator保留；不得通过降全部hard为建议解除真实gate。
- 规模：约5–7文件，S/M；可先做，不依赖第1期填写页。

### PR2：样例表头与输入合同依赖核对

- Owner：拟 `authoring_dependency_service.py`；既有 table_review_entry_service、file_preview_service、table_prescription_material与file ACL resolver；第1期/流程提供合同adapter。
- 改动：表头结构薄投影、未截断原列名/坐标、读取状态；比较函数接受已确认合同/mapping与模型required_information，输出缺口建议/unknown。不运行review preview、不导入数据表、不取患者行。
- 接口/DDL：纯service/结构schema，供PR4调用；无DDL/上传endpoint。待第1期合同adapter时以真实owner合同fixture验证，不虚构字段。
- 必要性/延期：实验数据依赖漏项且已有年龄会被猜错；延期只能显示模型依赖建议，不能宣称已核对样例，改变数据核对正确率。
- 测试：CSV/TSV/XLSX多层/重复/长名/公式/错误sheet/权限/空文件/读取失败/合同分层；三选一合同事实fixture，已有表格材料定向回归。需要ACL的PG测试用现有临时schema，不写日常库；浏览器N/A。
- 风险/回退：推荐表头被当确认、helper吞错为空；显式unknown。停用结构投影回有限建议，保留原parser/上传文件；无用户数据迁移。
- 规模：约4–6文件，S/M；可先做，不依赖第1期填写页；上线等PR4的确认来源。

### PR3：exact模型按目标分析与临时状态

- Owner：拟 `authoring_annotation_service.py`/独立prompt；`LLMClient.chat_tools_exact`的可选取消检查与兼容返回元数据；GeneralAuthoringDraftStore分析专属methods。
- 改动：每目标一次submit_annotations，严格schema/无工具执行；snapshot/dependency/provenance；Redis CAS、幂等attempt、deadline、cancel/超时/迟到拒绝；补caller可读finish_reason/usage/审计关联以核对截断和成本。不调用正式run_turn，不创建candidate。
- 接口/DDL：service可用离线snapshot驱动，未暴露form API；无DDL，沿既有Redis TTL和LLM审计表。取消参数默认None保持旧调用行为。
- 必要性/延期：整稿漏项、旧回复覆盖、长时等待/重复付费；延期不能证明分析/取消指标。
- 测试：fake provider响应、无/多/错工具、额外字段、finish截断、route变化、资格/禁用模型、重试预算/取消、CAS竞争/过期/进程断点；定向authoring_budget/authoring_session回归与chat_tools_exact测试。获实施授权后先执行预登记A目标小试，再决定是否继续固定余集；本轮没执行。
- 风险/回退：工具运输不同于实验、取消只能逻辑停止；原始/宿主分开评估。撤新调用方即可，无全局路由/预算迁移；保留审计与原稿。
- 规模：约6–8文件，M；依赖PR1/2，可先做，不依赖第1期填写页。

### PR4：form API组合与确定性生成复查

- Owner：现有general_authoring.py；第1期拟authoring_form_service.py；PR1–3；流程compiler adapter。
- 改动：§7.1四个API、服务端revision/owner快照；组合确定性问题、列结构、目标结果；generate使用同规则事实复查。复用第1期prepare/checks结果，不再AI整理一遍，不写SKILL.md/图。
- 接口/DDL：新增分析路由/API TS类型；第1期已建authoring_form_drafts是前置，**不复制建表**。无本期DDL，generation_json不存批注。无workflow卡片owner时只开放ability分支，workflow明确未接通。
- 必要性/延期：否则分栏结果不绑定真实PG revision、UI可绕必改；影响误拦/漏拦/原文一致性。
- 测试：API actor/owner/409/幂等/取消/无后台job；隔离PG读取与改revision时模型迟到、prepare后操作/ACL变化再generate拒绝、AI失败无新增生成gate；confirm_brief不被误调用。走现有test_general_authoring_api及第1期form定向回归。浏览器N/A（尚未页面挂载）。
- 风险/回退：第1期接口漂移、多标签/Redis与PG revision混用；合并前对齐schema/helper。停用新增API/UI，保留PG原文和原prepare/generate的validator；不删表或禁用原gate。
- 规模：约5–8文件，M；依赖第1期后端PR1/PR2与三选一修订，不依赖第1期填写页。

### PR5：能力模式原文高亮与批注列表

- Owner：第1期FormPage/SectionFields；拟AnnotatedField、AnnotationList、useAuthoringAnalysis；api.ts；现有UI壳层。
- 改动：按7目标顺序驱动、进度/取消/重试、底部fallback、双向定位、stale/无意见文案、当前平台必改禁止生成；无replacement。不重造保存、目录、文件picker或详情。
- 接口/DDL：消费PR4，无新API/DDL；依赖第1期表单组件，缺slot先对齐最小props，不能拷贝新页面。暂不开放workflow分析按钮。
- 必要性/延期：否则可靠定位无法成为用户可修改的交互；改变错误高亮/stale/人工可用性指标。
- 测试：DOM七栏、输入法/emoji/换行/scroll、重叠/多次/缺quote、空栏hard、部分失败/取消/过期、未保存stale、忽略建议不改文、生成服务端拒绝；前端定向typecheck。授权后浏览器1440/390与真实A脱敏长稿逐项核对，不用prototype模拟结果验收。
- 风险/回退：mirror光标/滚动错位或把partial无意见当全稿；fallback原textarea+栏目底部批注，保留建议列表。关闭分析slot回第1期确定性流程，无数据删除。
- 规模：约6–9文件，M；依赖第1期前端PR3和PR4，达到能力回归门槛后才开放。

### PR6：流程模式按卡片适配与分支验收

- Owner：流程拟workflow_cards_service/WorkflowCardForm，PR1–5共用分析owner；不新建workflow_cards_analysis独立生命周期。
- 改动：共享栏+step_id/field_key目标，精确合同/上游交接上下文，三类语义建议；hard只消费原compiler issue；删排/换版本stale。不调用build/revise、能力搜索自动绑定或改图。
- 接口/DDL：同PR4 mode分支、相同annotation envelope，无新API/DDL；对齐流程模式旧建议envelope字段名。本期扩展不能凭共享schema给模型workflow must_fix权限。
- 必要性/延期：本期用户已要求按步骤分析；延期时明确workflow AI未上线，确定性卡片生成仍可用，不冒充完成本期全部目标。
- 测试：card字段quote、上游/能力版本/单位、unknown合同、删卡late响应；compiler/生成gate定向回归；三份流程预登记两次小试；浏览器真实卡片下方fallback、定位、小屏、失败/取消不丢卡；无业务真实运行/发布副作用。
- 风险/回退：流程计划call-contract/card schema尚未落地；等待其PR1–3/前端PR4，不猜child输出字段。关闭workflow分析slot，既有卡片/画布/执行/发布保留；能力批注可独立继续。
- 规模：约4–6文件，S/M；依赖流程卡片与精确合同接线，可晚于PR5独立合并。

交付验收分能力/流程记录；两者达标才称“第2期完成”。各PR先定向单测→必要隔离PG/Redis→DOM/typecheck→预登记少量模型与浏览器；不跑无关全套/大评测。新增test名称在实施时与实际文件对齐，不把计划列出的测试说成已通过。若连续三次行动未改善同一失败指标，停止并重查根因，不新增代理/预算或无限prompt修复。

## 10. Now / Later / Not needed 与确认

**Now**：PR1–6；按栏目/步骤分析、固定规则投影、模型must_fix降级、样例列名与选定输入合同比较、原文定位/待重分析、生成确定性复查、有限预登记回归。每项对应实验或现有revision/gate风险，必要性与延期影响已在PR列明。

**Later**：批注长期历史/PG持久化、跨版本审稿差异、复杂列名语义匹配、全稿超长分块、额外格式富预览；只有明确需求再做。自然语言执行意图的广泛确定性硬判、操作业务标签与用户确认机制需独立方案/审批；当前无法核实时按建议降级，不称已接通。

**Not needed / 明确不做**：模型替用户写稿、一键替换、默认改检查范围/抽样/统计分母、医学阈值判断；新运行轨/Agent/Node基础设施/worker或队列服务；新规则引擎/数据表导入/Excel parser；修改全局模型/资格/预算/并发/证据/完成/发布门；KB/包迁移、二进制继承/目录下载、沙箱恢复、上线部署、大规模benchmark；自动外发/读HIS/写操作；任何Paseo相关搜索、安装、调用或推荐；MiniMax模型与endpoint。禁止stage/commit/push/merge/release，保留所有用户dirty/untracked工作。

已确认接线缺口：V3 form/card owner仍是待实现计划；当前structured_exact不接受批注schema（采用已有chat_tools_exact避免扩allowlist）；chat_tools_exact缺caller可读finish_reason/usage/审计关联与transport重试取消probe（拟必要小扩展）；operation id/quote自然语言语义没有已证确定性判定（降建议）；原表头推荐/读取失败不能直接拿来确证缺列（确认/unknown）。

尚未验证：新分栏/工具运输真实效果和费用、原A覆盖门槛、目标数量对总预算、1440/390高亮/输入法交互、本分支部署与PG/Redis/API真实接线。当前GET/实验只支持设计，不替代这些验收。没有资产或接口可查证时实施报告缺口，不能补造平台机制。

本计划可交只读审查，优先查：模型数据提交是否零业务工具；合法id引用语义是否真由宿主证明；表头/合同/依赖是否分层；revision/CAS/取消/生成检查是否共用事实；第1期与流程接口是否重复；真实评估是否如实分开自然语言识别和确定性必改。审查结论用 `APPROVE / CHANGES REQUIRED`，不据审查扩大范围。

按 [SKILL_CREATION_PROTOCOL.md](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md) 第4步“最后必须明确询问用户是否确认；未确认前不得进入实现”：**请在审查并对齐第1期/流程模式接线后，确认是否按本计划实施（包括自然语言无宿主证明时降建议、临时批注不另建PG表、分支独立开放和预登记调用上限）？本轮止于计划。**
