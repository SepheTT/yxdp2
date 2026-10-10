# 逐项小包 PR4a：病历上下文原文

状态：READY（PR4a 宿主上下文送达）；真实临床判定仍未闭环，范围内 8 项全部需人工。

目标：宿主按检查项声明一次准备本次就诊上下文，按既有容量实际发送可引用原文；无法定位、歧义或无法唯一关联时记缺口，不猜、不跨就诊。完成条件为声明、共享准备、歧义、容量、引用隔离、恢复回归通过，平台零跳过，唯一一次 s4 或受限环境可运行脚本交付。

已读 AGENTS 执行标准、两份优先文档、创建协议/能力来源索引、主仓主方案 §3.4/§5/§PACK-PR4/§15、PR2/PR2-fix/PR3/PR3b/plain-query、scope-first 与 scope-basis 接线报告。主方案 §15 和本次任务已授权 PR4a 与二选一路径，沿用已有确认，不重复请求批准。

## 接线方案与现场库存

- 主轨：现有 Python tool_runtime_v1 / per_check_packet/v1，check_items/v1，medication_entries；不创建新 runtime。
- 选 input_scope.fields：PR1 的 FieldSelector/InputScope 已贯穿保存和冻结；扩展 context selector 的 record_source（文书类型优先序、字面关键词、可选关联文书类型与原文字面锚点唯一性约束），无须引入 record_documents/v2 结果及消费者修改。context 声明只用于病历输入，不进入 focus_fields 或指南查询。
- 现场缺口：per_check_packet_input.PacketInput.read 对 context 的 entries=[]；general_task_service.freeze_packet_run_options 的 context catalog 只有表单字段。
- 复用：BoundRecordReader.sections/read；BoundDocumentInput.dispatch/returned；patient_record_run_context.revalidate；DocumentDelivery；原 resolve_item_basis / object_basis_present / qualify_item。正文不使用患者事实摘要代替；原对象行仍必需，上下文不能替代对象依据。
- API/DB 只读库存已核：指定草稿存在、未发布、4 项、2 个表单字段；目录 complete，病历原文和 ACL owner 代码在场。技能/package 库存计数见 inventory.json；不新建 package/template/知识文档或规则资产。仅复制指定未发布测试草稿及四项声明。
- 同就诊麻醉记录有三份；只读定位计数表明仅第 74 页包含所声明的开始/结束词。宿主读取候选后按声明词核唯一性，不按目录第一份猜测；多份关联文书、多份匹配文书或单份关联文书内重复的声明锚点，记歧义 gap。锚点是声明的字面定位约束，不是手术实体解析；不能据此证明临床事件语义完全对应。
- 规则 N/A：PR4b，本包不消费。硬判/非硬判及证据要求完全继承四项原声明与 v1 政策；未交付/歧义/缺失不能支持硬判缺失或无问题，临床结果仍待药师审核。

Now：最小 selector 扩展、宿主缓存/窗口容量、指定离线与一次真实验收。Later：PR4b 本院规则。Not needed：专病代码、新解析、模型/预算/指南检索/证据门语义修改、发布、Git 写操作。

## 离线验证

最终聚焦 150 项通过，失败/错误/跳过均为 0，44.029 秒：11 项上下文合成回归、1 项真实 PG 回执/发送/封存/恢复、138 项原 packet/引用/范围回归。最终平台 2638 项通过，失败/错误/跳过均为 0，696.700 秒。最终聚焦与平台冻结 19 个生产/测试/manifest 文件，终态哈希漂移为 0。平台 manifest 保持原 108 组及其顺序/内容不变，仅末尾追加第 109 组。

新增回归覆盖声明限定与未知字段拒绝、目录不完整、找不到字段、多份文书匹配、关联文书缺失/重复、单文书重复关联锚点、不同文书类型回退、跨对象/检查共享、OCR 仍由原 owner 判断可引用性、低质量与身份错配、容量裁剪、未发送/裁剪尾部引用拒绝、恢复回执及恢复不重读/不重发。引用拒绝使用真正存在于完整窗口但未发送的唯一尾部片段。

