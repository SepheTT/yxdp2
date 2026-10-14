# 院内结构化病历事实交付报告

日期：2026-10-14。工作区：`yxdp2-wt-hisfacts`，分支：`feat/his-structured-facts`。
核对基线：HEAD `5d531218a94d9f0976cc8c050f0ef4c710e9088d`，origin/main `81b9a5220004251838bec7256841d612b7b9f0b6`。

**verdict：READY（结构化来源读取第 1 步工程交付）。** 新事实通过确定性映射发布，不新增模型调用；保留的大版本完成事实整理，低于 5 分钟。业务候选由 Claude 审定，界面按下文清单由 Claude 复核。本轮中位数全新导入失败且未重试，因此不能声称本轮测到了新的“导入 + 整理”总耗时；下文明确区分本轮复用实测与上轮历史实测。

## 目标与因果链

目标：将 mda_medcase 的首页、摘要、检验、叙述和医嘱读为完整、带缺失状态且可导航的事实；原始明细和定位不丢，旧快照可兼容读取。

原映射只直接处理医嘱和治疗，其他字段依赖叙述整理或暂缓，造成诊断、过敏、手术、体重、检验缺少结构化事实。v2 按原始标签/JSON 与正文的一致绑定提取，叙述保留为原文片段，直接原子发布事实与来源，避免逐明细模型任务。完整性仍核对原始文件、规范化快照、内容单元、manifest 和冻结目录。

本轮发现的阻断：指定 C02589 版本的冻结目录使用新版类型名称，但没有 directory_types_version 标记。当前主干按未标记的旧类型表重建，914 个节点仅 document_type/type_status 不同；原始快照、内容单元、934 个目录节点和覆盖关系均正确。新增兼容读取只尝试已知 v2 类型表，要求完整重建结果同时等于产物目录与数据库目录；没有修改该版本元数据、目录产物或原始内容，也没有豁免类型、边界或定位校验。

## 改动文件与理由

以下包含上轮 wip 中保留的实现和本轮收尾。

| 文件 | 为什么改 |
|---|---|
| backend/app/services/patient_record_his_structured.py | 新增首页诊断/过敏/手术切口、摘要体重身高、检验及明确标签的叙述字段映射；原文字段绑定与显式缺失；临时导出重复识别。 |
| backend/app/services/patient_record_his_mapping.py | 事实映射升级 mda-structured-facts/v2；保留 v1 重放；医嘱日期精度和单位缺口；长期展开关联改为索引查找，避免全量重复扫描。 |
| backend/app/services/patient_record_his_facts_publish.py | v2 在调用事务内发布事实及来源，不生成模型工作项；临时重复合并事实并保留全部来源，记录覆盖与缺失栏目。 |
| backend/app/services/patient_record_facts_storage.py | HIS 复用已校验快照与目录、去除事实输入中单位 content 的重复行载荷、复用序列化；接确定性发布与进度摘要。PDF 分支保留原行为。 |
| backend/app/services/patient_record_snapshots.py | 原始行经现有标准化冻结；内容单元 COPY 批写；保留主干 summary 计数、detail_count、directory_types_version 和目录分组。**本轮**增加新导入的 fact_mapping_version，以及未标记历史 v2 类型目录的严格兼容读取。 |
| backend/app/services/patient_record_medication_service.py | 只适配 v2 精简单位载荷的冻结来源读取；继续严格比较原始内容、manifest、目录及定位，未改用药推理或检查执行链。 |
| backend/app/api/v1/patient_records.py | 再次读取已有且已解析的版本时安排事实映射，避免已有快照永远没有新版事实。 |
| frontend/src/components/patient-records/RecordFacts.tsx | v2 缺字段显示“缺”；过敏药物、检验时间、原始有值但未绑定字段可见；展示缺失栏目。 |
| frontend/src/lib/api.ts | 补齐事实元数据/映射版本和缺失栏目类型。 |
| backend/tests/unit/test_his_structured_facts.py、test_his_structured_facts_pg.py | 验证字段定位、缺失、冲突、日期精度、临时重复、零模型调用、原子落库、权限和原件损坏拒绝；本轮核对新版本映射标记。 |
| backend/tests/unit/test_his_snapshot_reading.py | 原有目录类型版本兼容测试；本轮新增未标记历史 v2 的正例，以及伪造类型/状态/边界和显式旧标记的反例。 |
| backend/tests/support/his_facts.py、backend/tests/unit/test_his_snapshot_facts_pg.py、test_his_narrative_extraction_pg.py、test_his_snapshot_contract.py、test_his_snapshot_import_pg.py | 固定旧映射夹具，更新新导入零模型工作项及冻结 SQL 锚点；同时保留旧代次读取测试。 |
| frontend/src/components/patient-records/RecordFacts.dom.test.tsx | 验证“缺”、过敏药物和有值未绑定字段的用户可见显示。 |
| scripts/acceptance/his_structured_data.py | 仅统计 C+5 位数字脱敏病例，流式读取映射相关行，输出聚合覆盖与候选字段。 |
| scripts/acceptance/his_structured_samples.py | 生成 8 例短字段验收候选；本轮重新核对来源，并注明首页与指南切口分类口径差异，避免错误套用预防疗程。 |
| scripts/acceptance/his_structured_api.py | **本轮**改为对已有版本执行进程内 FastAPI 成员路由验证，验证原文导航、字段绑定和其他成员 404；不新导入、不启动服务。认证身份取自真实成员所属关系，未验证登录页。 |
| scripts/acceptance/his_structured_timing.py | **本轮**禁止大病例导入，固定复用保留版本；记录一次性导入尝试及版本清单，测试版走产品作废 handler；记录脚本自身峰值 RSS，错误输出仅类型/白名单代码。 |
| tasks/platform-capability/his-structured-* 验收与证据文件 | 刷新覆盖、API、候选、实测、测试、历史目录诊断及版本处置证据；旧 timing JSON 保留为历史证据。 |
| frontend/.next-his-structured/（68 个上轮新增生成文件） | 删除上轮误纳入 wip 的编译输出、缓存和字体，避免把本机开发产物交付为源代码；只删除 origin/main...HEAD 中该目录的新增文件。 |

