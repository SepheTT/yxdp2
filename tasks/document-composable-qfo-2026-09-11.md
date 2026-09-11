# 问原文接入原生可组合 QFO（2026-09-11）

## 目标与本轮基线

新建的知识库“问原文”会话走普通 Chat 使用的 Default Agent、QFO、解释审核与消息出口，但资料来源永久限定为创建时批准的一个文件及其 parse/projection。先本机真实页面验收，再更新中间机同一候选并保持运行。普通 Chat 和旧会话身份不变。

起点：e39dec9f1dc8c442f972d7a7395ef2edd8ced872；远端 main 经 ls-remote 同值。实现树 codex/document-composable-qfo-20260911，全新干净；运行树的既有未提交改动保留。本轮不推送、不合并。

已确认因果链：library 按前端构建开关创建 legacy 会话；旧 document 分支未使用可组合 QFO；旧结构路由关闭后进入 prose RAG，再被结构保护阻止。原会话 8fdbe976-8734-4ea5-ba6d-7221d58c142a 的报错是 structural_prose_fallback_blocked。最终重建的 retrieval_mode=not_called 不证明整轮没有检索；离线表格适配不命中也不是原执行轨迹。保持结构保护，不修关键词分流。

## Now：最小实现

1. 在既有 document_context_json 增加版本化、Host 生成的固定阅读绑定及 hash，无新表。库文件按钮由服务端默认创建 pi_v1 可组合会话，不依赖前端实验开关；旧显式专用实验 API 合同保留。
2. ingress、dispatch、execution profile、Host frozen target 使用同一绑定。每轮授权并核对 active parse/projection、文件与 IR hash；版本失效明确要求重新从资料页建立会话，不静默读取新版本。用户参数不能增加资料范围。关闭开关只能拒绝新生成。
3. 复用普通 Default Agent 执行器及可组合 QFO。此固定资料入口的工具权限仅为 QFO 与原生任务管理，防止 Web、其他附件或子执行器绕出单文档范围；这不是新 Runtime，也不改变普通 Chat 的 Skill/文件/网络工具。将来扩展此入口的 Skill 必须另行证明其继承固定版本，本轮不冒充已经支持。
4. 可组合 QFO 合同从会话冻结原文身份，不按新一轮的全库/最新版本重选成员。复用既有完整段落、标题、表格上下文、Review 与来源重读检查。此入口不能由 completion_review 的 not_required 放行自由候选；转回正规 QFO，最终只发布已审核结果或既有明确不可用状态。
5. 页面沿用 ChatView、来源面板、反馈和导出。新绑定显示原生资料问答/固定版本；旧历史保留，提供明确的新路径会话链接，不改旧 runtime、不重发问题。

## 验收和更新顺序

- F：正常绑定/身份篡改/跨文件/版本更新/ACL 撤销/关闭开关/缺绑定；普通 Chat 与专用旧合同回归；profile、grant、Host 工具集合相同；零工具 not_required 不放行，正常 select/explain 仍可发布。
- 构建：受影响 Python 测试、前端类型与生产构建、必要 Node 回归。有效历史结果仅证明对应历史版本。
- 本机：备份被更新源码及当前运行资产，使用既有启动脚本。真实点击“问原文”，问奥美拉唑适应症及条件追问，验证新 pi_v1/run、正确固定身份、审核发布、同 message 的 DB/SSE/history/页面来源；普通 Chat 最小回归。
- 中间机：备份当前镜像和 overlay，更新必要 backend/worker/frontend 资产；backend/Node 共享网络命名空间必须同时核验，nginx 上游刷新；同入口实际验证。失败则回退代码/镜像，不回退/清理数据库。
- 保留原失败；记录答案质量与结构/来源/消息检查分别证明什么，不以仅服务健康或单测数量称交付成功。

## 计划自评（非独立审核）

### 1. 总体判断

范围明确，复用现有执行器可实施；以下约束已纳入实现顺序，实际通过仍待验证。

### 2. 严重问题 P0

无已发现必须新增系统的 P0。不能放宽来源或提交检查来迁就入口。

### 3. 重要问题 P1

- 只设置 kb_scope.doc_ids 会在每轮解析为最新版本。原因是普通合同按当前 active 成员冻结；影响是跨版本采用。修订：持久单文档身份，在 Host 构建前比较原绑定，每次 QFO 及提交仍核验。
- 只换 Pi 会保留 not_required 自由正文出口。影响为固定资料承诺无效。修订：固定来源合同使完成检查回到 QFO，finalizer 再阻止未审普通候选。
- 只限制 QFO、不限制其他读取工具会绕出范围。修订：在既有工具授权投影集中限定新入口；普通 Chat 工具保持原样。

### 4. 一般问题 P2

旧页面用户容易仍测试旧会话。修订：明确入口版本和创建新会话操作，保留旧答案而不隐式迁移。

### 5. 缺失内容

执行前尚缺实际测试、页面记录及构建 hash，必须后补真实结果，不预写通过。

### 6. 最易返工的环节

