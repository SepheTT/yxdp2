# PACK-PR3：宿主资料声明、检索、读取与小包交付

状态：**PARTIAL / NOT READY（真实资料适用性尚未通过，不建议启用）**。

PACK-PR3 接线已实现；四个指定包确实发送了 2015 指南原文，也经原依据门校验。但本次命中没有证明是围手术期条款，当前投影没有章节路径；对象 7 的 selection 另有提交格式失败。不能把“同一指南原文已交付”当成“相关规范已正确支持结论”。最终离线验收已全部通过、零跳过；真实质量限制仍保留。

## 目标、边界与接线依据

唯一目标：根据冻结检查项的 references，在宿主准备阶段有界取得原文，并把实际发送窗口送入现有依据门。不得由包内模型补检；不得绕过绑定、ACL 或文档版本；缺口显式保留。

已读取工作区 AGENTS.md、两份优先文档、Skill 创建协议及能力来源索引；方案从主仓只读读取第 4、7、PACK-PR3、14 节；PR2 与 PR2-fix 报告已读。任务指令已明确批准该接线和测试资料，未额外请求确认。库存经本机 API 与只读数据库核查，复用现有用药技能及其绑定 KB，不新建 skill family、package、template 或规则资产。

主轨仍为 Python deep_agent / tool_runtime_v1 的 per_check_packet/v1。事实 owner 为 per_check_packet_service、PacketInput、search_skill_kb payload executor、read_skill_kb_section、document_retrieval_gateway、HostReceiptRegistry / DocumentDelivery 与 check_items_contract。未做 PR4/5/6，未改变模型、S/O/C/T、并发槽、全局部署或资料适用性政策。

## 实现

- `per_check_packet_retrieval.py`：纯 query 与 selector 消费、文档标题与 canonical parse/projection 身份冻结、一次逻辑准备、准备计数/耗时/缺口。query 仅含本项 label/instruction、声明 focus_fields 的原值、核准标题与字面章节；Unicode/空白规范化，用户值为 JSON 数据，原文及 offset 不变。
- references 未填或 null 继承冻结技能资料；显式 `[]` 不准备外部资料。指定 doc_id 只能缩小绑定范围。不可用、无资料、缺章、同名定位歧义、版本变化、定位/容量上限均留缺口，不转全局 KB、不猜标题或章节。
- 精确章节走现有 reader；其他声明走一次 search，再按实际 source_chunk_id 最多读取 3 个定位单元。无章节锚点时每次仅读当前 canonical 单元；仍披露后续未读范围，不能宣称完整章节。没有搜索/读取失败后的跨路线补检。
- 仅 packet 宿主给 search 开启 query_title_context；gateway 已核准 named_topic 锚点在 skill top_k 裁剪、渲染、mint 前保留，最多两个，候选预算不增。普通技能与 Default Agent 的默认行为不变。
- reader 增加宿主 doc_id 与单元数参数；精确 ID 消除标题别名选择，名字无法唯一定位时原错误仍保留。锚点请求缺章返回 section_not_found，避免迭代器异常。小包单元读取优先精确 chunk_id，不能被共享 block/table 标识的较早单元替代；没有精确 ID 且别名匹配多个单元时显式报歧义。单元读取不回退章节首部；显式章节读取及普通 reader 保持原行为。
- 使用既有预算 payload 估算，先保必需原文/检查项/tool schema，资料使用剩余容量并留请求与纠正封套余量；不裁掉业务原文，最终 HTTP admission 原封不动。prepare 与 actually_sent 分开；只有保留并实际发送的窗口能供原依据门引用。
- 小包 accumulator 恢复窗口时同时恢复 KB receipt，首次校验、纠正、持久恢复/汇总都继续走原引用授权与依据门。Skill Studio 与普通 launch 调用点均传入现有连接以冻结资料身份。

## 测试草稿

