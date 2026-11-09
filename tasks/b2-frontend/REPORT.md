# 工作包 F 第 1 轮交付（2026-11-09）

前端主体已经按已确认原型实现，46 项新增定向测试、相关旧流程回归和 TypeScript 检查通过。**当前仍不能签收普通 member 的完整链路**：B 已明确阻断真实来源/获准运行配置/资料冻结接线；跨样例预览与名称来历还有两个 F5 缺口。生产代码没有 mock 旁路，没有把 DOM 通过当成真实试跑或浏览器验收。

## 页面与组件落点

入口仍是 `/skill-studio/create?draft_id=…`，不新开一套创建系统。已读创建协议、能力来源索引及现场 API/运行 owner；本轮是用户已明确授权的前端接线，不选择或创建业务 skill、知识资产、模型或运行机制。

| 原型部分 | 文件（均在 frontend/src/ 下） | 实现 |
|---|---|---|
| 完整草稿入口 | `components/skill-studio/authoring-v3/LightQuestionnaireWorkspace.tsx` | 替换旧“尚未试用”完成卡；进入生成流程，原十题编辑继续复用 |
| 后续步骤、保存、历史版本 | 同目录 `BridgeWorkspace.tsx` | 完整草稿／生成版本／版本与试跑／查看结果／发布；服务端确认保存、确定性生成、自然版次、只读冻结内容 |
| 一页四／五块 | 同目录 `BridgeGeneratePanel.tsx` | 样例、实际名称搜索和分页、跨页已选、全部模式保留名单；背景独立；栏目增删改；原词归三类；仅歧义资料出现第五块 |
| 试跑 | 同目录 `BridgeTrialPanel.tsx` | 复用原 `TestRunner` 保存版本入口与 `PatientRecordPicker`；显式开始、停止、连接恢复、历史查看 |
| 结果 | `components/skill-run/CheckItemsReport.tsx`、`PacketCheckItemsReport.tsx`、`packet-result-presentation.ts` | 新合同读取 F4；旧报告保留原展示；正常只计数，问题／主动人工／未完成分开；真实引用、通用判断与整理提醒 |
| 发布 | `components/skill-studio/authoring-v3/BridgePublishPanel.tsx` | 沿用 `getDecisionPublishGate`、`previewCanPublish`、发布前二次读取、`publishSkillVersion`；普通作者没有自行批准入口 |
| 类型与样式 | `lib/api.ts`、同目录 `bridge-model.ts`、`bridge-styles.ts` | 真实 F5 DTO、按已确认要求逐字段保留未受影响的选择、桌面布局及原型文案 |

`PatientRecordPicker.tsx` 仅增加可选标题、说明、选择按钮文案；既有调用不变。原来完成卡的内容和操作已由新页面覆盖；旧表格试做与其他创建入口仍服务各自运行方式，不在本包退场。

## 与原型的对应及保留边界

- 不带入演示专用的“查看示例”“查看状态”。沿 B1 浅蓝底、白卡、12px 圆角、270px 摘要列、固定底栏；正文预留底栏空间。只承诺桌面。
- 对象方式和结论归类没有预选。缺项时允许点生成，显示汇总与原位提示；背景、栏目建议随最终生成一并确认，不增加五个确认关卡。
- 背景不继承目标名单，不增加分母；明确“不额外参考”和空选不同。栏目删光后保持 `[]`，不从建议复活；增删栏目不改变检查方面。
- 同名记录分别检查。名称搜索、翻页、查看已选、切换全部模式均保留选择；全部模式的保留名单由 B 保存，编译不把它当筛选。
- 修改结果词后，只有实际改过的词需要重新归类；改方面/标准时保留未受影响的栏目编辑。比较来自真实历史 checkpoint，无法证明可沿用的内容重新提出建议；不从业务词面推断。
- 选择和版本以服务端为准；自动保存、手动保存、返回前保存共用 CAS 和幂等请求。未知保存回包重试复用同一请求键；过期、失败和冲突保留本页输入。步骤、版本/运行编号及病历选择指针放在 URL；病历指针刷新后重新核验权限、身份和可运行状态，没有用 localStorage 存业务真相。
- 原型要求“每层最多一个可用蓝色按钮”。生成/发布中禁重入；试跑运行中只提供次级停止操作。未收到运行编号时先恢复，不能把断线变成另一次运行。
- 历史版本使用保存的内容、确认和摘要；历史结果使用对应报告。正常没有明细入口；主动人工计已完成判断，系统未完成不放进作者结论词。外层 `success` 不替代 `completion`。
- 通用判断只标实际采用政策的已完成项；隐藏正常项涉及的提醒在页首保留。整理丢弃数量按“段＋提议位置”去重，优先使用运行自身的去重总数，不把丢弃说成原文没记载。非阻断引用提醒不改变分类；未与原文对应的引文不标成已核实摘录。
- 零对象、全部按范围不查、部分完成、全未完成分别说明。下载复用现有 `downloadBlob` 文本形式，保留分母、未完成逐项原因、通用判断、整理提醒和出处；没有新增导出后端。

