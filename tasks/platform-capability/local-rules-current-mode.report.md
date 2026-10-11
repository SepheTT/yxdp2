# 本院规则接现行点评方式

READY：普通长循环接线、回归、平台验收、前端及四张真实试跑证据已完成。真实试跑保留 1 项需人工、4 项未检查，未将其算作检查通过。

## 冻结目标与边界

目标：仅对技能作者明确声明并确认的版本内本院规则，在普通 tool_runtime_v1 长循环中交付可引用原文，并按用户 2026-10-10 口径判定依据是否齐全。完成条件：声明保存/发布原文校验、实际交付授权、issue/no_concern 分支、报告和 Excel 来源分组、旧技能零变化回归、平台验收零跳过、前端 tsc/DOM、指定 PPI 未发布测试草稿与 3–5 张真实处方 ≤80 次模型请求验证均有记录。

Now：local_rules 及逐项显式声明、原文交付/授权、现行证据门、现有指纹、展示/导出与有限验证。Later：正式本院条文及药师确认后发布，由用户另行决定。Not needed：逐项小包、新规则资产平台、全局模型/预算/部署策略变更、批量质量基准。

接线确认：用户本次明确说明 Claude 已按长期授权代为确认字段与方案，因此直接实施；不另起确认步骤。已读 AGENTS.md 的 Decision and Execution Standard、两份优先文档、Skill 创建协议与能力来源索引、主仓 per-check-packet-plan.md §5/§15/§16。主轨现场核查是 check_items/v1 → TableRowAccumulator → resolve_item_basis → qualify_item → common_result_exit/seal；小包未启用、未修改。

现场库存：指定 skill 3bf06e57-fdab-41a1-9e67-190650b90d08、版本 0d2b9708-8c18-43ce-8f5f-899786cefbff 已发布，deep_agent/tool_runtime_v1/table_objects/check_items/v1，无 local_rules。数据库库存及绑定数量见 local-rules-current-mode.evidence/preflight.json。复用现有版本/绑定/运行轨/输出面；不新建 skill、package、template 或规则资产库。新建的是用户要求的同技能未发布测试版本 78a858fa-ed22-4aa4-8325-d36edc492b8f，标签为“PPI 本院规则 测试资料 Claude 代确认（现行长循环）”。

判断边界：issue 必需对象原文 +（指南·说明书原文、本院规则原文至少一类）；no_concern 保留原要求，逐项 no_concern_allows_local_rule=true 才允许本院规则替代规范；范围外/不适用沿原 scope_basis_roles。规则不能替代患者事实。已发布 PPI 前七项 no_concern 原本只要求对象原文，第八项还要求规范；不将前七项隐式改成更严格的要求。

## 实现与因果依据

- 原证据门将 assessed_basis_roles 按 AND 校验，直接增加第三个角色不能表达 any_of。仅关联已声明规则的检查项使用新政策；未声明分支的消息、快照、依据状态和导出保持原路径。
- local_rules 包含 rule_id/label/text/check_ids/source_locator；定位允许版本 logic_notes、SKILL.md、rules/ 或 references/ 下的 .md/.txt。校验唯一 ID、检查项关联、字符范围和 UTF-8 SHA256，并核对原文属于版本内容；拒绝 system_prompt 定位、隐藏目录、secrets、路径越界。保存、创建助手 Apply、发布共用同一原文 owner。
- 首轮稳定前部以独立 user JSON 原文窗交付 source_kind=skill_rule/source_role=local_rule；模型只传 source_ref+quote，宿主赋 role=local_rule_original。原文 prepare/return 不赋引用权，复用 DocumentDelivery 的实际发送区间授权；拒绝未发、改写、错项、虚构页码、版本/规则身份漂移。版本、规则、哈希与运行身份冻结在快照，随现有交付 HMAC 和结果 seal 留存；per-object 回放明确识别 skill_rule，不恢复为 KB。
- local_rule 不进入对象事实集合。病历数值核验只允许明确复制的完整规范原文承载规则阈值，余下患者断言继续核对对象事实；增加“规则含3天，患者原文无3天”的拒绝用例。该门证明来源/字面身份，不替代药师对临床语义的审核。
- 复用 version_fingerprint、创建助手快照/候选及表单 prepared hash。发现创建助手 normalize_snapshot 遗漏 local_rules，已补入该字段；规则 text、适用项、版本正文/文件、逐项显式声明纳入现有指纹，不新增 proof 协议。
- 有本院规则的报告和 Excel 分别标注“对象原文 / 指南·说明书原文 / 本院规则原文”；显示 rule_id、技能版本，规则页码和原页链接为空。旧报告显示文字和列布局不改。

## 验证记录

