# 逐项小包：章节未读全与 issue 门禁

PARTIAL — 最小通用修正、157 项聚焦回归及 2645 项平台零跳过验收均完成。唯一真实 s4 已完成，临床结果仍全部需人工，不能宣称问题判定闭环。

目标是移除“规范章节未读全就无条件人工”的提示及宿主门禁。完成条件：实际原始提交与最终码逐包核对；只允许已送达、逐字、通过原依据门的对象原文及规范/本院规则原文支撑 issue；相同章节缺口仍阻断 no_concern/not_applicable；其他缺口及引用安全语义不变；平台零跳过；一次同草稿真实 s4 及清理。没有约定必须产生 issue，不以强迫模型给问题结论替代证据。

已读本工作区 AGENTS Decision and Execution Standard、两份优先文档、创建协议与实时能力来源索引、主仓方案 §5.2/§15、PR4a 报告。沿用用户已确认的 Python tool_runtime_v1 / per_check_packet/v1、check_items/v1 和 medication_entries 接线；本任务不创建/迁移/发布技能，不重新要求确认已授权范围。只读库存：指定草稿存在、未发布，4 检查项、2 输入字段；文书目录 complete，数据库 skill 3881 / package 81。代码中的 resolve_item_basis → object_basis_present → qualify_item 为实际依据门。

§15 口径沿用：issue 要对象原文及规范/本院规则原文至少一类；no_concern 默认保持原要求，显式逐项声明后才可院内规则替代。当前基线 require_packet_executor 仍以 packet_pr4_policy_not_available 拒绝 basis_policy/local_rule_ids；本次不交付 PR4b，不将元数据中存在该角色误称为已接线。实际本次依据只有 object_original/reference_original，原 v1 assessed_basis_roles AND 要求保持不变。

## 原运行只读诊断

运行 bf056927-2634-4250-ac5a-04317f838196。读取 general_runs 的封存报告，以及 workflow_v2_iteration_items 的 frozen_input_json、result_json.submission 和 attempts_json.packet_responses。原始响应用现有 parse 解析，患者值只在内存中使用；对外交付只投影代码、计数、页码、哈希。共八包、11 次包内原始响应（含三次纠正），**每次原始 conclusion_code 都是 manual_required**。模型最后提交 → 台账宿主提交 → 父报告均一致，实际 issue/no_concern 降级 0 包，属于 (b)，不属于 (a)。

理由分类使用明确文字模式，仅是模型理由的分类，不是独立证实的临床缺失。主类别：指南不全提示 6 包；缺信息/歧义 2 包。优先归入指南不全，类别可能同时含缺信息或核实措辞；不输出原始理由。

| 对象 | 检查项 | 模型每轮 → 最终 | 主理由类别 | 宿主原因链 | 已接受依据角色 / 页码 |
|---:|---|---|---|---|---|
| 2 | selection | manual_required → manual_required | 指南不全提示 | input_gap ← packet_reference_incomplete_section；manual_required ← 模型提交 | object_original 11,59；reference_original 8 |
| 2 | duration | manual_required / manual_required → manual_required | 指南不全提示 | input_gap ← packet_reference_incomplete_section；citation_rejected (quote_not_actually_sent)；literal_claim_unverified (3)；manual_required ← 模型提交 | object_original 59；reference_original 9 |
| 2 | first_dose_timing | manual_required → manual_required | 缺信息/歧义 | input_gap ← packet_reference_unavailable,packet_reference_incomplete_section；manual_required ← 模型提交 | object_original 59,74；reference_original 9 |
| 2 | pediatric_dose | manual_required / manual_required → manual_required | 指南不全提示 | input_gap ← packet_reference_unavailable,packet_reference_incomplete_section；literal_claim_unverified (1)；manual_required ← 模型提交 | object_original 3,59,64；reference_original 11 |
| 7 | selection | manual_required → manual_required | 指南不全提示 | input_gap ← packet_reference_incomplete_section；manual_required ← 模型提交 | object_original 11,61；reference_original 8 |
| 7 | duration | manual_required → manual_required | 指南不全提示 | input_gap ← packet_reference_incomplete_section；manual_required ← 模型提交 | object_original 61；reference_original 9 |
| 7 | first_dose_timing | manual_required → manual_required | 缺信息/歧义 | input_gap ← packet_reference_unavailable,packet_reference_incomplete_section；manual_required ← 模型提交 | object_original 61,74；reference_original 9 |
| 7 | pediatric_dose | manual_required / manual_required → manual_required | 指南不全提示 | input_gap ← packet_reference_unavailable,packet_reference_incomplete_section；citation_rejected (quote_not_actually_sent)；literal_claim_unverified (1)；manual_required ← 模型提交 | object_original 3,61,64 |