无 git 写操作、无部署、无浏览器/前端服务/病历后台进程启动；没有改 skill 内容、模型路由或检查执行链。#934 的轻量找活与可终止子进程、#935 的事实优先检查、#936 的版本视图/作废逻辑均保留。

## 字段语义与旧版本

- 体重/身高采用现有 vital_sign：名称、原值、单位、时间可分别标缺，能与正文生命体征共用展示。SUMMARY 未说明单位时不推定 kg/cm；正文明确单位才绑定。
- 药物过敏“无”是源记录明确否认，“缺”表示未记录；“有”但未列过敏药物时明确标缺，不能当安全或禁忌结论。
- 手术名称、日期、切口类别、愈合等级及麻醉分别定位；跨行孤立单元不猜归属。切口/麻醉保存于 his_metadata，并汇入现有 procedure.details 展示。
- 检验保持项目、结果、单位、参考范围、异常标记、报告时间及采样时间；test_time 仅作为检验时间保留，不能冒充采样时间。结果缺失的检验行也保留为“缺”。
- 入院/病程/出院/超声正文保留为带 narrative_only 标记的可导航原文片段；明确诊断、体重/身高标签可规则提取，未对其他叙述生成新的临床断言。
- 临时判重键：TEMPORARY_ORDER 中 MEDICATION/TREATMENT 的类型、源事件日期、完整正文、语义 JSON；JSON 排除传输 id/day_number/keywords/content，但保留 order_id。不同 order_id 不合并；长期基础医嘱和 V_* 按天展开不参与去重。只合并事实，源明细/定位全部保留。
- 每条事实都有 detail_id、unit/document、version/parse、原文范围和字段来源。来源导航的 citation_eligible=false 保留，不将导航误称为检查运行已交付的引文凭证。
- 原始快照映射仍为 mda-rows/v1；事实映射独立升级为 mda-structured-facts/v2。新导入明确冻结 fact_mapping_version。已冻结的旧事实代次及显式 v1 映射兼容读取，不改写旧 snapshot_json；未标记的早期快照在安排事实时用 v2，未标记目录仅在完整匹配已知类型表时兼容。未批量迁移旧代次。

## 全量覆盖统计

