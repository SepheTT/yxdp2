# 病历能力主干增量重新取证（2026-10-25f，补证更新）

**READY：8/8 项通过限定范围取证；等待独立审阅，草稿未批准。** 正式登记未改，全部 approved_by/approved_at 为 null。通过仅覆盖冻结输入、材料、来源、算术及失败语义，不批准临床判断。

## 每项结论

| binding | 结论 | 证据与复用范围 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 沿用25f原证据（1a473bae3），指纹一致；8/8 报告绑定一致；4 份 completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 沿用25f原证据（1a473bae3），指纹一致；三项输入/顺序一致；两个有效子项 success/completed，不存在项 failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 沿用25f原证据（1a473bae3），指纹一致；预取8项computed来源及独立复算通过；同输入同结果；动态选入6条，保留6条。 |
| `material.record.basics:material_plan` | 通过 | 沿用25f原证据（1a473bae3），指纹一致；原版基本信息首包4/4，pending=0；报告completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 沿用25f原证据（1a473bae3），指纹一致；原版诊断首包7/7，pending=0；报告completed。 |
| `material.record.medications:material_plan` | 通过 | 当前补跑；当前29项首轮success/completed；台账29/29 complete，无缺失/多余/重复，行级与维度级not_checked均0；29项均not_applicable。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 沿用25f原证据（1a473bae3），指纹一致；精确模板5例；4例完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 沿用25f原证据（1a473bae3），指纹一致；4例completed报告有成功原文读取和已核对引用。 |

## 目标与边界

在基线 `788d05f03` 上补齐 `material.record.medications` 的同一29项输入。完成条件：运行 success、报告 completed、台账条目完整且行级/维度均无 not_checked；每种输入最多3次，成功即停。首轮达到门槛，29项1/3次、8项0/3次，8项旧partial保留。其余7项按用户明确授权，在8项依赖及implementation指纹一致后沿用25f原证据，不冒称在新revision全部重跑。

Now：真实补跑、核对、更新报告/证据/未批准草稿。Later：药师复核、独立审批及原未覆盖分支。Not needed：生产修复、修改资产、正式登记、发布或扩大评测。已重读AGENTS、开发指南、技能创建协议、能力来源索引与原验收协议；不创建、改造或接线skill，生产实现/接线审批N/A。

取证脚本先丢弃继承环境映射，并启用敏感文件/写入/网络审计门禁；不读取或打印 .env、凭据文件或真实环境变量。SQL一律先 SET TRANSACTION READ ONLY，仅访问127.0.0.1:8000及指定本机PG；原文/完整病历标识仅内存核对，落盘为白名单摘要。不改backend生产代码、既有技能/版本/病历/资料/用户数据、963721a2/b28d80d2或正式登记；未commit/push、未SSH。只新增preview运行及正常派生审计数据和25f交付文件。

## 版本、部署与指纹

- 当前基线/服务主检出：`788d05f030f0ca04b936171abf13d058ad04bb8b`；工作树HEAD保持 `1a473bae3332c30c44df0605b1e5d2d9eb5f07f5`，没有切分支或改生产文件。
- `git diff 1a473bae3 788d05f03`仅 `backend/app/services/tool_loop_budget.py` 两处收尾提示文本变化。目录29项依赖无变化；12个单独核对的运行/显示文件中仅该文件hash变化，服务主检出字节逐个等于788d05f03 Git对象。
- catalog_revision：`e47c73bbf3ba92a36001f09bee779ddc9547381251c6dacf8847d60a1b932ae7`。
- dependencies_hash：`4affe5f9afb2a56a62a2108a578ae30fc6a66e0323fa31cbd70fc7a427a898f5`（紧凑有序JSON的SHA256）。
- 8项implementation_hash与原25f完全一致，补证前后snapshot完全一致；冻结技能版本/发布状态/snapshot_digest及监听PID/cwd前后相同。监听cwd为主检出，部署关联依赖用户已重启说明、监听身份和版本字节；非逐调用内嵌代码hash。
- 补证窗口：2026-10-25 19:31:29.177305+08:00 至 2026-10-25 19:33:36.430344+08:00。详见 `tasks/platform-capability/acceptance/record-real-acceptance-2026-10-25f.evidence/supplement-788d05f03/snapshot-before.json`、`snapshot-after.json`、`listener-before/after.json`、`assets-before/after.json`。

| binding | implementation_hash | 与原25f/补证前后 |
|---|---|---|
| `input.encounter:authoring` | `3587fb1bf1c0f64620094ddc94a1a232e4b158a629b55b26209b4cae324265c6` | 一致 / 一致 |
| `input.list<encounter>:workflow_v2` | `5cd50ac6df4eaf8326e3fec05a9b73e4897a58644a5ca749a6fd37a7330ebab0` | 一致 / 一致 |
| `material.compute.medication_math:material_plan` | `457fc34e12dd50fb91ed06366e4a384b6b616353ef6bddf8f72c8de301760f04` | 一致 / 一致 |
| `material.record.basics:material_plan` | `9a33dcb3fa3a7ca7732ebc1cf0e9db0e7fea485cd3cae99ea2953aa413ab1281` | 一致 / 一致 |
| `material.record.diagnoses:material_plan` | `399240b664aa18bdb0011e6f43a98af3ddde8850b4d6de27ab81e3988aa50946` | 一致 / 一致 |
| `material.record.medications:material_plan` | `f82eac054a1f964c0ee5f6cabd07fb0ce4b0cdd0b5477f52c603f04d4b3e7cca` | 一致 / 一致 |
| `template.check_one_record:v1:general_record_check` | `b32ef8f2a211f161b84fca8379912c5df8e77f4420a8ccc9df60d5748c43fda1` | 一致 / 一致 |
| `tool.patient_record_read_original:deep_agent` | `a6f0327ebc6bb733a109259e23cf661f691f43c3e59d3936654b3ce33e9d516f` | 一致 / 一致 |

