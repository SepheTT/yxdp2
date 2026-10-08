# PPI 普通技能与通用表格路线验收

状态：**BLOCKED — #782/#783已部署，正式改造意图继承、单对象发布与自动批量草稿均已通过；第3轮发现表格逐项提交历史被改写为空行，通用修复及必需离线验收已完成，待用户合并部署后真实复跑。** 最新情况见末尾“第 3 轮结果”；前文保留历轮记录。

## 冻结目标与边界

- 普通、药师可编辑的单处方技能；业务判断仅在技能文字里。逐项结果采用 `frozen_table_items_v1` / `check_items/v1`；批量使用 `user_table_review/v1`，调用同一已发布单对象版本。
- 新50：45张明确问题中判合理的数量为0；需人工不超过10/50；技术失败另列，不能算零漏判的成功样本。旧60：一致尽量达到50/60，需人工不超过12/60，合理被判不合理尽量为0。
- 依据必须来自本次实际交付的处方对象与绑定参考资料；无依据不硬判。机构口径优先级属于技能内容，不能冒充资料原文。非硬判范围：资料未覆盖、相关临床背景确有缺口、慎用场景。仅点评PPI，不评价其他药物方案完整性。
- 不导入、调用旧PPI固定流程。`content.v10.json` 仅作文字口径参考。未修改主目录、环境变量配置或运行服务；未直接写数据库行；未commit/push/SSH。
- 单次运行超过20分钟通过平台取消；不得将取消/技术失败冒充需人工的成功报告。

## 现场平台事实与接线

工作分支：`feat/ppi-general-path`，起始HEAD `0f2685a4e3ce68471418587a6be4cc54c1b0db1b`。本机主目录HEAD `24b26b20651ae25e9eecaf9ed6f141b472fc0a11`。工作区领先本机运行代码的#776/#777不能视为已部署。