## F5/F4 对齐与未关闭依赖

以现场 B 的 `backend/app/schemas/authoring_form.py`、`authoring_runtime_bridge.py`、`tasks/b2-bridge/INTERFACES.md` 与 `F5-requests.md` 回执为准；并核对两份 B 导出 DTO 的实际字段。运行展示以只读 R1 `tasks/b2-runtime/INTERFACES-F1-F4.md` 及其真实 `packet_layered_evidence`／`packet_v2_contract`／整理提醒 owner 为准。

已接真实客户端：

1. GET/PUT `forms/{id}/bridge`：checkpoint、修订号、作者选择、真实样例身份、当前和历史生成。
2. GET `bridge/candidates`、POST `bridge/preview`：实际名称与计数；单样例预览的真实记录、locator 和原文入口。
3. 原 `prepare`（仅接受 `checks_status=deterministic`）→原 `generate`：不走旧模型整理；使用返回的版本编号/时间、冻结确认和摘要。
4. 原 `skill-editor/{skill}/versions/{version}/preview-stream`、preview detail/cancel、原 form 试跑关联；恢复只读取同一 owner、skill/version、`studio_eval` 的记录，不自动开始新运行。
5. 原发布门与发布 API；门没通过时显示其原因。即便门通过，也须读到对应有效试跑并完成既有确认，不展示假的可发布状态。

仍须收口：

| 依赖/缺口 | 现场事实与影响 | owner / 最小下一步 |
|---|---|---|
| 实际来源与获准运行配置 | B REPORT 已列 `authoring_bridge_sources`、`authoring_bridge_runtime` 尚无生产接点；真实 GET/生成会明确拒绝，前端不提供替身 | R/I 按已核来源描述和已获准配置接 owner |
| 旧资料冻结守卫 | B 已复现当前可编辑稿 revision/raw hash 阻断旧已保存版本；这不应由前端绕过 | R/I 按 B 的最小反例修冻结身份，保留 ACL/内容核验 |
| 跨样例预览 | 当前 preview 仍要求 confirmation 中只有一份样例，并验证全部名称都在这份样例；“A 选甲、B 选乙，预览 B”会被拒绝 | 已写 F5 请求：独立指定当前预览样例，保留全局确认与合法零对象；未收到第二次回执 |
| 名称来历 | GET 有样例身份，没有名称→样例映射；前端不能把当前页没出现的名称猜成来自其他样例 | 已请求只读 `selected_name_samples` 投影；当前已选视图可取消所有已选名，但尚无跨样例来历标注 |
| 实际四阶段进度 | preview 类型允许 events，现行服务端 projection 没有返回；目前没有逐阶段的真实证据可消费 | 四阶段控件已实现；缺事件时只显示“试跑中”，不按计时虚构阶段。R/I 给出现有可读阶段投影后补接 |
| 普通 member 与桌面验收 | 本轮按指令未运行真实模型、业务库、浏览器或部署 | 先完成汇合与精确资格检查，再由 Claude 验收；不能用 admin/DOM 替身签收 F 完成门 |