会话/turn 绑定漂移；profile/grant/Host 工具集合不一致；完成检查绕出审核；前端编译产物仍旧；中间机共享网络与 nginx 未更新。

### 7. 修订顺序

先绑定与统一工具授权，再完成检查及 UI；F/构建后本机真实验证，最后中间机更新与同对象核验。

## Later / Not needed

Later：固定文档入口继承版本的 Skill 执行（普通 Chat 原能力不受影响）。Not needed：全库审计、旧控制器关键词修补、新检索/证据库、模型切换、历史分数重跑、历史会话批量转换。

## 实际结果

### 结论（2026-09-11，实际执行）

**新入口接线及固定来源合同已实现；本机、中间机均已更新并保持运行。完整医学问答验收 NOT READY，不能宣布原问题在中间机已修好。**

- 本机原问题成功，完整来源、表格、反馈控件和导出可以使用；另两次追问失败，保留全部记录。
- 中间机原问题失败；另一个明确限定注射剂的原文对照成功，但同一原文重复展示两次，不视为无瑕疵回答。
- 新增实际证据：中间机当前 active projection 排除了第 3、14 页（`table_alignment_failed`）。第 3 页有口服制剂 IR 表，但该页 `kb_chunks` 为 0。因此原题的口服部分对当前 QFO 不可达。这不是单次关键词未命中推断，也不能靠再 Find 或提高轮数补齐。
- 本轮没有关闭页级保护、降低阈值、重写 active 标志、移植本机解析产物或静默改变会话版本。后续应核对第 3 页对齐失败的具体单元/原 PDF，修复真实数据或准入原因后，正常生成新 projection，再新建固定版本会话。当前记录还不能判断该页保护是误报还是必要排除。

### 代码、Git 与运行资产分开报告

| 对象 | 身份及状态 |
| --- | --- |
| 本轮开发树 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-document-composable-qfo-20260911`；其他历史实验树保留 |
| 当前分支/HEAD | `codex/document-composable-qfo-20260911` / `e39dec9f1dc8c442f972d7a7395ef2edd8ced872`，本轮差异全部未提交 |
| GitHub main | 收尾再次 `git ls-remote origin refs/heads/main` 仍为 `e39dec9f1dc8c442f972d7a7395ef2edd8ced872`；没有提交、推送或合并 |
| 本机 3000/8000/8091 | 实际运行树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909`，目录 HEAD `4c676452…` + 保留的既有修改 + 本轮已核对源码覆盖，**不能称目录 HEAD 就是进程完整版本** |
| 中间机 backend/worker | `medai-backend` / `medai-worker:e39dec9f-document-composable-20260911`，image `sha256:58fda86fffd9dcdce59830db335046a3bff1686c191f2a3e2a04b13934edf48f` |
| 中间机 frontend | `medai-frontend:e39dec9f-document-composable-20260911`，image `sha256:52c3a70034e041bf76492eb4c4c72722129e3998c84ed358b8d29aa4a540d69e`，BUILD_ID `Uyjrte5H9KpGHawSzVvZ3` |
| 中间机 Node | 保留 `medai-agent-runtime:4c676452-qfo-context-20260911`，image `sha256:0c08096b81601bf38a2a9c338e85fc41fbaec2f98a63d61ea7437cd190436d3b`；本轮无 Node 源码变化，重建容器仅为跟随 backend 网络命名空间 |

发布包 SHA-256：`7db6d946d288f1dfc5e0ee160e0d0113df1ee95d42eff40e4a66ef351f433cdf`。它绑定实际覆盖源码及完整前端构建输入，不代表已提交新 SHA。`storage/document-composable-release/source-SHA256SUMS.txt` 给出文件 hash；`storage/document-composable-checks/middle-runtime-assets.txt` 保存实际容器文件 hash，核心 helper、library route、finalizer 与本地实现一致。发布包不含 .env、密钥、数据库或模型捕获。

服务更新前保存 `/tmp/yxdp2-document-local-73DtHD/source-before.tar.gz`、`live-before.patch`、状态和覆盖路径；覆盖前逐一确认原有生产文件等于本轮 HEAD 对应基线。运行树另外的未提交修改不动。本机用规范脚本停/启应用进程，不停基础设施。中间机保存旧镜像、`images-before.txt` 与旧 override；使用实际 `.env.production`，未改配置内容。更新 backend/worker/frontend，重建共享网络的 Agent 容器并校验、重载 nginx。未删除数据库、失败会话或旧镜像。

### 主要差异