已阅读 `AGENTS.md`、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`、能力来源索引和最高优先级开发指南。任务已明确授权普通技能/逐项结果/通用批量的接线与本机创建、运行、发布；据此展示具体方案后继续，不重复索要同一授权。

实时查询：products、method-types、capabilities、skills、packages、kb documents/bindings、rule collections、general-authoring brief-options/readiness。表格入口可用，authoring route为`qwen3.8-27b`。旧PPI产品记录仍存在于产品库存，但本任务不选择它们。

复用：药师版v3文字、8份已有KB资料、普通host-tool runtime、逐项合同、自动批量草稿。新建：本次普通技能资产。无需新增业务runtime、规则引擎或PPI平台代码；临床case preset为N/A，本任务走文字对象而非临床PDF工作流。

现场owner：

- `skill_brief.py:build_table_reviewer_candidate`：单对象技能及检查声明。
- `general_authoring_session_service.py:confirm_brief`：整理清单、人工编辑、确认与生成。
- `general_authoring_service.py:_draft_skill_config`：`frozen_table_items_v1`配置。
- `check_items_contract.py:table_host_input/bind_table_input`：冻结输入文字或批量表格对象并绑定对象原文。
- `check_items_contract.py`与`tool_runtime/table_rows_tool.py`：逐项身份、原文依据校验与保存。
- `authoring_table_batch_service.py:materialize_table_batch_after_publish`：单对象发布后创建引用精确版本的通用批量草稿。
- `user_table_review.py:definition`：普通V2逐对象调用与通用结果汇总。

## 本轮资产与检查清单

创建会话：`gas_b3ddb98963b146728711a07a2790061c`。

单对象skill：`3bf06e57-fdab-41a1-9e67-190650b90d08`，名称“PPI处方点评（通用逐项版）”。草稿版本：`fcfa29f5-04a0-4143-ae27-d7d131c21779`，label=`package-20261008035130`。当前未发布，不是最终验收版本。`runtime_mode=deep_agent`、`execution_protocol=tool_runtime_v1`、`skill_config.table_review_contract=frozen_table_items_v1`。API回读确认8份reference绑定。

| ID | 检查项 |
|---|---|
| check_1 | 适应证（含治疗与预防指征） |
| check_2 | 重复用药 |
| check_3 | 剂量和频次 |
| check_4 | 疗程与数量/供药天数 |
| check_5 | 给药途径和剂型（含注射配液） |
| check_6 | 服用方法 |
| check_7 | 特殊人群和特殊病理状态 |
| check_8 | 禁忌和药物相互作用 |

每项声明保留药师版对应需求的逐字`source_quote`；问题须对象与参考原文，未见可疑/不适用须对象原文。未检查/待人工不折算合理。

## 入口步骤实测

1. 需求卡创建HTTP 200，8份资料均readable/searchable，platform_gaps为空。
2. “整理检查清单”真实模型调用68秒后HTTP 422：`No JSON object found: line 1 column 1 (char 0)`。本机owner仍用完整`GeneralAuthoringModelDraft`提取清单，不能把此步骤记为通过。
3. 使用正式`PUT /general-authoring/sessions/{id}/brief`填入用户已有8项清单；确认/生成HTTP 200，静态blocking为空。没有跳过逐项声明、确认或apply校验。
4. 核对并修改草稿展示名称，所有专业需求仍保留；apply HTTP 200，创建未发布普通技能。
5. 生产`POST /skill-runs`对未发布草稿返回409 `skill_not_active_published`：属于入口用法，改用Studio正式preview-stream试跑，不降低发布门。
6. 旧60第1张发布前试跑：`ae71c02b-fc2c-4187-a3c2-f14a2d9d3315`，运行411477毫秒后failed，错误`check_items_host_submission_required`。未生成可接受的最终逐项报告。属于技术失败，不能计作需人工或临床分歧。没有发布单对象，也没有触发自动批量草稿。

## 迭代与成绩

本轮尚未完成新50/旧60全量，暂不计算一致率、漏判率或人工率。历史v1–v3结果来自用户给出的夜间报告，不计作本轮逐项合同成绩。v1本轮基线沿用药师版v3，删去自由文本输出要求，改由平台逐项提交；没有依据新50标签调优。

| 本轮版本/迭代 | 内容变化 | 新50 | 旧60 | 判断 |
|---|---|---|---|---|
| 通用逐项草稿v1（上述精确版本） | 保留药师版v3业务文字，采用平台8项逐项合同 | 0/50执行 | 第1张技术失败，其余59张未执行 | 无可接受临床结果，停止扩大运行 |
| 技能内容后续迭代 | 尚未进行 | 未执行 | 未执行 | 先部署通用修复；不针对个别处方加规则 |

本轮没有可作逐张临床对比的最终结果，因此没有编造110张分歧说明或成绩，也没有生成对比Excel。续跑时新50必须先作为主验收，分别列明：预期、总体结论、逐项代码、漏判/误判/人工、技术状态、run_id与依据缺口；旧60标签分歧逐张解释，不以技术失败充当合理或人工。

新50预期文件标记`synthetic=true`、`not_for_clinical_use=true`，50张/162药品行；旧60标签明确注明“Claude暂定判定，非临床金标准”。按这些预期验收不能冒称完成药师签认的临床金标准验证。旧60逐张分歧仍须结合机构口径而非追求标签拟合。

## 平台缺陷与验证状态

- 已复现通用清单整理缺陷。已有#776修复（专用`TableChecksOrganizeOutput`，宿主分配ID及依据角色）在当前分支，但未部署。因正式清单编辑API可继续，本轮暂不重写该修复。
- 首个实际`append_table_rows`回执已保存8项、remaining_pairs=0，随后发生空提交和重复修改：共18次实际保存调用，原先的文档摘录提醒仍要求继续读、交行，重复结果冲突进一步降为人工，最终耗尽输入预算。
- 只读核对持久化输入与签封摘要：签封绑定了格式化的input_text，而外层出口要求inputs_json完整记录（input_text/input_files/options）。模型调用成功和保存8行都不证明最终结果通过；外层拒绝是正确的安全行为。

本次最小通用修复（没有PPI业务代码）：

| 文件 | 改动及原因 |
|---|---|
| `backend/app/services/deep_agent_tool_runtime_service.py` | 普通表格逐项结果采用已有submission_input读取完整持久化输入，与外层校验签封一致；不放宽签名或依据门 |
| `backend/app/services/structured_table_result_service.py` | 仅table_objects逐项合同不再受文档摘录“连续两读必须提交”限制；提醒报告尚余检查项，全部保存后仅结束确认；保留原有时间/输入/尝试预算、重复冲突及其他runtime行为 |
| `backend/app/services/tool_runtime/table_rows_tool.py` | 仅table_objects工具说明改为固定检查清单提交；未见可疑的依据要求与既有合同一致，问题仍须对象和参考原文 |
| `backend/tests/unit/test_table_check_items.py` | 新增3项回归：两读不强迫定稿、齐项后提示结束、展示文本与持久化记录不同仍可通过外层签封；使用合成输入和mock模型 |
| `backend/tests/unit/test_patient_record_api.py` | 总验收实测清理schema耗尽共享锁；仅将测试夹具清理改为逐表自动提交释放锁，再删除schema，不改PostgreSQL配置或业务运行 |

| 已执行检查 | 结果 |
|---|---|
| 新增回归，修复前 | 3项，3失败；0.867秒 |
| `tests.unit.test_table_check_items`，修复后 | 23项全部通过，0跳过；6.063秒 |
| `scripts/acceptance/run_platform_acceptance.sh` 首次 | 861项，0失败、1错误、0跳过；177.284秒；错误为测试schema清理共享锁耗尽 |
| 同一平台验收，清理修复后 | 861项全部通过，0失败/错误/跳过；170.081秒；退出码0 |
| `scripts/test-all.sh` 后端 | 收集13588项，13474通过、114跳过、0失败/错误；702.841秒；退出码0 |
| `scripts/test-all.sh` HMAC代理 | 3项全部通过；0.11秒；整套脚本退出码0 |
| `git diff --check` | 通过 |

114项跳过由现有默认门控制，包括独立PG额外opt-in、私有历史资料/真实病历夹具、已退役入口、Docker或OS进程元数据条件、Node独立投影器；没有为本任务新增skip或修改门控。不能把13588项说成全部实际执行通过。逐项原因计数、代码SHA256、日志SHA256和脱敏现场失败证据见`ppi-general-path.validation.json`。

两套脚本均在本工作区执行，Python借用主目录已有venv，不改其文件；前端依赖为用户指定的`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`。独立数据库`ppi_general_20261008_1210_test`已在全部测试完成后删除，核对pg_database不存在且连接数为0；没有使用或删除本机业务库。临时登录token也已清除。离线通过不能替代真实模型重跑。

修复仍为本分支未提交改动；未stage、commit、push或部署。原有无关`.codex-out/`保留。主目录HEAD复核仍为`24b26b20651ae25e9eecaf9ed6f141b472fc0a11`。

## 导出/导入能力查证与迁移方案

只查本机，不连接中间机。尚无最终版本，以下为迁移路径准备，不是已交付可部署包。

| 路径 | 现场依据 | 本任务适用性 |
|---|---|---|
| SKILL.md导出 | `GET /skills/{id}/export?version_id=...`；药师v3及本轮草稿均HTTP 200 | 可保存正文，不能单独保全逐项合同、工具声明和KB绑定 |
| portable package | 药师v3和本轮通用逐项草稿 `GET /skills/{id}/versions/{v}/portable-package`均实测HTTP 422：缺`section_schema`；owner是clinical_method_bundle导出器 | 不能据此宣称普通工具技能可完整迁移；不补伪临床schema |
| skill asset export/import | `_build_skill_asset_files`首先调用同一个portable导出器，然后附KB原文件 | 同样依赖临床portable字段，不作为当前普通技能方案 |
| content deployment | 实时candidates：临床技能0、Workflow V2 0、上传知识48；8份资料均在候选内 | 可封装资料；普通prompt/deep_agent技能未列入支持family，任意新增批量技能不在V1允许清单。不能用它自动迁移整个技能闭包 |

最小可执行路径：资料原文件与身份清单 + 正式authoring API重建单对象，随后自动重建通用批量。不扩展内容部署协议。

需要保存到非仓库交付目录的文件：最终`SKILL.md`、确认需求卡（raw_text/choices/table_checks）、最终authoring candidate（完整skill_spec与bundle_files）、最终skill/version API快照、8份PDF原文件、reference identity清单（源doc_id/file_id/标题/类型/版本/SHA256/大小/reference角色）、逐项和批量试跑结果、源/目标身份映射。不得含真实患者样本、凭据、.env、主机绝对bundle路径或旧PPI固定流程。

源端执行：

1. `GET /skills/{skill_id}/versions`选取最终精确版本；`GET /skills/{skill_id}/export?version_id={version_id}`保存正文，另保存确认需求卡与candidate的完整结果合同/工具声明。
2. `GET /skills/{skill_id}/kb-bindings`确认正好8份启用reference；逐份`GET /kb/documents/{doc_id}/download`取原文件并计算SHA256。本轮8份下载均200，源身份与hash见同目录`ppi-general-path.references.json`；它只含资料元数据，不含患者数据。

目标端由操作者执行（本轮不调用）：

3. 使用目标环境正式登录得到token。`POST /kb/documents` multipart `files`上传8份资料，逐份保留`doc_type/version_label`；等待`GET /kb/documents`索引成功、可检索。按文件SHA256、标题与版本核对建立源doc_id/file_id→目标doc_id/file_id映射，不能直接沿用旧UUID。
4. 所有路径加`/api/v1`前缀。`POST /general-authoring/sessions`：唯一`request_id`，`object_type=skill`、`operation=create`、`description`为源需求正文，`brief_choices={object:table,source:runtime,result:json,multiple_steps:false}`，resources用目标8个file_id及role=reference。
5. `PUT /general-authoring/sessions/{sid}/brief`提交`{expected_revision,expected_brief_revision,raw_text,choices,table_checks}`，值取当前会话，table_checks为源8项已审核声明；`POST .../brief/confirm`提交`{expected_revision,expected_brief_revision,content_hash,turn_id}`，turn_id须唯一。该路径使用现有清单编辑能力，无需猜测导入时自动恢复合同。
6. 生成后核对完整skill_spec。如果需要保全最终技能文字和工具声明，用正式`PUT .../candidate`提交`{expected_revision,candidate}`，candidate里的resources全部改为目标身份；保留其`result_contract`与bundle_files。静态校验通过后`POST .../apply`提交`{expected_revision,brief_review_hash,apply_request_id}`，`brief_review_hash=coverage.candidate_hash`且apply_request_id唯一，获得目标新skill/version。
7. 回读`GET /skills/{id}/versions`和`.../kb-bindings`：检查8项、8份reference、`tool_runtime_v1`、`frozen_table_items_v1`均相符。通过`POST /skill-editor/{id}/versions/{v}/preview-stream`试跑无患者数据的审核样例，`GET /skill-editor/previews/{run}`核对真实逐项报告。通过后`POST /skills/{id}/publish`传`version_id`。
8. 回读单对象version的`authoring_meta.table_batch_entry`，平台自动生成指向该目标精确版本的批量草稿。使用正式表格上传/inspect/preview与Workflow V2 Studio试跑，核对分组、子版本和Excel；试跑通过再发布批量版本。源目标skill/version身份映射写入交付清单。

目标缺少相同逐项合同或host工具能力时停止，不把旧PPI流程当替代品。中间机是否已部署相关通用能力，本轮未验证。

## 输出目录约束

当前沙箱可读取`~/.yxdp2`，但可写范围只有任务工作区与临时目录；已请求加入`/Users/ryan/.yxdp2/ppi-general`。未得到可写范围前，患者明细不写到仓库或临时目录，无法按指定路径保存含患者内容的对比Excel。

## 合并部署后续跑顺序

1. 由用户处理本分支通用修复的合并部署，包含当前工作区已有但本机尚未部署的#776/#777；本轮不commit/push、不改主目录、不重启服务。
2. 重新读取运行主目录HEAD和实时能力，确认部署版本。先对上述未发布精确草稿复跑旧60第1张，核对最终output_object、8项完整覆盖、签封出口成功、停止重复提交；真实模型效果尚待验证。
3. 单对象preview成功后发布，回读自动批量草稿，使用通用user_table_review试跑并发布。先执行新50主验收，再跑旧60；每次只迭代技能内容，保存版本变化与完整成绩。
4. 写入指定目录的逐张Excel及最终身份；最后保存正文、完整authoring配置和8份资料原文件/映射，按迁移步骤准备中间机交付包。

Now：通用运行修复、离线回归、部署交接。Later：部署后的110张真实验收、技能文字迭代、最终迁移文件。Not needed：PPI专用平台代码、恢复旧固定流程、扩展临床portable协议、大范围模型/架构变化。

## 续跑结果（2026-10-08，#782 部署后）

### 部署与验收边界

本工作区和运行主目录均现场核对为 `3bb7e25cba5581d675a253d4508477e7be4ce58a`。开始时只有原有未跟踪 `.codex-out/`；本节的改动仅在本工作区。原任务全部限制继续遵守，整表运行上限改为90分钟、单张上限20分钟。本次全部真实试跑均在20分钟内结束，无需取消。

重新查询了产品、method-types、capabilities、packages、规则库存、技能版本及KB绑定；8份启用reference均索引成功。单对象仍用 `deep_agent` / `tool_runtime_v1` / `frozen_table_items_v1` / `check_items/v1`；批量owner仍为 `authoring_table_batch_service.materialize_table_batch_after_publish`，生成 `user_table_review/v1` 草稿并冻结精确单对象版本。临床case preset继续为N/A。本次真实任务运行没有选择或调用退役PPI流程；要求执行的总测试脚本包含已有历史流程的合成回归。

### Studio真实试跑与文字迭代

以下均通过正式保存版本的 `POST /api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream` 启动，并回读 `GET /api/v1/skill-editor/previews/{run_id}`。未发布草稿没有走生产入口。持久化脱敏证据见 `ppi-general-path.continuation.json`，只含索引、身份、检查项代码、覆盖计数、耗时和摘要，不含患者原文。

单对象skill继续为 `3bf06e57-fdab-41a1-9e67-190650b90d08`。

| 草稿 | 旧60索引 / 类型 | run_id | 时长 | 真实结果 |
|---|---|---|---|---|
| v1 `fcfa29f5-04a0-4143-ae27-d7d131c21779` | 1 / 口服、食管炎 | `e06b5b1e-9f42-4d93-8cc1-4e7fb425cfbe` | 73.400秒 | success；8/8由模型保存、resolved=8，completion=complete；合理；与暂定标签一致 |
| 同v1 | 8 / 抗血小板合并用药 | `ed379308-6922-4efd-bb55-b0e4853f6d7e` | 62.338秒 | API status=success，但输入预算耗尽、模型提交0项；宿主补齐8个not_checked，completion=not_completed；不能算完成点评，也不能冒充临床需人工的成功样本 |
| 同v1 | 26 / 儿童注射剂 | `19134b2b-7444-49f3-9c18-178946d4f7ce` | 89.826秒 | 8项由模型提交，5个no_concern、1个not_applicable、2个manual_required；需人工；与暂定“不合理”标签有分歧 |
| 同v1 | 20 / 慢性胃炎口服 | `140b169e-62ad-40f5-8d78-26aad84f01b1` | 136.030秒 | success；8/8由模型保存、resolved=8，completion=complete；合理；与暂定标签一致 |
| v2 `0a6c581d-eaf7-425a-9df5-bd4af3c4954a` | 8 / 同一处方复跑 | `606b17ff-2bcb-4685-945b-023f0274687f` | 144.734秒 | success；3批保存8/8、resolved=8，completion=complete；合理；与暂定标签一致 |

所有上述返回均含 `common_result_exit/v1` 逐项封存摘要和1个结果附件。第1张只有1次实际append保存，上一轮外层签封失败及齐项后重复提交问题本次未再现。签封成功不等于各项专业判断已完成，第8张v1的“宿主补齐未检查”单独计为技术未完成。

v2通过正式authoring改造会话 `gas_b04d5f132bb74cb59e2a16bba386eb1e` 手工提交candidate并apply，静态blocking为空。只增加“查证与保存顺序”文字：当前项能判断就分批保存；优先小范围检索与按实际chunk补读；已有可引用原文不重复整页续读；常规未写信息按原口径处理；实际触发儿童/严重肝病/相互作用时仍查对应资料，缺依据据实需人工。原8项、本院业务口径、依据要求及8份绑定均保留，没有用新50预期调优。

第8张v1实测为10次检索、6次读资料、0次保存，最终input_cap；v2为7次检索、1次读资料、3次保存，8项完整完成。这只是该张的执行改善；单张用时变长，尚无全量延迟或准确率结论。第26张的2项人工原因是儿童剂量缺体重、该次未取得可引用的对应规范原文；暂定标签认为注射途径不适宜。不能因为暂定标签不同就将途径判断升级为硬判，后续须用绑定资料与本院口径逐项复核。

### 阻断：改造版本丢失自动批量意图

现场API回读：v1 `authoring_meta` 含 `brief/coverage/table_batch_intent`；v2保留了8项 `table_review_report` 合同和8份reference，但meta只剩普通authoring来源字段，没有 `table_batch_intent`。未发布v2，没有伪称已触发或验收自动批量入口。

因果链：`create_session(operation=revise)` 将精确基线投影为candidate，会话无新建brief → `_session_draft_payload` 不带原brief → `_revise_deep_agent_skill` 用 `_authoring_meta(draft)` 全新构造meta，而自动批量意图只从新建brief推导 → `materialize_table_batch_after_publish` 读不到intent直接返回None。此缺陷不限PPI，也会发生于基线已发布后仅编辑普通逐项审核文字的场景。

最小通用修复：在 `_revise_deep_agent_skill` 写新版本前，从精确基线读取宿主保存的批量意图；只有新candidate仍保留 `check_items/v1` / `table_review_report` / `table_objects` 合同时继承意图，使用**本次改造会话**生成新draft_id。绝不复制旧 `table_batch_entry`，不发布新版本或批量入口，不改变绑定、模型、预算、逐项证据门或流程资格判定。删除逐项合同的改造不继承意图；原本无意图的普通技能不凭空增加批量能力。

| 本次修改文件 | 内容 |
|---|---|
| `backend/app/services/general_authoring_service.py` | 14行内的基线意图继承，仍由原publish owner自动创建引用新精确版本的批量草稿 |
| `backend/tests/unit/test_authoring_gaps_batch1.py` | 新增3项PG回归；分别覆盖未发布/已发布基线改造后发布、普通技能不新增意图、删除逐项合同不继承；验证未发布批量、精确冻结、重复发布owner幂等、旧版本内容和资料绑定保留 |

修复前先执行2项新回归：普通技能阴性通过；逐项改造在未发布和已发布基线两个子情形都因缺 `table_batch_intent` 报错（共2个errors，2 tests，3.340秒）。修复后本模块14项全部通过，0跳过，4.721秒。两套必需脚本结果见下方验证记录。

用户第5条明确要求遇到通用缺陷后修复、离线验收、记录并停下交合并部署；据此停止发布和扩大真实运行。没有以手工新建批量绕过这个正式路径缺陷。

### 最终身份与成绩状态

- 当前试验单对象v2：`0a6c581d-eaf7-425a-9df5-bd4af3c4954a`，仍未发布、不是最终可交付版本。
- 最终可交付单对象版本：**尚无**。
- 自动批量skill/version：**尚无**；本轮未发布任何批量入口。
- 新50主验收：**0/50执行，明确问题漏判数、判不合理数、需人工数、技术失败数均未建立**，不能报为0或达标。
- 旧60整表验收：**尚未执行**，不统计全量一致数/需人工数/误判数。4张不同处方的最新试跑为3张合理且与暂定标签一致、1张需人工与标签不一致；混合版本smoke不能当作60张性能成绩。
- 对比Excel：**未生成**。既因整表未执行，也因沙箱未开放 `~/.yxdp2/ppi-general/` 写权限；患者明细未写进仓库或临时目录。

部署后必须从仍带意图的原v1 `fcfa29f5-04a0-4143-ae27-d7d131c21779` 重新发起正式改造，重用v2已验证的完整candidate文字，创建新版本；修复不会自动修补已经落库且丢失意图的v2，不直接改数据库。核对新版本具有新intent，再试跑、发布、回读自动批量草稿及其精确依赖，试跑并发布批量入口。随后先新50、再旧60，按用户90分钟/20分钟上限监控；输出目录开放后保存逐张Excel。仍不得把宿主not_checked或技术失败计成临床合理/需人工的成功结果。

### 导出导入方案复核

本次8份PDF均再次通过正式download API取到原文件，SHA256与大小全部匹配 `ppi-general-path.references.json`。本轮SKILL.md导出HTTP 200；普通技能portable package再次实测HTTP 422 `missing required portable package field: section_schema`。现场owner复核：skill asset export仍先调用该临床portable导出器；content deployment仍未提供普通deep_agent技能family。`import-local/materialize`虽可导入文件包，本次未证实它能独立保全逐项合同、8份KB身份及自动批量意图，不能替代完整迁移闭包。

因此沿用前文正式authoring API重建方案：资料原文件＋身份清单＋**最终确认需求卡和完整candidate**＋最终版本快照。目标端新建table需求并确认8项，替换全部资料身份后提交最终candidate、apply、试跑及发布，再由平台生成目标精确版本的批量入口。本次新增修复也应部署到目标端，以保证以后编辑版本仍会自动产生对应批量草稿。目标端保持独立UUID映射；不得复制源的 `table_batch_entry`、冻结依赖UUID或服务路径。当前没有最终版本/批量闭包，因此仍不是可部署交付包；不连接中间机。

Now：此通用修复的离线验收与部署交接。Later：部署后重新改造和110张验收、按实际分歧继续文字迭代、Excel和最终迁移文件。Not needed：扩大预算或全局模型政策、PPI专用代码、强行补临床portable字段、数据库补行。

### 续跑修复的离线验收与清理（已完成）

| 已实际执行 | 结果 |
|---|---|
| 新回归修复前 | 2 tests，1项通过；另1项的两个基线子情形各报missing intent错误；3.340秒；退出码1 |
| 修复后 `tests.unit.test_authoring_gaps_batch1` | 14项全部通过，0失败/错误/跳过；4.721秒；退出码0 |
| 平台离线验收首次 | 897项，1失败、0错误/跳过；181.015秒；失败是本工作区缺少Node依赖ajv |
| 缺依赖项单独复核 | 1项通过；0.255秒；退出码0 |
| 完整平台离线验收重跑 | 897项全部通过，0失败/错误/跳过；180.326秒；退出码0 |
| `scripts/test-all.sh` 后端 | 收集13624项，13510通过、114跳过，0失败/错误；690.129秒 |
| 同脚本HMAC代理 | 3项通过；0.12秒；整套脚本退出码0（wall time 707.883秒） |
| `git diff --check` | 通过 |

两套脚本显式使用独立数据库 `ppi_general_20261008_continue_test`、mock模型与测试隔离；前端依赖仍为用户指定主目录node_modules。为执行本轮main新增的Node合同检查，临时在本工作区链接主目录已有 `agent-runtime/node_modules`；两边lockfile SHA256均为 `c7ec0936bccf1c9ad6e2a5d37909b9ad86f9cbc01b003a81478d470c6340d2de`。仅准备测试依赖，没有修改主目录、package-lock或运行配置；测试结束后已删除本次临时链接。

114项跳过全部为现有独立PG opt-in、真实/私有夹具、已退役入口、Docker/OS进程元数据条件及独立Node投影器门控；没有新增skip或放宽测试门。逐项原因计数、日志SHA256、生产和测试代码SHA256保存在 `ppi-general-path.continuation.json`。

独立测试库已删除；删除前连接数为0，删除后 `pg_database` 不存在且连接数为0。没有操作业务库。真实Studio试跑均已结束；登录token仅驻留已结束的脚本进程内，未写到文件。

结束时工作区与主目录HEAD仍为 `3bb7e25cba5581d675a253d4508477e7be4ce58a`。交付改动仅为上述生产owner、测试模块、本报告与脱敏续跑证据JSON。未stage/commit/push、未改主目录/重启服务、未发布。原有 `.codex-out/` 保留。**停止于通用修复部署交接；本轮临床整表验收仍为BLOCKED。**


## 第 3 轮结果（2026-10-08，#782/#783部署后）

### 当前判断与边界

**BLOCKED，停止于新的通用修复部署交接。** 新50和旧60整表均未运行，不能报告110张成绩；未生成110张对比Excel。当前不发布批量草稿，不以技术未完成的“需人工”充当专业验收通过。真实模型修复后复跑尚待部署。

工作区分支 `feat/ppi-general-path-3`，起始HEAD与origin/main均为 `6f0a0e317cca928f75c245d3a21d9d02c94103b1`；现场主目录HEAD亦相同。仅本工作区修改通用生产owner/测试/本报告/脱敏JSON；未直接修改主目录代码或.env，未重启服务，未直接写数据库业务行，未stage/commit/push/SSH。通过正式API创建、试跑与发布；诊断时只读查询了父子run的状态、合同和轨迹。`~/.yxdp2/ppi-general/`写权限已实际使用，处方文字、表格、完整运行证据和临时脚本全部留在那里，不放仓库。

重新读取创建协议与能力来源索引，查询products、method-types、capabilities、skills、packages、KB documents/bindings、rule collections、general-authoring readiness/brief-options；普通table入口可用，authoring route为`qwen3.8-27b`，8份启用reference均索引成功。沿用用户已明确授权的接线：普通deep_agent/tool_runtime_v1＋frozen_table_items_v1/check_items/v1，自动草稿使用user_table_review/v1并冻结精确单对象版本；不新增PPI代码，不选择旧固定流程。临床case preset为N/A，因为本轮采用表格/文字对象。

### 正式改造、发布与自动批量回读

1. 用正式revise会话只读投影原v2完整candidate，再从仍带意图的原v1 `fcfa29f5-04a0-4143-ae27-d7d131c21779` 发起正式改造；没有直接补修旧v2数据库行。投影用会话已discard。
2. 改造会话 `gas_7cb4801978244587a208a74345c6cbf2`，candidate静态blocking为空，创建新单对象版本 `40797e09-fd05-4ac0-aebd-f1d1ac49b827`。逐项检查仍为前文8项，业务文字复用原v2，包括先保存可判项、targeted search/top_k=3等要求。
3. 回读新版本意图 `draft_id=gas_7cb4801978244587a208a74345c6cbf2_table`。8份绑定完整保留；未复制旧batch_entry。
4. Studio复跑旧60第8张：`f40cbee7-89d6-4a18-a522-4ff5dc9f9f19`，77161毫秒，success、8/8模型保存、resolved=8、host_missing=0、completion=complete，合理，逐项封存通过。随后正式publish单对象返回published、warnings=[]。
5. 平台自动生成批量skill `baeffaff-5b40-46ec-97fd-a3b3eb475274`，未发布版本 `17ae1cf6-788a-4d05-9847-def2082c0db5`。API回读其judge节点及frozen_dependencies，精确指向单对象 `40797e09…`；仍为通用V2表格草稿，不是可交付批量入口。
6. 3张不同类型处方通过正式上传→inspect→preview，按样本序号分成3个对象；Studio批量试跑父run `0a331013-3118-4522-983f-d76054cc46ec`，92484毫秒，父运行封存与全部节点success。必须另看子结果：只有1张完成8项，另外2张均为0项模型保存、8项host not_checked。未发布此批量版本。

| 旧60索引 | 批量子run | completion / 模型提交 | 平台展示 | 验收解释 |
|---|---|---|---|---|
| 1 | `12cf4a12-4613-44bb-b208-6ae404b4df3d` | not_completed / 0 of 8；tool_call_repeated | 需人工 | 反复检索同一内容；8个not_checked，技术未完成 |
| 8 | `9e4343d6-fa83-4453-9145-1a2a72720780` | complete / 8 of 8 | 合理 | resolved=8，与暂定标签一致 |
| 26 | `9184f384-35bb-458d-8b39-351d20b293bd` | not_completed / 0 of 8；input_cap | 需人工 | 收尾提交check_items_envelope_invalid；8个not_checked，技术未完成 |

新50原始XLSX预览：header_rows=[2,3]，按处方号分组，50对象、162行、missing_group_keys=0，ready=true；未附预期答案。旧60以原rx-texts-old60.json完整处方文字生成CSV，60对象、60行、missing_group_keys=0，ready=true。预览只证明列对应/分组，不代表50/60张已执行。

### 本轮仅文字迭代与再现

仅修改查证和保存顺序，保持8项和本院专业口径：澄清“必须先查资料”是当前需规范支持的项目，而非通读所有项目；先保存对象原文即可支持的重复用药等项目；按实际异常触发查证，同项两次针对性检索仍有缺口就据实保存需人工，不连续同义检索。没有使用新50逐张预期调优，也没有放宽证据要求。

改造会话 `gas_ced2a03c1ddd4efaa353bd5793f5dba3`，新草稿 `2cecbb74-5902-4cfb-868d-3d0fe2755876`，静态blocking为空，带新intent，**未发布**，没有对应新批量入口。它只是本轮文字试验版本，不是最终推荐版本。

| 索引 | Studio run | duration_ms | 实际结果 |
|---|---|---:|---|
| 1 | `05360fce-14e6-4ed2-9fa7-56844f5339ad` | 45874 | success，但只保存check_2/6/7共3项；余5项host not_checked；tool_call_repeated；不是完整点评 |
| 8 | `47549c8f-d67c-4cd3-9cd3-b9b496eb875e` | 37441 | success，但只保存check_2/6/7共3项；余5项host not_checked；tool_call_repeated；不是完整点评 |
| 26 | `e982e450-f9f1-41a3-9bf0-6bf422aba24a` | 104563 | 模型保存8/8，6项resolved、2项专业manual_required；check_3为issue，总体不合理；与暂定“不合理”一致；input_cap后完成提交，不能冒称8项均已解决 |

第1/8张按新顺序先保存了3个项目；第一次KB检索后开始连续空rows提交，其中一次以“占位确认，待保存项在下一批提交”作为no_entries_reason。最终循环保护停止，宿主正确保留5个not_checked。此时没有继续叠加技能提示来掩盖平台原因。

### 新通用缺陷、因果证据与最小修复

已确认机制：`deep_agent_tool_runtime_service.py` 在每次成功append之后，为压缩历史把真实assistant工具参数改成`{start_row,columns,rows:[],saved_rows}`；`tool_loop_budget.py:_finalize_submissions`亦做同样改写。下一次模型调用看到的历史并非实际提交：非空检查项变成空行，且saved_rows是当前additionalProperties=false schema不允许的输入字段。成功回执属于tool结果，不应伪装成一条原本没有发生的assistant空提交。

现场症状为成功保存3项后连续空行/非法envelope并停止。两项离线回归分别实际走完整宿主工具循环和submit-only收尾，截取下一次模型真正收到的messages，均确认原行丢失、额外saved_rows存在。**历史失真已证实；它对真实模型循环的贡献与现场序列一致，但修复能否消除全部检索/预算问题仍需部署后复跑，不能宣称专业指标已修好。**

最小修复只对`object_collection=table_objects`的有限逐项合同保留成功工具调用的真实参数；正常循环与submit-only收尾都覆盖。host保存/回执、签封、原文交付、逐项证据校验、重复冲突与现有输入/时间/调用预算继续生效；其他文档摘录和临床runtime保留原行为。保留真实参数会占用实际输入预算，预算门继续计数和拒绝超限，不以扩大预算解决。

| 文件 | 本轮改动 |
|---|---|
| `backend/app/services/deep_agent_tool_runtime_service.py` | 表格逐项成功提交不再改写历史参数；收尾传入同一范围标记 |
| `backend/app/services/tool_loop_budget.py` | 收尾可保留真实提交参数，默认行为不变 |
| `backend/tests/unit/test_table_check_items.py` | 新增2项完整PG宿主工具回归，验证下一轮历史行、逐字quote、schema有效性和最终签封；覆盖普通循环及预算收尾 |

修复前2项回归均失败：历史含saved_rows，2 tests / 2 failures / 0.996秒。修复后相关50项通过，0失败/错误/跳过，6.143秒。首次相关模块运行漏传前端依赖变量导致tsx不存在，50项中1 error；补用用户指定依赖后通过。补传依赖不属于生产修复。

### 必需离线验收与清理

两套必需脚本均在本分支执行并退出0：

| 检查 | 实测结果 | 日志SHA256 |
|---|---|---|
| `scripts/acceptance/run_platform_acceptance.sh` | 899项全部通过；0失败/错误/跳过；测试181.667秒 | `cd25eaa75093f6d791a3292fb6e0e4a416451077bffe92818bdcfb425fbc0ebb` |
| `scripts/test-all.sh` unittest | 13,626项；0失败/错误，114跳过；测试690.836秒 | `08d27bb7ee5a81697b10e49bbc8815603c376bf80edcc0be6a23d59ca1e55287` |
| 同一总测试脚本代理pytest | 3项全部通过；0.12秒 | 同上 |

114项跳过来自脚本既有的PG显式开关、私有历史夹具、宿主进程元数据、真实sandbox等条件和已退役合同；逐项原因计数写入本轮续跑JSON。本修复新增2项PG回归均实际执行，未跳过。总脚本中的旧流程合成回归只证明离线兼容性，本任务的真实试跑仍走普通技能和通用批量。

独立数据库 `ppi_general_round3_20261008_test`，mock模型和网络/DB测试隔离；前端依赖使用指定`FRONTEND_TEST_NODE_MODULES`。agent-runtime测试依赖临时链接主目录已有node_modules，两边lockfile SHA256均为`c7ec0936bccf1c9ad6e2a5d37909b9ad86f9cbc01b003a81478d470c6340d2de`，未改主目录或依赖文件。全部测试完成后确认测试库连接数0并删除；回查pg_database不存在、连接数0，临时依赖链接已移除。

交付仅为上表3个代码/测试文件、本报告与脱敏续跑JSON。结束时本分支和主目录HEAD均仍为`6f0a0e317cca928f75c245d3a21d9d02c94103b1`，主目录对应3个文件无工作区diff；索引为空，`git diff --check`通过，原有`.codex-out/`保留。未commit/push、未重启服务；**离线验收READY，110张真实验收BLOCKED，待合并部署本轮修复。**

### 导出导入准备与部署后续跑

8份原PDF已通过正式download API保存到 `~/.yxdp2/ppi-general/round3/transfer-preparation/references/`，每份大小及SHA256均匹配references.json。原v1需求卡也已保存；上述两个本轮版本的SKILL.md导出均HTTP 200，portable-package均仍返回HTTP 422 `missing required portable package field: section_schema`。这里只是资料/authoring准备文件，尚无最终单对象和批量闭包，不能称可部署交付包。

迁移沿用前文正式API重建方案：目标上传8份资料、核identity映射，以原需求卡确认8项table清单、提交最终完整candidate、apply、真实试跑、发布，再让平台自动产生冻结目标精确版本的批量草稿。须部署#782/#783及本轮通用修复；不要复制源batch_entry或旧冻结UUID，不伪造临床portable section_schema，不连接中间机。

部署后从本轮未发布文字草稿`2cecbb74…`复跑旧60第1/8/26张，确认真实调用历史不含空行伪回执、8/8均由模型提交、无host_missing。与已发布`40797e09…`内容对比后选择通过的精确版本；若改造仍走正式revise/apply并核对新intent。通过单对象试跑后发布，回读新自动批量草稿，再跑上述3对象；批量专业覆盖通过后才发布。随后新50→旧60，分别统计技术未完成、专业需人工、漏判/误判和一致数，Excel写到指定私有目录。整表90分钟、单张20分钟上限继续有效。

Now：本轮通用修复、离线验收、交接部署。Later：真实复跑、最终版本选择、批量发布、110张及对比Excel/迁移闭包。Not needed：新PPI平台代码、全局模型/预算变化、旧固定流程、直接数据库修补。