本轮重新读取本机库聚合，限 `^C[0-9]{5}$`。分母 4,188 个病例；4,102 个有明细，86 个无明细；明细共 1,800,391 行。before 是旧确定性结构映射能力重放，after 是新映射规则重放，**不是全量已导入/已发布版本数量**。过敏“无”计为有明确过敏记录，显式“缺”不计入过敏或体重覆盖。

| 事实类别 | 补齐前病例数 | 补齐后病例数 | 后覆盖率（4,188） |
|---|---:|---:|---:|
| 诊断 | 0 | 4,064 | 97.04% |
| 药物过敏记录 | 0 | 3,171 | 75.72% |
| 手术/操作（含明确治疗操作） | 1 | 1,867 | 44.58% |
| 体重原值 | 0 | 1,348 | 32.19% |
| 检验项目事实 | 0 | 3,987 | 95.20% |

检验源行 801,836，全部生成检验候选事实（含结果缺失项）；上轮证据只列 792,486 行，新复核不再漏掉缺失结果的检验行。缺体重条目 2,738，缺过敏条目 867；这是条目数，不能当作互斥病例数。抗菌药家族选样口径有医嘱的病例 1,941；该口径含皮试、局部用药，不等于系统抗菌预防病例数，也不是生产分类器。全量扫描 57.516 秒，没有导入任何病例。

证据：`his-structured-coverage-2026-10-14.json`。

## 耗时实测与边界

| 病例 | 本轮测量范围 | 明细数 | 至事实 published | 后置计数核验 | 脚本自身峰值 RSS |
|---|---|---:|---:|---:|---:|
| C01923 | 复用已有 active 版本，安排 v2 事实 | 272 | 0.244 秒 | 0.004 秒 | 124.0 MiB |
| C02589 | 复用指定 active 大版本，安排 v2 事实；没有导入 | 128,754 | 64.665 秒 | 0.035 秒 | 3,610.1 MiB |

两例均模型调用 0、未覆盖内容单元 0。大版本事实计数：基本信息 30、诊断 23、检验 912、医嘱 257、手术/操作 1、生命体征 2；35 条临时精确导出重复合并，来源保留。published 状态和当前代次指针已另行从库核验。

这里的 uncovered=0 指工作内容单元覆盖，accounted_details 指所有明细已计入；不代表医院提供了完整住院病历，也不代表每条明细都有临床断言。空行、每日展开和不能规则化的内容保留其原始/覆盖状态，hospital_completeness 保持 not_established。

本轮唯一 C01923 导入尝试 operation `def652a7-51cd-4025-930c-903e9a7e0689` 返回 HIS_READ_FAILED、version_id=null。配置的共享存储根在沙箱可写范围外；底层异常未保留，不能把这一推断升级为已证实的产品根因。没有重试，没有留下新版本。于是本轮两项均为复用版事实实测，**没有本轮新导入端到端总耗时**。

上轮历史实测 JSON 仍保留：C01923 导入 0.057 秒、导入至事实 0.383 秒；C02589 导入 18.912 秒、总计 281.912 秒，使用的是现已作废版本 b8baeb95-ff5b-47bb-9d18-1c08cd6ef9e8。这些数字不是本轮重测，也不作为当前最大版本导入耗时。

RSS 来自 resource.getrusage(RUSAGE_SELF)，为脚本进程峰值，不能代表整机内存/swap；整机负载仍由 Claude 沙箱外监控。历史目录诊断进程峰值 3,692.2 MiB，另行单次只读诊断 52.922 秒，不计为成功事实测量。

证据：`his-structured-timing-resumed-2026-10-14.json`、`his-structured-large-directory-diagnosis-2026-10-14.json`、历史 `his-structured-timing-2026-10-14.json`。

## 已执行验证