## 一次真实 s4

- 测试草稿 `48a93a9a-a6d1-49ad-8640-da8209224c5c`，基于 `ce28bd00-d308-4a8b-aad4-0b8bc275a260`；标签为“PR4a 病历上下文 测试资料 Claude 代确认”。只增加四项的 7 个 context selector，其余 CreateSkillVersionRequest 内容逐字段核对一致，bundle 保留；新旧草稿都未发布。
- 运行 `bf056927-2634-4250-ac5a-04317f838196`。8017 隔离后端、启动前确认 Redis DB 9 为空、随机 agent_runtime schema；执行前连接数 27，持有同一全局测试锁。8000/3000 未重启。只提交一次，未重跑。
- 表单输入哈希与 plain-query 一致，对象清单/顺序一致，模型集合一致，禁用模型使用为 false。原始输入哈希见 real-summary.json。
- 当前范围先判仅对象 2/7 留在范围内，1/3/4/5/6/8 范围外；plain-query 的范围内对象是 1/2/6/7。范围算法、模型与政策未修改，观察到的模型范围结果不同，因此两次成本不能作性能改善的因果证据。

下表全部来自冻结输入及持久化 actually_sent/sent_ranges；两对象同项送达相同上下文窗口。各字段窗口可能重叠，字符数不能直接相加为整包容量。“信息形态”仅指测试脚本命中字面标签及类别/名称/时钟/年龄/重量形态，不证明临床适用性、时刻含义或事件对应已正确判定。

| 检查项 | 声明字段 | 实际送达文书 / 页码 | 窗口数 / 字符 | 标签 / 信息形态 | context gap |
|---|---|---|---:|---|---|
| selection | incision_category | 手术记录 / 11 | 6 / 264 | 是 / 是 | 0 |
| selection | procedure_name | 手术记录 / 11 | 7 / 164 | 是 / 是 | 0 |
| duration | procedure_end | 麻醉记录 / 74 | 2 / 3575 | 是 / 是 | 0 |
| first_dose_timing | incision_start | 麻醉记录 / 74 | 2 / 3575 | 是 / 是 | 0 |
| first_dose_timing | anesthesia_start | 麻醉记录 / 74 | 2 / 3575 | 是 / 是 | 0 |
| pediatric_dose | age | 入院记录 / 3 | 6 / 91 | 是 / 是 | 0 |
| pediatric_dose | weight | 体温单 / 64 | 2 / 377 | 是 / 是 | 0 |

本药停药时间继续由原 complete_object 的医嘱对象原文承载，不另造标准化时间或字段来源。体温单使用已有 OCR 物理原文及 owner 可引用性，未改 OCR 准入。

对象 2 的 7 个字段各准备 1 次，对象 7 各 0 次，共 7 次逻辑准备；两对象均实际发送。本次无 context 容量/缺失/歧义 gap。实际引用沿用原依据门，接受的依据角色与页码如下；所有结论代码仍为 manual_required。

| 检查项 | 对象 2 已接受依据 | 对象 7 已接受依据 |
|---|---|---|
| selection | object_original 59、11；reference_original 8 | object_original 61、11；reference_original 8 |
| duration | object_original 59；reference_original 9 | object_original 61；reference_original 9 |
| first_dose_timing | object_original 59、74；reference_original 9 | object_original 61、74；reference_original 9 |
| pediatric_dose | object_original 59、3、64；reference_original 11 | object_original 61、3、64 |

**有据的 issue / no_concern：均为 0。** 32 个对象×检查项中，24 个宿主范围外，8 个模型提交且全部 manual_required；技术封存核验通过，不能据此称临床判定成功。对象 2 duration 拒绝 1 条 object_original 引用，对象 7 pediatric_dose 拒绝 1 条 reference_original 引用，均为 quote_not_actually_sent；页码不匹配 0，格式失败 0，对象错配 0。

