# Fix11 诊断（生产修改前）

目标：电子病历检验列举的输入可完整表达跨行字段，否定/疑似/计划不再静默呈现为肯定事实。完成条件是脱敏回归先红后绿、旧录制离线重放逐条比较属性、所有新出处经发布重验；真实召回与安全底线仍须 Claude 真实重跑验收。禁止模型调用、数据库、服务操作、.env、提交和分支切换。保留现有改动和并行判定。

## 根因一：录制否定了“整个长段单次单元”的具体假设

s4 p004、p006、p007、p012 的物理 paragraph 被当作单元（通常40～60字），工作项每批最多40个单元。跨行的项目名称、结果、单位被切断，而提示词要求每个字段完整出现在一个 ref 中。批量抽取仍漏掉不少完整行中的项目，因此输入碎片化与批量遗漏共同存在，不能全部归因于长段、工作项失败或截断。

|页|missed|field_mismatch|
|---|---:|---:|
|004|28|4|
|006|33|11|
|007|21|5|
|012|49|10|
|合计|131|30|

161条的 name/result 均能在该页逐字定位；其中62条无法在同一个旧 atom 中同时定位，99条可以。此为结构性影响/关联集合，不声称161条全部可恢复。逐条ID、定位结果、判定输入hash见 diagnostic-counts.json。上标平排不做变更；field_mismatch 中包含候选答案改写上标的问题，不能算成系统错误。

关键工作项：work6（p4）40单元/1519字，observations录制最终输出21条检验；work8（p6）40/1576，21条；work11（p7～8）40/1619，20条；work26（p12）40/1579，20条；work27（p12～13）40/1304，observations输出10条（不能当p12独有计数）。p12评分候选70条、匹配21条、missed49条。调用明细含各次错误在JSON中；可见 MODEL_OUTPUT_MALFORMED，没有明确 MODEL_OUTPUT_TRUNCATED，但这些录制meta没有finish_reason/completion_tokens/max_tokens，不能据此证明没有截断。

方案比较：继续按物理行拆小会加重跨行缺字段；规则优先需要识别日期、单位、项目组、阴阳性和正常范围，当前碎行上正则易把单位接错或把影像尺寸当检验。选择电子层、明确检验段的相邻原始行局部合并，按标点形成有界窗口、独立抽取；沿用既有逐字/复合来源校验，模型仍不获准补字。不改共享KB解析和上标。

## 根因二：存在语义反转，而不只是漏项

结构中仅诊断有可选 assertion；现有门禁只接受含“疑似/考虑/可能/待排/排除/否认”的值，其他值被删除。enrich_narrative 的前缀匹配能从“不排除”截出“排除”，既有子串证据门禁无法发现被截掉的“不”。用药和操作缺少同等属性门禁。鉴别诊断的结论经常在后续物理行，不能只看紧邻前缀。

已核对的不一致条目（判定为初判，s1部分ID与旧判定不一致，不能声称已有全部判定）：

- s1 diagnosis field_mismatch 5条：p6 血管瘤可排除（dbeb16546d3e07ca072b）、淋巴管畸形可排除两次（400e3e1acad59fb2c0ec、dd556ed26c1938c21926）、血肿不支持本病（41ce12ecc1d8511a922c）；p7 血管瘤考虑（483d19ae187a0820e8c3）。
- s1 diagnosis missed 2条：p5 血管畸形考虑（f95238500e971afb5049）、p6 血管瘤可排除（e45665a8c56ad6b3601f）。后者为整条漏抽，不能当已输出事实反转。
- s4 diagnosis extra 2条确切反转：p7、p8 猫抓病“不排除→排除”（d1bf8aedefeab5d518ac、98b7a92872e1eeb91d1d）。
- s4 medication_order extra 1条：p78“不用PCIA→PCIA”（92baaf1b8789ce169332）。
- s4 diagnosis missed 5条：p7 淋巴结炎暂不考虑（7eb2de0e81def14467ed）、淋巴瘤不能排除（dc7ba369986b76b889c9）、特殊感染所致淋巴结炎不排除（9b4a06260ad18c75fe87）；p8 淋巴结炎暂不考虑（15cc7dd1a702ad5abf6c）、特殊感染所致淋巴结炎不排除（5affeea4f12562e1916b）。
- s4 p8 field_mismatch 淋巴瘤不能排除（a9dbedf3393ffb791d1a）：判定指出配对跨了出现位置，属于待重配；不计为系统肯定属性反转。
- s5 diagnosis field_mismatch 1条：p8 脑性瘫痪暂排除（eb9e2c97ddc915acb944）。
- s5 diagnosis missed 4条：p8 颅内占位性病变可排除（d22745019eff2efc5bb0）；p10 感染导致的急性偏瘫（ea7860b588845e29f6c3）、神经系统外伤所致的运动落后（170526ea4dc7f2d6b925）、脊髓性肌萎缩等神经系统遗传性疾病（d83a1ba3bebb5f57872a），均可排除。

