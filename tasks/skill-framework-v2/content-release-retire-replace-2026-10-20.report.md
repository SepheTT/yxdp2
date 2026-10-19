# 内容发布：确认下线与取代已有能力

基线：当前分支 `feat/content-release-retire-replace`，本地 HEAD 与本地 `origin/main` 均为 `35d8dff529209561800a1172cd1c92cde0eaec83`；未联网 fetch，未进行任何 Git 写操作。

目标：目标管理员能确认完整下线集合，并可让包内能力取代本机同类能力；缺少确认、集合不一致、存在阻断或取代对象非法时拒绝。激活失败不得留下旧能力被归档的半完成状态；既有恢复链能恢复被取代者。

## 实现

- 预检返回 `removals`（名称、类型、逐项原因）和 `replacement_candidates`，覆盖技能、流程、知识下线；技能和流程提供同类取代选择。
- 安装、激活都重新计算完整待下线集合。缺少确认返回 `managed_asset_removal_confirmation_required`，集合不等或重复返回 `managed_asset_removal_confirmation_mismatch`，存在阻断返回 `managed_asset_removal_blocked`。
- 管理员决定保存为目标部署的 `target_decisions`，刷新和重试可继续使用；显式空列表/空映射不会被当成“未传”。未传新参数且没有待下线项时保持原行为。
- 取代校验拒绝不存在、已归档、本包内、类型不符和一对多歧义；在管旧能力必须同时属于本次确认下线集合，其他环境的在管对象不能借取代绕过管理边界。
- 全部新能力发布成功后，调用现有 `archive_skill`，同事务写入取代指向与发布原因。普通下线继续原路径；已被 lifecycle 归档的取代者跳过重复的直接归档和取消发布 SQL。
- lifecycle 增加调用方控制提交和归档前状态快照。失败由事务回滚；发布恢复与恢复证据对账复用 `restore_skill`，恢复原状态及归档时改变的市场入口、定时任务。完整数据库恢复已还原时幂等跳过，取代关系漂移则拒绝恢复。
- 激活回执记录下线键及新旧能力关系；未改 manifest 或打包侧。恢复交接携带目标侧生命周期快照，并纳入既有交接哈希。
- 同批下线的旧流程和子能力不互相阻断；真正的包外使用、复用资产仍阻断。

## 文件清单（每文件一句话）

| 文件 | 修改 |
| --- | --- |
| `backend/app/services/content_deployment_service.py` | 接入预检清单、精确确认、取代校验、同事务归档、回执与恢复，并删除一刀切分支。 |
| `backend/app/services/skill_lifecycle_service.py` | 为现有归档/撤销增加事务控制、草稿取代及精确生命周期恢复。 |
| `backend/app/api/v1/skill_assets.py` | 安装和可选激活请求体接收并传递目标管理员决定。 |
| `frontend/src/lib/api.ts` | 同步清单、候选、决定类型与安装/激活请求参数。 |
| `frontend/src/app/(admin)/skill-assets/page.tsx` | 接入选择组件、全部确认门槛及刷新后恢复选择。 |
| `frontend/src/components/content-release/ContentTargetDecisions.tsx` | 展示逐项下线确认、阻断原因及默认不选的同类取代下拉框。 |
| `backend/tests/unit/test_content_retire_replace.py` | 覆盖决策、入口接线、基线规则、激活原子性、普通下线及取代恢复。 |
| `backend/tests/unit/test_content_deployment_service.py` | 给原安装重试测试补齐真实部署标识，继续验证旧行为。 |
| `backend/tests/unit/test_content_general_install.py` | 将旧一刀切断言改成复用资产的实际安全阻断断言。 |
| `frontend/src/components/content-release/ContentRetireReplace.dom.test.tsx` | 验证勾选门槛、阻断、同类选择、安装/激活参数及刷新恢复。 |
| `frontend/package.json` | 新增 `test:content-release`，同时运行原页面与新增页面用例。 |
| `scripts/acceptance/offline_manifest.json` | 登记“内容发布目标机确认下线与取代”后端测试组。 |
| `scripts/acceptance/run_content_retire_offline.py` | 提供不启动服务、不读本地密钥配置、不联网且不打印断言操作数的三组单测入口。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 追加本次删除和保留的代码及原因。 |
| 本报告 | 记录实际验证、环境标识与知识复用结论，以及未覆盖边界。 |