接口请求及 B 第一轮回执均留在 `tasks/b2-bridge/F5-requests.md`（由 B 的白名单携带）；本包不修改 backend。

## 验证结果

工作目录 `frontend/`。完整日志在 `tasks/b2-frontend/evidence/`，命令回执为 `commands.json`。所有网络边界均为测试内合成响应；正式代码没有 mock 分支。

| 命令 | 结果 | 证明范围 |
|---|---|---|
| `npm run test:b2-bridge` | **46 passed** | 四类 F4/F5 样例；缺项、选择/栏目/原词、保存与过期、重复提交、历史/刷新、下载提醒、停止/断线；真实 TestRunner 传输（fake HTTP）；发布等待/确认/失败/成功 |
| `npm run test:authoring-questions` | **exit 0**（末组 Light 33 passed，其余组见日志） | 旧问卷、分组、样式及十题；完成页测试按新文案/导航更新 |
| `npm run test:record-picker` | **51 passed** | 既有病历选择、分页及运行入口回归 |
| `tsx …/FormPage.dom.test.tsx` | **160 passed** | 原创建页与表单流程回归 |
| `tsx …/TrialTransport.dom.test.tsx` | **6 passed** | 原保存版本传输、失败与 StrictMode 去重 |
| `tsx …/CheckItemsReport.dom.test.tsx` | **exit 0** | 旧报告静态断言、来源角色、完成原因和正常只计数 |
| `tsc --noEmit --incremental false` | **exit 0** | TypeScript 全前端检查 |

DOM harness 对 JSDOM 的 `:has`/Radix 选择器限制做了测试侧兼容，不改变生产 CSS。DOM 不证明真实浏览器布局、读屏或临床判断。

没有调用模型、写业务库、重启/部署、操作屏幕/Chrome、git add/commit；没有改动或删除 node_modules 软链。前端与本包交付文件白名单为 `tasks/b2-frontend/files.txt`，未纳入其他并行改动。

## 给 Claude 的桌面验收步骤（本轮未执行）

前置：先核实上表 R/I 与两项 F5 缺口的当前状态、运行/发布资格和精确集成版本。未部署的行为、环境阻断和产品缺陷分别记录。使用普通 member、最小化或合成材料；真实试跑涉及模型时沿已有授权与预算，不因本报告自行扩大调用。

1. 桌面 1120、1440、1600px 检查 `/skill-studio/create`：十题仍是十题；完成卡文案正确，进入生成不自动运行。对照原型检查蓝按钮数量、摘要列、底栏及末块滚动空间。
2. 空选择直接生成：缺项汇总能定位；输入未丢。检查第五块仅有歧义时出现，无演示状态切换器或技术字段。
3. 名称跨页、搜索无结果、查看已选、补第二样例、切全部再切回；保存并刷新。分别核对真实记录数/位置、背景不入分母；跨样例预览/来历若接口未补齐应明确记为阻断。
4. 背景清空后必须明确“不额外参考”；编辑/新增栏目校验标题、用途、方面和重名。删光后保存刷新不复活。修改一个原词含义后只重分该词。
5. 生成成功后查看冻结版本内容；修改草稿再回历史版本不改旧内容。选另一份病历，返回/刷新后应保留并重新核验该选择。点击开始前无运行请求。
6. 运行中快速重复操作、停止、刷新、断开连接后恢复：只读同一运行，不额外 POST；未发生的阶段不得提前显示已完成。停止/失败保留已经完成的结果。
7. 逐一验部分完成、全未完成、零对象、全按范围不查：正常只计数，主动人工不混同未完成；检查三个主要未完成原因、隐藏正常项的政策/整理提醒、引用原文与位置、筛选空状态及下载。
8. 发布门未通过/待管理员时不能自行批准。通过时仍须既有确认，失败不显示成功；成功保持原使用范围。刷新后核对保存的版次、运行和发布状态。
9. 键盘走查所有单选/复选、缺项定位、弹窗 Escape/焦点返回；放大字体检查遮挡。保留真实 URL/状态/响应摘要和确认存在的截图路径；无完整网络捕获时不声称“无 4xx/5xx”。

