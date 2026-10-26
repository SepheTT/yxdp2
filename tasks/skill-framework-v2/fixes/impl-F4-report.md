# F4 实现报告

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-basistarget`  
分支：`feat/check-runner-targeted-basis`

## 目标与因果链

目标：提高每个目标获取依据的针对性，并让模型明确指出的资料缺口获得一次补查机会，同时保留全部现有结论与来源校验。

代码确认的原因：原先以检查项名称拼接目标全文、每次仅取 2 条，所有依据正文共用 12000 字预算；填格完成后仅补交缺格，没有按资料缺口补查。此次不改变范围判断、列清单、批量编排、出处回填、资料模块的匹配逻辑或能力内容。

完成条件：两条定向查询、均衡初查预算、一次补查及严格重判落地；新测试纳入离线清单，相关可运行单测通过；报告明确记录环境限制与执行偏差。

## 改动文件

| 文件 | 改动 |
| --- | --- |
| `backend/app/services/check_runner/basis.py` | 共用识别名、两条定向查询、初查常量、补查去重与独立预算 |
| `backend/app/services/check_runner/cells.py` | 可选 need 的工具声明与提示；首轮校验后一次补查及定向重判 |
| `backend/app/services/check_runner/ledger.py` | 只接收模型自判 manual_required 的非空字符串 need |
| `backend/app/services/check_runner/model.py` | Cell 增加可选 need 和 supplement 来源 |
| `backend/app/services/check_runner/__init__.py` | 初查、补查复用同一个受保护检索器及冻结绑定；向报告传入补查统计 |
| `backend/app/services/check_runner/report.py` | 接受 supplement 来源和可选 need；保存并校验 completion.supplement，保留原有账目及来源检查 |
| `backend/tests/unit/test_check_runner_targeted_basis.py` | 20 项通用合成用例，包含主入口的绑定优先级、报告统计与来源投影接线 |
| `backend/tests/unit/test_check_runner_basis.py` | 更新两查询及 top_k=4 的预期，保留均衡预算、去重等原场景 |
| `backend/tests/unit/test_check_runner_cells.py` | 工具字段预期增加可选 need，必填字段保持原约定 |
| `scripts/acceptance/offline_manifest.json` | 增加“检查器定向检索与一次资料补查”，列入新增模块及 5 个相关回归模块 |
| 本报告 | 规则、预算估算、验证与偏差 |

## 定向查询与预算

| 常量 | 值 | 理由 |
| --- | --- | --- |
| `TARGET_PREFIX_CHARS` | 80 | 没有可用识别名时保留较短的原文前缀，限制其他字段对检索的稀释；不是按字符定位来源 |
| `INSTRUCTION_PREFIX_CHARS` | 160 | 比识别名回退留出更多执行语义，容纳动作、条件与资料要求，同时避免把整段说明放进查询 |
| `SEARCH_TOP_K` | 4 | 按要求扩大每条查询的候选数量 |
| `MAX_CHARS` | 20000 | 按要求扩大初查正文预算，继续使用现有 `_deliver` 按检查项轮转分配 |
| `SUPPLEMENT_TOP_K` | 3 | 每个模型明确写出的资料缺口只作一条短查询 |
| `SUPPLEMENT_MAX_CHARS` | 8000 | 每个对象补查新增正文的独立上限；初查正文不被二次裁切 |

识别名与 `_tool_inputs` 使用同一份冻结绑定和模块输入声明：运行对象有 `tool_inputs` 时优先使用，缺省才使用版本的 `tool_bindings`。遍历能力启用模块的声明，只读取 `key='name'` 所指列；去首尾空白后按出现顺序去重、以空格拼接。数值 0 保留；不存在或空白值不作为识别名。组目标合并组内条目的这些值。

没有可用值时，条目目标回退 `unit.text[:80]`；组目标回退组内原文拼接的前 80 字，组内无条目原文时使用组标签前缀。

每个“检查项 × 目标”执行两条查询：`check.label + ' ' + 识别名`、`check.instruction[:160] + ' ' + 识别名`，各取 4 条。原有模块取资料逻辑保留。全部结果仍按 `source_ref` 去重，正文交付仍由 `_deliver` 决定，`basis_id` 按交付顺序编号。查询词没有新增业务常量或特判。

字预算仅统计依据 `text` 的 Python 字符长度；标题、小节、编号及其他提示词另计。

## 一次补查与校验

1. `submit_cells` 每格可选 `need`，提示词要求只在因资料不足而自判“需人工”时填写。平台仅保留该状态下非空字符串 need，忽略其他状态或非法类型的 need。
2. 首轮含既有缺格重试完成后，先执行现有 `_validate_sources`。只选择 `code='manual_required'`、`gap` 为空、`need` 非空的格子。平台因引用失配、必需依据缺失或无依据的资料断言而降级的格子不进入补查。
3. 每个入选 need 查询 `need + ' ' + 同一识别名`，取 3 条。使用与初查相同的已绑定资料范围、调用者、run 和来源登记链；不增加检索权限或新的检索工具。
4. 从真实返回结果中排除无正文、无 source_ref 和已交付来源；新增结果之间也按 source_ref 去重。复用 `_deliver` 将新增正文限制在 8000 字内，保留真实原文前缀及原 locator。编号从当前最大 basis_id 续排。
5. 有新依据才发起一次重判。只列入选格子，同时交付原依据与新依据、待补资料说明及“补查后的重判”提示。模型额外交回的其他格子无法覆盖原结果；补查重判不再作缺格重试，也不会发起下一轮补查。
6. 重判先经 `ledger.accept`，再经全部既有 `_validate_sources` 检查，最后继续通过报告、证据底线与公共结果出口。已接受的重判格子标记 `origin='supplement'`，包括再次被来源校验降级的格子。
7. 普通检索失败、无新增依据、重判调用失败或重判缺格，保留对应原结论；已获取的新依据仍留在对象依据列表。沿用现有取消和配额耗尽传播规则。

对象报告增加 `completion.supplement`：

- `triggered_cells`：实际进入补查查询的格子数，查询失败也计入。
- `added_basis`：去重、预算裁切后实际加入对象依据列表的条数。
- `changed_cells`：重判结果经过全部来源校验后，最终 code 相对首轮发生变化的格子数；只改解释或引用不计入。

未触发时三个字段均为 0。报告验证保留原 completion 账目核对，另外检查补查计数类型、非负性与可接受范围；旧报告未带 supplement 时仍可验证。

## 单对象提示词估算（F4b 修正）

容量按仓库已登记的实测口径比较：`backend/app/core/database_pg.py:5356-5362` 为 `qwen3.8-27b` 登记 `effective_input_tokens=100000`、`output_tokens=16384`，来源为 `runtime-limits-audit:2026-10-09`；其中区分了输入传输成功和长输入执行质量，记录了 56643 输入正确、113242 输入错误的探针边界。此处使用有效输入上限，不以模型标称窗口或最大传输成功记录作质量保证，也没有查询当前在线注册表。

换算采用 `backend/app/services/material_blocks/run_budget.py:21-27` 的已有校准：五次探针测得每字符 0.41–0.44 prompt tokens；该文件实际预算公式为 `ceil(字符数 × 0.5) + 512`，用于保留估算余量。这是同一模型在仓库内的实测换算，并非本轮重新调用 tokenizer 或模型。

`/tmp/f4b-context.py` 调用当前 `cells.build_messages`，构造与 F4 同规模的通用合成对象：12 条目、每条 500 字；8 检查项、每项 instruction 160 字；96 格；能力原文 5000 字；初查依据共 20000 字、补查新增共 8000 字。序列化包含 messages 和完整工具声明；重判提示使用当前实际文本，包含全部 96 格的 need 行。

| 阶段 | 序列化字符数 | 按 0.41–0.44 token/字估算（向上取整） | 仓库保守公式 | 再预留模板开销 2048 后的输入规划量 |
| --- | --- | --- | --- | --- |
| 初查填格 | 54033 | 22154–23775 tokens | 27529 tokens | 29577 tokens |
| 补查重判 | 63830 | 26171–28086 tokens | 32427 tokens | 34475 tokens |

结论：上述规模的重判输入规划量约 3.45 万 tokens，低于已登记的 10 万有效输入上限，输入余量约 65525 tokens；输出按单独登记的 16384 tokens 容量规划。该样例没有显示提示词容量阻塞，但估算不能证明长输入理解质量，也不覆盖任意大的对象或能力原文。此次不新增预算机制或改变模型路由。字符计数证据：`/tmp/f4b-context.json`。

## 测试结果

离线执行：`PYTHONPYCACHEPREFIX=/tmp/f4-pycache backend/.venv/bin/python /tmp/f4-tests.py --offline`。

临时入口设置测试模式和 mock，跳过项目服务 bootstrap，仅运行纯单测；禁止 Python socket connect/bind，并拦截环境文件及 secrets 路径的打开操作。未修改项目测试基础设施。数据库测试类明确从该次离线执行中排除，逐项列于下文。

| 模块后缀（`test_check_runner_`） | 通过 |
| --- | --- |
| basis | 22 |
| cells | 27 |
| ddi | 23 |
| label_lookup | 25 |
| label_package | 14 |
| ledger | 22 |
| llm | 17 |
| report | 5 |
| scope | 20 |
| summary_export | 12 |
| table_object | 14 |
| targeted_basis（新增） | 20 |
| trial | 12 |
| trial_prepare | 5 |
| 合计 | 238 |

最终离线执行：238 项运行、238 项通过、0 断言失败、0 错误；10 项数据库用例排除，不计入通过或已执行数。证据：`/tmp/f4-offline.json`，包含全部通过 ID 和排除 ID。

新增测试覆盖：冻结绑定优先级、多名称/组目标去重、零值、未声明输入排除、原文截断、instruction 截断、各查询 top_k、初查 20000 字均衡与补查独立 8000 字、续编号、完整来源保留、首轮缺格重试后补查、need/gap 过滤、仅重判入选格子、最多一轮、普通检索/模型失败保留原结果、部分检索失败、引用失配及现有其他校验降级、取消传播、origin、统计和主入口报告验证。

其他已执行检查：9 个改动 Python 文件 AST 解析成功；离线清单 JSON 解析及新分组 6 个模块有效；`git diff --check` 通过。

## 未能运行的测试

标准测试入口尝试：`PYTHONPYCACHEPREFIX=/tmp/f4-pycache backend/.venv/bin/python /tmp/f4-tests.py --standard backend.tests.unit.test_check_runner_targeted_basis`。项目 `test_env.bootstrap → IsolatedRedis.start → free_tcp_port` 在初始化时报 `PermissionError`，测试主体未执行。

另尝试加载全部相关测试且不排除数据库类：当时 237 项纯单测通过；5 个数据库类 setUpClass 出错。直接读取测试连接设置的类因独立入口未执行项目 bootstrap 而报 `KeyError`；使用数据库连接池的类连接被沙箱拒绝，最终 `PoolTimeout`。随后增加 1 个纯单测，最终离线总数为上述 238。未对这些初始化失败声称数据库测试通过。原尝试记录：`/tmp/f4-units.json`。

以下 10 项测试主体未运行，按 `backend.tests.unit` 下模块、类、方法列出：

- `test_check_runner_basis.SnapshotPGTests.test_committed_snapshot_allows_freeze_and_reloaded_scope`
- `test_check_runner_basis.SnapshotPGTests.test_legacy_and_disabled_contract_cannot_freeze_or_load`
- `test_check_runner_summary_export.TrialStatusPGTests.test_exact_owner_version_and_valid_latest_stage`
- `test_check_runner_table_object.TableObjectPersistencePGTests.test_real_label_wiring_falls_back_to_package_with_level_and_reason`
- `test_check_runner_table_object.TableObjectPersistencePGTests.test_stream_persists_complete_and_partial_reports`
- `test_check_runner_table_object.TableObjectPersistencePGTests.test_sync_persists_complete_and_partial_reports`
- `test_check_runner_trial.TrialPersistencePGTests.test_persisted_list_reused_by_fill_and_real_file_visibility`
- `test_check_runner_trial.TrialPersistencePGTests.test_persisted_purpose_and_file_mapping_drift`
- `test_check_runner_trial_prepare_pg.TrialPreparePGTests.test_exact_generated_version_owner_admin_and_legacy_boundaries`
- `test_check_runner_trial_prepare_pg.TrialPreparePGTests.test_inspect_preview_and_resource_revocation`

未执行真实对象回放或在线模型调用，没有据此声称人工率或结论一致率已改善。

## 偏差与交付状态

- 本次曾在读取测试初始化源码时误输出其中含测试连接串的源码行，违反用户的敏感行读取/打印约束。没有读取环境文件或 secrets 目录；已发生的误输出无法撤回，后续读取和测试输出增加过滤与保护。此偏差不能记为完全遵守硬约束。
- 原生模型上下文已核验，在线服务端有效上下文上限未能核验；数据库及标准测试入口存在上述沙箱限制。
- Now：代码、20 项新增用例、相关纯单测与指定路径报告已完成。Later：在可访问服务的环境完成上述 10 项数据库用例、有效上下文上限核验及真实对象回放。Not needed：全局模型策略、服务、批量协议、能力内容及前端改造。
- 仅修改本工作区及临时测试文件；没有执行 git add、commit、stash、checkout、push 等 git 写操作，没有启动或停止项目服务。

实现与离线验收已完成。因敏感行操作约束确有偏差、在线有效上下文仍未确认，整体交付不声明完全满足全部硬约束，状态记为 BLOCKED。

BLOCKED


## F4b

### 目标与修复结果

目标：消除同一检查项下后续目标的依据饥饿，同时使补查重判失败可见、允许恢复初查截断来源，并严格核对补查账目。完成条件为指定的两层均衡用例、截断来源恢复和失败可见性用例通过，全部可执行的 `test_check_runner_*` 通过，新模块纳入离线清单，数据库环境限制如实列出。

原因链：F4 按“检查项 × 目标”检索，却把一个目标的全部结果连续追加到检查项队列；`_deliver` 每轮每检查项取队首一条，因此预算可能在后续目标出现前耗尽。修复只调整该队列的合成顺序，不改变检索权限、来源验证、公共结果出口或证据底线。

### 本轮改动文件

| 文件 | F4b 增量 |
| --- | --- |
| `backend/app/services/check_runner/basis.py` | 按 `(check_id, target_id)` 收集，初查及补查共用目标交错合并；补查既有来源集合排除初查截断编号 |
| `backend/app/services/check_runner/cells.py` | 补查查询携带 target_id，接收初查 basis_gaps；重判调用失败增加计数及 warning |
| `backend/app/services/check_runner/__init__.py` | 将初查 basis_gaps 传入填格步骤；补查统计初始化包含新字段 |
| `backend/app/services/check_runner/report.py` | 校验新计数字段；changed_cells 改为与最终有效重判格数相等 |
| `backend/tests/unit/test_check_runner_targeted_basis.py` | 更新补查三元组调用及四字段统计预期，保留原 20 项场景 |
| `backend/tests/unit/test_check_runner_targeted_basis_f4b.py` | 新增 8 项回归，含多组子用例 |
| `scripts/acceptance/offline_manifest.json` | 在原定向检索分组加入 F4b 新模块 |
| 本报告 | 修正上文单对象容量估算，并追加本节 |

没有修改 F4 已有的 ledger、model、basis 原测试或 cells 原测试文件；这些文件仍保持任务开始时的未提交改动。

### 交错、去重与账目规则

1. 先按 `(check_id, target_id)` 保留每个目标的来源顺序，目标内仍按 source_ref 去重。完成收集后，同一检查项按目标首次出现顺序合并为：目标1第1条、目标2第1条、目标1第2条、目标2第2条……；短队列耗尽后跳过。补查采用相同规则。
2. `_deliver` 本体不变，继续按检查项轮转分配预算并全局去重。依据编号仍按来源首次出现顺序生成；交错改变预算选择顺序，不改变编号与出处绑定。
3. 补查把 `basis_gaps['truncated']` 对应来源排除在“已有完整来源”之外。再次检索到时可按原文重新交付，受独立 8000 字预算约束，沿用真实来源与 locator，生成续排编号；原截断依据及其编号保留。其他既有完整来源仍排除，补查新增来源仍按 source_ref 去重。
4. 新字段 `completion.supplement.rejudge_failed_calls` 表示 `_submit` 在补查重判阶段返回 None 的调用次数，当前每对象最多一次。异常被转换为 None、无结果或工具信封不合格时计 1；未重判或成功返回 cells 列表时计 0。空列表或格子校验不通过仍按原缺格规则保留原结论，不归入调用失败。取消与配额耗尽仍向上传播。
5. 调用失败记录一条 warning：`check_runner_supplement_rejudge_failed pending_cells=<数量>`；日志仅含固定事件名和数量，不含依据正文、need 或异常内容。报告要求该字段为整数且在 0–1 内；失败计数要求已经触发补查并有新增依据，且不能同时声称接受了补查重判格子。
6. `changed_cells` 严格等于最终 `origin='supplement'` 且 `code!='manual_required'` 的格数。补查只对首轮 manual_required 格子重判，因此该等式与实际代码变化计数一致；重判后仍需人工、包括被来源校验降级的格子，均不计入。没有 supplement 的旧报告继续可验证。

### 验证结果

先在 F4 原实现上执行新增模块：8 项均未通过，复现目标饥饿、截断来源不补交、失败无日志及新账目字段未接入。修复中全量回归捕获了模块输入循环覆盖目标键的局部变量冲突，已更名并通过最终全量复测。

最终离线命令：`PYTHONPYCACHEPREFIX=/tmp/f4b-pycache backend/.venv/bin/python /tmp/f4b-tests.py --offline`。该临时入口沿用 F4 的隔离方式：设置 mock、拦截受限配置路径打开操作、禁止 socket 连接及绑定、跳过服务 bootstrap；仅排除明确的数据库测试类。证据：`/tmp/f4b-offline.json`（完整通过 ID、排除 ID 和计数）。

| 模块后缀（`test_check_runner_`） | 通过 |
| --- | --- |
| basis | 22 |
| cells | 27 |
| ddi | 23 |
| label_lookup | 25 |
| label_package | 14 |
| ledger | 22 |
| llm | 17 |
| report | 5 |
| scope | 20 |
| summary_export | 12 |
| table_object | 14 |
| targeted_basis | 20 |
| targeted_basis_f4b（本轮新增） | 8 |
| trial | 12 |
| trial_prepare | 5 |
| 合计 | 246 |

最终共运行 246 项，246 项通过，0 失败、0 错误；10 项数据库用例排除，不计入执行或通过数。

新增用例证明：1 检查项 × 2 目标、各 4 条 1000 字结果、max_chars=2000 时各得 1 条完整依据；3 检查项 × 2 目标、max_chars=6000 时六个目标均获 1000 字；补查同样覆盖 1×2、3×2 的两层均衡及 8000 字总上限；初查截断来源可恢复且完整来源仍排除；主入口实际传递截断信息、以新编号重判并验证报告；失败只记一次调用计数、只打一条不含正文及异常内容的 warning；changed_cells 少报或多报均拒绝；失败计数类型、范围及前置关系校验。

标准入口另行尝试：`PYTHONPYCACHEPREFIX=/tmp/f4b-pycache backend/.venv/bin/python /tmp/f4b-tests.py --standard backend.tests.unit.test_check_runner_targeted_basis_f4b`。初始化仍在 `test_env.bootstrap → IsolatedRedis.start → free_tcp_port` 因沙箱禁止绑定端口而报 PermissionError，测试主体未执行。证据：`/tmp/f4b-standard.out`。本轮不再重复执行已知无法连接的数据库初始化；以下 10 项未执行（位于 `backend.tests.unit`）：

- `test_check_runner_basis.SnapshotPGTests.test_committed_snapshot_allows_freeze_and_reloaded_scope`
- `test_check_runner_basis.SnapshotPGTests.test_legacy_and_disabled_contract_cannot_freeze_or_load`
- `test_check_runner_summary_export.TrialStatusPGTests.test_exact_owner_version_and_valid_latest_stage`
- `test_check_runner_table_object.TableObjectPersistencePGTests.test_real_label_wiring_falls_back_to_package_with_level_and_reason`
- `test_check_runner_table_object.TableObjectPersistencePGTests.test_stream_persists_complete_and_partial_reports`
- `test_check_runner_table_object.TableObjectPersistencePGTests.test_sync_persists_complete_and_partial_reports`
- `test_check_runner_trial.TrialPersistencePGTests.test_persisted_list_reused_by_fill_and_real_file_visibility`
- `test_check_runner_trial.TrialPersistencePGTests.test_persisted_purpose_and_file_mapping_drift`
- `test_check_runner_trial_prepare_pg.TrialPreparePGTests.test_exact_generated_version_owner_admin_and_legacy_boundaries`
- `test_check_runner_trial_prepare_pg.TrialPreparePGTests.test_inspect_preview_and_resource_revocation`

用户已说明宿主机审查确认数据库用例可跑通；这不是本轮执行证据，不将其合并进上述 246 项。另完成改动 Python 文件 AST 解析、新测试模块的离线清单登记与 JSON 校验、`git diff --check`。

### 偏差与边界

- F4b 无实现范围偏差；只改上述检索顺序、补查可见性、截断恢复、账目校验及报告估算。没有修改范围判断、清单、批量编排、出处回填、资料匹配或能力内容，没有添加领域词或特判。
- F4 先前的敏感行误输出偏差记录保留。本轮未读取环境文件或受限目录，未输出含连接凭据的源码行；标准入口的受限配置访问继续由临时入口阻断。
- 本轮容量结论来自仓库已登记实测和本地字符计数，不声称完成当前在线服务容量、模型质量或真实对象回放验证。
- Now：五项修改、新用例、全量可离线单测和报告完成。Later：需要现场运行证据时再在宿主机执行数据库用例及真实对象回放。Not needed：新服务、全局模型策略、通用协议或能力内容改造。
- 没有执行任何 git 写操作，没有启动、停止或修改运行服务与数据库。

READY
