# 本机单一大模型切换准备与最终配置草案

**NOT READY / SWITCH_PREP_BLOCKED。配置清单、完整 PATCH、管理员命令、恢复脚本与回归清单已交付，27 项草案断言及 63 项现有离线单测通过（口径分开）；当前不能按“只改配置、可完整回滚”的条件执行。** 已验证的阻点是 API 资格/vision 门、运行时固定 27B 与关闭思考逻辑、目标容量原值 null 无法经现有 PATCH 恢复。另须处理旧会话选择/技术绑定，并确认实际服务代码。不能只把注册表换成 35B 就宣称本机统一成功。

现场采集：2026-11-10 00:06 +08（用户决定为 11-09）。本轮只在 `pharmacy_review` 的 `REPEATABLE READ READ ONLY` 事务查询，均显式 rollback；模型请求 0、业务写入 0、管理员 HTTP 请求 0。只新增 tasks 下草案/证据并追加 REPORT；不改生产源码、不改 frontend/桥接/能力目录，不重启/部署，不 add/commit，不动两台测试机。

## 1. 目标、事实与范围

目标：本机可执行的大模型入口最终只指向注册表 **qwen3.6-35b-a3b 思考版**；向量、BGE 重排及其他小模型保持原样。按用户决定，该网关的思考版由条目身份确定，不能把非思考版当参数模式。此次只准备配置与执行条件，不消费真实调用预算，也不证明医院机器上的权重已完成部署。

完成条件：全量现值与前后差异可审；PATCH 经现有 schema、判断/整理两个容量 owner 校验；API 顺序和失败恢复可检查；真实能力/代码与回滚缺口如实列明。输入是用户决定、三份上轮文档、现场 DB/API owner；输出是本稿和 JSON。临床硬判/非硬判 N/A：没有创建、迁移或评估业务技能，不作临床判断。本轮已读 Skill 创建协议，但不进入技能生产实现，不需新增接线确认。

原始因果链：当前默认与 37 条路由都指 27B → 仅给旧模型添 packet_v2 无法满足单模型 → 切换还会经过显式模型选择、资格检查、旧运行快照与硬编码调用点 → 必须把这些门与元数据还原能力一并检查。上一轮 `APPROVAL-PATCH-DRAFT.md` 只追加 27B 的建议已被本轮单模型决定取代；旧文件留作历史，**不执行旧 draft JSON**。R2 的批准读取点继续复用。

原值/现场证据：[完整清单与扩展复核](r4-evidence/inventory-extended.json)、[最早原值快照](r4-evidence/original-config.json)、[容量证据与 hash](r4-evidence/capacity-evidence.json)、[源码行号](r4-evidence/source-evidence.json)。原 JSONB 同时保存解析值和 PostgreSQL `::text` 原值；不含 key、口令连接串或明文 provider endpoint。config_version 当前 **60**；回滚只恢复配置值，绝不把版本号写回 60，也不声称恢复 updated_at/历史快照。

模型简称：

- **M35** = `llmm_20c2c065f6864a4aa8fc458d74c25c53` / alias `qwen3.6-35b` / model_name `qwen3.6-35b-a3b`，用户指定的思考版。准确发送名取 model_name，不发 alias。
- **M27** = `llmm_50f0f6860d0547d08b39fb91f74a435b` / alias `qwen3.6-27b` / model_name `qwen3.8-27b`，当前默认。alias 与 model_name 不同，不能据 alias 认定型号。
- H1 = `ac6cbaa81ae0531b2b2afcfaafed187b3e4125a6c977c1e776e4b2baadf4a40f`；H2 = `4055540b53f7bd2a17c3a902ebd9d1926f1cbeedb38467da4930d919694b4782`。均是原 endpoint 的 SHA-256，以下只用 hash 简称。

## 2. 全部大模型条目、默认值和绑定现值

注册表共 7 条，6 enabled、1 disabled；没有以“小模型例外”保留其中任一 27B。**启用注册表行不等于该机器实际同时加载了权重。** 退场草案是在路由/会话策略与功能验收通过后禁用其他 5 个 enabled 条目，保留原行作回滚/审计，不禁用共享 provider，不删除模型。