Now：前端接线与本轮测试/报告；关闭明确的 F5/R/I 依赖并做 Claude 验收。Later：真实专业作者走查、运行侧发布证明、PDF 核准来源。Not needed：新模型/执行器、业务模板分支、第二套运行/导出/权限逻辑、大型评测。

verdict: F1_BLOCKED

## 第 3 轮（sol C，2026-11-09）

**C2_READY。两项 F5 缺口已在当前 authoring 工作区闭合，前端也已接入 A 本轮实际提供的阶段投影。** 本结论签收跨样例预览、名称来历和进度消费；真实普通 member、获准路由、模型质量、浏览器和发布验收仍按“汇合二”办理，不能由 DOM 或隔离 PG 通过代替。

### 根因、改动与边界

| 项目 | 已完成的最小闭环 |
|---|---|
| 跨样例预览 | 原 preview 强制单样例，前端又把全局样例缩成当前一份，导致 A 中选甲、B 中选乙后无法预览 B。`PreviewBridgeRequest.sample_version_id` 现在单独指定预览版本；完整 `confirmation` 原样提交，后端对全部确认样例核验精确名称，再仅枚举当前预览版本。单样例旧请求可省略指针；多样例必须明确指定。独立预览的版本仍经过同一 ACL/来源读取，可不加入全局选择。 |
| 合法零对象 | 某名称已由其他确认样例证明、当前样例没有相应记录时，返回 200、空对象与零分母，页面显示“这个样例中没有符合所选名称的记录。可以更换样例，已选名称仍保留。”；未在全局样例中出现的名称仍拒绝，不把错误名称包装成合法空结果。同名多条仍分别计对象，未知来源仍保留既有核对语义。 |
| 名称来历 | GET/保存回包增加只读 `selected_name_samples: {精确名称: [version_id]}`，包括全部模式的保留名单。只从当前可读、同类别、已核验的原始名称建立映射；复用本次验证已读取的样例。撤权/来源不可核对不暴露其身份或来历，保留全局选择及既有失效状态。投影不写入确认、不进入编译/生成键，客户端写入仍拒绝。 |
| 查看已选 | 显示“来自：样例甲、样例乙”或有后端依据的“来自其他已选样例：样例甲”。当前候选页没有出现某名称，不会被当作来自其他样例；未保存/无法核对的映射显示“名称来源待核对”，保存回包后更新。刷新与全部模式往返保留来源，仍可逐名取消。 |
| 实际进度 | 只读核对 A 的 `packet_v2_progress.project/read_progress` 和 `skill_test._project_saved_version_preview`：消费 `packet_progress`（`packet-progress/v1`、`persisted_execution_ledger`），按逐阶段的真实 state 显示读取、整理、逐项检查、汇总；实际进入补充缺失项时显示对应阶段，展示已有段数/组数。`not_required` 隐藏；新投影优先于旧 events，不用后一个阶段推定前一个已完成。旧事件仅能标示其当前步骤；没有投影/事件时保持“试跑中”。 |

`general_authoring.py` 原有 preview handler 已将请求完整 `model_dump(mode='json')` 传给桥接，新增 schema 字段无需再改 API 实现。生成/保存/CAS/全局确认、原试跑和发布入口继续复用；本轮没有修改 A 的运行文件、`material_blocks/templates.py` 或 D 的能力目录。

创建协议与能力来源索引已读；本轮沿用户明确授权的 F5 接线方案实施，不创建业务 skill/package/template/知识资产，相关库存选择为 N/A。使用的事实源是上述现场 owner、schema/API、既有真实来源枚举器及已确认 `b2-generate-proto.html` / `b2-ui-spec.md`。旧 guide 引用的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在当前工作区仍缺失，没有据此猜测平台能力。

### 定向验证

