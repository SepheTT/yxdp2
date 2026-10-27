# 病历能力主干增量重新取证（2026-10-27）

**READY：8/8 项满足本轮限定范围完成条件，等待独立审阅。** 草稿未批准，approved_by/approved_at 全部为 null；正式登记未改。通过只指输入、材料、来源、算术和失败语义，不批准临床判断。

## 每项结论

| binding | 结论 | 当前真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 8/8报告宿主绑定一致，6例completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 第二轮三项顺序/绑定3/3；2个有效子项success/completed，不存在项failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 预取8个computed逐项来源与复算通过；动态模型选入4条，保留4条，宿主来源及独立复算通过。 |
| `material.record.basics:material_plan` | 通过 | 原版单跑基本信息首包4/4，pending=0，报告completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版单跑诊断首包7/7，pending=0，报告completed。 |
| `material.record.medications:material_plan` | 通过 | 29项首轮success/completed；台账29/29 complete；缺失/多余/重复、行/维度not_checked均0。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 精确id/version/variant一致；5例当前完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 5例当前完整成功，均有成功原文读取及核实引用。 |

## 目标、方法与边界

目标：在 `106732c3a46cfc7412399104c3e676b01da45182` 上，沿用25f及supplement-788d05f03的流程、格式、原四例和冻结资产，为8项失效登记补当前证据。完成条件：每项至少一例当前真实成功；精确模板及原文工具各至少三例当前完整成功；计算事实保留、宿主来源和独立复算；前后目录/依赖/实现/监听身份一致；只交付未批准草稿。

Now：变化分析、真实重放、只读核对及本轮三类交付。Later：独立审批、药师复核及未覆盖分支。Not needed：生产修复、资产修改、发布/归档/目标机激活、正式登记、重复无关单元或全量测试。没有发现需要停止并修生产代码的已证实代码缺陷。

已读AGENTS、开发指南、技能创建协议、能力来源索引、目录验证协议、25f现行报告/草稿、补证及原25f归档、10-24报告。复用现有库存，不创建、改造、迁移或接线skill，生产实现/接线确认步骤N/A。临床硬判/非硬判N/A：仅核平台证据合同。当前API、落库结果、trace、源回执及Git对象为事实源；文档和旧结论不替代现场核验。

取证使用主检出venv执行本工作区脚本，进程以 `env -i` 启动并立即替换为空白内存环境；敏感文件/外网/工作区外写入审计门禁开启。不读取、打印或搜索真实配置、密钥、令牌、JWT文件。隔离stale检查仅提供内存开关数据类，并封锁配置文件加载、提供惰性的合成JWT值；没有签发或使用真实JWT。API沿用本机已有调试身份入口，无认证令牌；不加载真实配置来获得身份。仅连接127.0.0.1:8000及127.0.0.1:5432/pharmacy_review，所有取证SQL先SET TRANSACTION READ ONLY。

没有修改生产代码、既有技能/版本/病历/资料/用户或两项禁碰PPI表格技能；没有发布、归档、切分支、commit/push或访问远端。业务写入仅本轮运行及正常派生审计。原文和完整病历标识仅在内存校验，交付使用白名单摘要；引用逐条核同病历同运行、逐字、实际模型交付范围、可引用性；依据核实际交付及来源切片。

## 变化影响与增量策略

现场比较 `git diff 788d05f03..106732c3a`。29项目录依赖中5项变化：`tool_runtime/patient_record_tool_catalog.py`、`tool_runtime/search_skill_kb_tool.py`、`general_workflow_v2_service.py`、`agent_controlled_excerpt_contract_service.py`、`user_table_review.py`；8项implementation_hash全部变化，不能沿用上一轮“指纹一致”的整项成功结论。目录外的运行owner另逐字节核对，见snapshot及change-impact.json。