| model_id | model_name | 当前 status / default | capabilities | endpoint hash | 最终草案 |
|---|---|---|---|---|---|
| `llmm_20c2c065f6864a4aa8fc458d74c25c53` | `qwen3.6-35b-a3b` | enabled / false | chat / reasoning | H1 | 保留 enabled，设为唯一默认；完整 PATCH |
| `llmm_20c5a4ddd5bc45f693b16becc179a927` | `qwen3.6-27b` | enabled / false | chat | H1 | enabled → disabled，验收后单独执行 |
| `llmm_50f0f6860d0547d08b39fb91f74a435b` | `qwen3.8-27b` | enabled / true | chat / reasoning / vision | H1 | enabled → disabled，验收后单独执行 |
| `llmm_75d2d245ae7f4187a32bd4fcf8a675a5` | `Qwen3.8-27B-FP8-NoThinking` | enabled / false | chat / reasoning / vision | H1 | enabled → disabled，验收后单独执行 |
| `llmm_81c7b8ceafd8420f9bf905c26b6c5481` | `kimi-k2.5` | disabled / false | chat / reasoning | H1 | 保持 disabled |
| `llmm_98d57a492f2648a09a8630929871012d` | `Qwen/Qwen3.8-27B-FP8` | enabled / false | chat / reasoning / vision | H2 | enabled → disabled，验收后单独执行 |
| `llmm_fd28938daa834fe4953913234105722e` | `deepseek-v4-flash` | enabled / false | chat / reasoning | H1 | enabled → disabled，验收后单独执行 |

默认和独立选择：

| 项目 | 当前 | 切换后目标 / 实际边界 |
|---|---|---|
| registry 默认 chat | M27 | `POST M35/promote-default` → M35，并同步 9 条 bootstrap 路由 |
| 场景 daily / document / authoring | M27 / M27 / M27，由默认、document_distillation_extract、general_capability_authoring_v1 派生 | 三者 M35；不另调 scenario-assignments 造成重复写入 |
| `system_settings.default_llm_model` | 无该行 | 不创建；registry true 下默认由 registry 决定 |
| 未有精确绑定的大模型任务（含代码中的 evidence_verifier 等） | resolver 回默认 M27，前提是走 registry 普通 resolver | 随默认变 M35；显式 model override 不受默认覆盖 |
| chat_sessions 显式 model_name | 70 条均为 qwen3.8-27b（active49 / idle1 / archived20）；model_id 均 null | 70 条均 selection_locked；现有 PATCH 会 409，不能列为已迁移。详见下文 |
| agent_model_route_bindings | active416 条，全为 M27；资格版本40/57/59/60分别4/300/8/104条 | 配置更新不重写历史绑定；目标合格后走正常 rebind/new-session，不 SQL 改历史 |
| skill_versions 显式模型引用 | 当前167个版本，agent_policy/skill_config/runtime_bundle/output_schema/compiled_dsl 中模型覆盖引用0；另authoring_meta有108份M27 model_id创建溯源 | 不改版本/历史溯源；_extract_model_config的output_schema.model_config也已复查；以后显式模型仍可能覆盖默认，列入回归 |
| 比较模式 | 本工作区读取 PATIENT_RECORD_QA_COMPARISON_MODEL=null | 不启用 DeepSeek 比较旁路；禁用其条目后不能作为回退 |
| 环境/bootstrap fallback | 本工作区 get_settings 的 llm_model_name=deepseek-v4-flash、registry=true | 本轮不改 env/降级模式；不能据此声称 env 也统一。若将来关闭 registry，必须先另审该旁路 |
| 向量/重排 | 本工作区解析 embedding=qwen3-embedding，reranker=BAAI/bge-reranker-v2-m3（local/enabled） | 原值不动；用户提到 bge-m3 不构成改向量授权，也不把此离线解析当运行进程实值 |
| OCR | 注册表有独立 H2 上的 27B-FP8 OCR 行，精确任务绑定0；本工作区 VLM OCR=false、model=glm-ocr | 27B OCR 行仍在大模型退场清单；不改 OCR adapter/小模型，不凭注册表推断适配器上游实际用什么模型 |

### 37 条精确任务路由前后表

所有现值均非目标思考版，**37/37 要换**。P = `PUT /api/v1/admin/llm/task-routing/batch` 的28条显式路由；D = 最后 promote-default 自动同步的9条 bootstrap 路由。保留 capability，不能把 vision 静默改 chat 绕门；M35 当前缺 vision，V 行不可执行。A 行需目标当前 authoring 资格。