- 技能：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`。
- 基准：`98ba2c3f-2f8b-4675-affc-cd0fd7359442`。
- 新草稿：`ce28bd00-d308-4a8b-aad4-0b8bc275a260`，标签 `PACK-PR3 测试资料 Claude 代确认`，未发布；清理后再次核查 bundle_root 仍存在且不在已删除 capture 目录中。
- 仅 selection、duration 增加 `references: [{doc_id: "3c5ba92b-8d35-4fab-a53c-bfec1e42d687"}]`；其他业务字段逐项与保存后内容核对一致。框架生成的身份/时间字段除外。
- 文档：《抗菌药物临床应用指导原则（2015年版）.pdf》。实际 parse：`prun_469baac92429afe31041d6c103b39302`；projection：`drp_76a7cded412309e92975904078c88f5a`。
- 当前 canonical units 没有任何 section_path，不能填写虚构的围手术期章节定位。基准另外两项 references 未填，按已确认方案继承技能整体资料；未为了降低测试成本改成空数组。

## 唯一一次真实 s4

运行：`c599c20e-ffb4-422d-9e4c-38bd9b53558b`。复用修复后基线的完整表单值与同一就诊；表单哈希、绑定身份及模型集合均核对。真实运行期间生产文件未改动，运行代码哈希存于 real-analysis.json。**随后离线发现并修正 reader 单元锚点定位问题，最终 reader/retrieval 代码尚未再次真实运行；不能把该真实记录称作最终代码的真实通过。**

8017 隔离实例、Redis DB 11、随机 packpr3_eval_* schema、工作区临时 .private-run/。没有重启 8000/3000。DB 13 非空的预检停止，没有清理该库；DB 11 使用前为空，仅清理此次实例生成的 2 个键。隔离进程已结束、schema 已删除、Redis DB 11 剩余键 0，病历正文、流、日志、响应、workbook 和 artifact 私有目录已删除。

| 对象 | 检查项 | 实际发送的指南页码 | 原文字数 | 章节 | 最终代码 |
|---|---|---|---:|---|---|
| 2 | selection | 5、21 | 705 | 投影未提供 | manual_required |
| 2 | duration | 21、5、82 | 1,090 | 投影未提供 | manual_required |
| 7 | selection | 5、21 | 705 | 投影未提供 | not_checked |
| 7 | duration | 21、5、82 | 1,090 | 投影未提供 | manual_required |

四包上述窗口均 actually_sent=true；每单元文档身份、物理页码、发送长度及 SHA-256 保留于 real-summary.json。每包仅一次逻辑准备、一次 search、三次有界 read；重复单元不重复交付。它们均有 incomplete_section 缺口，模型没有补检工具。

资料适用性限制：只读词项计数发现，第 5 页所交单元含“结核”，四包所交原文均没有“手术”，第 82 页单元含“预防/疗程”。这不是医学适用性证明；不能据此称已交付围手术期规范。不得猜章节或在此次任务中改指南投影来掩盖这一缺口。这是真实运行所用代码的结果；最终锚点定位修正可能改变实际读到的单元，尚未真实复验，不能把结果直接归因为资料 owner。下一步须人工核准章节/条款与检查项主题，并在批准后验证最终代码的实际适用性。

对象 2 的 selection 另有 object_original_not_for_object / citation_rejected 等依据缺口；对象 7 的 selection 与对象 2 的 pediatric_dose 最后提交仍为 packet_submission_shape，保持失败，不放宽 PR2 解析器。

| 指标 | PR2 修复后基线 | 本次 |
|---|---:|---:|
| 持久耗时 | 76.873 秒 | 102.041 秒 |
| 客户端墙钟 | 未保留 | 102.657 秒 |
| 生成 HTTP / 逻辑调用 | 28 / 28 | 24 / 24 |
| 输入 token | 30,097 | 75,421 |
| 未知 usage 次数 | — | 0 |
| 格式失败包 | 2（末次归一化前） | 2 |
| 汇总 not_for_object 项 | 2 | 1 |

耗时增加 32.7%，输入增加 150.6%；不能宣称性能改善。16 个范围内包合计 16 次资料准备、16 次搜索、48 次有界读取，准备时间之和 18.908 秒（串行准备）。另外两项按继承语义也准备资料，这是保持草稿其他项不变的结果。24 次仅为 llm_call_audit 中的生成调用，不包括检索 embedding/rerank 外呼；后者次数未单独实测。

| 对象序号 | 最终结论代码分布 |
|---|---|
| 1 | manual_required 4 |
| 2 | manual_required 3；not_checked 1 |
| 3、4、5、8（各自） | out_of_scope 4 |
| 6 | manual_required 4 |
| 7 | manual_required 3；not_checked 1 |

固定分母 32；模型提交 14 项、宿主范围外 16 项；原公共 seal 和 workbook 生成已核验。父 success 不代表所有项完成或临床结论成立；实际无 issue/no_concern 通过。

## 离线验证

首次聚焦 130 项出现 1 个错误：KB receipt 的窗口跨度未显式加入包行 source，accumulator 的 source_ranges 要求 start。修复后 130 项通过、零跳过。去掉导入测试类造成的重复发现，并增加真实 reader 同名/缺章、容量不裁业务原文与 authority 异常回归后，127 项通过、零跳过。另补的 reader 锚点回归先复现 1 个失败；章节回退修正后，增加共享 block 标识又复现 1 个失败。两者均修正后，最终聚焦 **128 项通过、失败 0、错误 0、跳过 0，42.051 秒**。

覆盖 query/selector、继承与显式空数组、无资料、范围缩小、同名歧义、缺章、named_topic top_k 保留、跨版本准备结果清除、部分章节、容量裁剪、未发送/发送后的窗口，以及恢复后原依据门。说明书分支的 test_document_named_topic_retrieval、test_document_retrieval_boundary、test_label_section_review_fixes 和既有 bound delivery / packet PG 流程均包含于聚焦集。

中间平台：2,605 项全部通过，零跳过，674.615 秒；由于后来追加锚点回归并修正生产代码，不作为最终验收。最终平台：**2,606 项全部通过，失败 0、错误 0、跳过 0，645.745 秒**（platform-final.log）。最终源码与最终聚焦/平台启动哈希一致，git diff --check 通过。使用 /tmp/yxdp2-test-all.lock 互斥；独立 packet_pr3_20261010_test 库；每次启动前记录 pg_stat_activity，达到 45 时每分钟复查；同一时间只有一套测试。manifest 仅在末尾追加新测试组，旧内容与顺序保留。依赖临时链接复用主仓安装，没有安装依赖；临时依赖链接已移除，测试库删除记录和实时 pg_database 查询均确认不存在。测试日志交付前缩减为用例代码/计数，原日志哈希保留；isolation 明细仅保留计数/字节数/哈希。

## 交付与未决事项

Now：PACK-PR3 接线、未发布测试草稿、离线验证、一次真实运行、窗口/页码/调用/计数/哈希证据。

Later：人工核准围手术期章节与检查项关注主题；在批准的准确资料声明下验证最终代码的质量；PR2 两个残余格式失败及页码引用错误分别处理。未批准前不改主题/selector，不补跑本例，不启用。

Not needed：PR4 本院规则/通用文书对象、PR5/6、改预算/模型、增加服务、大规模评测。

未执行 git fetch/rebase/checkout/commit/push，未修改主仓，未 SSH，未发布技能。既有 .codex-out/ 保留。提交由 Claude 处理。最终实时检查确认测试草稿仅有 1 个运行、未发布；隔离端口关闭、随机 runtime schema 和测试库均不存在。

执行偏差：读取旧测试脚本时，终端输出中出现构造连接串的源码行；另一次配置源码读取含配置字段/默认地址行。优先说明文档读取还输出了连接串示例。未打开 .env/.env.* 或 secrets，未输出从环境/运行时配置取得的凭据值。此偏差违反用户源码输出限制，不能描述为全过程满足该项约束。病历提取和摘要始终采用明确结构/代码/计数/哈希白名单，未把病历原文或身份输出到终端/交付物。

证据目录：`tasks/platform-capability/per-check-packet-pr3.evidence/`。重要文件为 draft-identity.json、real-summary.json、real-analysis.json、real-cleanup.json、最终测试日志/退出/源码哈希/清理记录及脱敏脚本。