## 实际验证

以下后端命令均在工作区根目录运行，使用 `PYTHONPATH=backend:.`，没有运行主仓代码；测试入口直接加载三个纯单测文件，绕过会启动数据库/隔离 Redis 的常规测试引导，并禁止网络及本地密钥文件读取。

| 命令 | 实际结果 |
| --- | --- |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/relretire-pycache backend/.venv/bin/python scripts/acceptance/run_content_retire_offline.py` | 55 项通过，0 失败，0 错误，0 跳过。 |
| `cd frontend` 后执行 `npm run test:content-release`（内部为 `node --import tsx --test --test-reporter=tap` 加两个页面测试文件） | 19 项通过，0 失败，0 跳过。 |
| `cd frontend` 后执行 `./node_modules/.bin/tsc --noEmit --incremental false` | 0 个 TypeScript 错误。 |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/relretire-pycache backend/.venv/bin/python -m py_compile backend/app/services/content_deployment_service.py backend/app/services/skill_lifecycle_service.py backend/app/api/v1/skill_assets.py backend/tests/unit/test_content_retire_replace.py scripts/acceptance/run_content_retire_offline.py` | 5 个文件编译通过。 |
| `git diff --check` | 通过。 |

事务测试使用 SQLite 内存库执行共享 SQL 子集，仅适配参数占位符和行锁语法；真正运行 lifecycle 写入、事务回滚和数据库备份恢复，发布验证/模型/启用后检查用替身。这证明服务编排和事务恢复，不证明 PostgreSQL 方言、院内发布门禁或真实模型效果。

本机 `127.0.0.1:5432` 的只读连通探测得到 `PermissionError`。未运行 `test_content_general_install.GeneralInstallPGTests`、`test_content_general_lifecycle.GeneralLifecyclePGTests` 等 PostgreSQL 集成用例，未启动 Redis/数据库/应用，未连接远程机器。没有把这些未执行项计为通过。

## 环境标识结论（未改代码）

`create_content_release` 按目标环境标识查找 `is_receipt_head`，所以独立新标识可得到无 base 的全新基线包。目标没有 current state 且包没有 base 时，预检不触发两条基线错误；没有 current state 却声明增量 base 会触发 `deployment_base_missing`，已有 current state 却导入无 base 包会触发 `fresh_baseline_requires_empty_target`。因此“改独立标识 + 全新基线包”在代码上可行，仍须满足原有构建身份、资料策略和资产冲突等检查。本次未读取目标数据库，目标为空的事实采用任务提供的只读核实结果。

## 知识重复调查（未改代码）

- 普通能力包的上传知识路径会启用 `_general_document_candidate`：首先按原文件 SHA256 查询，而非按标题或来源渠道；普通资料库上传的文件也可成为候选。
- 文件须有效、为 system 范围，且本地实际文件哈希一致。个人/非 system 文件不会被提升为系统共享资料。
- 已有知识文档还须是未归档的 system/system 文档，并精确匹配 `doc_title`、`doc_type`、`version_label`、`effective_date`；多个匹配文档报复用歧义，失败索引报错。只有同名但哈希不同不会复用；哈希相同而语义元数据不同也不会直接复用已有文档。
- 找到候选时记录 `reused=true`、`owned_by_deployment=false`；索引准备完成则无需重建，尚未完成则继续确保索引。原文件没有知识文档时可基于该文件创建系统知识文档。
- `_unmanaged_collision` 检查目标已有的原始文档/蒸馏文档 ID 或技能 code，不是按标题/哈希做去重；同 key 的非在管资产仍会先被拒绝。
- 最小建议：先对齐同一指南的文件内容和上述四项元数据、保持系统可见性，现有路径即可复用；若还需要处理相同 key 或元数据差异，另行增加目标管理员明确选择已有文档的预检机制，不用标题模糊匹配，也不自动放宽个人资料边界。本任务未改知识导入。