- 新 `document_composable_chat_service.py`：版本化 session 绑定、不可扩展的请求范围、dispatch/persisted 一致性、ACL/active parse/projection/文件和 IR hash 检查、关闭时拒绝而非 legacy fallback。
- `library.py` 默认创建 native `pi_v1`；显式旧实验调用保留旧合同。`chat.py`、profile、adapter、Host 使用同一固定资料绑定及工具集合。
- 现有 composable contract 从 pinned context 构造单成员，不解析为最新文件或扩大为全库。固定入口 completion 的 `not_required` 不能发布自由候选；既有 finalizer 再拒绝未经审核的普通正文。没有新 Runtime、Agent、存储或模型分类器。
- 前端库按钮不再取决于旧构建开关；固定资料页显示“原生资料问答 · QFO 阅读与审核 / 仅当前文档 · 固定资料版本”。旧会话保留，提供创建新路径会话按钮，不更改旧 runtime 身份。
- 此入口不授予跨源 Web、附件、Skill 工具；普通 Chat 的原 Skill/网络工具与连续对话合同未改。不要把二者的工具范围宣传为完全相同。

### 本轮验证与真实失败

固定/局部回归：109 个 Python 单测通过。新增 8 个固定测试覆盖身份篡改、ACL/版本失效、漏传范围、跨范围、开关关闭、dispatch 漂移、普通 Chat 工具保留、固定合同及完成检查。它们使用 mocks，不是生产故障注入。前端 `test:chat-pi-runtime` 的 first-turn/API/DOM 通过；本地生产构建及中间机最终 Docker 前端构建通过；`git diff --check` 通过。没有重跑历史大评估。

| 实际页面运行 | 结果 | 网络时间 | Host 轮次 / 已持久工具回执 |
| --- | --- | --- | --- |
| 本机：奥美拉唑的适应症 | 成功；注射剂、口服分列，页 2/3 表格来源 | 32.855 秒 | 5 / 4 |
| 同本机会话：幽门螺杆菌联合用药条件追问 | 失败 `agent_review_output_truncated` | 139.839 秒 | 8 / 6 |
| 失败后同会话：展示口服适应证原文 | 失败 `agent_review_output_truncated`，期间修订参数也曾被拒绝 | 229.282 秒 | 14 / 9 |
| 中间机：奥美拉唑的适应症 | 失败；表 5 未可达、反复 Find、partial Review、非法 read、局部轮数上限 | 218.295 秒 | 16 / 14 |
| 中间机窄对照：请展示该共识中奥美拉唑注射剂的适应证原文，并注明来源。 | 成功；2 个合法 Select publication 重复同一原文，不能算原完整题通过 | 53.973 秒 | 8 / 7 |

Host 轮次不是所有供应商外发/辅助调用的总数；网络 SSE 的零 usage 不是费用为零。本轮沿用既有真实模型路由，未切模型或增加重试。这里只报告实际捕获层的事实，不虚构供应商原始报文、成本或精确外发总量。

本机失败后的新问题在 HTTP body、Host 当前问题、Harness user message 中均存在；不能将随后偏向前题直接归因为“新问题未送达”。现有 Node 已有完成 QFO 历史裁剪逻辑，本轮没有据猜测重写它。

中间机终态 UI `assistant_error` 对应 Harness 最后 `errorMessage=agent_controlled_local_model_budget_exhausted`。原题连续 11 次 Find（含 3 次可恢复协议错误），Review 回执为 `candidate_rejected_revision_available`、只允许 stop；模型仍发带多余字段的 read，被 Node schema 拒绝，下一模型请求被现有 Host 上限拒绝。不能把它解释成资料不存在或正文已经审核通过。

### 同对象证据与实际入口