缺口分布：input_gap 8、manual_required 8、citation_rejected 2、literal_claim_unverified 3。病历 context gap 为 0；8 包都有 packet_reference_incomplete_section，first_dose_timing 与 pediatric_dose 的 4 包还带 packet_reference_unavailable。每项指南准备均搜索 1 次、读取 3 次，在 read_limit 停止。plain-query 原来 16 项也都有 input_gap；这证明上下文缺失不是全部人工结论的唯一阻断因素。本包不修改指南检索、读取预算或输入缺口降级语义。

| 指标 | plain-query | PR4a 本次 |
|---|---:|---:|
| 范围内模型提交对 | 16 | 8 |
| issue / no_concern | 0 / 0 | 0 / 0 |
| manual_required | 16 | 8 |
| citation_rejected 项数 | 1 | 2 |
| 页码不匹配 / 格式失败 | 0 / 0 | 0 / 0 |
| 模型 HTTP 尝试 / 逻辑调用 | 27 / 27 | 12 / 12 |
| 输入 token（含缓存） | 110692 | 63817 |
| 数据库 duration 秒 | 112.941 | 77.842 |
| 墙钟秒 | 114.114 | 78.611 |

本次输入 token 用量未知数为 0，缓存输入 12288 token。比较仅为本次观察值；范围内包数减半，不能宣称 PR4a 提速或降低每项调用成本。

## 实现边界

- 目录必须 complete；按声明的文书类型优先序读取同就诊候选，用关键词筛选物理原文单元及相邻单元。字段/文书/关联锚点缺失或重复均记明确 gap；患者事实仅作现场库存核查，不作为引用原文替代，也不用事实条数推断手术台数。
- 缓存限定本父运行，文书读取和字段准备跨对象共享，命中缓存仍重新检查权限/取消。指南原文先按原路径准备，上下文利用剩余容量；按真实请求估算裁剪，保留宿主原始定位。单文书预备读取上限 48000 字，超过时显式记 packet_context_read_limit，不改模型预算。
- delivery 的窗口先 staged，只有模型输入确实发送才产生 sent_ranges；引用沿用现有依据门。上下文仍是 object_original，但对象自身原文仍须存在，不能用上下文替代对象依据。
- 恢复复用已冻结 packet 与发送回执；不重新读病历或调用模型。

## 清理与交付

- 唯一真实运行的隔离进程已停止，随机 schema 已删除，Redis 9 自有键删除 2 个、剩余 0。测试库数量 0；PR4a runtime schema 数量 0；.private-run 不存在。
- 临时依赖链接 3 个已删除，剩余 0。新旧草稿均未发布，新草稿 bundle 存在且未随私有正文清理删除。
- 病历相关交付物仅保留文书类型白名单、页码、布尔、结构代码、计数及哈希。捕获正文、SSE、工作簿与后端私有日志已删除；离线日志仅保留测试名/状态/统计及其他行哈希。
- 只改本工作区文件；无 Git 写操作、主仓修改、SSH 或技能发布。原有 .codex-out/ 未改动。

证据目录：`per-check-packet-pr4a.evidence/`。最终验收以 `focused.log` / `platform.log`、对应 `*-exit.json` / `*-cleanup.json` / `*-source-hashes.json` 为准；`before` / `baseline-before` 为开发阶段诊断，不是最终通过结果。真实验收见 `test-draft.json`、`real-summary.json`、`saved-diagnostics.json`、`real-cleanup.json`；终态见 `final-state.json`、`manifest-check.json`。`delivery-source-hashes.json` 固定交付源码/脚本/报告哈希。

Now 已完成：声明、上下文定位与共享准备、裁剪/发送回执、引用隔离、恢复、指定离线与一次真实验收。Later：PR4b 本院规则。指南 read_limit / incomplete_section 是已观察到的独立阻断，本包保持原行为；原文送达不等于 issue/no_concern 已成立，也不证明临床事件语义对应。Not needed：扩展模型/预算/全局政策、新病历解析、发布或 Git 写操作。

结论：READY — PR4a 上下文送达机制；临床判定结果仍为 manual_required，不将技术封存或字面信息形态计作临床通过。