- 后端：22 个模块，222 项通过，0 failures/errors/skips。覆盖全部 test_his_*，以及 dispatch_light、facts_storage、medication_service、facts_revalidate。使用 scripts/test-all.sh 的相同测试隔离 bootstrap、mock 默认和 *_test 数据库，未执行全仓发现或 HMAC proxy；本任务未改代理或其他平台。工作树无 .venv，复用主工作树 Python，导入本工作树代码。
- 最初标准输入入口引发 2 个 multiprocessing spawn 测试错误；改文件入口后完整重跑，222 项通过。没有把首次失败报告成通过。
- 历史类型兼容正反例与新导入映射标记：8 项单独通过，再纳入最终 222 项。
- 前端 RecordFacts：11 项通过。病历测试脚本中的其他 26 个文件亦通过，合计 27 个通过文件。
- npm run test:patient-records 整组仍有 1 个主干既有失败：PatientRecordRun.dom.test.tsx:180 期待 `第 1 版 · 2026-10-01`，当前 EncounterSelector/localTime 显示上海时间的日期加时分。单独重跑同样失败；相关生产/测试文件相对 origin/main 无本分支差异。按用户禁止改检查执行链的范围保留该失败，未为此改运行入口或测试断言。证据记录为失败，不能声称整组全绿。
- 成员事实 API：3 个已有 active 样例、6 个维度，315 个来源与 1,477 个字段范围绑定通过；原文 detail 导航均 200，其他成员均 404，模型调用禁止；不等同真实浏览器登录验证。
- git diff --check 通过。未执行检查能力、模型、后台 worker 或前端服务。

执行失误：读取测试隔离支持代码时，工具曾回显其中硬编码的测试连接/鉴权默认值，违反本任务的输出禁令；没有读取 .env、.env.* 或 secrets。随后所有测试输出均先写临时日志，只回传统计、错误类型和白名单代码，不再完整打印该类支持文件。此处记录失误，不宣称硬性输出约束从未被违反。

证据：`his-structured-tests-2026-10-14.json`、`his-structured-frontend-tests-2026-10-14.json`、`his-structured-api-2026-10-14.json`。

## 验收样例

文件：`tasks/platform-capability/his-structured-acceptance-2026-10-14.md`。

8 例：C00181、C00494、C00374、C00061、C00011、C00213、C00132、C00603。覆盖首页Ⅰ/Ⅱ类切口、儿童有体重数值、跨术后 3 天医嘱、同日短疗程候选、过敏有/无/缺。每例列手术及切口、抗菌药药名/剂量/途径/频次/日期和 detail 字段依据，并列品种、疗程、首剂、儿童剂量四项期望。