## 反例、保留边界与未做事项

- 现有 lifecycle 仅允许已发布能力归档且会自行提交；已在其原函数增加显式选项，支持本任务的非归档草稿目标，并让内容发布控制事务；原调用者默认行为不变。
- 运行记录和旧目标的对话自动选用设置未迁移；未找到现成的自动选用复制函数。需要纠正“一律重新开启”的假设：发布包现有内容字段包含 `default_agent_auto_select_enabled`，新版本本身可能已在包中开启。本次不改包格式或该字段导入规则；管理员应核对新版本开关，关闭时重新开启。
- 既有技能名称/code 冲突检查仍有效；取代不会绕过同名/同 code 的非在管资产冲突。若将来要让这种冲突也直接安装，须另行处理身份/名称分配，不应借取代校验静默覆盖。
- 既有恢复交接依赖可恢复的完整备份及上一份发布回执锚点；普通下线依靠完整数据库恢复还原。没有上一份发布状态的首次基线，不具备现有增量恢复交接锚点，本次没有新增“空目标状态恢复协议”或一键回滚入口。首次基线仍应由运维保留部署前完整备份；真实宿主机恢复及恢复回执闭环需单独验证。
- Now：本次管理员确认、取代与既有恢复接线完成并通过离线验证。Later：可访问 PostgreSQL 后运行现有集成用例，再由目标机管理员进行真实包导入及宿主机恢复演练。Not needed：业务规则、环境配置修改、知识导入算法、运行记录迁移和新回滚协议。


## 补修

2026-10-20，在本工作区已有未提交实现之上继续修改；未回退既有改动，未执行任何 Git 写操作。

### 完成条件与实际行为

- 取代与下线共用 `_skill_reference_blocker` 查询已发布、未归档能力的编译定义引用，覆盖在管和不在管目标；引用者属于本包、同批下线或同批取代时排除，其余拒绝安装/激活。`consumer_keys` 同时给名称与编码，错误详情给出“谁还在使用谁”和一起取代/下线的处理方式。
- 预检在下线条目上展示引用阻断；此类可通过后续取代选择解决的阻断不再直接把整份预检标为失败。前端只在全部引用者都选为同批取代对象时解除对应条目的勾选限制，取消选择即重新阻断；安装/激活仍重新查库校验。
- 确认缺失或集合不一致的错误携带最新 `removals`（包括空清单和逐项阻断）；前端替换旧清单、清空全部勾选、保留取代选择，管理员可直接重新确认后提交。第二次激活校验发现变化时也返回确认错误，不进入正式发布恢复分支。
- 旧在途部署缺少 `removals` 时保留“未检查”语义，页面提示并提供“重新预检下线清单”入口；复用原预检接口补查清单和取代候选，保留安装阶段、维护窗口、备份信息及已完成验证，不新增端点或重装资产。
- 页面直接显示后端结构化错误的中文详情；同时覆盖后端实际 `ready_to_activate` 的第 4 步，避免激活按钮已出现而下线勾选入口不可见。
- 激活接口把当前管理员传到归档调用，`archived_by` 记录执行激活者；直接调用服务而未传管理员时保留原创建者/system 兜底。

### 本轮修改文件（每文件一句话）