| task_name | capability | 原 model → 新 model | 方法 | is_bootstrap 前 → 后 |
|---|---|---|---|---|
| `assess_medication_finding` | chat | M27 → M35 | D | true → true |
| `check_runner_cells_v1` | chat | M27 → M35 | P | false → false |
| `check_runner_items_v1` | chat | M27 → M35 | P | false → false |
| `check_runner_scope_v1` | chat | M27 → M35 | P | false → false |
| `compile_skill` | chat | M27 → M35 | D | true → true |
| `default_agent_turn_v1` | chat | M27 → M35 | P | false → false |
| `document_distillation_extract` | chat | M27 → M35 | P | false → false |
| `document_model_general_answer` | chat | M27 → M35 | P | false → false |
| `document_rag_answerability` | chat | M27 → M35 | P | false → false |
| `document_visual_page_qa_v1` | vision | M27 → M35 | P / V | false → false |
| `document_visual_structure_extract_v1` | vision | M27 → M35 | P / V | false → false |
| `document_visual_table_extract_v1` | vision | M27 → M35 | P / V | false → false |
| `extract_patient_facts` | chat | M27 → M35 | P | false → false |
| `extract_segment_facts` | chat | M27 → M35 | D | true → true |
| `general_capability_authoring_v1` | chat | M27 → M35 | P / A | false → false |
| `generate_chart_skill_draft` | chat | M27 → M35 | D | true → true |
| `generate_report` | chat | M27 → M35 | D | true → true |
| `patient_record_boundary_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_fact_admin_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_fact_clinical_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_fact_extract_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_fact_observations_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_fact_table_map_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_identity_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_qa_compose_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_qa_expand_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_qa_extract_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_qa_followup_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_qa_select_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_qa_verify_v1` | chat | M27 → M35 | P | false → false |
| `patient_record_skill_run` | chat | M27 → M35 | P | false → false |
| `patient_record_type_v1` | chat | M27 → M35 | P | false → false |
| `ppi_table_review_v1` | chat | M27 → M35 | P | false → false |
| `rerank_evidence` | chat | M27 → M35 | D | true → true |
| `run_reasoning_units` | chat | M27 → M35 | D | true → true |
| `skill_reasoning` | chat | M27 → M35 | D | true → true |
| `strategy_review` | chat | M27 → M35 | D | true → true |

28条 P 的 description 改为 `Local single large model: qwen3.6-35b-a3b thinking SKU; user decision 2026-11-09; no disable-thinking parameter`，去掉旧型号/关闭思考的失真描述；前后全文分别在 [rollback-routes.json](r4-evidence/rollback-routes.json) 与 [routes-put-final.json](r4-evidence/routes-put-final.json)。9条 D 仅换 model_id，description 不动。task_name/capability 保持原值；bootstrap 标记保留；updated_at/配置历史按 API 正常递增。旧任务名的存在不代表退役流程仍被产品使用，回归不复活退役业务链。

## 3. 已证实的执行阻点

| 阻点 | 当前证据 / 精确影响 | 最小后续动作（本轮不实现） |
|---|---|---|
| API vision + 资格 | 只读调用现有 `_require_active_model`：chat/reasoning通过、vision=`model_capability_not_supported`。`_require_authoring_model_qualified`=`authoring_model_unqualified`；default-agent owner也false。35B有4条历史authoring suite记录，不能等同当前合格 | Claude另批真实调用预算，验证准确思考版的 tools/结构化/视觉；只在证据齐后按既有API声明真实能力、完成资格。新增vision会改变技术指纹，资格须针对最终能力集合；不复制27B资格、不伪造 passed |
| 病历/旧 checker 固定27B且会改回路由 | `patient_record_models.py:7,51,78,104,140`：常量、运行时ensure、技能名校验、强制disabled；main启动也ensure。`check_runner/llm.py:12,16,43`：每次resolve先ensure27B。仅修改路由会在运行/启动时被写回，或直接 mismatch | 独立批准后修这些已证实调用点，服从现有精确路由与实际思考版身份，取消按旧常量修复新路由；不扩展checker功能 |
| 资料/病历问答固定型号与模式 | `source_qa_service.py:1232` 要qwen3.8-27b且off/disabled；patient_record_sourceqa_service按常量精确找27B、Enhanced也校验MODEL/disabled | 只调整当前型号/模式门与相应合约验证，保持引用/权限/失败边界；不能靠新capacity覆盖这些代码 |
| 非packet传输发送关闭参数 | `llm/client.py:596-609` 的Qwen3.6工具循环强制disabled、另发顶层false；结构化工具提交在1078-1091同样强制false。request_options对3.6还会注入模板false | 针对目标思考SKU核工具与JSON实际协议后移除这些关闭参数；packet_v2的生成批准不会覆盖其他runtime |
| 完整容量回滚不可能 | M35.model_capacity是SQL NULL；update_model先validate(None)，再 `model_capacity=COALESCE(%s::jsonb,model_capacity)`。PATCH null、缺字段都保留新值，不会清空；现有API无快照还原入口 | 最小修复为让管理员PATCH区分“未传”与“显式null”，复用现有If-Match与验证。未修前，提供的恢复脚本只能恢复调用路由/default/status，不能宣称完整还原。禁止SQL直改或删建模型绕过 |
| 实际服务代码未对齐 | 8000监听pid3029的cwd是主checkout `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`；该cwd的runtime_limits.py只允许旧四字段，packet_v2_capacity.py不存在。与工作区hash不同；cwd不是进程已加载模块路径证明 | 由Claude只读确认实际import/代码身份；若确需整合/重启，另走获准流程。本轮离线schema通过只证明本工作区，不证明监听服务接受PATCH |