- 聚焦回归：214 项与扩大后的 299 项分别全过，均零跳过。随后新增“规则正文与 locator/hash 同步修改后，旧 trial proof 被真实门函数拒绝”的用例，纳入最终平台验收。
- 原基线字节验证：以本分支基线 87248500b763178d9f808795e702827281d7859d 的代码，逐字节对比未声明技能的合同、提示、冻结快照、6 类结论的证据门及报告正文，1 项通过。该比对脚本仅为本任务验收附件，不将固定 commit 写入生产测试。
- 前端：tsc --noEmit --incremental false 通过；既有 CheckItemsReport/PatientRecordReport DOM 与新增规则来源、规则 ID、技能版本、无虚构页码场景通过。
- 首轮完整平台验收：2,738 项，0 跳过，2 failure / 2 error。定位为：旧 fanout fixture 不含 coverage_snapshot；Node 消费者缺依赖；普通 local_rules 校验误读已停止的小包 metadata，造成 2 项 packet 回归。已修正 optional snapshot 读取、连接本机已装依赖、packet_execution 明确维持旧 validator 与普通循环隔离；扩大后的 299 项包含这些失败模块并全过。修正模式边界后的整套验收已执行 2,740 项，0 失败/错误/跳过，703.07 秒，原基线字节再验也通过。由于末尾发现并修正短规则阈值边界，再启动冻结文件上的最终整套验收（platform-closure），最终冻结验收通过，详见下文。
- 所有平台/聚焦测试用独立 *_test 库、同一互斥锁；启动读 pg_stat_activity，达到 45 则每分钟等一次，不终止其他连接。每套结束等本库连接归零后删除测试库。manifest 原有组与顺序保持完全相同，只在末尾追加一组本任务测试。

## 真实试跑与隐私

预选上一轮抽样中的 1/3/6/7 号四张，原文身份保持原冻结表格行。上一轮样本均为口服，故不用不能触发的静脉规则，改用明确标注“仅测试，非正式临床规范”的每日一次和口服途径示例条文。每日两次样本 3/6 应触发测试规则，1/7 不触发；金标仍仅用于离线说明，不注入模型。测试规则改变了点评口径，因此不将与原金标不一致直接算作模型漏判/误判，不将试跑当质量基准。

隔离进程直接执行现行 _execute_deep_agent，不启动应用 lifespan，不重启 8000/3000。隔离 Redis 实例、随机 app/agent_runtime schema、捕获和临时目录均由工作区运行脚本管理；写入只允许私有影子表。正式库唯一授权新增内容为未发布测试草稿。处方报告/Excel/原文仅在私有目录或私有 schema 分析，结束删除；可交付输出采用明确字段白名单，仅保留序号、枚举、计数、校验结果、哈希和测试规则元数据。模型配置只通过主仓 run-with-local-env.sh 加载。

未执行 Git 写操作、commit/push、SSH、发布技能、主仓文件修改或 ~/.yxdp2 写入。

试跑脚本错误如实保留：第一次 preflight 缺少禁用模型校验的 where 参数，0 请求；第二次已跑完 1 号并通过报告/seal 校验，汇总读取未生成的 bid 特征而中断，消耗 12 请求（9 生成、3 其他模型请求）。修正仅涉及验收脚本，复用既有未发布草稿；重试从 12 开始累计，整个任务仍硬限制 80。两次中断均清理私有 schema/Redis/原文目录，正式版本及选中正式运行/审计哈希不变；对应 preflight-*、attempt-1-* 证据保留。

## 真实结果（已完成）

测试声明仅改新草稿：check_3/check_5 的 no_concern_basis_roles 设为对象＋规范，并显式 no_concern_allows_local_rule=true，以验证“本院规则替代原需规范”的分支，而非借用已发布 PPI 前七项对象原文即可通过的默认。其余项及已发布版本不改。两条均为本任务授权 Claude 代确认的测试资料，定位于新版本 logic_notes：

- LR_TEST_QD（check_3）：本院规定（仅测试用，非正式临床规范）：本测试的门诊口服PPI处方给药频次以每日一次（qd）为准；每日两次（bid）判问题提示。
- LR_TEST_ORAL（check_5）：本院规定（仅测试用，非正式临床规范）：本测试的PPI给药途径以口服（po）为准；肠溶片或肠溶胶囊按口服给药判本检查项未见可疑；非口服或途径未记录须人工核查。

4 张处方按普通长循环完成试跑，累计 80/80 次 HTTP 模型请求，含所有中断与重试；其中 54 生成请求、26 其他远程模型请求（按请求结构分类）。有效四张的审计生成调用为 7/11/23/4；此前中断消耗 9 次生成。未换模型，所有有效审计与启动时解析路由一致，外发前逐次执行禁用模型/端点检查。配置加载仅走指定主仓 wrapper。

| 原抽样序号 | 频次测试触发 | check_3 频次结果与依据 | check_5 口服结果与依据 | 其他未完成项 |
|---|---|---|---|---|
| 1 | 否 | no_concern；对象＋规范＋本院规则 LR_TEST_QD | no_concern；对象＋本院规则 LR_TEST_ORAL | 无 |
| 3 | 是 | issue；对象＋本院规则 LR_TEST_QD（无指南也通过） | no_concern；对象＋本院规则 LR_TEST_ORAL | 无 |
| 6 | 是 | issue；对象＋本院规则 LR_TEST_QD＋规范 | no_concern；对象＋本院规则 LR_TEST_ORAL | check_8 manual_required |
| 7 | 否 | not_checked；预算耗尽前未提交 | no_concern；对象＋本院规则 LR_TEST_ORAL | check_1/3/4/8 not_checked |

