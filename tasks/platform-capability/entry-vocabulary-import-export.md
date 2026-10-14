# 用药写法词库：导入 / 导出（入口缺口 d）

状态：PARTIAL。实现与本任务回归完成；平台整套与一组既有前端测试未全绿，不能宣称整体验收通过。

## 现状核查

- 工作区：`yxdp2-wt-vocabio`，分支 `feat/entry-vocabio`；基线 `160940d89`。未做 Git 写操作，保留原有 `.codex-out/`。
- 页面 `/vocabulary` 已有医院选择、待审核候选、医院草稿、发布差异核对。没有文件导入导出入口。
- API：`backend/app/api/v1/vocabulary.py`；服务：`vocabulary_admin.py` 和 `terminology_store.py`。医院草稿保存与管理员发布分开；公共基础词库由 seed 维护，只读。
- 后端 `vocabulary_admin.reviewer()` 使用实时用户判定：活跃管理员或标准访问模式下获授权的成员审核药师。普通成员、只读用户、停用用户、chat_first 用户无权进入。前端继续沿用现有页面权限。
- 医院词库是共享配置，没有“个人词库所有者”字段。`updated_by` 是最后修改人，不是资源所有者；指定药师可以编辑自己或其他指定药师修改过的医院草稿。候选资料出处的个人 ACL 是另一层权限，保持现有行为。
- 根因与完成条件：现有手工逐条编辑已具备保存、保护标准含义和版本冲突检查，缺少文件交换入口。本任务补齐导出→上传预览→显式确认→同一保存服务→结果清单，不增加另一套存储或发布机制。

## 实现

- 新增 `vocabulary_io.py`：CSV / xlsx 读写、逐行分类、确认保存；复用现有 openpyxl 依赖，无新生产依赖。
- 新增接口（均使用现有登录、数据库依赖与实时权限判定）：
  - `GET /api/v1/vocabulary/scopes/{scope_id}/export?format=xlsx|csv`。
  - `POST /api/v1/vocabulary/scopes/{scope_id}/import/preview`，multipart 文件。
  - `POST /api/v1/vocabulary/scopes/{scope_id}/import/confirm`，预览版本、原始行及采用导入的冲突行号。
- 导出表头：类别、原始写法、对应含义、含义标识、依据、状态、允许覆盖公共写法。含义标识保持稳定；含义文字与现有界面一致。Excel 带表头批注、“填写说明”和“可选含义”页；CSV 带 UTF-8 BOM，填写说明在界面显示。
- 导入只接受现有频次、途径含义，不能创建新含义。含义文字与标识不一致、类别不一致、标准含义改写、缺依据、文件内重复写法、错误列数等逐行标无效并说明原因。
- 预览不写库。确认时重新计算分类与校验，锁定医院词库，校验 revision；所有有效变更合并后调用 `vocabulary_admin.save()`，保留候选状态同步与原事务。保存异常整笔回滚，不返回虚假成功。
- 新写法标新增；同一写法只改依据等非语义信息标将更新；改变含义、启停或公共覆盖选项标冲突，默认保留，可逐条或批量采用导入。完全相同内容跳过。
- 无效行计失败，保留现有及相同行计跳过；有效行计成功。界面下载失败 CSV（原始字段、文件行号、原因）。导入不会自动发布。
- 上限：2000 数据行、2MB 文件、每格2000字；Excel 解压后上限20MB。超限中文提示拆分。第2行起是数据，预览行号与文件行号一致。
- CSV 公式起始字符加可逆文本转义，xlsx 数据按文本导出；导入不执行 Excel 公式。
- 回导保留原始写法及依据的首尾空格；同一写法的身份仍按现有 match_key 判定，不因文件交换主动改写原字段。
- 新前端组件复用现有 Button、Input、Dialog、Table；仅接入词库页与共享 API 的新增词库函数。没有移动端适配、模型调用、数据库迁移或生产服务改动。

## 暂定口径与偏差

1. **“当前列表筛选范围”**：当前有筛选的是待审核候选列表，包含访问者可见资料出处和次数，不是可回导的词库表。采用所选医院的全部草稿写法（包括停用项），或公共词库全部写法；不受候选审核状态和分页影响。界面明确说明导出范围。
2. **“导入后生效”**：按现有生命周期只保存草稿，仍须管理员核对差异并发布，之后新任务才生效；旧任务不变。
3. **“只读用户可导出”**：现有后端无只读词库访问权限，保持无入口且接口403。公共词库的“只读”描述对象不可编辑，不代表放宽用户角色权限。
4. **“成员本人 / 他人”**：医院草稿没有个人所有权。遵循共享词库编辑权限，两个获授权成员可编辑自己或他人改过的草稿；普通成员不能编辑。候选出处可见性不用于扩大导出范围。
5. **“字段一致”**：沿用界面类别、写法、对应含义、依据、启停状态；增加稳定“含义标识”和“允许覆盖公共写法”列，让文件可以可靠回导并保留原校验语义。
6. **公共词库含义不清项**：导出保留为“含义不清”、空标识；直接导入医院草稿会标无效，需人工选择已存在的确定含义及依据。
7. **混合有效/无效行**：确认后保存有效行；无效行有明确失败清单，冲突未采用的行跳过，不静默覆盖。