| 文件 | 本轮修改 |
| --- | --- |
| `backend/app/services/content_deployment_service.py` | 抽出共用引用查询，补齐取代检查、最新清单错误、旧部署补预检、确认失败保留阶段及激活者归档署名。 |
| `backend/app/services/content_release_contract.py` | 给内容发布错误增加可选的最新下线清单，未传时保持原错误字段不变。 |
| `backend/app/api/v1/skill_assets.py` | 激活接口传递当前管理员身份。 |
| `frontend/src/lib/api.ts` | 区分未预检清单与已检查空清单，并补充引用者展示和判断所需类型。 |
| `frontend/src/app/(admin)/skill-assets/page.tsx` | 展示后端中文原因、刷新变化清单并清空勾选，提供旧部署重新预检入口及实际激活步骤的确认组件。 |
| `frontend/src/components/content-release/ContentTargetDecisions.tsx` | 同批取代全部引用者后解除引用阻断，取消选择后恢复阻断。 |
| `backend/tests/unit/test_content_retire_replace.py` | 增加真实内存 SQL 引用检查、清单变化与空清单、旧部署保留阶段、HTTP 错误载荷及激活署名测试。 |
| `frontend/src/components/content-release/ContentRetireReplace.dom.test.tsx` | 增加结构化失败原因、清单更新清勾、旧部署重新预检、联合取代和实际第 4 步交互测试。 |
| `frontend/src/components/content-release/ContentReleasePage.dom.test.tsx` | 给现行部署测试夹具显式标注已经检查且无下线项，区别于升级前缺字段的旧部署。 |
| `scripts/acceptance/run_content_retire_offline.py` | 在安全离线入口加入本轮修改所涉及的错误契约原有测试。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 追加本轮删除的旧分支及保留边界。 |
| 本报告 | 追加本轮实现、实测命令和未验证边界。 |

新增用例仍在已登记的 `tests.unit.test_content_retire_replace` 模块和 `ContentRetireReplace.dom.test.tsx` 内，分别由 `scripts/acceptance/offline_manifest.json` 的“内容发布目标机确认下线与取代”组和 `frontend/package.json` 的 `test:content-release` 脚本执行，无需重复登记。

### 本轮实际验证

后端命令全部从本工作区根目录执行；后端安全入口拒绝网络和本地密钥文件读取，失败时只输出用例 ID 与异常类型，前端测试输出只保留计数和失败用例名，不输出断言操作数。

| 命令 | 实际结果 |
| --- | --- |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/relretire-pycache backend/.venv/bin/python scripts/acceptance/run_content_retire_offline.py` | 最终 76 项通过，0 失败、0 错误、0 跳过；含新增 15 项后端测试和额外纳入的 6 项原错误契约测试。 |
| `cd frontend` 后执行 `npm run test:content-release`（输出经计数过滤） | 最终 28 项通过，0 失败、0 跳过；本轮新增 9 项 DOM 测试。 |
| `cd frontend` 后执行 `./node_modules/.bin/tsc --noEmit --incremental false` | 通过，0 个 TypeScript 错误。 |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/relretire-pycache backend/.venv/bin/python -m py_compile backend/app/services/content_deployment_service.py backend/app/services/content_release_contract.py backend/app/api/v1/skill_assets.py backend/tests/unit/test_content_retire_replace.py scripts/acceptance/run_content_retire_offline.py` | 5 个文件编译通过。 |
| `git diff --check` | 通过。 |

本轮仅探测本机 `127.0.0.1:5432` 与 `127.0.0.1:6379` 的连接权限，均返回 `PermissionError`，未运行 PostgreSQL/Redis 集成测试，未启动任何服务，未连接目标机。SQL 引用测试使用 SQLite 内存库执行现有共享查询；候选枚举的 PostgreSQL LATERAL 查询使用替身，因此不把内存测试计为 PostgreSQL 方言或真实部署通过。DOM 测试不代表浏览器实机验收。

Now：三项补修及相应离线验证完成。Later：在允许访问数据库的环境运行 PostgreSQL 集成用例，再由目标管理员验证真实包及在途部署。Not needed：业务规则、模型/端点配置、包格式、运行记录迁移、新服务或新恢复协议。本轮继续沿用现有编译 JSON 的 LIKE 引用查询，没有扩大为新的依赖解析机制，也没有迁移既有部署数据。