32 个对象×检查项组合：issue 3、no_concern 24、manual_required 1、not_checked 4；27 个已核对依据，5 个保留人工或未检查状态。执行 status=success 和 seal 只证明已交付可信结果，不意味着全部检查完成。第 7 张并未获得“全部没问题”的结论；硬上限后不续跑。第 6 张原金标 no_concern 与测试频次 issue 的差异源于明确修改后的测试标准，非原金标质量统计。

四张共 7 条通过身份与字面核验的本院规则引用，全部显示正确 rule_id 与测试技能版本，无物理页/原页链接。两条规则在四张都实际完整发送；有效试跑捕获的 45 条生成请求均将两条规则置于 messages[1] 的稳定前部。保存结果校验和 seal 四张全过，正式已发布版本、选中正式运行及其审计的前后哈希相同。

真实报告按字段白名单脱敏后渲染实际 CheckItemsReport，4 张 DOM 全过（7 条规则行）：对象/规范/本院规则分开标注，规则 ID/版本可见，无 PDF 位置或下载/查看补充原文按钮；脱敏 HTML 在 actual-report-*.html。Excel 由每张真实结构生成并逐行检查相同来源标签、规则 ID/版本和空页码；只交付工作簿哈希及白名单检查结果，不交付含患者原文的工作簿。详见 live-results.json、trial-acceptance.json、actual-dom.json。

最终复查补充：旧实现若规则原文只有“3天”这样的短阈值，会把患者断言里的同一字符串整体移除，导致字面事实校验可能漏过。已限制为完整条文自带“本院规定/本院规则/规则原文”归属，或复制处有明确相邻规则归属，才豁免规范阈值；未归属的患者“已使用3天”仍须对象原文，规则归属引用与患者断言同句时也分别校验。反例加进原数值核验测试。真实两条测试规则均以“本院规定”开头，该分支的归属处理保持相同；真实模型不越过 80 次重跑。最后一次平台验收已在此修正后的冻结文件上使用新测试库完成，结果通过。

现场末次只读复核：测试草稿 78a858fa-ed22-4aa4-8325-d36edc492b8f 仍 is_published=false，基线仍已发布，规则 text 与版本正文 locator 对应；隔离 schema 剩余 0，私有原文目录不存在，8000/3000 返回 200。凭据和连接信息均未打印。详见 final-readonly.json。

## 最终验收结论

READY。冻结代码上的 platform-closure：2,740 项，失败 0、错误 0、跳过 0（695.273 秒；含 17 项本院规则测试，其中 1 项真实 PostgreSQL＋模拟模型的首轮交付/普通循环/seal 集成）。启动 pg_stat_activity=42；本库连接归零后已删除。全套与真实试跑互斥串行；规则文本与原文定位改后旧 proof 被拒绝、短阈值不能充当患者事实等反例均已执行。未声明分支基线字节验收、前端 tsc/DOM、真实报告脱敏 DOM、导出检查全过。

18 个生产/测试/manifest 文件与冻结 SHA256 相符，git diff --check 通过；manifest 原有内容与顺序不改，只追加最后一组。用户原有 .codex-out/ 保留。测试草稿仍未发布；没有 Git 写操作、提交、推送、SSH、主仓修改或 ~/.yxdp2 写入。代码与证据可由 Claude 按用户另行授权提交；正式条文、正式发布与额外试跑不在本次交付中。

可核验附件：

- [最终平台日志](local-rules-current-mode.evidence/platform-closure-tests.log) / [测试库清理](local-rules-current-mode.evidence/platform-closure-cleanup.json) / [最终校验](local-rules-current-mode.evidence/final-verification.json)
- [旧分支字节比较](local-rules-current-mode.evidence/legacy-tests.log) / [前端状态](local-rules-current-mode.evidence/frontend-checks.json)
- [四张真实白名单结果](local-rules-current-mode.evidence/live-results.json) / [试跑验收指标](local-rules-current-mode.evidence/trial-acceptance.json) / [累计请求](local-rules-current-mode.evidence/live-count.json)
- [实际报告 DOM](local-rules-current-mode.evidence/actual-dom.json) / [脱敏预览](local-rules-current-mode.evidence/actual-report-1.html)
- [草稿及规则原文](local-rules-current-mode.evidence/draft-identity.json) / [隔离清理](local-rules-current-mode.evidence/live-cleanup.json) / [正式数据未变](local-rules-current-mode.evidence/public-integrity.json)
- [现场最终只读复核](local-rules-current-mode.evidence/final-readonly.json) / [冻结文件哈希](local-rules-current-mode.evidence/code-hashes.json) / [隐私扫描](local-rules-current-mode.evidence/privacy-scan.json)