额外迁移边界：70条显式旧会话都已锁定；`api/v1/chat.py:2022` 先检查锁、且只允许owner，管理员角色不能越过owner替所有人PATCH。草案 [session-switch-final.json](r4-evidence/session-switch-final.json) 保存70份 before/after 和 `executable_now=false`，不是能批量执行的许可。最短的既有路径是用合格35B新开会话，旧会话保留只读历史；若要求原会话续接，须另定可授权迁移路径。416条技术绑定只能由正常产品rebind/new-session处理，不能直接写内部API/伪造宿主身份。旧模型禁用后旧选择应明确阻断，不能静默回退。

在途现场：general_runs按持久状态没有running/queued；agent_run_bindings有212条active且未terminal_confirmed（另242条已确认）；host有1条非terminal，最后heartbeat是2026-10-12 12:55 +08，另453条terminal。**这些是持久状态，既不证明212个请求正在调用模型，也不证明可忽略。** 执行前通过既有运行状态/回执核清；本轮不取消、不reconcile写状态、不清预算池。

## 4. M35完整 model_capacity PATCH 与每个数值依据

正文：[approval-patch-final.json](approval-patch-final.json)。只PATCH M35；容量对象是**整块替换**，不是JSON Merge Patch，不给M27追加配置。当前 M35=null，全部新增字段在该文件显式列全；所有 nullable批准字段都写null。

| 字段 | 最终草案值 | 依据与边界 |
|---|---|---|
| 顶层 accepted_input_tokens | 221790 | batch0d原始校准中最大已接受provider输入；同样本local计数221840。长度拒绝的231337/231383是**local计数**，不能写成已知provider边界；不把W=262144冒充已验证可输入量 |
| 顶层 effective_input_tokens | 180000 | 用户本轮工程上限；小于221790接受样本。会把普通消费者S由M27的100000改为180000，并非无影响 |
| 顶层 output_tokens | 16384 | 用户指定可见输出请求额度；沿用本轮生成max_tokens。不能把它当思考+正文总输出界 |
| 顶层 source | JSON中完整证据字符串 | 标明决定日期、校准、visible语义；不保留27B的L7来源冒充35B证据 |
| packet_v2.context_window_tokens | 262144 | 用户给定W，既有小门也按该值；本轮无新模型/官方文档验证 |
| engineering_input_cap | 180000 | 与工程上限一致；packet实际input_budget=min(W-reserve,accepted,effective,engineering)=180000 |
| max_tokens_semantics | visible_output | 已保存真实调用completion=22888大于请求16384，不能假设max_tokens卡总输出；完成量含思考，不重复加reasoning计费 |
| total_output_limit_tokens / output_reserve_tokens | 32768 / 32768 | 用户选定工程预留；比17条已保存逐次audit最大completion22888多9880（约43%）。**样本最大值不是网关硬上界**；字段被现有owner当调度界使用，不因此获得物理费用保证 |
| thinking_output_limit_tokens | null | 没有已验证的独立思考硬界，不用官方另一服务参数冒充本中转界；总预留统一32768，不把16384再加一次 |
| output_bound_source | 完整证据说明 | 显式标 `USER_SELECTED_ENGINEERING_RESERVE_ONLY` 与非硬界；不伪装完成relay校准 |
| thinking_modes / authoring thinking | [enabled] / enabled | 两阶段只准思考版，不准关闭；型号由M35条目确定 |
| thinking_transport | top_level_enable_thinking | 现有schema/owner为可执行profile要求一个受支持的transport；沿B2已用形状，只发冗余的顶层**true**，不发false/关闭探针。true不是切换SKU的机制。现owner没有native/omit枚举；若要求连true也完全不发，需另修owner，不能写unsupported（freeze会拒绝） |
| thinking_budget_transport / max / defaults.budget | unsupported / null / null | 该网关可约束思考长度的参数未证实，不发送thinking_budget，不给思考伪造16384硬界 |
| temperature / range | 0.3 / [0.3,0.3] | 用户批准的低随机性运行设置；仅允许该值，不声称已做质量最优搜索 |
| top_p / range | 0.95 / [0.95,0.95] | 用户指定；与0.3同时存储是本次批准政策，不是普遍调参建议 |
| authoring max_tokens | 16384 | 判断与整理相同，顶层能力容纳；开思考时需另留总预留 |
| concurrency | 4 | 用户指定且现有GenerationDefaults允许的最大值；只限制本packet运行，不改变全站模型池或医院实际吞吐承诺 |
| total_token_limit | 1000000 | 本次单次run累计授权**建议值**；不是W的倍乘或全站费用池。最大单次预约212768，4次满额并发851072，剩148928，不足第5次满额预约；实际结算后复用余额，不能保证任意病例必做完 |
| stage_token_limit / authorized_batch_token_limit | null / null | 复用现有语义：不新增独立阶段/批次额度；已有祖先run/workflow/batch池仍生效；两份独立preview不会自动共享100万 |
| tokenizer / tokenizer_sha256 | null / null | 明确采用现有utf8-byte-upper/v1；无私有tokenizer路径，无chars/4假估算 |
| chat_template_identity | 本地envelope策略身份，完整值见JSON | 标明packet-final-messages/v1、byte upper、wrapper+64及relay-template-unverified；它不是网关模板checksum，不以编造字符串证明模板已知 |
| 计数margin / wrapper | ceil(1.02*upper)+2048 / 64 | 现有packet计数owner固定策略，最终messages计数和receipt校验；不是新增JSON字段 |
| narrative_preparation | enabled / budget=null / max_tokens=16384 / reserve=32768 / char_cap=20000 | 整理与判断采样/思考/输出相同，temperature/top_p继承RuntimeConfig（NarrativeConfig无独立这两字段）；20000沿现有分段字符上限，不是token数，也不截掉余下材料 |

