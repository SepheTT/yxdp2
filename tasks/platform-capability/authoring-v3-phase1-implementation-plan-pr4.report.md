# 第 1 期 PR4 试跑与发布实施报告

状态：BLOCKED。PR4 与四项指定修复已完成；平台离线验收、DOM 与类型检查通过，但 `scripts/test-all.sh` 尚未通过。指定基线存在一条范围外目录来源登记缺口，最小修复尚未获额外授权。真实浏览器与模型试跑由 Claude 负责。

## 范围与基线

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authv3`，分支 `feat/authoring-v3-phase1-pr4`，指定 HEAD `5b9ce996d4020da202f4df3fe00cdfcce910e053`，交付时保持不变。本轮曾观察到共享 origin/main 引用向前变化，未 fetch、rebase 或把引用变化带入本次工作。

按已批准计划 §4.3、§5 PR4 与 `.codex-out/plan-amendment-1.md` 实施。目标是同页完成确定性草稿生成 → 精确已保存版本试跑 → 输出样例对照 → 人工确认 → 原发布接口；另外修复用户列出的四项 PR3 走查问题。默认入口、能力详情、模型、预算、证据规则、运行器和发布门均不在本轮改动范围。

已读 Decision and Execution Standard、优先开发/架构文档与 Skill 创建协议及事实源索引；用户已明确批准本次接线实施。本轮为 UI/薄接口接线，不创建任何生产库 skill 或新知识资产；实时运行环境与模型可用性未在本轮验证。

## 原因与复用

填写页原先只接保存、prepare 与检查项核对，缺少生成后的试跑/发布闭环。PR4 只调用现有执行链，不将 UI 核对当作平台资格证明。

| 行为 | 复用 owner / 本轮接线 |
| --- | --- |
| 生成草稿 | `generateAuthoringForm` → `authoring_form_compile_service.generate_form` → 正式 candidate/apply；绑定当前 revision、prepared_hash 与 checks_review_hash |
| 已保存版本试跑 | `TestRunner(savedVersionPreview, hideControls, autoRunToken, onSavedVersionRunChange)`；原 preview-stream、GET preview 和 cancel 接口 |
| 结果、表格逐项、病历报告 | `RunResultRenderer` → `PatientRecordReport` / `CheckItemsReport`；仅把持久 preview 字段映射到已有展示入口 |
| 来源与产物 | 原 `AnswerSourcesWithPreview`、`generalRunKnowledgeSourceOwner` 与 `RunArtifactDownload`；不伪造来源或下载路径 |
| 输出样例 | 文本走原 `getLibraryFileTextPreview` / MarkdownRenderer；其余走 LibraryFilePreviewDialog 和原文件下载，Office 二进制不解码成文字 |
| 发布 | 原 `publishSkillVersion` 与服务器 `publish_version`；调用前重新 GET 精确试跑记录，publish gate 仍可拒绝 |
| 回退 | `/skills/{id}/edit?version_id={version_id}`，打开此次草稿的精确版本 |

新建 `TrialCompare` 只负责布局、交互与资格核对，不另建结果渲染体系。共享 `RunResultRenderer` 新增可选来源 owner 参数，默认行为保持原有 owner；`TestRunner` 向 headless 调用方补充 HTTP/断流/缺编号错误，离开时中断流读取。

## 最终行为与失效边界

- 清单整理并核对后生成草稿；空检查项不要求核对不存在的清单。保留只核对原文的既有非表格降级路径。
- 同页填写真实试跑文字，选择随附输入样例；一次住院病历复用固定就诊/版本选择。请求仅携带输入、文件 ID 与原运行选项，不覆盖保存版本的模型参数。
- 试跑结果来自持久 GET。必须匹配 skill/version 和 `studio_eval`，为成功终态、有真实结果且无失败/取消标记，才允许进入发布确认。流结束、缺 `X-Run-Id`、不可读、错误版本、失败或取消都不能授权发布。
- 有输出样例时宽屏并排、窄屏上下排列；无样例只展示结果。表格逐项结论、行号、依据与建议动作沿用现有组件。
- 修改七栏、名称、处理方式、文件或依据资料后，旧结果显示“已过期，需重新生成并试跑”；保存不会恢复资格。迟到生成响应不能恢复已失效草稿；重新生成即使返回相同版本，也重置试跑面板。改动本次试跑输入须重新试跑。
- 保存/恢复只关联运行 ID：扩展原 forms PUT 的可选 `preview_run_id`，在现有 generation_json 内保存指针，不增加表或运行接口。服务器核对 owner、CAS revision、完全相同的表单、正式 apply 对应版本、`studio_eval` 和病历报告 ACL；不接受客户端写入成功状态。恢复重新 GET 并核对实际状态。
- 发布确认包含“我已看过检查项和试跑结果”、只读使用范围、版本说明和目录限制提醒；未勾选不能发布。发布请求期间冻结表单编辑。gate 拒绝保留原文、真实原因和人工勾选状态；病历仍须原管理员事实核对，可跳专业编辑器完成，不自动批准。
- 重开页面会读原版本列表确认该精确版本是否已发布，避免将已发布版本继续显示为待发布。

## 四项 PR3 修复

1. “处理什么”按钮显式 `justify-start`，内层 `w-full min-w-0`，文字靠左。
2. 本人草稿摘要增加名称与处理类型；继续填写显示名称（空名为“未命名能力”）、类型、最近保存时间。没有向列表暴露七栏原文或文件路径，owner 边界保持原状。
3. assembler v2 只在栏目含非空白内容时输出标题，填入内容仍逐字保留，不 trim。prepare 预览和正式候选使用同一拼装 owner。没有迁移或重写已有已生成版本，其保存正文/包及旧缓存预览不变。
4. 确认用途后目录统一显示预定落点，保存、重开采用相同规则；服务器确认的文本目录和确认仅保存在文件库的文件按真实结果展示。长文件名/落点截断，title 悬停全名，不在单词中间拆行。

## 验证

| 检查 | 实际结果 | 证据 |
| --- | --- | --- |
| `scripts/acceptance/run_platform_acceptance.sh` 最终串行执行 | 1870 项，失败 0、错误 0、跳过 0，336.386 秒 | `.codex-out/pr4-evidence/platform-acceptance.log` |
| 填写页 DOM | 37/37，跳过 0 | `.codex-out/pr4-evidence/form-dom.log` |
| 真实 headless TestRunner 传输 DOM | 5/5，跳过 0 | `.codex-out/pr4-evidence/transport-dom.log` |
| `tsc --noEmit --incremental false` | 退出码 0 | `.codex-out/pr4-evidence/tsc.log` |
| 既有保存版本/补充文件/外部写入/表格/病历/API 回归 | 全部通过；15、5、6、6 项计数套件及两项 DOM 脚本 | 本轮离线执行记录；不计为真实模型验证 |
| HMAC proxy 独立检查 | 3/3，0.15 秒 | `.codex-out/pr4-evidence/hmac-proxy.log` |
| `scripts/test-all.sh` 首轮 | 14193 项，错误 23、跳过 114；未通过 | `.codex-out/pr4-evidence/test-all-first.log` |
| 基线目录覆盖单独复现 | 1 项，错误 1；仍阻断 | `.codex-out/pr4-evidence/catalog-baseline.log` |
| `git diff --check` | 通过；index 空，HEAD 未变 | `.codex-out/pr4-evidence/delivery-state.json` |

平台 manifest 只在末尾追加 PR4 的 PG/传输 DOM 组，原验收条目未删除或放宽。平台套件包含新指针 PG 5 项、原表单 PG、assembler 与填写页 DOM 的完整验证。没有第二轮完整 test-all 的通过证据，不能用定向复查代替完整套件通过。

首轮 `test-all.sh` 执行 14193 项，错误 23、跳过 114，没有完成后续 HMAC 阶段。22 个错误来自 PostgreSQL 连接耗尽；另 1 个为指定 HEAD 已存在的目录登记缺口：`frontend_navigation / agent_admin.structured_create` 在 PR3 路由登记中存在，但不在目录来源策略中。单独复跑 `PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail` 仍报 uncovered key；读取 HEAD 原文件同样确认这一条缺失。本轮尚未修改该目录策略。

两文件、50 行的最小登记修复已准备在 `.codex-out/pr4-evidence/catalog-registration-proposal.patch`，并对提案内存数据执行 CatalogPolicy 模式及全量 static source coverage 校验通过。该提案只登记现有前端入口为 support 来源，但超出列明的 PR4/四项修复范围；依据 AGENTS.md 第 5 条已请求额外授权。未获回复前不应用，不能把 test-all 写为通过。

测试仅使用独立 `*_test` 数据库、测试框架私有 Redis、临时 storage 与模型 stub。PG 的三类用例验证真实 generate/apply、指针恢复与精确版本/用途/ACL边界；输出行是合成持久记录，**不证明真实模型试跑已完成**。材料发布验证原 publish 与 snapshot/正文保真，病历用例验证原门禁照常拒绝。

DOM 使用真实 Card/Button/Dialog/Tabs/Checkbox 与结果/逐项/病历/下载组件；表单层 mock 试跑传输和资料选择以核对接线，另有真实 TestRunner 的独立 headless 传输用例。所有网络响应为 fixture；意外 fetch 会失败。jsdom 焦点限制沿用 PR3，不能代替浏览器焦点与像素验收。

首轮并行执行两个完整套件造成 PostgreSQL 连接耗尽：平台验收 1870 项，失败 14、错误 1、跳过 0。异常明确包含 `too many clients already`；另缺 `agent-runtime/node_modules` 的 ajv 依赖。代表性表单 2 项、逐对象 2 项和 HIS 1 项定向复查通过。此轮结果不计通过；补临时依赖软链后，平台验收单独串行复跑全通过。未改变服务或数据库容量。test-all 的 23 个错误块中 22 个含数据库连接耗尽，目录覆盖错误另行复现；未经完整串行 test-all，不能断言其余全量用例最终均通过。

## 清理与交付状态

仅创建并删除四个本轮测试库：`authv3_pr4_20261009_test`、`authv3_pr4_acceptance_20261009_test`、`authv3_pr4_all_20261009_test`、`authv3_pr4_acceptance_final_20261009_test`。维护连接只访问 `postgres` 用于这四个准确库名的 DROP/存在性核对，剩余本轮库为 `[]`；未连接或写入 `pharmacy_review`。未终止生产数据库连接。

`frontend/node_modules` 和 `agent-runtime/node_modules` 两个临时软链验证目标后仅 unlink 链接，主仓依赖目录未动。清理证据在 `.codex-out/pr4-evidence/cleanup.log`；生产/测试交付文件 SHA-256 在 `.codex-out/pr4-evidence/source-hashes.json`。没有暂存、commit、push、服务重启或真实模型调用。

## Claude 真实环境交接

本轮未启动浏览器、未调用真实模型、未重启主服务。Claude 在加载本分支前后端的环境完成：

- 1440 与 390 宽截图、页面无横向溢出、并排区窄屏上下排列、键盘与焦点核对。
- 一份材料、表格、病历各核对真实试跑输入、结果与来源/产物；验证无输入失败、取消、断流恢复，Office 样例预览/下载的真实限制。
- 修改字段/处理方式/文件/依据后旧结果过期，重新生成并试跑；在已有发布版本旁打开此次精确草稿的专业编辑器。
- 勾选后实际发布、回读准确 skill/version/run ID、发布 snapshot 及真实来源；病历需要原管理员事实核对，checkbox 不替代该 gate。

没有真实运行 ID 或浏览器截图证据时，不能称真实全链已通过或发布/合并验收完成。

## Now / Later / Not needed

Now：PR4 与四项走查修复、离线验证及证据交付。

Later：Claude 浏览器与真实模型验收；PR5 详情和默认入口由后续单独授权处理。

Not needed：新运行轨、新结果渲染体系、新证据/发布门、全局模型或预算政策、额外部署/基础设施。

未 commit/push，未写 `pharmacy_review`、未重启服务、未 SSH 或调用真实模型；保留原 `.codex-out/` 和用户工作。