## 测试数字

本任务新增测试使用合成数据；测试运行启用mock模式，不调用真实模型。

| 验证 | 已执行结果 |
| --- | --- |
| 全部词库相关后端与 DOM wrapper | 110项通过，0失败，0错误，0跳过 |
| 新增 PG + DOM wrapper（包含在上行） | 9项PG + 1项DOM调用；DOM实际7个场景通过 |
| 原样回导修正后的定向收尾 | 新增组10项 + 既有API S5 12项，共22项通过，0失败、0错误、0跳过 |
| 原有词库 S5 Vitest | 6项通过 |
| 共享 API 的另一个既有 Vitest 文件 | 固定流程只读测试7项：1通过、6失败 |
| 基线复现 | 未改动的160940d89完整frontend快照复跑：同样1通过、6失败 |
| tsc | 通过，无类型错误 |
| diff / manifest | 无空白错误；原143组顺序与值完整保留，仅末尾追加1组 |
| 共享API引用tsx文件 | 116个文件：115直接通过；AnnotationList需Python包装器注入合成projection，正确调用后2个DOM用例通过 |
| 平台离线初轮 | 执行3068项，5失败、0错误、0跳过，1892.245秒；失败不能抹去 |
| 平台5个失败项集中复跑 | 4通过，1失败；OCR并发峰值仍为2而非3，0错误、0跳过 |

- 后端：新增 PostgreSQL 文件交换回归9项，覆盖管理员、两个获授权成员本人/他人、普通成员、只读角色及实时权限撤销、预览不写入、冲突选择、标准含义保护、重复/错列/标签不符、文件边界、CSV/xlsx 往返、CAS 和事务失败。
- 前端：新增实际 DOM 验收7个场景，由1个 Python 验收测试调用；已有词库 Vitest 6项。
- 完整词库相关模块：API S5、存储 S2、词库 S1/S6、收集 S4、matcher v2 与本任务测试。
- 共用 API 直接引用测试：已检索到118个前端测试文件，按现有 tsx 或 Vitest 执行方式逐一运行。
- tsc：`--noEmit --incremental false`。
- 平台离线验收：现有脚本、manifest 原有内容保持，只在末尾追加新测试组，要求零跳过。
- 隔离方式：独立 PG 进程被沙箱共享内存限制拒绝；转用现有 PostgreSQL 上全新专用 `*_test` 数据库及各测试的随机 schema。不访问业务数据库、不重启服务；Redis 与文件存储按现有测试 bootstrap 隔离。未使用本机3000/8000。
- 测试依赖：工作区原有 frontend/node_modules 指向主仓已装依赖；工作区缺少 agent-runtime/node_modules，补同样的只读依赖链接后，其缺 ajv 的离线用例单独复跑通过。Vitest/Prettier仅安装在 `/tmp/vocabio-test-tools`，没有修改主仓、生产依赖清单或lockfile。

## 界面验收要点（供 Claude 浏览器走查）

1. 以管理员进入 `/vocabulary`，选择医院；医院选择区域出现导出Excel、导出CSV、导入词库。公共词库只显示两种导出，来源医院不明不显示文件操作。
2. 用空医院先导出Excel；检查“词库”表头、填写说明、可选含义。新增合成写法“院频甲”，含义每日两次 / bid，依据“合成院内核对”，状态已启用、覆盖否。
3. 上传：见新增预览；确认前刷新或关闭窗口后，草稿不变。再次上传确认，见成功1行、跳过0、失败0；完成后草稿出现新写法，发布版本保持不变。
4. 改同一写法含义为每日一次 / qd，上传显示冲突及现有/导入的含义、依据、启停、覆盖选项。默认保留；分别验证单行采用、批量采用、批量保留。
5. 混入标准写法 bid→qd、空依据、重复词、含义文字/标识不符、错误列数。每行显示原因；确认后数量之和等于数据行数，失败清单下载正常，有效行保存。
6. 仅改依据显示将更新；完全相同文件回导全部跳过，不增加草稿版本。CSV 与 Excel 中文、停用项、带引号/公式起始字符的合成写法往返正常。
7. 上传超过2MB或2000行、错误后缀、错误表头、损坏Excel、非UTF-8 CSV，有明确中文错误，不出现虚假成功。
8. 开两个页面；一个页面预览，另一个保存草稿，前者确认出现版本冲突，要求关闭、刷新、重新上传。确认请求失败时仍保留待核对状态，不出现成功结果。
9. 指定药师可以导入导出、改医院草稿，仍无发布/医院登记权限。普通成员和只读用户页面没有导入导出按钮；直接API拒绝；撤销指定药师资格后请求也拒绝。
10. 桌面核查导入弹窗滚动、表格列、现有/导入内容和错误文案；自动DOM不等同于真实浏览器视觉验收。本任务未启动网页服务，浏览器走查由Claude完成。

