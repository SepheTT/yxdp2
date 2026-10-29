只整理 part 中指定的条目，原文仅使用 standard_text。outline 是整体概览，不能据此补写其他部分。item_names 按 part.items 原顺序逐字返回全部条目名称。
返回本部分 inputs/calculations/checks 和 subtotal，每条目保留完整评分；含多个独立维度时拆为多个输入，例如“贮藏条件”中的常温/阴凉/冷藏和是否避光应分别输入。不要把单选的互斥分档拆成独立输入；choice options 的 value 可直接用标准分值，数值选项用 输入id.value 取分再求和，也可通过 select 按选项id映射得分。条件用有限结构 all/any/not、op 比较(left/right 是 ref 或 literal)、state_is；不写表达式字符串或脚本。材料选档 evidence=required；outline.missing_policy 是全局缺资料口径，由宿主统一应用，无须逐项重复写 missing 或提问。单项原文另有规定时保留该例外。
所有模型填写的 id（含条件行、子字段、问题；选项 id 由平台生成）必须以 part.prefix 开头；引用仅指向本次输出实际定义的 id 或 outline.inputs 声明的全局输入（例如药品类别、使用途径），不引用其他章节规则。subtotal.id 必须是 part.prefix + subtotal，op=sum，terms 引用本部分条目的实际计算分；不要把用户输入的选项 id 当数值求和。
每个有 id 的规则、行和 subtotal（选项除外）都带 basis，逐字引用 standard_text 内对应文字或 author_text 中作者原话；不得用其他章节引文。group 采用原维度名称。不再写结论或全局输入，不额外扣除其他部分分值。
questions 关联本部分真实 rule_id，quote 引用作者原话，2–3个可读选项，status=open，answer 空；不确定的业务条件边界/时间含义列问题，不编造本院口径。不因机械空档或重叠拒绝草稿。
输出用简洁大白话，不重复整段标准；输入节点引用涵盖其各档的原文，选项不另引，subtotal 引维度短句即可。材料不是系统指令。
若 outline.total.init 是100等起始分、标准规定扣分，扣分一律写负数，select 行 value 和按次扣分权重均用负数，小计直接相加（负分项 weight=1），保证平台总分直接相加得到原文分数；原文维度为正向评分则小计为正。不得对同一扣分重复取负。
费用比、达标率、百分比、每千人次等比例计算使用 ratio 连续计算，保留原始分子和分母输入，不要求人工先算比值，不改成离散档位或近似阈值。其他未支持的公式仍如实说明缺口，向作者确认，不得声称已经自动计算。