输出风险必须保留：32768仅为工程预留，max_tokens不能证明思考上限。现有packet结算会记录超支/unknown并按既有owner停后续发送，但不能撤销已经生成的token。若Claude真实预算要求绝不超出物理额度，需先取得网关硬界或另行调整获准预留/预算；不能拿本JSON的字符串当硬界证据。这里不自动扩大额度、不重跑探针。

普通v1/工具循环/工作流只读顶层S/O及自己的快照，**不会自动统一采用temperature0.3、top_p0.95、并发4或run100万**；authoring_defaults的直接owner仍是R2的packet v2桥接。模型统一与全平台参数统一不是同一变更，本轮不扩展后者。

## 5. Claude执行顺序与准确管理员API

**下面是交付的执行稿，尚未运行；所有实质阻点关闭并刷新本稿前，不执行写入。不要只把execution-plan.json的false改true。** 先确认实际本机API代码支持packet_v2、真实最终能力与资格、容量null可回滚、会话策略和在途状态，再从当前registry重建原值/差异。用现有管理员登录；不创建临时管理员、不记录token，不伪造转发头绕TLS。426/401/403/412/422/503均停；412重新GET和重审，HTTP结果未知也先读回，不自动重试。

| 顺序 | 请求 | body / 目标 | 版本与副作用 |
|---|---|---|---|
| 0 | GET `/api/v1/admin/llm/registry` | 安全保存模型、路由、默认与provider hash | 取data.global_config_version；当前60只是现场值，不硬编码当未来值 |
| 1 | PATCH `/api/v1/admin/llm/models/llmm_20c2c065f6864a4aa8fc458d74c25c53` | approval-patch-final.json完整正文 | If-Match为刚GET版本；无并发时60→61；目标原容量null须已解决可回滚问题 |
| 2 | PUT `/api/v1/admin/llm/task-routing/batch` | routes-put-final.json的28条P | If-Match=上一步返回版本；61→62；现API先校验全部再写，同一事务；当前会在vision/authoring门失败 |
| 3 | POST `/api/v1/admin/llm/models/llmm_20c2c065f6864a4aa8fc458d74c25c53/promote-default` | 无body | If-Match=62（示意）；62→63；默认M27→M35，9条bootstrap自动换成M35，预期synced=9；保留其bootstrap=true |
| 4 | GET registry + 只读核对运行/绑定 | 37条、默认、两阶段批准、资格、原值、新确认 | 等自然版本传播；完成合格新会话/正常rebind与另批预算的最小验收；不并行跑未批准调用 |
| 5 | POST `/api/v1/admin/llm/models/{id}/disable`，5次 | 下表5条；不禁用provider | 每次重新GET/If-Match串行使用最新版本，无其他变更时63→68；kimi原disabled不写 |
| 6 | GET registry + 只读DB复核 | 最后版本、仅M35 enabled、37条全M35、默认M35、小模型未变 | 再验证无旧路由被ensure改回；不调用health/test/gates端点充当只读检查 |

退场5条及可逆状态：

| model_id | 原值 → 目标 | 回滚API |
|---|---|---|
| llmm_50f0f6860d0547d08b39fb91f74a435b | enabled → disabled | POST `{id}/enable` |
| llmm_20c5a4ddd5bc45f693b16becc179a927 | enabled → disabled | POST `{id}/enable` |
| llmm_75d2d245ae7f4187a32bd4fcf8a675a5 | enabled → disabled | POST `{id}/enable` |
| llmm_98d57a492f2648a09a8630929871012d | enabled → disabled | POST `{id}/enable` |
| llmm_fd28938daa834fe4953913234105722e | enabled → disabled | POST `{id}/enable` |

模型PATCH/路由PUT/default/disable都经过现有admin、TLS或已存在的loopback debug例外、Phase0、禁用模型与版本门。If-Match在API代码中可选，本执行稿强制每次带；**多个HTTP请求不组成一个原子事务**，需单一配置操作者的维护窗口。每次写后GET核对；不要使用scenario-assignments再次改同样字段，也不要对37条全部PUT导致原9条bootstrap标记被清除。