原因链对应代码：

- per_check_packet_retrieval.py:192–195：读取结果 complete=false → packet_reference_incomplete_section，stop_reason=read_limit；read_limit 是准备元数据，当前真实 gap 代码为 incomplete_section。
- per_check_packet_retrieval.py:166–170：声明资料在搜索结果中缺失或无可读任务 → packet_reference_unavailable。原运行 first_dose_timing/pediatric_dose 四包带此码；不等于这些包没有任何送达规范原文。
- 原 structured_table_result_service.py:669–673：packet_scope 且 input_gaps 非空 → input_gap，不分缺口类别。修改后同位置只对有合格依据的 issue 豁免上述规范章节覆盖缺口。
- structured_table_result_service.py 的 resolve_item_basis / literal_gaps / object_basis_present 调用及 evidence_floor_service.py:595–643：原引用拒绝、患者字面核验、对象归属、角色要求、理由/建议门仍生效。qualify_item:631–634 仅在硬判有 gap 时降人工；原运行模型本就人工，因此 input_gap 是并存的宿主人工原因，不能称为实际降级。
- qualify_item:628–629：模型 manual_required 追加同名 gap。原运行八包 input_gap、两包 citation_rejected、三包 literal_claim_unverified；病历 context gap 为 0。

## 最小修正与回归

生产只改两个 owner：

1. per_check_packet_service.messages：删除“缺资料或原文不完整须需人工”的硬指令；明确已实际送达且逐字可引用的原文直接支持问题时可判 issue，不能据未读部分判 no_concern 或证明缺失/not_applicable。关键资料不可用、对象原文缺失、必需上下文缺失/歧义仍人工。
2. structured_table_result_service._append_items：packet 输入 gap 全部属于 packet_reference_incomplete_section / read_limit，且提交 issue 并已有接受的 object_original 与 reference_original/local_rule_original 至少一类时，不追加 input_gap。混有任何其他 gap 一律维持 input_gap；no_concern/not_applicable/out_of_scope 不豁免。表格 packet 使用同一分支，旧非 packet 表格行为不变。冻结输入仍保留原 gap，不删除未读记录；引用拒绝、字面、对象归属及原角色门继续可降人工。

虽然原运行没有 (a)，宿主的无差别 input_gap 已由复现测试证实：仅修改提示后，有据 issue 仍会被这个 gap 降级，因此修正该分支是闭合当前用户口径的必要动作。没有扩大读取额度、改模型、改范围算法、添加专病逻辑或重算历史运行。

新增 test_per_check_packet_issue_gate.py 的 7 项测试（含多组子场景）：issue 保留；no_concern/not_applicable/out_of_scope 继续人工；unavailable、对象缺失、上下文歧义/读取上限、未知/混合 gap 继续人工；对象/规范原文未引用不能豁免；伪造及未发送引用经原逐字发送门拒绝；旧表格行为不变；提示不再强制人工。只 mock ACL 授权，不 mock 原文匹配/实际发送/依据资格逻辑。

