# 说明书规格按条清理（2026-11-11）

本轮关闭“一条公式清不干净就把整栏清空”的设计缺陷。上一轮 verdict 原句：“FIX_READY”；本轮从 `origin/main` 的 `ca3266fa1` 开始，工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-specitem`，分支 `fix/identity-spec-per-item`，开始时无未提交改动。旧工作区不再修改。本报告是本机代码和离线验证结果，尚未在两机重抽取或写回数据。

## 根因与改法

v7 将新增的三类 OCR 残渣（公式命令/花括号、图片路径、数字拆散的上下标）与原有章节污染检查共用 `return None`。因此它们从“这条规格不可读”变成“整段可能串入其他章节”，同栏其他合法规格也被丢弃。

本轮把两种失败范围分开：

- 三类 OCR 残渣仅 `continue` 跳过当前条；没有可保留条目时仍返回空，不恢复残留公式原样存值。
- 无单位、超长，以及批准文号、企业、地址、电话、适应证、用法、HTML 等原有整栏拒收条件保持不变，并先于残渣检查执行；带章节污染的坏公式也不能被跳过后悄悄保留其他条目。
- `_plain_specification_markup` 的既有循环中仅补两种写法：去除 `\left` / `\right`，保留后随的圆括号、方括号或竖线，点定界符表示不可见，删除；裸花括号组去括号保留内容。先处理上下标，保留尚未处理完的命令参数及 `_ {}` 这类无效上下标组，让下一轮处理或拒收，避免吞掉层级。其余未知写法不再扩充。
- 版本升为 `document_identity/v8`。Unicode 上下标、科学计数、嵌套还原、原文引用范围和 hash 继续保持；不补猜缺失的右括号。

Now 仅以上规格清理和回归。Later 是 Claude 的两机只读试算及另行授权的存量处理。Not needed：章节切分、更多公式语法、前端、预览脚本、模型或服务配置变更。

## 改动文件

- `backend/app/services/document_identity_extractor.py`：失败范围分开、两种通用还原、v8。
- `backend/tests/unit/test_document_identity_extractor.py`：真实样例、同栏好坏条目、章节污染优先、上下标保护。
- 本报告。预览脚本与前端未改。

## 冻结样例与测试语义

| 样例 | v7 | v8 |
|---|---|---|
| `1c7127f5` 的完整三条旧值 | 整栏空 | 三条均保留；第二条为 `1.5g(C₂₅H₂₇N₉O₈S₂1.0g 与C₈H₁₁NO₅S0.5g`，按授权不补右括号；无反斜杠或花括号 |
| `f35ccaa4` 的完整两条旧值 | 整栏空 | `10ml:门冬氨酸钾1.712g(按C₄H₆KNO₄计)`、`20ml:门冬氨酸钾3.424g(按C₄H₆KNO₄计)` |
| 合法 `5mg` 与未知公式/图片路径/拆字上下标同栏 | 整栏空 | 只保留 `5mg`；换行、分号分隔及好坏两种顺序均覆盖 |
| 只有一条，且残渣无法还原 | 空 | 仍为空并有 `invalid_specifications` |
| 坏公式同时混入批准文号、地址、用法等 | 整栏空 | 仍整栏空，不因含公式残渣而忽略污染 |

按新语义调整了既有测试中“好条目 + 残渣条目 → 整栏空”的断言，改为保留好条目；没有删除这些混合输入的覆盖。`10mg({C14})` 按本轮裸花括号要求改为合法 `10mg(C14)`。其余既有污染负例保留；`10^{8}` 仍为 `10⁸`，`^{-1}` 保留负指数，空上下标不因去花括号而误变合法。用户点名的 `7b34b6df`、`d26d64c0`、`070e2fb1` 三段可接受输出也冻结为不变期望。

在 `ca3266fa1` 基线上先新增三个测试方法：真实两例在换行/分号下共 4 处失败，混合条目共 32 处失败；章节污染优先的 16 个组合原本通过。改后 extractor/stage3/API **41 项测试全部通过**，真实样例和已有正例同时校验引用仍指向完整原文。

## 50 份旧值离线回放

输入为 `/Users/ryan/.yxdp2/ops/deploy-ca3266fa/identity-preview.json` 的全部 `documents`，仅取 `specifications` / `manufacturer` 的旧值文字。文件 SHA-256 为 `9d1a5474c03405bf52c516fa9bee104310c789ab15aeb4402946a257cf639317`。规格列表按原有顺序用换行连接，再调用 `clean_product`；不把已在预览中算出的新值当输入。

| 指标 | 结果 |
|---|---:|
| 回放文档 | 50 |
| 规格字段 | 49 |
| 原本非空规格字段 | 33（共 38 条） |
| 原本为空规格字段 | 16 |
| 仅厂家字段 | 1 |
| 同批输入用基线 v7 清理，非空→空 | 2（上述两份） |
| 同批输入用 v8 清理，非空→空 | **0** |
| v8 非空规格保留率 | **33/33，100%** |
| v8 输出规格条目 | 38 |
| v8 输出仍含反斜杠或花括号的规格字段/条目 | **0 / 0** |
| 厂家非空→空、公式残留条目 | **0 / 0** |
| 数据库连接、模型调用 | **0 / 0** |

这是给定旧值的非空保留率，不是两机原文重抽取的临床正确率；16 个旧值为空的字段仍为空，不能从空输入推导其新规格。两份失败样例的规格数量从 v7 的 0/0 恢复为 3/2。逐份结果保存在 `/Users/ryan/.yxdp2/logs/tests/identity-spec-per-item-20261111/offline-replay.json`。

离线脚本显式绑定本工作区源码并断言版本为 v8，`psycopg.connect` 被替换为抛错函数以验证不连接数据库；共享虚拟环境载入主仓库版本的初次结果已作废，报告数字均来自固定工作区后重跑。

## 门禁与交付状态

首次门禁出现环境失败：新工作区没有 `agent-runtime/node_modules`，Node 验收测试 `DeadlineNodeAcceptanceTests.test_compiled_host_closeout_without_model_retry` 报找不到 `@earendil-works/pi-agent-core`。已核对主仓库三份 Pi 包均为清单要求的 `0.84.1-yxdp.5`，补上本工作区到现有依赖目录的软链（未安装、未修改依赖），该测试单独重跑通过。首次门禁已中断，其结果保留在 `/Users/ryan/.yxdp2/logs/tests/identity-spec-per-item-20261111/summary.json`，不作通过依据。

`scripts/dev/test-affected.sh --workers 2 --report-dir /Users/ryan/.yxdp2/logs/tests/identity-spec-per-item-retry-20261111` 重跑同一门禁：**PASS，退出码 0，耗时 1059.737 秒**。受影响模块加固定冒烟，选择后端 **1039 模块**，有效项 **14,242 passed / 119 skipped**；未登记失败 0、检查问题 0、隔离库清理错误 0。其中 **62 项 identity 相关单测/PG 测试全部 passed**。没有前端改动，选测前端 0 条命令，未另跑 tsc；本轮无全量退回、无选测策略改动。完整摘要：`/Users/ryan/.yxdp2/logs/tests/identity-spec-per-item-retry-20261111/summary.json`。

既有隔离清单 4 项均单独执行：`DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` 为已登记 error，`WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` 为已登记 failed；`FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` 和 `TableItems.test_forged_quote_and_foreign_object_are_local` passed。均符合原登记条件，没有新增或变型失败，未修改隔离清单。

`git diff --check` 通过，HEAD 仍为 `ca3266fa1`，仅上述三份交付文件有改动；前端清单、预览脚本及输入 JSON 的哈希与开始时一致。

未提交、未暂存，未写业务库，未重启服务，未触碰两机或旧工作区。代码回退仅撤销本轮 extractor 的 v8/按条清理/两种还原及对应测试，不回退已合主干的批次 A/B。模型调用 0；工具未提供精确额度计量。

测试环境仅补了本工作区 `agent-runtime/node_modules -> ../../yxdp2/agent-runtime/node_modules` 的忽略软链；可仅移除此链接回到初始环境，不改其目标目录。

FIX_READY