本机：[真实原题及追问会话](http://127.0.0.1:3000/chat/9490ac61-9e38-4bec-becd-8394b5a12c70)。成功 run `agent_run_097a8dcf15d267ed802b87eb62ffa635ba9a81128434734c`，message `860f41d9-74cc-541c-8e48-dfc68e641a7b`。`query → explain → review → completion_review → 原 finalizer`；publication `sha256:c22a6ffbcb0c7e493b87c8bf3e007eda39934d589cb74f94813d47a0da593370`。

中间机：[原题失败](https://myclaw.chocwell.com/chat/8339713c-2831-494f-abc2-df1d7214b9e2)；[窄原文对照成功](https://myclaw.chocwell.com/chat/04785280-fa0b-4a4c-8baa-b4998cfe44fc)。成功 run `agent_run_cb22c9c45f279661f9615b567cc1a4b609fae6a4aacfbc5e`，message `124e9168-1287-5604-a939-48e17818b6d1`。它证明合法原文发布，不是 Review 医学语义通过。

两项成功分别核对工具准入 publication、finalizer、DB artifact、正式消息、网络正文、history 同版，结果保存 `storage/document-composable-checks/{local-review-parity,middle-quote-parity}.json`。旧 review-only checker 在失败 run 或 Select 上不适用，本轮并未改写它；新增纯同对象 checker 明确区分 Select 与 Review，并不评分医学质量/完整性/去重。

实际截图、原始 SSE、请求体、history、限定 session 的 DB/Host/Harness 捕获分别保存在 `storage/document-composable-local-*`、`storage/document-composable-middle-*`。成功页面展开表格、线性原文、文件/页码；点击导出取得实际 TXT，保留原建议文件名及下载时间。只验证反馈控件存在，未提交“医学正确”评价。即时截图可能先于既有终态 hydrate，重载截图及 API publication 已核验，不凭瞬间截图推断来源丢失。

UI 取证脚本曾遇到本机无 Playwright 专用 shell、304 无法取 body、嵌套 summary 选择器、默认已展开 details 被脚本关闭等取证错误；已改用现有 Chrome、禁浏览器缓存、直接 summary 与 open 状态检查，只读重载补录；这些不是重新发送题目。失败 run 无 publication 时等待反馈栏超时同样保留，不算产品回答成功。

### 中间机资料差异（只读）

两端 PDF 文件 hash 相同：`a1332706e9969436aaaf15c669e5bc55ea58e4948b4f8e754b8612fff5923521`，但 parse/IR/projection 不同。

- 本机：`prun_d5e305c703173ba33435b9a852a4c1ce` / `drp_1fcc144944baf78e265cc2a873e80cb0`，IR `sha256:81e78e7ff35d607c8d669990faa997146ee67f629d065fdd7224a1fd6ff4711f`。
- 中间机：`prun_d4c16dcd94b2c1df17ae3ddb8847c246` / `drp_94a97a5a995ca0e47387e59e252e8db8`，IR `sha256:32ea2f648e158ba3b4c7c4d6ad760cb6f9a1355b2f30ad6c8fe6fb7cf8cf3446`。
- 中间机 active projection 397 chunks，排除 48 units；`stats_json.table_page_safety` 明确 `exclude_pages=[3,14]`、`reason_codes=[table_alignment_failed]`。IR 表 5（页 3）仍为 structured/matrix_safe，不能单凭该表状态否定页级对齐问题。
- 源码 `document_retrieval_projection_service.py` 构造 projection 前调用 `filter_document_ir_for_table_page_safety`，后者剔除被排除页上的块、表及对应行/单元。实际该 active scope 页 3 查询为 0；当前 Find/Open 从该 projection 读取，不能突破它直接取未准入 IR。
- `active-table-inventory.json`、`active-page3-projection.json`、`active-projection-status.json` 为本次只读证据。没有将本机成功归因于单纯“代码一样”；数据版本差异真实存在。

### 可复现检查、运行和回退

在实现树运行：

```bash
PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_document_composable_chat backend.tests.unit.test_library_document_chat_service backend.tests.unit.test_agent_composable_qfo_integration backend.tests.unit.test_agent_composable_completion_loop backend.tests.unit.test_agent_runtime_phase6_host_policy backend.tests.unit.test_agent_runtime_phase6_chat_adapter backend.tests.unit.test_agent_default_finalizer_service -q
cd frontend
npm run test:chat-pi-runtime
npm run build
```

`scripts/document_composable_ui_smoke.mjs OUTPUT_DIR` 从 stdin 接受 `{baseUrl,username,password,fileId,questions}`；指定 sessionId 与空 questions 只重载取证，inspectSources=true 展开和导出。只将既有安全配置通过进程管道传入，不把密码写入命令行或记录。该脚本 questions 非空会发真实请求，不应随意重跑。

`scripts/document_composable_binding_capture.py SESSION_ID` 与已有 `qfo_context_diagnostic.py SESSION_ID` 使用只读事务。`scripts/document_composable_publication_check.mjs CAPTURE_JSON HISTORY_JSON SSE_TXT RUN_ID` 离线检查同对象；缺字段/失败不默认为通过。

本机状态/停用（数据库保留）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909
scripts/dev/status-local-stack.sh
# 仅用户决定停用时执行：
scripts/dev/stop-local-stack.sh
```

中间机当前启动配置（已实际执行；保留 env 原值）：

```bash
cd /opt/medai-validation
docker compose --project-name medai-os-prod --env-file .env.production -f docker-compose.prod.yml -f releases/qfo-context-20260911/compose.override.yml -f releases/document-composable-20260911/tasks/document-composable-compose.override.yml --profile agent-runtime up -d --no-deps backend worker frontend
docker compose --project-name medai-os-prod --env-file .env.production -f docker-compose.prod.yml -f releases/qfo-context-20260911/compose.override.yml -f releases/document-composable-20260911/tasks/document-composable-compose.override.yml --profile agent-runtime up -d --no-deps --force-recreate agent-runtime
docker exec medai-os-prod-nginx-1 nginx -t
docker exec medai-os-prod-nginx-1 nginx -s reload
```

回退镜像时使用同命令但移除本轮最后一个 override，保留 qfo-context override，并再次重建 agent-runtime/reload nginx；旧镜像已保留，不回退/清库。**该镜像回退方案未实际演练**。新固定绑定不会被安全地自动转成 legacy；如回退至不识别新绑定的旧代码，新绑定只能不可用，旧普通会话保持其身份。仅中间机停用应用可用相同 compose 参数 `stop frontend agent-runtime backend worker`，不执行 down/volumes。

收尾服务健康，数据库和既有 worker 保持运行。入口改造与计划自评的固定版本/完成检查约束已经落实；尚未获得“完整问题稳定完成”的验收。下一步必要工作是中间机第 3 页准入根因及真实有限读取的任务完成性，不能退回旧 legacy 或靠增加重试掩盖。

## 续批：页级准入与真实交付收口（2026-09-11，保留上轮结论）

### 起点和本批已证实因果链

承接同一开发树 HEAD e39dec9f，保留全部已跟踪/未跟踪改动。起点完整源码备份、tracked patch、status 位于 `/tmp/yxdp2-document-closeout-fNurrG/`；没有清理、重置或回退。远端 main 再次 ls-remote 仍为 e39dec9f。没有提交、推送或合并。

1. 第 3 页不是原文不存在，也不是 Query 单次未命中。下载的是通过既有 IR repository 校验的中间机原始 OCR artifact，PDF hash 与本机完全相同。逐格复现显示该页唯一低于 0.9 的单元来自续表4第7行第3列：`严重肝功能不全时给药日剂量 $\leqslant 20$ mg`，相似度 0.653846。原 PDF 直接显示 ≤20 mg。第14页另两格为 `\#a`/`\#b` 脚注显示编码。已经渲染并检查原 PDF 第3/14页，截图在 `storage/document-composable-closeout/alignment/`。
2. 修复现有对齐视图的标准 TeX 比较符及字面 # 转义；**没有修改 OCR/IR 原文、删比较符、加药名词典、降低 0.9 阈值或取消页级保护**。同一中间机 raw 产物经完整原校验，943格最低值变为0.986301；`alignment/after.json` 保存原 receipt 与新计算值。未知命令前缀、比较符/数字差异、跨页错误继续有固定反例。
3. 原 Query 只给 candidate 截断等事实，未传递已知的页级排除 receipt。新增 `read_bound_projection_availability` 在真实授权/固定版本解析之后，只读取匹配 doc/parse/projection 的 active stats，核验既有 receipt hash。作为 `availability_only` 随新固定入口的 Query/后续读取公开，不当作证据，不宣称无排除即完整，也不强迫所有问题 Stop。旧独立入口和普通 Chat 的工具集合未变。
4. 中间机窄对照的两个 publication 经离线比较是同一完整摘录；差别来自新 Query 的 invocation refs。新增 Select 采用层复用：本次正常 Select 仍完整重读/授权/核验，再比较完整源身份、全文、顺序、表格上下文和模板，精确相同才返回既有 evidence_result_ref；不创建第二个 publication。最终出口再次要求 reuse hash 指向本轮已经核验的先前结果，原正文及 DB/SSE/history 不重写。解释结果、不同版本、不同上下文、不同顺序不做语义去重。

### 审核截断：证明边界

原两次失败的 llm_call_audit 确认最终审核均消费16384 completion tokens，HTTP200。历史没有保留这些失败响应的字段级原始观测，因此**尚不能判断历史的16384全部花在推理、工具参数还是其他输出**。不能把总token直接当工具参数长度。

本批对第一个失败的原候选、完整证据、原 schema 和原16,384/temperature=0设置只做一次冻结重放，沿用资格校验的 deepseek-v4-flash 路由，没有 retry/fallback、伪造 run 或发布回执。18.569秒获得有效 Review；本次解码流观测为 reasoning=3461 tokens，工具参数722 bytes，无 assistant正文。完整冻结输入、实际传输JSON对象与响应字段计数在 `review-observation-01/`。这不是原失败报文，也不是原 Chat 已成功，更不能据一次重放宣称唯一根因/稳定性已解决。

首次诊断脚本因实现树未加载运行配置而在 Registry 前置处拒绝，外部调用0；随后仅读取已获准运行树的安全配置到诊断进程，使用真实已资格路由。未改变 Registry、readiness、路由、模型、审核条件或重试次数。原生v19的审核执行合同仍保持单次；没有盲目把它加回旧 recovery allowlist。

### 当前实际验证

- 局部 Python 回归154项通过（含新增4项关闭反例、原固定入口/普通组合/Host/finalizer及页级保护）；`final-regression.log`。初轮新增测试暴露 scope 字段应为 `active_parse_run_id/active_projection_id`，已修正业务适配并保留失败日志 `unit.log`。没有删断言。
- 中间机旧两份重复原文的离线恒等比较通过，`duplicate-adoption-offline.json`；新增固定测试验证再次选择复用先前 result、不产生 publication、父轮次继续。这不是已经在真实网络上强制模型重复调用后的验收。
- 本机新会话 `cf008265-adaf-49a9-a5a7-f4a1e83a444e`：原题40.626秒、6 Host rounds/5工具；追问118.975秒、11 Host rounds/9工具，均真实 Review → completion → 原 finalizer 成功。原题按表4页2/表5页3分别回答；追问给出查阅条目的原文和“本次未确证具体联合方案”的边界，没有据空Find声称全文不存在。该追问仍较慢、存在无收益读取，不能宣传为全部质量问题修好。
- 本机两条正式message分别为 `07767e13-054a-5039-a0ce-2b806cd1a108`、`9a7cf168-30be-550a-9750-d1740ef1df86`。DB/artifact/finalizer/SSE/history同对象验证通过，`local-parity-turn{1,2}.json`；实际页面、来源展开和导出在 `local-real-01/`。固定来源事实已实际进入 Query 工具结果。

### 运行更新与资料版本

本机在无近期活动Agent任务时备份5个修改文件到 `local-runtime-before.tar.gz`，通过规范脚本更新应用（数据服务保留），Node build及全部服务ready。本机仍使用原有效资料版本，未无故重解析。

中间机5文件覆盖包SHA-256 `f63c33f7468c0ed8a04ffb6d6e10692720104d1619b1a7e674f0ed2b3e1a0f29`；增量镜像基于上一轮实际运行镜像，不是GitHub旧main。backend/worker/kb-worker更新为 `medai-backend:e39dec9f-document-closeout-20260911`，image `sha256:55136f286cf34f8592d34a6fe36c4b3c102fb9e7f8fba0a0c5dcecbfd5acef99`，其余既有功能/服务保持。frontend和Node代码没有本轮修改。

首次Node重建早于Python初始化完成，`startupError=fetch failed`会保留在该Node进程，readyz503。已在Python health200之后仅重启Node并取得ready200，未启动问答去碰运气。后续更新必须先等待backend ready，再重建共享网络的Node；不能只看容器Up。没有因此扩建恢复框架。

通过认证后的正常 `/api/v1/library/files/.../reprocess` 单文件操作（request `dir_d7b1551962e17f1bca75894d745d0cdd`），产生并正常启用新parse `prun_58710577f1ac84b2390e136bf404ca23`、projection `drp_c47a6c2db9bac745609b2de6d09cb7e1`。新projection476 chunks，第3页38 chunks，包含表5适应证；无table_page_safety排除/ingest警告。旧parse/projection、旧会话和失败记录均保留，没有手写active状态、迁入本机IR或填造receipt。`middle-reprocess-request.json`和`middle-active-after-02.json`为实际证据。

更新/停用命令沿用原Compose四份文件：增加最后一份 `releases/document-closeout-20260911/tasks/document-composable-closeout-compose.override.yml`。先对 `backend worker kb-worker` 执行 `up -d --no-deps --wait`，确认8000 health200，再对 `agent-runtime` 执行 `up -d --no-deps --force-recreate`，确认其8091 readyz200，最后 `nginx -t`/`nginx -s reload`。上述无依赖重建及健康后Node重启已执行；加入 `--wait` 的整段顺序命令未重新演练。回退仅移除本次最后overlay回到上一镜像，仍需相同等待/Node/nginx步骤；不回退数据库，旧固定会话不能偷偷读取新版本。停止仅用相同Compose参数 `stop frontend agent-runtime backend worker kb-worker`，不执行down/volumes。

后续中间机本轮真实页面验收结果在下文追加；不改写上轮失败，也不把资料恢复或HTTP健康等同问答成功。

### r1 中间机验收与本批内第二次小修正

新会话 `da3f85e6-0605-4e83-9b3e-be80bc7efd93`，新启用资料版本：

- 原题102.352秒，8 Host rounds/6工具；第一次Review要求修订，正常Revise后Review通过。正式回答包括第2页注射剂及第3页口服制剂适应证。run `agent_run_69a0881452896bc24a6d7c7ede18bc0881c0b40c706ed052`。
- 原追问172.347秒，12 Host rounds/10工具，run `agent_run_bed86d9ee32daafa964700bdf44ce25082dcee7d0a352ed0`。**执行成功，但任务质量不通过**：只有Select的三份原文，未解释所问联合用药条件，并附加了第5页艾司奥美拉唑条目。原文身份和标题真实不代表选段相关；不能把它算成奥美拉唑问题完成。
- 两条消息DB/artifact/finalizer/SSE/history均同版，见 `middle-parity-turn1.json`、`middle-parity-turn2.json`。追问message `2bf421dd-2505-5f36-ae51-89ff7303b317`。同版检查不替代质量评分。完整失败答案/来源/导出在 `middle-real-01/`，没有删改旧成绩。

自检还发现精确复用结果没有新publication时，父级 `_completed_composable_qfo_status` 会误认为未发布。r2使它沿本轮已提交因果回执找到匹配的既有published hash；孤立reuse拒绝。新增正负固定断言，不绕过原finalizer。

r2同时澄清固定文档入口的输出合同：Select仅适用于纯摘录交付；问题附带“原文/出处”不免除解释任务，解释仍走Explain+Review，追问保持原问题对象，不以相似对象替代。不新增药名/词语分类器、不做确定性语义放行、不更改Review阈值或路由。这针对已观察到的提示歧义，**不是声称已通过单变量实验证明它是唯一根因**。改后另起全新会话，原问题和追问原样复测；r1失败永久保留。

r2局部回归155项通过，见 `final-regression-r2-prompt.log`；源码冻结 `source-r2-sha256.txt`。没有重跑全部历史模型批次。r2真实结果续记于下。

### r2 本机真实结果及部署身份

本机新会话 `265ce04d-d50c-4c7c-8b7e-5a4cfa3ecff2`，不是在失败上下文上反复重试：

| 问题 | 网络终态耗时 | Host rounds / 工具 | 实际交付 |
|---|---:|---:|---|
| 原题 | 91.047秒 | 7 / 6 | Explain首次Review要求修订，正常Revise后Review通过；分别回答注射剂及口服适应证 |
| 原追问 | 149.753秒 | 14 / 12 | 补读后Explain+Review成功，明确第3页表5适应证/用法用量行未写明联合药物条件；引用其他药物条目时明确它不是奥美拉唑 |

追问仍附加了禁忌、相互作用和其他PPI条目，存在无收益Find和两次window_blocked读取；不能将上述边界内回答当作完整临床联合方案或高质量简明回答，不能宣传时延改善。r1/r2样本过少且模型波动存在，不据百分比或单次耗时归因。

原题run `agent_run_bb74fd14a5586a8eff474928be6d0b6439b456b63c1a33d9`，message `c1bd51ab-2a15-5cb5-9053-648431c0c517`；追问run `agent_run_5a71c8f601eeffc87ec3a67d1f13748405e32824b92855d5`，message `0222e63b-7e09-5b1b-99b2-6183410cd4b7`。两项 `local-r2-parity-turn*.json` 确认DB/artifact/finalizer/SSE/history同对象，admission均Review。

首次UI取证在问答均已完成后遇到浏览器Network.getResponseBody过期，随后只读重载又暴露取证脚本错误地假设第一来源必是表格；实际第一来源是正文段落。修正仅涉及取证脚本选择有表格视图的来源，仍保留段落来源，不改业务页面或模型输入。`local-real-r2/failure.json`、`local-real-r2-reload/failure.json`保留两次取证失败；`local-real-r2-sources/`补齐同消息的实际表格/线性原文/文件页码/导出。没有再次提问冒充补证。

r2覆盖包SHA-256 `934edd2f77357406a375b8752a07668f520591ffe1ceb8a8b8bb775bfca6d255`，以r1实际镜像为base，仅覆盖tool与固定入口helper两个文件。中间机新tag `medai-backend:e39dec9f-document-closeout-20260911-r2`，image `sha256:74cdce55dd034f7b2b491bee0790a54c0901474264d66956e24907e27099e9f9`。本机运行文件、镜像内五个相关文件与冻结源码逐个hash相同。

本次实际按顺序完成backend/worker/kb-worker `--wait --wait-timeout 90`、Python health、Node网络共享重建/readyz、nginx检查/reload，见 `middle-deploy-r2.log`。没有再发生r1的Node提前初始化问题。Compose在上一段四个配置之后增加 `releases/document-closeout-r2-20260911/tasks/document-composable-closeout-r2-compose.override.yml`。无数据库回退或第二次资料重解析，frontend/Node镜像代码不变，旧版本与失败记录均保留。

### r2 中间机正式验收及收尾

实际会话：https://myclaw.chocwell.com/chat/6016c679-3fc8-4f0a-a4bd-cecb5cc048e4 。

| 问题 | 网络终态耗时 | Host rounds / 工具 | 实际答案与审核 |
|---|---:|---:|---|
| 奥美拉唑的适应症 | 48.117秒 | 7 / 6 | 分注射剂及口服制剂列明；来源表4第2页、表5第3页；首次Review要求修订，Revise后通过 |
| 原联合用药条件追问 | 113.629秒 | 10 / 8 | Query→Find→Read→两次Find→Explain→Review→completion；引用表5第3页适应证、成人用法用量，明确只在已查阅条目内未写明联合条件，不推断全文件不存在，不用其他药物替代 |

原题message `08c86115-1845-5f81-833d-1489b979f55d` / run `agent_run_1232ba9d85e5fb6a7771c9e3f6636d0e422205825fbd3ef9`；追问message `c1e5bf9e-9f36-5c37-bc63-5e51a03bb998` / run `agent_run_832e7af5372a5498719f417bc9bc644f2feba73b5133ae0a`。两次实际admission均为Review。`middle-r2-parity-turn{1,2}.json`通过完整同对象检查，`middle-real-r2/`保留请求、SSE、DB回执/finalizer、history、实际DOM/截图/来源展开/真实导出。首次成功取证后没有再发同题刷分。

本批r2范围内持久 `llm_call_audit` 捕获见两端各自 `audit.json`，本机22条、中间机19条，任务为default_agent_turn_v1/chat_title，实际记录模型均deepseek-v4-flash，HTTP200且error_kind为空。这里是实际审计行，不是供应商原始报文、计费单或所有外发已无遗漏的保证。Host binding顶层model_name为空，不能用空字段推断无模型；模型身份依据这些实际调用审计及对应持久route binding/fingerprint，而不是补填默认值。

这次中间机追问确实给出有范围的资料解释，不是r1纯Select交付；它没有提供已被该资料确证的具体联合治疗方案，不能将“本次未确证”宣传成临床不需要联合或医学结论。两端的新鲜两轮均正式完成，但只覆盖本问题/资料/版本，不代表全部医学问答成功率。

当前状态：

- **已修复并实际验证**：标准显示编码导致的第3/14页误排除；通过正常重解析新版本恢复目标表格；固定文档原生路径可Query、补读、Explain/Review并在现有页面发布来源；本次四条r2正式消息DB/artifact/finalizer/SSE/history同版。
- **已实现、局部验证**：精确重复Select采用复用及父级消费，权限/版本/原文/上下文/孤立reuse反例保持拒绝；没有另造真实模型重复行为来宣称网络去重已普遍验证。
- **仍有限制**：历史Review输出截断的响应形态缺口仍在，一次冻结重放及本次成功不能证明其稳定性根因已完全解决；模型可无收益读取，延迟约48–150秒；本机追问仍有多余展开。未做领域D签字，不承诺患者适用性或全文件穷尽。没有新增retry、提高输出额度或放宽Review换取成功。
- **旧版本兼容**：旧会话8339…的真实只读固定版本校验返回 `document_source_context_mismatch`，见 `old-version-check.json`。保留旧会话及旧数据；需从文档“问原文”新建会话使用新active版本，绝不静默更新原绑定。
- **Git**：实现树HEAD及远端ls-remote均为 `e39dec9f1dc8c442f972d7a7395ef2edd8ced872`，本批及前批未提交实现保留；未提交、合并、推送。当前远端main还不含这一批源码，不能按干净main重建后声称与正在运行版本相同。
- **运行版本**：本机服务工作目录为 `yxdp2-medical-kb-main-integration-20260909`（目录HEAD `4c6764528f6805cb9b447755391daac1c3d2b821`），不是实现树；本批五个运行文件已与r2冻结/中间机镜像逐个核对hash一致。不能将目录HEAD当作加载版本。中间机backend/worker/kb-worker为r2镜像74cdce55…，frontend为52c3a700…，Node为0c08096b…；其余服务未更换镜像。

本机及中间机最终health/readyz正常、前端可达，`final-{local,middle}-status.log`；保持运行和数据不变。必要时本机仅执行现有 `scripts/dev/stop-local-stack.sh`。中间机停用应用（只有用户决定停用时执行，不操作卷/数据库）：

```bash
cd /opt/medai-validation
docker compose --project-name medai-os-prod --env-file .env.production -f docker-compose.prod.yml -f releases/qfo-context-20260911/compose.override.yml -f releases/document-composable-20260911/tasks/document-composable-compose.override.yml -f releases/document-closeout-20260911/tasks/document-composable-closeout-compose.override.yml -f releases/document-closeout-r2-20260911/tasks/document-composable-closeout-r2-compose.override.yml --profile agent-runtime stop frontend agent-runtime backend worker kb-worker
```

本轮使用context-degradation方法核对真实模型上下文/回执，不凭摘要推断根因；使用PDF工作流渲染和对照原页，决定只修编码对齐而不降低覆盖检查。最终tracked diff、未跟踪源码清单及取证脚本hash在 `final-tracked.patch`、`final-new-source-files.txt`、`final-capture-script-sha256.txt`。没有重新打包全部历史、没有把浏览器/固定函数证据冒充外部模型能力或医学复核。

**收口判定：本次问原文原题与补读追问已恢复可交付，可继续限定医生测试；不宣布稳定性全部解决，不自动扩展任务或推送仓库。**

## 2026-09-12 本批源码发布授权与检查（不改写上述历史状态）

用户随后明确授权“把刚才所有的修改提交推送以及合并”。范围为本批31个源码、测试、取证脚本及说明文件；不包括storage原始捕获、密钥、数据库或其他工作树的未提交修改。保留回退引用 `codex/backup-main-before-document-composable-20260912` 指向合入前main `e39dec9f1dc8c442f972d7a7395ef2edd8ced872`。

本次重新fetch/ls-remote确认origin为 `https://github.com/SepheTT/yxdp2.git`，远端main仍为e39dec9f。GitHub分支查询protected=false，webhooks/deployments/environments列表为空；现有三份仓库workflow为测试流程，没有生产部署步骤。rules枚举接口返回套餐限制403，不能把该结果写成成功读取空规则。沿用用户“不走CI”的发布要求，以 `[skip ci]` 正常推送，不修改GitHub规则或工作流。

发布前重新执行155项后端局部回归、`npm run test:chat-pi-runtime`、`npm run build`、取证脚本Node语法及staged diff检查，均通过；未追加真实模型调用或重跑历史题集。新生产构建在非服务工作树完成，没有替换运行资产。模型偶发截断/多余阅读/领域判断等限制仍按上文保留，不因代码合入改成全部通过。

本地main工作树的output及中间机部署记录为未跟踪材料，与本批路径无交集，保留不动；实际提供3000端口服务的sibling工作树不切换、不重启。本批发布仅更新Git源码，不包含新的部署或数据迁移。最终提交及远端重新读取的SHA在本次交付回复中报告。