顶部按要求写“Claude 代确认（测试环境）”，同时注明待 Claude 审定。因缺给药与切皮时分，首剂全部需人工；同日医嘱不能证实实际≤24小时，跨日医嘱须先区分预防/治疗；儿童摘要体重缺单位，不能推定 mg/kg 已可判定。参考对照表已在主工作树亲自阅读。另核对 [卫健委 2015 指导原则](https://www.nhc.gov.cn/yzygj/c100068/201508/9f7136d6fb034339a7c9348c72a8a1fd/files/1732864152643_67691.pdf) 正文第4–5页及附录2，特别注明首页切口编码与指南分类的差异。

## 作废与保留的版本清单

本轮新建 version：**0**；本轮作废 version：**0**。唯一导入尝试失败且未关联版本，所以没有本轮测试版需要作废。孤立的导入操作保留 failed 审计。没有动其他旧中位数测试版本。

以下已有版本保留 active，创建时间均为 UTC；两例性能版本刷新了当前事实代次，3 个界面/API 样例只读复核：

| version_id | 病例 | 创建时间 UTC | 保留理由 |
|---|---|---|---|
| 5d9a8e1a-d759-48f0-a8b6-15d53c12243e | C02589 | 2026-10-14 05:54:45.688356 | 用户指定的大版本；本轮 v2 事实 published。 |
| 877e2fe3-ee49-46db-9d2c-ebec84188a6e | C00132 | 2026-10-14 06:26:27.274951 | 儿童、体重数值、切口与延长医嘱的 API/UI 样例。 |
| d4ef0dc2-3fd9-4d67-a348-3f7a2311a16a | C00011 | 2026-10-14 06:28:24.966209 | 过敏缺失、Ⅱ类切口的 API/UI 样例。 |
| 0407486c-adc5-44be-8690-04e2b2171341 | C00061 | 2026-10-14 06:28:26.135522 | 有过敏记录及过敏药物的 API/UI 样例。 |
| 3b9cc058-7094-4d94-b234-d7e9dc79eddf | C01923 | 2026-10-14 06:35:00.092596 | 中位数事实复用实测。 |

用户说明由 Claude 上轮作废的 4 个 C02589 版本，本轮只读确认仍为 voided：

| version_id | 创建时间 UTC | 本轮动作 |
|---|---|---|
| 20dde55e-e6cb-4dba-aebc-b91567dd8f3a | 2026-10-14 06:09:03.833997 | 无，保持 voided。 |
| 0bc54294-7be6-47b6-b8e8-4feab724aea2 | 2026-10-14 06:16:33.457887 | 无，保持 voided。 |
| d9b1361d-16fa-4e26-8417-7aec785c3b71 | 2026-10-14 06:23:29.813647 | 无，保持 voided。 |
| b8baeb95-ff5b-47bb-9d18-1c08cd6ef9e8 | 2026-10-14 06:35:18.937819 | 无，保持 voided；历史 timing 指向该版。 |

完整持久状态证据：`his-structured-versions-2026-10-14.json`。

## Now / Later / Not needed

Now 已完成：字段映射、定位与缺失、确定性发布、历史目录兼容、覆盖复核、允许范围内的复用实测、候选与复核清单。
Later：Claude 审定候选和界面复核；若需要当前代码的全新导入端到端耗时，由 Claude 在可写共享存储的环境另择未导入的中位数病例单次验证并作废纯测试版；主干日期标签测试另行修正。
Not needed：重复导入 C02589、整机内存采集、自起后台进程、模型抽取、检查执行链扩展、全量病例导入/发布或大规模临床评测。

## Claude 界面复核清单

本轮按新规定不启动浏览器、不截图。上轮 `his-structured-ui-2026-10-14/00-login-blocked.png` 仅是登录受阻的历史记录，不能作为事实页面通过证据。

前置：由 Claude 确认界面与 API 使用本分支交付代码；本轮没有切换或重启主栈。用拥有上述 3 个样例的普通 member 验收账户登录（身份和口令沿用环境变量，不写入报告）；管理员可核对大版本。不要用新账户点击“读入”制造重复版本，C02589 仅查看指定保留版。

| 入口路径 | 操作 | 期望看到什么 |
|---|---|---|
| `/patient-records?tab=his` → 院内病案 | 定位 C00132/C00011/C00061 对应源记录，点击已有“查看” | 进入已读入版本；路径为 `/patient-records/uploads/{version_id}`，确认身份后亦可为 `/patient-records/{encounter_id}?version={version_id}`；与上表 version 一致。 |
| `/patient-records/uploads/877e2fe3-ee49-46db-9d2c-ebec84188a6e` | 打开分类事实的诊断、基本信息、手术／操作、生命体征、检验、医嘱／用药 | 6 类均有事实；儿童体重原值可见，摘要单位缺显示“单位：缺”；手术、日期、切口/愈合与麻醉可见；缺日期/给药时分显示“缺”。 |
| `/patient-records/uploads/d4ef0dc2-3fd9-4d67-a348-3f7a2311a16a` | 基本信息中查“药物过敏” | 值为“缺”，不能显示空白、正常或无过敏；Ⅱ类切口与检验、医嘱可见。 |
| `/patient-records/uploads/0407486c-adc5-44be-8690-04e2b2171341` | 基本信息中查过敏，再看手术和医嘱 | 过敏“有”，过敏药物“青霉素”可见；不得从该字段推断头孢绝对安全/禁用；首剂时分缺。 |
| 上述任意事实行的“出处” | 点击首个来源和额外来源 | 导航到同一 version 的 detail 原文/片段；字段范围能对应原值，无跨病例/跨版本。 |
| 检验分类 | 查看结果缺失、参考范围、异常标记和时间缺口 | 缺失结果为“缺”；报告/采样缺口可见；检验时间单独显示，不冒充采样时间；缺失不当正常。 |
| 医嘱／用药分类 | 查看剂量单位、频次、起止日期和给药时分 | 字段存在时原样显示；缺字段为“缺”；JSON 有值但不能绑定正文时显示原值及待核对；长期每日展开不作为重复删除。 |
| 管理员仅打开 `/patient-records/uploads/5d9a8e1a-d759-48f0-a8b6-15d53c12243e` | 查看版本状态、事实计数、目录与来源；不再读入 | active、事实 published；诊断23、过敏所在基本信息30、手术1、生命体征2、检验912、医嘱257；目录可导航，原版本未作废或重建。 |
| 普通不拥有该版本的 member | 尝试打开另一成员版本 | 无权访问；不能看到事实或原文。 |