修正前：7 项运行，7 个断言失败（含六个 issue 子场景及提示），错误/跳过 0；其余保护场景通过。修正后最终聚焦：157 项通过，失败/错误/跳过 0，unittest 44.751 秒，runner 47.037 秒，测试库已删除。平台最终 2645 项通过，失败/错误/跳过 0，unittest 672.575 秒，runner 677.926 秒；测试库已删除。全局锁 /tmp/yxdp2-test-all.lock 覆盖测试数据库创建至删除及一次真实实例执行；所有观察到的离线启动连接数为 30–32，均低于 45（阈值达到 45 的分支按每分钟复查，未在本次触发）。manifest 原 109 组内容与顺序不变，仅末尾追加第 110 组 packet-issue-partial-reference-gate；prefix 字节保持，唯一旧末组后补逗号。

## 唯一真实 s4

同一未发布草稿 48a93a9a-a6d1-49ad-8640-da8209224c5c；未克隆新草稿、未发布。只读恢复已核对提交表单与 PR4a 完全一致，归一化表单哈希保存在 real-summary.json。运行 0695866a-0103-4442-a3c4-e903da33b424。隔离 8017 后端，先确认 Redis DB 9 为空，随机 packissue_eval_* agent_runtime schema；与离线测试持有同一全局锁，不与另一套测试同时执行，8000/3000 未重启。模型配置只由主仓 scripts/dev/run-with-local-env.sh 加载。模型集合与 plain-query 基线相同，禁用模型使用 false。

运行 success，validate_saved 和父提交 seal 核验通过；32 对完整分母，模型提交 16 对、宿主范围外 16 对。范围内为对象 1/2/6/7，范围外为 3/4/5/8；原 PR4a 范围内仅 2/7。范围算法未改，差异来自模型判定，成本对比不具有性能改善的因果解释。

| 对象 | 检查项 | 模型每轮 → 最终 | 已接受依据角色 / 页码 | 输入 gap | 最终其他 gap |
|---:|---|---|---|---|---|
| 1 | selection | manual_required / manual_required → manual_required | object_original 11,59；reference_original 8 | packet_reference_incomplete_section | literal_claim_unverified,manual_required |
| 1 | duration | manual_required → manual_required | object_original 59 | packet_reference_incomplete_section | manual_required |
| 1 | first_dose_timing | manual_required / manual_required → manual_required | object_original 59,74；reference_original 9 | packet_reference_unavailable,packet_reference_incomplete_section | literal_claim_unverified,manual_required |
| 1 | pediatric_dose | manual_required / manual_required → manual_required | object_original 3,59,64；reference_original 11,44 | packet_reference_unavailable,packet_reference_incomplete_section | literal_claim_unverified,manual_required |
| 2 | selection | manual_required → manual_required | object_original 11,59；reference_original 8 | packet_reference_incomplete_section | manual_required |
| 2 | duration | manual_required / manual_required → manual_required | object_original 59,74 | packet_reference_incomplete_section | citation_rejected,literal_claim_unverified,manual_required |
| 2 | first_dose_timing | manual_required → manual_required | object_original 59,74；reference_original 9 | packet_reference_unavailable,packet_reference_incomplete_section | manual_required |
| 2 | pediatric_dose | manual_required / manual_required → manual_required | object_original 3,59,64；reference_original 11 | packet_reference_unavailable,packet_reference_incomplete_section | literal_claim_unverified,manual_required |
| 6 | selection | manual_required / manual_required → manual_required | object_original 11,61；reference_original 8 | packet_reference_incomplete_section | literal_claim_unverified,manual_required |
| 6 | duration | manual_required → manual_required | object_original 61；reference_original 9 | packet_reference_incomplete_section | manual_required |
| 6 | first_dose_timing | manual_required → manual_required | object_original 61,74；reference_original 9 | packet_reference_unavailable,packet_reference_incomplete_section | manual_required |
| 6 | pediatric_dose | manual_required / manual_required → manual_required | object_original 3,61,64；reference_original 44 | packet_reference_unavailable,packet_reference_incomplete_section | literal_claim_unverified,manual_required |
| 7 | selection | manual_required → manual_required | object_original 11,61；reference_original 8 | packet_reference_incomplete_section | manual_required |
| 7 | duration | manual_required → manual_required | object_original 61；reference_original 9 | packet_reference_incomplete_section | manual_required |
| 7 | first_dose_timing | manual_required / manual_required → manual_required | object_original 61,74；reference_original 9 | packet_reference_unavailable,packet_reference_incomplete_section | manual_required |
| 7 | pediatric_dose | manual_required / manual_required → manual_required | object_original 3,61,64；reference_original 11 | packet_reference_unavailable,packet_reference_incomplete_section | literal_claim_unverified,manual_required |