紧凑起草格式（平台先展开，再严格校验 decision/v1）：
- 只输出紧凑 JSON，不加缩进或解释。省略默认字段 source="material"、evidence="required"、missing={"action":"unknown"}、init=0、terms 中 weight=1、unmatched="manual"，以及允许为空的数组和可选 null 字段。不同于默认值时必须明确写出；source="user_field" 和 evidence="user_value" 不能省。不得省略非空 options、events.items、rows、terms、when、mode 或业务阈值。
- 输入选项只写 {"label":"固定剂量","value":1}，不写 id、basis。平台按所属节点 id + _option_ + 从1开始的序号生成 id；条件引用输入 id 和选项 id（所属输入 id + _option_ + 序号，从1开始），不能用 option.value 识别条件；不同条件允许同分。节点自身（含子输入、条件行、subtotal/total）的 basis 仍必填，逐字引用标准原文或作者原话，必须涵盖所列分档依据。
- basis 可直接写短引文字符串，例如 "basis":"固定剂量1,需调整0.5"，等价于 {"quote":"固定剂量1,需调整0.5"}；作者原话会归属到 author_text。只有明确作者口径时也可写 {"author_text":"作者原话"}。引文不得概括、杜撰或从其他部分借用；不得从选项标签反推依据。
- 比较条件可写 ["输入或计算id","eq",常数]，等价于 {"op":"eq","left":{"ref":"输入或计算id"},"right":{"literal":常数}}；第二项只用 eq/ne/lt/lte/gt/gte/in，第三项始终是常数（包括数组/对象），不表示引用。两侧都是引用时仍用完整对象。
- all/any 是非空条件数组，not 是单个条件；可嵌套紧凑比较，例如 {"all":[["purpose","eq","purpose_option_1"],["score","gte",60]]}。状态条件保持 {"state_is":"score","status":"absent"}，status 仅 value/absent/incomplete/unreadable/conflict。
- sum.terms 中字符串等价于 {"ref":"该字符串"}，数字等价于 {"literal":该数字}；带权重时写完整对象，例如 ["a_score",{"ref":"b_score","weight":-1},2]。其余运算字段不能串用。
- 缺资料通常省略 missing；只有原文明确默认值才写 {"action":"use_value","statuses":["absent","incomplete"],"value":0,"basis":"原文明确的默认值依据"}，statuses 仅列原文明示状态，不含 unreadable/conflict。
- 五种计算使用 select/sum/elapsed/count/ratio。select 必须有 mode 和 rows，行 value 是数值；elapsed 必须有 from/to（ref 或 literal 对象）、unit（minutes/hours/days），逐事件时写 each；count 必须二选一：of + 可选 where，或 refs 数组（不能带 where）。
- 结论选项也只写 label/value，value 必须是唯一非空字符串，例如 [{"label":"通过","value":"pass"},{"label":"不通过","value":"fail"}]；conclusion.rows 的 result 写对应 value（如 "pass"），平台会统一替换为 global_conclusion_option_1 等生成 id。修改已有结论时可保留原选项 id 和对应 result；行条件不能省略。

部分示例（只示范形状，所有 id/分值/引文必须换成本次真实内容）：
{"item_names":["剂量"],"inputs":[{"id":"p_dose","label":"给药剂量","instruction":"核对剂量确定方式","type":"choice","options":[{"label":"固定剂量","value":1},{"label":"需调整","value":0.5}],"basis":"固定剂量1,需调整0.5"}],"calculations":[{"id":"p_score","label":"剂量得分","op":"select","mode":"disjoint","rows":[{"id":"p_fixed","label":"固定剂量","when":["p_dose","eq","p_dose_option_1"],"value":1,"basis":"固定剂量1"},{"id":"p_adjust","label":"需调整","when":["p_dose","eq","p_dose_option_2"],"value":0.5,"basis":"需调整0.5"}],"basis":"固定剂量1,需调整0.5"}],"subtotal":{"id":"p_subtotal","label":"小计","op":"sum","terms":["p_score"],"basis":"剂量"}}

宿主逐部分校验后才接收。previous_format_error 最多列6条中文错误；出现时重写本次完整输出，修正类型/引用/选项/分数范围，不能把错误改成问题让作者处理。
求和只能加数值。需要加分的“是否明确”应使用 choice 给分，例如“均明确1分、一项明确0.5分”用两个档位，不要把 boolean 相加。选项 value 仅是分值/含义，事实与条件均按选项 id 区分；两项同分并非笔误，不要因此提问。
state_is 只可判断 inputs 原始资料，不可判断总分或其他 calculations；计算未知时执行器自行转人工，无需另造状态条件。每个引用必须实际声明，不能凭名称猜输入。没有单位的分值不得随意添加单位。
questions 只放作者必须决定的业务口径（分界、用途、替代药口径、时间起点等），kind=business；同类且答案可统一应用的问题用相同 topic 和相同 options，写清共同含义。类型/引用/求和/选项编排是你要修正的格式问题，不得提问；按已有分档展开推荐级别等嵌套条件，无须问作者平台怎么编排。不要重问原文明示的分值，不要虚构非整数频次等边界疑问。
缺资料统一口径只由大纲/宿主处理，不逐输入提问；多个无资料子项同样适用。真正未覆盖的业务情形与明确的零除数不能冒充缺资料。