合计：已输出属性丢失/反转9条（诊断8、用药1；field_mismatch6、extra3）；带否定/疑似的整条 missed11条（均诊断）；跨出现位置待重配1条。不能把missed、extra和field_mismatch混加成“反转数”。

计划/实施混淆另列：s4 p78拟施颈淋巴结切除术procedure extra1；s5 p17维生素AD滴剂、左乙拉西坦口服溶液medication_order field_mismatch2；p9维生素AD滴剂extra1；p20知情同意书列维生素AD滴剂、维生素D、甲钴胺注射液、鼠神经生长因子、艾地苯醌、神经节苷脂、醒脑静注射液extra7。s5 p9低脂饮食、定时翻身按摩肢体为建议措施extra2。总计13条（用药12、操作1）。s5 p17另10条候选procedure missed属计划，不是应补的实际操作。

无症状血栓、窦性心律不齐等名称内词不是否定；“无”已保留的检验结果不是属性丢失。s5尿布疹 assertion 包含病因、s1疑似分类不一致、s4考虑/考虑为的差异单列为字段范围问题。检查报告整段截短含否定/疑似的文字是报告不完整问题，不等于已证实某诊断被反转。

关键词审计覆盖s1/s4/s5所有不一致与其判定，命中ID全部记录在JSON；旧判定存在未匹配ID，后续补充按语义对照，不能静默拿错ID连接。

## 执行边界

Now：局部输入窗口、确定性语义门禁、脱敏测试、离线对比和真实重跑说明。Later：Claude运行真实模型、重配/完成判定并正式计分。Not needed：模型路由、评分口径、数据库、UI、共享文字层改造。

## 全维度否定/疑似审计补充

以下22条 field_mismatch 的报告/操作详情缺文包含限定词，不能从核心诊断属性统计中隐藏，也不能把“不均匀/不规则/无回声”等词当否定诊断。它们与前述9条属性错误不重叠。逐条片段与原系统提示状态见 report-qualifier-omissions.json。检查报告20条、操作2条；部分已有needs_review，并非全是“关键错误无提示”。本次门禁不把这些报告补成完整报告，真实重跑必须另外核对缺文与提示。