issue **0**、no_concern **0**、manual_required **16**；原始每轮提交都人工，没有硬判被宿主降级。逐个 issue 的实质依据支持核验：**N/A，本次没有 issue**，不以送达或引用接受冒充条款适用性审查。规范章节未读全 16 包、资料 unavailable 8 包，context gap 0。最终 citation_rejected 1 包、literal_claim_unverified 8 包。

| 指标 | 本次 |
|---|---:|
| HTTP 尝试 / 逻辑调用 | 26 / 26 |
| 输入 token（含缓存） | 145540 |
| 缓存输入 token | 38656 |
| 输出 token | 15845 |
| 输入 / 输出 usage 未知数 | 0 / 0 |
| 数据库运行耗时秒 | 115.241 |
| 提交至汇总导入失败观测秒 | 116.058 |

真实运行本身成功，之后汇总模块 analyze_context 的旧 draft_context 导入缺失，runner 返回失败；不是运行/模型失败。私有正文已清理。已修正分析器以直接读取冻结 check 中的声明，并由 recover_summary.py 对同一运行只读补齐结果，**没有再提交、没有模型重跑**。未记录精确成功墙钟结束点，故 wall_seconds=null；116.058 秒仅是提交到汇总错误的观测区间，不冒称精确模型墙钟耗时。

## 清理、边界与未闭环项

真实隔离进程已停、随机 schema 已删、Redis DB 9 自有键已删，剩余 0；.private-run 已删除。原始响应/病历继续只存在应用原本要求的受控运行台账，本工作区交付不带病历正文、姓名、编号、原始理由、原始请求、SSE 或工作簿。查询原运行只读，未改原运行或技能草稿。

当前不再存在平台“章节未读全一律人工”的规则；但一次真实结果仍全部由模型先提交人工。送达原文≠支持问题或完整排除问题。本次没有证实模型临床判断已有改善，不能声称八包问题已解决。范围内 8 个 first_dose_timing/pediatric_dose 仍有 unavailable，按明确要求保持阻断。剩余原因只能依据实际所需事实及条款适用性另行诊断；不在本包强迫 issue、不加额度、不换模型、不再跑真实实验。

Now：本任务诊断、通用提示及门禁修正、指定回归、唯一真实运行和只读恢复汇总。Later：如用户另行授权，分析仍人工的临床必需信息及规范适用性；PR4b 本院规则接线。Not needed：专病平台逻辑、新基础设施、全局模型/政策调整、扩大读取/大型评测、历史 run 重写、技能发布、Git 写操作。

证据目录：per-check-packet-issue-gate.evidence/。以 diagnosis.json、before/focused/platform 日志及 exit/cleanup/source-hashes、real-identity.json、real-summary.json、real-cleanup.json 为事实源。run_real_s4.py 已有提交/身份防重放标记，不得再次运行。recover_summary.py 仅复读已存在的运行。

验收基线 HEAD=426c76e045fab52958ffc87bd529fdfdf4a699b8。终态只读核对 origin/main=5cb985674689a6d805dc1fbb16ad1439ea966a04，领先本 HEAD 3 个提交；124 个文件有基线差异，与本次生产 owner 无重叠，manifest 有重叠。本报告测试只证明本工作区固定基线，不证明领先三提交的新基线。未执行 fetch/rebase/merge；由 Claude 提交时保留双方 manifest 的追加分组。

不改主仓、不 SSH、不 commit/push、不发布。原 .codex-out/ 未改动。终态测试库及本任务 runtime schema 计数均为 0；草稿仍未发布；三个自建临时依赖链接已删除；冻结的 20 个生产/测试/manifest 文件哈希漂移为 0，git diff --check 通过。清理见 final-state.json，交付源码/脚本/报告哈希见 delivery-source-hashes.json。