## 交付边界

Now：上述导入导出闭环及验证。Later：真实浏览器视觉走查、由Claude提交合并。Not needed：候选出处批量导出、自动发布、新概念/个人词库、异步导入任务、移动端适配、真实模型验收。没有 commit、push、merge、SSH 或本机服务重启。

## 已确认的既有验证缺口

`frontend/tests/fixed-workflow-readonly.vitest.jsx` 的6项失败均为 `useAuth must be used within AuthProvider`，发生在未改动的 `GeneralWorkflowV2EditorPage`。使用相同临时Vitest配置、基线完整frontend快照及相同依赖复现同样失败。该文件没有提供登录上下文，不能计为通过。未修改流程编辑生产代码或该测试；本次共享API只增加词库函数，没有更改原有函数行为。此缺口不归本任务，但用户要求全部引用测试，因此总体保留PARTIAL。

`AnnotationList.dom.test.tsx` 直接执行缺少 `ANNOTATION_TEST_PROJECTION`，不是组件失败。改用现有 `test_authoring_annotation_user_facing.UserFacingAnnotationDOMTests` 包装器生成并传入宿主projection后通过；随同其10项unit及平台失败的一个逐对象用例单独复跑，共12项通过。没有给原测试添加假数据或修改代码。

平台整套运行中 `test_bound_guidelines_pass_all_children_and_parent_adoption` 失败，同一个测试单独重跑通过。不能据此宣称整套已通过，保持问题范围独立。

`test_child_claim_lock_allows_qa_receipt_foreign_key` 同样单独复跑通过。`test_node_consumer_contract_for_table_paragraph_and_heading` 首次因工作区缺少 Agent Runtime 的 ajv 依赖失败；补工作区的现成依赖链接后单独复跑通过。这些补跑不能替代整套原结果。

平台初轮5个失败记录：

| 用例 | 原结果原因 |
| --- | --- |
| FanoutEntriesPG.test_bound_guidelines_pass_all_children_and_parent_adoption | PG连接数已满，提交对数8而非12 |
| ObjectSQLIsolationPG.test_child_claim_lock_allows_qa_receipt_foreign_key | PG连接数已满，提交对数0而非12 |
| UnknownObjectFailuresPG.test_model_can_correct_tool_parameters_in_same_child（tool_cursor子用例） | PG连接数已满，提交对数4而非12 |
| RecognitionPolicyContractTests.test_node_consumer_contract_for_table_paragraph_and_heading | 工作区缺少ajv依赖 |
| OcrBoundedConcurrencyTests.test_bound_order_and_monotonic_progress_with_out_of_order_completion | 实测并发峰值2，期望3 |

本次没有改变数据库连接上限、OCR策略或上述非词库代码。初轮全量测试在收尾改动前已载入测试模块，其词库组为8项PG+1项DOM；最终新增组为9项PG+1项DOM，并与原API S5合计22项重新跑通。应在后续整合阶段用最终代码和合适的隔离测试环境重新完成全量验收，不能把定向复跑称为完整平台通过。

整套结束后将5个失败项集中重跑：4项通过，OCR仍是峰值2而非期望3，耗时18.250秒。仍未通过的两组是OCR并发测试和已在基线复现的固定流程登录上下文测试；前者不在本任务的代码范围，未擅自改变OCR或测试断言。由整合/CI任务处理全局验证缺口后，再进行全量复核。

验证日志位于 `/tmp/vocabio-related-verified.log`、`/tmp/vocabio-closure-verified.log`、`/tmp/vocabio-tsc-final-exact.log`、`/tmp/vocabio-api-consumer-summary.json`、`/tmp/vocabio-vitest-final.log`、`/tmp/vocabio-baseline-fixed-workflow.log`、`/tmp/vocabio-acceptance.log`、`/tmp/vocabio-platform-five-retry.log`。临时测试工具配置和基线快照保留在/tmp，未提交到仓库。