## 数据集

沿用原四例，dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。版本/file hash已现场重核；摘要见dataset.json，不输出患者身份。补跑从原run读取同一skill_id、skill_version_id与general_input，仅内存重放；请求SHA256、原run关联及材料声明/prefetch双hash逐字段一致证据见补证request-provenance.json和prefetch-consistency.json。确定性结果仅去除跨运行fact_ids后比较，完全一致（本29项输入0 computed/132 missing，未抹去缺口）。

## 补跑逐次记录

| run_id | 输入/本次尝试 | 运行/报告 | 台账 | 行/维度not_checked | KB交付遗漏 | GET完成状态 |
|---|---|---|---|---|---|---|
| `cddd603e-db9b-44c5-8e6e-186d42b443e4` | 29项 / 1 | success / completed | 29/29，complete；29项not_applicable | 0 / 0 | 0 | HTTP 404；N/A（studio_eval） |

新增1次模型HTTP attempt，qwen3.8-27b，HTTP 200；MiniMax模型/端点调用0，非Qwen调用0，缺原始端点审计0。运行耗时78.752秒；started_at为空，如实保留，不虚构开始时间。病历引用2/2通过同病历同运行、逐字、实际交付范围及可引用性核对；合同拒绝0、JSON解析错误0、coverage_incomplete 0，GET前后报告hash不变。无record_finding调用、无停止原因记录，不能推断不存在的停止码。
新增派生对象：{"encounter_run_bindings": 1, "output_files": 0, "qa_contexts": 67, "returned_sources": 47, "skill_versions": 0, "skills": 0}。技能/版本为本补证窗口计数，其他按显式run_id计。

## 失败记录保留与累计统计

补证首轮即成功，本次没有失败尝试。原25f的失败/partial未覆盖或改写，原始9次运行及逐次拒绝/停止/GET标签、源核对、计算保留、负例边界、157项定向合成测试记录完整保留。原报告、草稿和汇总原字节另存补证目录original-25f-delivery；这些合成测试是1a473bae3时已执行记录，本次未重新运行，不称为788d05f03新测试。

| 原run_id | 材料/次数 | 报告与已查结果 | 原失败证据 |
|---|---|---|---|
| `d029f1e3-40ef-49aa-9406-23f0985b1b6d` | 29项 / 原第1次 | partial；29/29，28项not_applicable、1项not_checked | 10个维度not_checked；KB遗漏retrieval_deadline_exceeded（本次重新核对）；同期构建负载为用户提供背景，未在本次独立重现。 |
| `06d62e32-63e0-4228-a358-5b96c3975bfa` | 29项 / 原第2次 | partial；29/29，28项not_applicable、1项not_checked | 首轮JSON解析错误1次；第二轮scope_decision修复后保留not_checked（原trace本次重新核对）。 |
| `8bdf8e90-6360-45be-8539-8b82e1fddf2b` | 8项 / 原第1次 | partial；8/8，仍有未查维度 | 原partial完整保留；本次29项已满足binding门槛，8项不重跑。 |

累计10个运行、9份病历报告，完成度{"completed": 5, "not_completed": 1, "partial": 3}；模型调用82次（原81+补1），禁用模型/端点0。引用51/51、依据13/13、材料块27/27覆盖计数自洽。原计算证据动态选入/保留6/6、原文工具4例完整成功、精确模板4例完整成功均沿用；补跑不增加这些原runtime的成功计数。

## stale前后与交付

补证stale前8项、后8项，集合相同；目录API的8项hash与隔离执行原stale_acceptance.py结果一致。隔离仅替换内存功能开关，未调用真实配置加载；工作树相关目录依赖与服务字节已逐个核对一致。正式登记未写回且草稿未批准，stale不减少符合现状，不能将8/8取证写成正式accepted。

当前草稿以788d05f03为基线。7项分别记录reused_success_run_ids和原证据revision，fresh_success_run_ids为空；用药材料记录本次fresh_success_run_ids。报告/草稿引用当前补证snapshot；根snapshot-before/after、runtime-code-hashes及原脚本仍是原阶段历史材料，禁止把它们当成当前revision。根summary/inventory/binding-evidence已合并，原始版本有归档；当前manifest与delivery-check重新核对最终字节、schema、审批空值、隐私标识和工作树边界。

## 遗留风险

- 当前29项均判not_applicable，无需维度对象；“维度not_checked为0”不表示逐一做了290个临床检查，类别/适用范围仍须药师复核。材料record.medications仍有projection_partial/undetermined_medications提示；completed按本次冻结任务范围解释。
- 报告仍保留record_evidence_missing 1条、basis_not_found 16条及132项确定性计算missing；基本信息/诊断子块仍有pending。它们没有变成已查，也不因目标药品台账complete而消失。
- 既有8项输入仍partial；本次证明29项当前成功，不证明所有输入稳定成功，单次成功不构成稳定性统计。
- studio_eval正式GET为404，显示state/label为N/A；原正式报告completed与incomplete/coverage_unknown的独立状态、局部coverage_incomplete缺reasons仍保留。
- 原版首跑1次computed因最终JSON不可解析，模型选择状态未知；真实粘连日期成功只含完整年份。分页/续读/异常收尾等原未覆盖分支与部署非逐调用hash关联限制不变。
- 正式登记、药师结论、独立审批与发布均未执行。

**READY：8/8项限定范围取证完成；未批准草稿交付。**