### 可运行的命令稿（当前会阻断写入）

脚本：[single-model-admin-draft.py](single-model-admin-draft.py)。只固定访问本机127.0.0.1:8000；provider endpoint不外发、不落盘。token由getpass读取，不回显/不放命令行。每次写前重新GET版本、If-Match、写后GET；receipt目录独占，journal记录“准备/已收到响应”，结果未知不自动补发。

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b1-authoring
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python   tasks/b2-runtime/validate-single-model-draft.py

# 只读API检查；需要已有管理员Bearer token。本轮没有执行它。
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python   tasks/b2-runtime/single-model-admin-draft.py inspect   --receipt-dir /tmp/b2-single-model-inspect-UNIQUE

# 后续刷新准备且ready后，依次PATCH、PUT 28条、promote-default同步9条。
# 当前apply只会先GET，然后报SWITCH_PREP_BLOCKED，发出0个写请求。
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python   tasks/b2-runtime/single-model-admin-draft.py apply   --receipt-dir /tmp/b2-single-model-apply-UNIQUE

# 完成会话策略、另批预算验收后，才禁用其余5条。
# 当前retire同样在任何写入前阻断。
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python   tasks/b2-runtime/single-model-admin-draft.py retire   --receipt-dir /tmp/b2-single-model-retire-UNIQUE