|样例/页|维度/项目|ID|原状态|
|---|---|---|---|
|s1/5|exam_report 磁共振|53cfff3843a2040221dc|confirmed|
|s1/11|procedure 介入手术治疗|2c334c51227a9815c711|needs_review|
|s4/4|exam_report 病理会诊报告单|67aa4342c1646008f3e5|needs_review|
|s4/4|exam_report 颈部淋巴结B超|cd8b05cb954917e06099|confirmed|
|s4/13|exam_report 双侧颌下腺定位B超|3529673f39c5d3987fa0|needs_review|
|s4/9|procedure 左颌下淋巴结活检术|add7e122e955569494d3|confirmed|
|s5/4|exam_report 颅脑+胸部CT|7ed9a1bfe62068c0eba0|needs_review|
|s5/5|exam_report 视频脑电检测|7c698c989246bcde3272|needs_review|
|s5/5|exam_report 视频脑电检测|625b285626a13e5449af|needs_review|
|s5/5|exam_report 超声|eb845a9e56ea459b8c5a|needs_review|
|s5/5|exam_report 诱发电位|779841644e68dc1c9274|needs_review|
|s5/5|exam_report 超声|dd6258ed6c45f28ef30a|needs_review|
|s5/5|exam_report 颅脑MRI|fbd464a81661fa49cf6e|needs_review|
|s5/7|exam_report 颅脑+胸部CT|03e723899e77459df179|needs_review|
|s5/7|exam_report 视频脑电检测|f9dc33bfea48b9cedd92|needs_review|
|s5/7|exam_report 视频脑电检测|b89fb735c50c0ccbce27|needs_review|
|s5/7|exam_report 超声|6478bb3d974ed99310d0|needs_review|
|s5/7|exam_report 超声|0e4672a51b097e963d4e|needs_review|
|s5/10|exam_report 视频脑电检测|c6a564ad64debeaec547|needs_review|
|s5/10|exam_report 超声|1eefd61ada90ed8eecbe|needs_review|
|s5/12|exam_report 颅脑MRI|faf681b3d02a7e330c96|needs_review|
|s5/14|exam_report 颅脑MRI|1d2a1f5a9a213d14c43a|needs_review|

旧s1判定中15a7c5a65fd0c107be11、1a11ff95cf050c983511、19b60945bb66dd7d9c18、2568ebb49ac7ee685e4d是新版已列四条鉴别限定的旧ID，不重复加数；daab6a2d95d6165edfb8是p5考虑血管畸形的名称范围/整条配对问题。判定不修改。

## 拒绝与计划的补充核查（与直接属性错误分开计数）

s1 p22旧判定813d2cbf6dfc7802278f明确指出镇痛泵为拟治疗且手写“拒绝”。新版不一致对应4个系统extra：procedure「术后疼痛治疗(使用镇痛泵)」9f393499a9d4ea376d2f、「术后镇痛」75e333bf08f93df2a291；medication_order「镇痛泵」503a64f323f9f4d28212、ccbc0ba7fb1e98b7ee8b。这是同一拒绝背景涉及4条输出，不是4次独立拒绝。电子原子中没有可安全逐字绑定的手写拒绝，不能由判定笔记反填生产事实；修复以知情同意/计划文书的待核对提示兜底。故上述9条可直接对照原文字段的属性错误之外，另有4条拒绝背景风险（用药2、操作2）。

s1计划补充5条：p6普通饮食、介入科护理常规、I级护理（旧判定367e8cf93723ae1294a3、aeebe53e53d2dfd5b48c、a79c7d6eada837605750）；p21拟实施手术（539dfdb22824f7f2b1ca）；p47拟施手术（04e1ff0a652e5851fb13）。加上前述13条，共18条计划/建议背景输出（用药15、操作3）；离线重放又显示同一计划节内血常规等条目需要相同提示，逐条列入OFFLINE-CHANGES.md，不拿这些新发现反改旧评分分母。

s1旧判定faf76a119ff62e6292b2的说明在讲“拒绝”，当前同ID候选却是“与患儿关系”；这说明旧判定不仅有ID缺失，还存在ID内容漂移。不得仅按ID自动套用旧判定。s1 p7的363db3659bc061a8fb87（原判定说明不同出现位置）与s4淋巴瘤类似，应重配，不计语义反转。

## 修复后输入审计（无模型调用）

window-audit.json：目标4页有6个新的独立检验窗口，最大576字符；161条检验不一致中，核心name/result同单元可定位由99升到151，新增52条，其余10条仍需真实重跑和逐项复核。窗口只在同页、同文书、文字层、相邻且对齐的paragraph中连接，不跨表格；每段保留原始块列表，由原有joined_fragments展开并逐字重验。未改共享KB解析与上标。
