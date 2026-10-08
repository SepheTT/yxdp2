# PPI 普通技能与通用表格路线验收

状态：**BLOCKED — 需要用户合并部署通用修复后续跑。** 当前技能未发布，不能视为可用验收版本；历史成绩不计作本轮通过。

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