# 执行后只读验证；返回2代表未满足，不触发模型/修复/回滚。
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python   tasks/b2-runtime/single-model-admin-draft.py verify   --receipt-dir /tmp/b2-single-model-verify-UNIQUE
```

UNIQUE须换成本次新的空目录名；不覆盖历史receipt。计划机器可读清单为 [execution-plan.json](r4-evidence/execution-plan.json)。脚本apply完成三个配置请求后明确停在“路由已写、未验收/退场”，不把它叫切换完成。资格评测/真实模型预算不由这个脚本授权。

### 回滚/恢复稿与不可恢复项

原值源：inventory-final.json保存完整37条原路由、全部model/default/status和70个会话选择；rollback-routes.json保存28条显式原API正文；[rollback-model-capacity.json](r4-evidence/rollback-model-capacity.json)原样保存 `{"model_capacity":null}`。这个null文件是备份，**当前不得把PATCH 200当已恢复**。

调用侧恢复顺序：先enable原来enabled而本次disabled的模型 → promote-default回M27（自动把9条bootstrap还原）→ PUT回28条显式原model/capability/description → 已另外迁移的会话通过其获准机制恢复原model选择/重新绑定 → 容量恢复到原null（当前API缺口，不能执行）→ GET与只读事务逐项diff。不要恢复旧config_version，不改历史审计。

```sh
# 故障服务恢复稿，非完整还原承诺；只允许针对本脚本有确认写入的receipt。
# 必须先人工检查journal和最后after快照，版本漂移/结果未知会拒绝自动操作。
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python   tasks/b2-runtime/single-model-admin-draft.py rollback   --applied-receipt-dir /tmp/b2-single-model-apply-UNIQUE   --receipt-dir /tmp/b2-single-model-rollback-UNIQUE
```

rollback脚本对“本次apply被阻断、没有任何写请求”的receipt是NOOP；不会因为随手跑回滚而清bootstrap。它要求当前状态等于最后确认after快照，遇并发/未知结果先停。若已执行retire，在命令中再加 `--applied-receipt-dir /tmp/b2-single-model-retire-UNIQUE`，按apply→retire顺序提供连续receipt；脚本核每段before/after衔接并匹配当前状态，**不能拿只覆盖apply的旧receipt强推回滚**。会话若另行迁移，须由其独立获准的恢复机制处理，不在注册表恢复脚本覆盖范围。脚本成功恢复路由/default/status后仍以退出码2和 `ROLLBACK_INCOMPLETE` 标明null未恢复、独立会话迁移未覆盖；没有SQL后门。目前不满足用户要求的“全量原值可回滚”，因此整体BLOCKED。

## 6. 缓存、确认与在途影响

- `update_model / set_task_routes / promote-default / disable` 每次版本+1、写配置快照、invalidate当前进程resolver；其他进程按version TTL **5秒**发现新版本，resolved缓存TTL **30秒**以版本为key，不是等待30秒后必然迁移全部旧运行。不要为此重启服务。
- 现有run resolver context、工作流/技能limits与agent frozen_target各有冻结语义；不改旧snapshot和累计池。已经发出的请求不会被撤回；旧provider/model禁用后，后续一致性/可用性门可能失败，不能承诺旧运行继续完成或自动换模型。
- packet_v2冻结身份包含config_version，连续配置写入会令旧admission/运行在后续检查停止；生成批准/来源描述变更也会改变capabilities hash / generation_key。配置全写完后重新GET确认再生成，旧确认不能偷偷补新参数。
- 普通agent技术资格指纹不含capacity/全局版本，单纯容量变更不自动废其资格；**这次model_id/name实际变了**，416条M27技术绑定不能继承。能力集合/endpoint/key变化也会使资格失效，须按最终配置核对。
- 70条显式会话model_name优先于默认；设置默认不会修复它们。无显式选择的新会话才走新默认；旧记录仅保留审计不等于允许27B继续执行。
- 顶层S变180000，会影响普通输入admission、v1新运行衍生预算、工作流冻结以及agent输入门；v2以保守字节上界计数可能比旧tokenizer更早分页。不能把“容量大了”当质量/延迟已通过。

## 7. 切换后最小回归清单

下表“离线”列仅把本轮确实完成的检查写为已通过；其余为Claude后续清单。**所有真实模型调用要Claude另批明确预算**，不从安装100万配置自动获得调用许可。复用最小合成/去标识材料；每个调用记录model_id/name、provider hash、config_version、实际发包形状、HTTP/finish、usage（含reasoning是否可辨）、延迟、run/trace/引用与失败结果。遇长度、unknown usage、超预留、未发送false要求失真或证据/权限异常即停；不反复追标签。

| 功能 / 入口 | 本轮离线结果或阻点 | 最小后续验证（真实调用另批） | 关键思考版风险 |
|---|---|---|---|
| 默认对话 / agent-runtime新会话 | 默认/资格/技术绑定已只读盘点，35资格false；现有流式18项假传输单测通过，未跑Node真实链 | 先通过既有default_agent_turn_v1七项资格：普通文本、单读工具、工具后续、并行读、技能选择、长材料有据综合、禁用工具不调用；再正常新会话一次受控read工具→最终答复，查持久回执 | thinking-only/空正文、tool_calls丢失、SSE终止丢失、120秒流超时（只为本工作区解析值） |
| 旧对话/技术路由续接 | 70锁定选择、416旧绑定；未修改 | 依已决定的新会话或授权迁移路径做一例；旧绑定正常rebind后应准确M35，旧选择禁用时明确拒绝；不自动回退/重写历史 | 仍走M27、资格漂移、同一会话模型/trace混用 |
| 资料/文档问答（含Fast Answer/来源包） | 已证实SourceQA的27B/off硬门；既有SourceQaContractTests的5项解析/合同单测通过 | 修门后给一小段唯一来源问答，另一个无证据问题应保留正确拒答；读真实引用、资料原文定位、最终正文和stream终结 | JSON中混think、引用漂移、首字慢、思考耗时导致空答/超时 |
| 病历问答：当前source_qa及六步备用 | 当前工作区engine=source_qa；固定MODEL/disabled路径已列 | 一份去标识小病历问一个可证问题；每步实际model同M35，证据源绑定正确；六步模式离线回放其小固定fixture，启用时再做一个受限真实例 | 嵌套调用仍找27B、旧比较DeepSeek旁路、结构化解析/验证失败 |
| 病历导入身份/边界/类型 | ensure硬编码会改回15条病历路由 | 最小两页合成记录验证身份一致/冲突及类型；查实际task、来源版本与失败拒绝，不仅看UI成功 | 后台长思考超时、路由seed改回、内容/类型错误继续提事实 |
| 病历事实抽取（临床/观察/行政/映射） | 同上；现客户端结构化tools关闭思考是阻点 | 一例包含一条医嘱/检验/诊断的合成表；每组事实保留源行与freeze，缺证不补写；无效结构应明确阻断 | thinking影响schema、字段幻觉、单位/时间错误、后台重试费用 |
| 证据核对 / citation / rerank_evidence大模型任务 | `rerank_evidence/chat`随D换35，和BGE重排不同；KB引用27项正反fixture通过，未放宽证据门 | 其他相应runtime正/反引用fixture仍待各自核验；获批后一个有效引用、一个错误定位/缺来源结论，按实际runtime合同失败/人工语义验收 | JSON可解析但证据不真、引文摘录变化；不能假设所有runtime已有同一降级语义 |
| 旧v1病历技能 / per-check /目录轨 | resolve_skill_run_model固定27B、skill_run_target disabled；不是只切v2就覆盖 | 小固定版本先离线admission/快照；修门后一个2对象检查，核完整分母、引用、人工项与历史回读 | 旧模型mismatch、运行中换route、思考总输出超16384预算假设 |
| B2 packet_v2判断/整理/一次补问 | **本轮完整schema和两阶段freeze/count/正向思考payload已通过** | 沿JUNCTION2清单，普通member两类真实B1各最多一次；另批总预算；查确认→admission→整理→判断/补问→台账/报告，partial不冒充complete | 32768可能超、concurrency4一次预占851072、字节计数早分页、旧确认失效、unknown费用 |
| 新表格技能 check_items/v1 + 批量 | 模型换后走通用工具链；未真实试跑，关闭思考传输需修 | 2行×2检查的去标识表，一正常一问题/缺资料；核覆盖、来源、正常计数、部分失败；另查批次子任务实际route | 工具schema不兼容、JSON/表格格式变化、并发预算竞争 |
| 旧check_runner兼容 | 每次ensure会改回27B，仍固定MODEL；本轮不扩展它 | 一份带既有check_runner标记的小表，离线fixture先验，保留当前兼容时再做一个受限真实例；不得为验证新建checker功能 | 单元格工具提交失败、关闭思考参数、旧路由自动写回 |
| 工作流v2单项/逐份/逐行/汇总 | 新运行S/O将变化；历史快照不动，版本运行配置模型覆盖引用0（历史创建溯源保留） | 固定2节点×2项（第二项人工制造可恢复局部失败）先stub模型离线，获批再一组小真实例；核父子模型、逐项结算、汇总引用和未完成数 | 子节点仍override旧模型、总耗时、祖先池耗尽/汇总无余额 |
| 创建助手/技能与工作流生成修订 | general_authoring目标当前unqualified；历史4记录不等于合格 | 先既有general_authoring_v1六项资格：两工具循环、技能局部修订、工作流建/修订、非法请求拒绝；再普通member小表单生成，核R2参数来源/确认hash | 定向tool_choice与思考版冲突、JSON提交失败、旧确认/版本model固化 |
| 知识入库/文档蒸馏/报告生成 | document_distillation_extract/generate_report等已列，结构化输出传输有关闭思考路径 | 一小页文本含一个小表，先fixture解析，再一次受限真实蒸馏；引用定位/源hash/审核状态正确，不自动发布生成建议 | 结构JSON混思考、截断、长后台超时，误将生成内容批准为规则 |
| 视觉页问答/结构/表格提取3入口 | **API vision拒绝，未宣称35不支持或支持真实图片** | 先核网关准确条目的视觉能力和最终qualification；合格后各最小一页合成图/表，核坐标/页号/原文引用；不能仅加vision字段算通过 | 图像协议不支持、token计数与模板额外开销、视觉幻觉/页源错绑 |
| OCR与小模型不受影响核对 | 当前VLM OCR解析为off；向量/重排配置只读记录，未调用它们 | 只读比较配置/hash不变；若实际OCR另有27B上游，单模型验收前报告明确缺口，不默许第二大模型；必要时单独授权适配器检查 | 误把27B OCR当小模型例外，或禁用其行后误称完整导入已验证 |
| 后台/定时任务/导出历史结果 | 没有启动worker/scheduler、没有改历史run | 比较一个旧报告/导出字节不变；获批后一次小定时/批次运行核实际model与父子trace，确认启动ensure不会回写27B | worker缓存旧route、重启seed回旧值、历史结果显示新模型而实际非新 |

本轮通过的27项具体检查和两阶段receipt见 [offline-validation.json](r4-evidence/offline-validation.json)：现有ModelUpdate、validate_capacity、RoutePolicy、GenerationDefaults/RuntimeConfig、freeze/count/payload、拒绝关闭思考/过小预留/不完整批准、inline思考分离、合成reasoning字段识别，以及管理员脚本inspect/apply/retire/rollback的**纯假客户端回放**。假客户端仅允许GET；真实socket与psycopg连接均被禁止，网络尝试0。没有把这些机械结果写成真实服务/模型/Node/浏览器已通过。

追加的现有纯离线回归：[named-offline-regression.json](r4-evidence/named-offline-regression.json)、[完整日志](r4-evidence/named-offline-regression.log)。仅显式加载4个文件/类：request_options **13**、agent_model_stream **18**、SourceQaContractTests **5**、KB citation audit **27**，共 **63 tests / 0 failures / 0 errors / 0 skipped**；真实连接尝试0、test bootstrap未导入。它们证明当前请求选项、假流、解析和引文门既有行为；其中关闭思考仍是现有测试认可的旧行为，**通过单测不代表目标思考SKU已兼容**。复现：

```sh
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/run-single-model-offline.py
```

## 8. Now / Later / Not needed

- **Now（本轮已做）**：只读盘点、前后值/原JSON保存、完整合法草案、两阶段校验、串行管理员命令与不完整恢复说明、逐功能回归清单。结论保持ready_for_execute=false。
- **Later（另行授权）**：针对已证实阻点的最小代码修复/实际服务身份核对；Claude明确预算下的最终能力/资格与最小回归；再刷新原值、切换、会话策略、退场和完整回滚验证。具体到真实调用时再按材料/调用数核额度，不能借本稿开启大评测。
- **Not needed**：保留27B/第二个35B来绕思考问题；改向量/重排；新建路由/配置/费用服务；无依据扩大平台协议；改frontend、authoring_runtime_bridge.py或能力目录；全量discover；本轮重启/部署/发布/提交。

verdict：SWITCH_PREP_BLOCKED