最终日志及文件/运行侧依赖 hash 见 [verification.json](evidence/c2/verification.json)。前端命令在 `frontend/` 执行；没有后端全量 discover。

| 检查 | 最终结果 | 证明范围 / 日志 |
|---|---:|---|
| 后端 `test_authoring_bridge_f5` + 原 compiler/桥接 PG 组 | **39 passed**（新增 13 + 原 26） | 全局多样例与独立零对象、同名多条、字面名称与全局伪造拒绝、撤权、只读来历、HTTP schema、单样例兼容、原保存/生成/历史/CAS/资料门回归；[backend-final.log](../b2-bridge/evidence/c2/backend-final.log) |
| `npm run test:b2-bridge` | **60 passed**（原 46 + 新增 14） | 原 46 项修改前基线也通过；新增覆盖全局确认不缩减、零对象、当前页之外的真实来源、保存回读/刷新/全部模式、阶段状态与段/组数、恢复运行及真实 HTTP 解码→TestRunner→进度组件；[bridge-tests-release.log](evidence/c2/bridge-tests-release.log) |
| `npm run test:authoring-questions` | **61 passed**（9+17+2+33） | 原问卷/分组/样式/十题；[authoring-questions.log](evidence/c2/authoring-questions.log) |
| `FormPage.dom.test.tsx` | **160 passed** | 原创建页回归；[form-page.log](evidence/c2/form-page.log) |
| `npm run test:record-picker` | **51 passed** | 原选择/分页/运行入口；[record-pickers.log](evidence/c2/record-pickers.log) |
| 原 `TrialTransport.dom.test.tsx` | **6 passed** | 原版本传输及恢复；[legacy-transport.log](evidence/c2/legacy-transport.log) |
| 原 `CheckItemsReport.dom.test.tsx` | **exit 0** | 原报告静态/DOM断言；[legacy-report.log](evidence/c2/legacy-report.log) |
| `tsc --noEmit --incremental false` | **exit 0** | 全前端类型检查；[typescript-release.log](evidence/c2/typescript-release.log) |

后端复现命令（仓库根目录）：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_b2_bridge_test \
TEST_ISOLATION_REPORT_DIR="$PWD/tasks/b2-bridge/evidence/c2/final-isolation" \
B2_BRIDGE_USE_INSTALLED_RUNTIME=1 PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/b2-c2-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_authoring_bridge_f5 \
  backend.tests.unit.test_authoring_runtime_bridge \
  backend.tests.unit.test_authoring_runtime_bridge_pg.BridgePGTests -v
```

测试仅使用 `yxdp2_b2_bridge_test` 的独立合成 schema 与私有测试 Redis；[连接日志](../b2-bridge/evidence/c2/final-isolation/database-connections.log)只有该测试库，[非本地请求记录](../b2-bridge/evidence/c2/final-isolation/nonlocal-attempts.log)为 0 字节。HTTP/DOM 均使用合成响应；新增 HTTP member 用例只证明字段传递与响应合同，owner/样例边界为测试替身，不冒充真实 member 全链验收。

初次新增 DOM 测试选中了两个同名关闭按钮，已修测试定位；初次 tsc 的 ES 库兼容/flatMap 推断错误已修，不改编译器配置；新增 HTTP 测试起初误把 profile 当 schema_version，已改为真实 schema。前序失败日志保留作过程记录，签收依据为表中最终日志。

本轮生产/测试改动共 10 个文件，逐项 hash 在 verification；报告/证据和累计交付名单已更新到 `tasks/b2-frontend/files.txt` 与 `tasks/b2-bridge/files.txt`。暂存区为空；未调用模型、写业务库、重启/部署、操作屏幕/Chrome、git add/commit，未改 node_modules 软链。

Now：本轮三个接线点和定向回归已完成。Later：A/D 各自生产者/资格收口及汇合二的真实 member、模型、浏览器和发布验收。Not needed：新增执行器/来源协议、模型或全局配置变更、业务模板分支、大型评测。

verdict：C2_READY