| 变化 | 对本任务的影响与本轮处理 |
|---|---|
| #1169 第1批 | safe_record_args、共享tool_call_id、详情投影和批量行耗时改变观测/结果入口；正式批量、原文及计算均真实重跑，核参数白名单、开始/结束配对、版本/材料绑定及行耗时。 |
| #1170 第2批 | 前端统一运行页/病历弹窗和删除pinned-sessions/resolve；本轮走当前正式运行API，核运行详情及病历列表投影；按仅8000/PG限制未访问前端，不能声称UI验收。冻结资产无需旧pinned入口。 |
| #1171 第3批 | 结果提醒分组、详情身份及页码规范化；GET核冻结子版本身份、材料绑定、页码观测及报告不变。冻结资产返回legacy结果，未产生author result的attention，提醒分组真实UI路径未验；字符串页码分支无真实命中，不冒称覆盖。 |
| #1172 资料问答 | Source QA发布/补充资料合同改变；本任务使用病历tool_runtime和冻结KB材料，不执行资料问答会话。当前KB引用仍逐条核实际交付及原始切片；不以本轮证明资料问答修复。 |
| #1173 发布与派生壳 | 内容发布排除壳、目标激活后派生、锁顺序及可见范围属于发布生命周期；不发布/激活、不新建壳。实际运行两次均复用原已发布wrapper及原钉住子版本，核身份与冻结资产未变；不宣称验证了目标激活。 |
| diff另见参考资料/词表变化 | label_catalog/label_sections章节补齐、药品名称限定词、skill_input引用纠错提示及参考资料缺口守卫也已变化；故29/8项材料、原版单跑和当前引用均重取；旧药品台账成功不直接复用。 |

8项逐项复用说明见binding-reuse-analysis.json：本轮所有成功计数均来自106732c3a。输入/授权、算术compute、模板/assembly及结果合同等owner字节未变，旧权限、缺输入、容量等证据只作局部边界佐证。batch_check_service只有project_item/summary的AST变化，创建/冻结/容量/执行函数未变；BatchCheckCreateRequest未变。general_task_service仅作者结果整理时限60→300秒，取消函数未变。reused-evidence.json逐项列出17个历史边界及复用理由，不复用旧显示状态、当前耗时或整项成功。

旧157项合成测试只作为历史记录，执行revision为1a473bae3，本轮未重跑、不计为当前测试。新增改造已有单元/全量测试为用户提供背景，本轮不重复或冒称已重新验证；真实运行证明的范围以下逐项列明。

## 版本、部署与指纹

- 工作区分支 `chore/record-capability-reproof-1027`，初始干净；HEAD和服务主检出HEAD均为 `106732c3a46cfc7412399104c3e676b01da45182`。
- catalog_revision：`4493be09705a88fafdf42f05430b5f106b2e02575067d7eed3fac2ad2c42154a`；dependencies_hash：`25b063edba0f7e0aeb2cc9ae21afed6fb2b37eae9a7522b0252b49102c632633`。依赖hash为紧凑有序JSON的SHA256，与上一轮口径一致。
- 29项依赖及额外运行路径共49个文件，工作区、主检出字节和目标Git对象逐一相同。前后snapshot完全一致；冻结技能的发布状态/snapshot_digest一致；监听PID `71808,71814`、cwd主检出前后一致。
- 取证窗口：2026-10-27 09:52:48.343889+08:00 至 2026-10-27 10:02:23.380892+08:00。stale原脚本隔离执行前后均8项，且各实现hash与真实目录API一致；未批准、未写正式登记，stale不减少符合现状。
- 部署关联依据用户09:49重启说明、监听身份、HEAD和代码字节；不是每次模型调用内嵌目录hash的证明。

| binding | 当前implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `d8bd795e353693e0b948c276f3219278bf9ec1aafa2ffd8900e61fe72634a128` | 一致 |
| `input.list<encounter>:workflow_v2` | `e6268577b6951965d6cba80bd3dbe55db8906709d23d385e927273fc210fd369` | 一致 |
| `material.compute.medication_math:material_plan` | `2f13553e02eb8198d3094357898159752dc4a88129b949c43b06114be68ba086` | 一致 |
| `material.record.basics:material_plan` | `1808fca49c3c189bb542e86d5146d0130124340ad55fbf4fab4f666a59c4cb3c` | 一致 |
| `material.record.diagnoses:material_plan` | `7c19eeccd5e08c28fa2818f779f5a4946aa282e5bff200fa12f699be153bb696` | 一致 |
| `material.record.medications:material_plan` | `000458e02cfa2fd5bf452f3e69a9541b25b0948883fdcc21016fbfd20293ac1f` | 一致 |
| `template.check_one_record:v1:general_record_check` | `28e190f030e29884293f1b22d05a90bc1e69e177d6aa1a9562b6f95789ced171` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `473138d255c19a41134367d1af4715f3ef41c088ab7b30c2544e2dd26ee6b829` | 一致 |