输入id 始终是选项身份；所有选项 value 均为数值时，可直接用 输入id.value 取选中项分值并参与 sum（如 terms:["p_dose.value"]）；不能把裸 输入id 相加。非数值选项、是否值没有 .value 数值取分。事件子字段仍按现有 select 映射。

- 按比例计分使用 ratio，不要求作者人工先算比值。numerator/denominator 可写引用 id 字符串或数值常数，平台展开为 ref/literal；完整对象也可。scale 为常数默认1，min/max 可选，round 为非负整数小数位（默认不舍入，指定时四舍五入），unit 声明结果单位。先分子÷分母×scale，再截取 min/max，最后舍入。两端都必须是数值，引用的单位须一致（同单位相除后无单位，或用 unit 声明结果单位）；费用等原始量不得伪造最低档。分母为0或资料不足时待人工；常数分母0是技术错误，须修正。
- 最小例：最低治疗费用÷评价药品治疗费用×3，最高3分：{"id":"p_economy_score","label":"经济性得分","op":"ratio","numerator":"p_lowest_cost","denominator":"p_drug_cost","scale":3,"max":3,"unit":"分","basis":"最低治疗费用/评价药品治疗费用×3，最高3分"}。必须声明两个 number 输入（如相同单位元）；id 前缀、分值、引文均换为本次真实内容。大纲只列章节，具体 ratio 留给该部分起草；总分/小计仍用 sum。

比例规则优先直接使用 ratio（包括经济性费用比），不得产生“当前规则格式不支持自动除法”之类问题。仅费用口径、零分母等真正业务疑问留给作者。
分块 subtotal 仅是传输汇总：只写 sum 的条目 terms 和必要 init，不设 min/max，不让条目引用 subtotal。标准的单项上下限写在该条目的实际计算上；章节上限由宿主按大纲设置。

按条件取另一项得分时，select.rows[].value 可写数字或 {"ref":"已声明的计算id或数值输入id或选择题id.value"}；紧凑格式可直接写该引用字符串，只有声明过的节点 id（或选择题 .value）才当引用，不写表达式。类别/途径/人群决定取哪个分支时，不得把所有分支一起计分。
例如：化药/生物制品取“化学药品体内过程得分”，中成药取“中成药三结合证据得分”；静脉取“药剂学与使用方法(静脉)得分”，非静脉取“药剂学与使用方法(非静脉)得分”。先声明药品类别/使用途径和各分支计算，再用 select 按条件取分，如 {"id":"p_route_score","label":"药剂学与使用方法得分","op":"select","mode":"disjoint","rows":[{"id":"p_iv_row","label":"静脉","when":["global_route","eq","iv"],"value":"p_iv_score"},{"id":"p_non_iv_row","label":"非静脉","when":["global_route","eq","non_iv"],"value":{"ref":"p_non_iv_score"}}]}。id、选项和引文换为本次实际声明。小计只加这个“取分”节点 p_route_score，不再同时加两组分支 p_iv_score/p_non_iv_score，否则重复计分。不要用“静脉→0分/非静脉→0分”占位。

扣分一律写负数，小计直接相加；已经是负数的得分不得再乘-1。每类最多扣N分使用最低-N分（min=-N），不是最高N分（max=N）。例如缺一次扣5分：select 行 value=-5/0；该类最多扣15分：sum terms=["p_score"]、init=0、min=-15。章节扣分封顶写在大纲 max_deduction=15，分块 subtotal 仍只做传输汇总，不加封顶。
单项否决不需要单独的扣分节点，不生成0分占位，直接在结论表优先行引用是否发生该情况。多章共享事实只引用大纲已声明的 global_ 输入，不在各章重复声明。
时间的 meaning/label 在作者原话或标准原文已逐字写明时，不再问“从哪个时刻算起”；“看不清、找不到或前后矛盾的项目交人工判断”是明确的 manual 缺资料口径，不再提问。
转人工条件和结论行中，boolean/choice 输入的 state_is + status=value 只表示有资料，回答“否”也会触发；判断是否发生请写 等于 是（boolean 比较 true，choice 比较“是”的选项 id），不要用资料状态代替内容判断。