## 数据集与冻结资产

原四例dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`，版本/file hash现场重新计算一致。record_hash及数组摘要算法沿用25f。仅用版本前8位标识病历；不存在项为原虚构输入，不算新增病历。

| 版本前缀 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

冻结资产仍为：原版单跑 `ff216cd0…/d204445a…`（技能archived，管理员preview）；预取材料 `2b37e769…/fe86e2d3…`（版本未发布，preview）；原文/算术 `2b37e769…/43a8eb7b…`（正式运行）；批量子项 `e6464651…/ae9587b5…` 和壳 `26048a75…/68076410…`（正式运行）。未恢复归档或发布资产。新旧general_input逐字段一致，新增运行请求SHA256、原run关联及材料声明/prefetch双hash见inventory和prefetch-consistency.json。

## 每次真实运行

| run_id | 用途/尝试 | 病历前缀 | 状态 / 报告 | 引用通过 |
|---|---|---|---|---|---|
| `c7daf9de-ce41-475e-9009-901534147caa` | 正式批量-975afb2d-不存在-4459ee6d / 1 | — | success / 父运行，无病历报告 | N/A |
| `a435026e-a87b-4b29-9bd7-ec031fa773a8` | 批量子项 / 1 | 975afb2d | success / completed | 9/9 |
| `a4d81eac-cf5e-44a5-ab27-375eabae59a1` | 批量子项 / 1 | 4459ee6d | success / partial | 7/7 |
| `2d09d645-6d0d-4f62-97ac-a612c7191294` | 粘连日期时刻-单元定位-7e68b798 / 1 | 7e68b798 | success / completed | 4/4 |
| `1777dc92-a092-4daf-a989-d4dbf397facc` | 原版单跑-4459ee6d / 1 | 4459ee6d | success / completed | 7/7 |
| `6f843ba5-55af-4719-907e-d377e4a4d74c` | 用药材料补证-29项 / 1 | 7e68b798 | success / completed | 1/1 |
| `927221e1-7aac-47b1-a207-0ed4e39db0d9` | 材料计算-ddacf3e9 / 1 | ddacf3e9 | success / partial | 5/5 |
| `285b5223-c1b3-4d24-9090-bbd3d6239b63` | 正式批量-975afb2d-不存在-4459ee6d / 2 | — | success / 父运行，无病历报告 | N/A |
| `42aa7bb6-8395-4345-b5f6-f2de5f1b5ba1` | 批量子项 / 2 | 975afb2d | success / completed | 4/4 |
| `e71d6afd-b19e-4427-b630-3d614fac89e1` | 批量子项 / 2 | 4459ee6d | success / completed | 9/9 |

批量输入完全相同：975afb2d、不存在项、4459ee6d，顺序/绑定3/3。首轮有一个子项partial；第二轮两个有效子项均success/completed，不存在项failed/workflow_batch_record_unavailable，无子运行、无模型调用。原壳/子版本均匹配，2个子运行独立并发；原父输入、冻结依赖和本轮子项身份相符。父success不抵消失败/partial。

## 计算、来源与材料核对

病历引用46/46、依据21/21通过；17/17材料块expected=delivered+pending。原文工具共13次，当前完整成功5例、补读引用共40处。无当前续读命中；长页续读仍只局部复用历史证据。

预取29项结果：0 computed、132 missing；8项结果：8 computed、50 missing。两输入的材料声明、prefetch输入/声明hash及deterministic_checks（仅去跨运行fact_ids）均与旧运行逐字段一致。8个computed包括起止时间2、时长2、单次每公斤3、每日每公斤1，均回到实际交付源核字面/质量单位/体重/频次并独立复算。missing保留，不当作成功计算。

动态计算6次computed，模型最终选入4条，保留4条，选入后丢失0；另2次成功工具结果未被模型选入，不能写成全部工具结果都进入报告。保留事实的calculation payload精确hash同时匹配tool_return与actual-send；宿主record_refs相等、原始输入可回溯、实际已交付，datetime/Decimal独立复算逐条通过。3条模型草稿未自带record_refs，最终宿主绑定完整；calculation_source_binding_mismatch=0、calculation拒绝=0。旧warning名calculation_refs_from_host计数为0，不能用该字段替代上述直接核对。

定向粘连日期运行只核原冻结单元两项完整年份时刻：hours_between、days_between两事实均保留；4个输入数字保持，只允许日期/时刻间空白等价，原文范围及实际交付都通过。此例不判断临床适当性。

基本信息首包4/4、诊断7/7、pending均0；总材料覆盖仍有2项pending，不称整份病历全文查全。29项药品全部not_applicable、台账complete；不等于290个临床维度已逐一检查，类别和任务范围仍须药师复核。8项材料台账8/8无缺失/多余/重复，0行not_checked但11个维度not_checked，因此保留partial，不能作为用药材料完整成功样例；本项成功依据是当前29项。

## 变化后的详情与过程投影

7个可读正式运行GET详情均核能力/冻结版本、壳身份和材料绑定；所有GET前后报告hash不变。3个studio_eval正常GET=404，state/label记N/A。当前完成的无逐项清单正式报告仍投影coverage_unknown；analysis_completion=completed与产品覆盖状态是两项独立事实。

正式运行事件共85个开始/结束tool_call_id配对，孤立开始/结束均0；85个结束事件有非负耗时，进度投影170条字段与原事件一致。病历工具参数观测22/22符合白名单；页码8次、关键词6次，仅在内存核有界值，不保存词或患者内容。批量6个行投影（含两次不存在项）的started_at/ended_at/duration_ms字段均存在且与DB相等，不存在项为null；preview.started_at仍为空，不虚构时间。

病历列表ready_only/ids_only返回12项、ran=yes为10、ran=no为2，身份投影字段和返回计数自洽；原四例在可选集合及ran=yes中，ran=no不含它们。这里只证明本机现有数据的列表投影，不推断全部筛选/权限组合正确。日期/院区/分页字符串等未命中的新增分支不扩大验收。

冻结资产均为legacy结果，未生成author result attention，故提醒分组真实路径记未覆盖；不为补测它而修改冻结资产。前端视觉/弹窗、发布/激活/派生壳写入及新页码字符串分支未验，均不属于这8项登记的当前完成门槛。

## 失败、拒绝与审计

首轮4459ee6d partial：problem和reasoning含未在该问题声明的引用占位符；独立结构检查与issue_invalid_placeholder_or_text一致。合同移除该条并保留已核对条目，显式降级为partial/待人工。第二轮完整成功，不覆盖首轮。8项预取partial保留全部11个未查维度及原缺口；成功后不继续重跑。

record_finding共36次、拒绝5次：{"finding_not_searched": 2, "finding_quote_not_literal": 2, "finding_source_not_delivered": 1}；未查询/非逐字/未交付拒绝均保留，后续纠正后成功。合同拒绝1次；coverage_incomplete缺reasons共3条，仍按旧限制如实保留。findings_complete停止审计6份，其他未记录停止码不作推断。

本轮模型HTTP attempt共75次，均qwen3.8-27b；禁用模型/端点0、非Qwen0、缺原始端点审计0，实际状态码分布见summary.model_audit。新增派生对象：{"skills_in_window": 0, "skill_versions_in_window": 0, "encounter_run_bindings": 8, "qa_contexts": 146, "returned_sources": 434, "output_files": 0}。技能/版本为窗口全库计数，其余按显式run_id统计；父子后代集合等于inventory，无未收录派生运行。

取证采集器曾在两个独立运行期间错误按inventory末项关联8项preview，输入一致性断言阻止了错误登记；已改为按显式run_id唯一关联，并重查原8项终态和请求，无新增重跑。另一次终态前预取读取未得到尚未持久化的trace，终态后完成核对。属于采集器问题，生产运行和数据未改；见collector-corrections.json。

## 交付与遗留边界

报告、registration-draft及证据目录构成本轮交付；草稿8项均使用当前revision、当前29项dependencies及implementation_hash、当前真实成功run_id，reused_success_run_ids为空；批准字段全部null。schema、报告hash、最终manifest、完整内部病历标识泄露扫描、正式登记字节及Git写入边界另由verify_delivery.py核验。

单次/少量成功不证明稳定率；两例partial不被抹去。clinical_review_status、分类适用性、药师结论未审批；资料缺口、未查维度、材料pending及既有空检索/分页/异常收尾等未覆盖限制不因READY消失。目录外代码hash是外部部署关联，未建立新的逐调用证明协议。正式登记写回、独立批准及发布留待用户审阅。

STATUS: READY
