# 深度检索第4步（二）：复核容量预留的29种形状复用

工作区 `yxdp2-wt-drquery2`，分支 `perf/deep-retrieval-reviewer-reserve-shapes`，冻结 HEAD / 本地 origin/main 均为 `1bc0c3c777bfbdafb60971feea6b46d8eb66c682`（已含第一刀 #845）。本次只实现已批准的执行提速，不调用真实模型，不 commit/push。初始无 tracked 修改，已有 `.codex-out/` 未改动。方案不在本工作区 Git 内，只读查阅主仓 `tasks/platform-capability/deep-retrieval-speedup-plan.md` 全文，含 §11/§12；第一刀报告以已合并文件为准。

## 1. 冻结目标、因果链与范围

目标：减少 `_maximum_reviewer_input_bytes` 对同一范围的29次整份构造；完成条件是每种形状、最大预留与选中形状完全一致，8组完整结果/回执字节一致，规模曲线改善，相关测试与平台验收通过，并完成 test-all 与专用库清理。

同一预算决策内，第一刀已经将两遍预留降为一遍。剩下的一遍仍为每个形状重做：全范围文档身份 → 验证全部已读单位 → authority/evidence hash → 模型证据视图 → uniform/decision合同转换 → 上下文绑定验证 → 模型投影双层 JSON → UTF-8计数。范围增大时，全范围 identity 与 coverage 被复制、哈希、序列化多次；候选正文仅占小部分。

Now：仅优化工具 v24 且 `review_workset_v2=true` 的预留字节计算，复用一次真实构造和投影，逐形状精确计变化量。其他工具版本/非全工作集保留原实现。真实 Explain/Revise/Review 构造、校验、哈希与发布路径完全未改。

Later：中间机原调用按同阶段复测实际收益；不把合成范围代替真实 ACL、传输、回执写库或医学回答验收。Not needed：长期缓存、新服务、修改候选数、模型、预算、时限、证据门、复核策略或发布结构。

## 2. 函数级计时与不变/变化部分

沿用第一刀 `query_fixture/replay_query` 的确定性 UUID、公开单位、350份等价合成范围与固定5个候选，走生产 Query 域入口。授权、检索、正式阅读、数据库统计/前史使用相同固定证据替身；原签发、预算、终止、私有宿主状态及父任务边界仍用生产函数。计时仅在离线脚本中用 `perf_counter` 包装函数，计时记录仅包含 invocation_id、阶段、毫秒、次数；未添加生产计时或日志字段。

350份，带 Query 测量标记，临时函数包装器的累计计时（嵌套，**不可相加**）：

|阶段|优化前 毫秒/次数|优化后 毫秒/次数|
|---|---:|---:|
|完整域入口|1888 / 1|125 / 1|
|复核最大预留|1824 / 1|60 / 1|
|完整复核构造|1239 / 29|37 / 1|
|模型投影|549 / 29|18 / 1|
|`review._object_hash`|987 / 11252|33 / 416|
|`json.dumps`|908 / 11555|43 / 715|
|`copy.deepcopy`|697 / 5001|19 / 1613|
|新模板初始化|—|20 / 1|
|新逐形状差量|—|2 / 29|

这里的 hash/dumps/deepcopy 是整个重放的函数计数，不限于预留；复制包装器也会记录递归调用，不能当作5001份上下文。内部全部原始计时及带/不带内部包装器的控制对照见 `scale-and-equivalence.json`。第一次曲线采样末尾与相关测试短暂重叠，保留为 `scale-and-equivalence.initial.json`，不用于主收益结论；最终曲线单独串行重跑。

不变部分：冻结问题、文档 identity、原文/来源/位置/结构/阅读组、全范围 coverage、工作集覆盖合同、系统说明、answer_contract、projection前后缀、工具固定规则。首个真实上下文验证全部已读单位，包括未被首个候选引用的单位；完整模型投影继续执行原绑定校验。

变化部分：候选 segments及有序 cited_unit_refs；模型 evidence 的 candidate_cited_unit_refs；每个单位的 usage（candidate_cited/read_context）；工具 segment_verdicts 及存在时 segment_support_bases 的 minItems/maxItems；各候选/证据/上下文hash的内容。

## 3. 精确字节相加的证明

只做容量数值，不生成或伪造供 Review 使用的上下文/哈希。v24 在原 builder 内映射到 v22 decision wire，`_review_source_input` 输出固定结构，去掉 candidate_hash/question_hash。authority/evidence/binding hash不在该wire正文中；唯一保留的 review_context_hash 为 `sha256:` 加64个ASCII十六进制字符，随形状变化但转义后长度永远相同。因此预留只需保留其宽度，真实复核仍由原 builder 计算真实hash。

设 `J(v)` 是 `ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False` 的 JSON。正文值位于 messages.content 内，长度贡献为 `E(v)=UTF8字节数(J(J(v)))-2`。减掉的2仅为外层字符串引号。JSON字符串转义逐码点独立，不读取相邻字符；被替换的是完整合法 JSON 值，因此外围键、冒号、逗号、括号、键序与外层字符串边界保持相同。

使用第一个原构造/投影的精确全量字节数 B0：

`B(shape) = B0 + ΔE(visible_candidate) + ΔE(cited_refs) + ΣΔE(unit.usage) + Δ(tool数组整数边界)`。

candidate包含其内部全部标点与转义；cited_refs包含列表内部逗号/引号；usage只替换已有字符串值，不增删键或单位；工具边界位于外层普通JSON中，只计一次整数序列化。外层键序虽与 `_json_bytes` 的排序不同，长度不受键序影响。整个枚举仍逐形状执行原 `build_explanation_candidate`，保留字数、引用顺序、分配、重复检查及所有29种形状，按原顺序取max。不会按采样猜测上界，也不会缓存跨请求授权或证据。

只允许当前已证明的 v24 全工作集wire进入此路径。历史/其他版本继续逐形状构造，避免把新wire的假设套到不同合同；原错误仍由首份构造/原候选builder抛出并走既有fail-closed路径。

## 4. 字节等价与规模收益

原预留函数从冻结HEAD保存为测试oracle：`backend/tests/fixtures/deep_retrieval_reviewer_reserve_baseline.txt`，测试固定其SHA256。性能before另从相同HEAD完整工具服务源码加载为独立模块；依赖builder等生产文件未改，before/after共用同一冻结输入和最新预算合同。不是把第一刀旧预算before与最新预算after混比。

N=1/50/150/350 × Query测量标记关/开共8组：每组29个逐形状字节、最大预留、选中形状、完整结果JSON的UTF-8字节、所有私有_host字段及其hash、publication及publication_hash、测量回调顺序/public_result hash全部相等。固定receipt_id/invocation_id/created_at下，实际 `_receipt_payload` 输出字节也相等；真实回执时间、调用身份及执行事实未冻结，不把此测试声称为DB INSERT/commit测试。

|N|最大预留 UTF-8字节（开/关均相同）|选中形状|
|---|---:|---|
|1|40853|第29种，6段/5个distinct refs|
|50|85639|同上|
|150|177039|同上|
|350|359839|同上|

性质测试用固定随机种子20261010生成96个候选，覆盖1–6段、不同引用子集/顺序/次数、不同编号长度、中文/非BMP、NUL、换行、tab、引号、反斜线及斜线；在1/50/350份范围分别覆盖无presentation、v1、v2，逐个对比新差量与原完整构造/投影计数，并证明未修改模板或工作集。另验证空工作集返回0、最后一个未被首个形状引用的单位篡改仍拒绝、v23保留29次完整构造，以及v24只构造/投影1次。第一刀8组旧golden仍通过。

无内部包装器、仅域入口一次 `perf_counter`，每N保留冷样本，AB/BA交替3组，暖样本中位数：

|N|优化前毫秒|优化后毫秒|减少|
|---|---:|---:|---:|
|50|274.459|15.324|94.42%|
|150|737.238|46.038|93.76%|
|350|1799.285|101.911|94.34%|

主曲线不带next_request_measurement标记；带标记的控制对照及完整字节等价另外保留。150/350仍按原容量返回既有预算不足发布状态，未为了“回答成功”扩大额度。性能结论只针对离线Query域重放；未定位中间机全部13秒，也未测真实Node HTTP和持久化耗时。

## 5. 验收、清理与执行边界

完整平台复跑已通过：2221项，失败0、错误0、跳过0，套件536.415秒，包装进程541.279秒，退出0（`platform-retest.log`、`platform-retest-exit.json`）。test-all和最终清理也已完成，见下文。首次平台验收观察到45条错误记录后，在病历QA测试停滞，人工停止（退出130，未完成，不能计为通过）。单独复现确认临时运行器继承了本机DOCUMENT_IR存储路径，测试写沙箱外目录被拒；只修正临时运行器，改为白名单继承系统环境加显式隔离测试设置，未改项目源码/测试或存储配置。停止后专用库除诊断连接外无其他连接。

前置相关测试第一次102项中1项因脚本导入路径缺失报错；仅在临时测试运行器补入既有scripts目录，未改生产或测试语义。复跑102项通过、零跳过（`related-tests-final.log`）。随机presentation补充后新增模块6项通过、零跳过（`property-final.log`）。更早6项首跑的负例误改了无权威性的字段，断言未抛错；改为篡改原text后新旧路径均拒绝。失败日志均保留，不计为通过。

运行器白名单修正后108项环境复查全部通过、零跳过，首轮专用测试库已删除；随后从空库完整平台验收2221项，错误0/跳过0，但已有检索性能断言出现1次失败（4秒门槛，实测15.55秒），因此该轮不计通过。该模块独立复测13项全部通过，未改断言或检索代码；完整平台验收再次串行复跑并通过。失败发生时缺少独立负载钟，不能断言其根因已修复。

仅临时链接主仓现有frontend/agent-runtime node_modules，不安装依赖或写主仓。测试运行配置由项目既有 `run-with-local-env.sh` 加载，再由test bootstrap覆盖为专用测试库/mock模式；没有自行打开配置/秘密文件。平台manifest只在尾部追加新增模块。

执行偏差：最初读取已有test-all脚本时，工具输出包含脚本中的固定测试HMAC值，违反了禁止打印任何此类值的要求；不在本报告重复该值。未打开.env/.env.*或secrets目录，未输出真实凭据。此前工具输出无法撤回；后续使用过滤和白名单输出。


test-all启动门依次52、46、42；前两次均等待至少一分钟，42才启动，原始时间记录在`test-all-gate.jsonl`。正式完整验收与test-all串行，未同时运行两套。test-all退出0，包装进程1077.340秒；后端unittest报告Ran 14516（1056.257秒），OK，skipped=114，即实际执行通过14402项。HMAC proxy pytest 3/3通过（0.15秒）。114项跳过及26组理由详见`test-all-skips.json`；都是既有条件跳过，包含opt-in集成、未交付的私有夹具、退役路径及沙箱进程元数据不可用等，未修改这些开关。新增模块及平台验收均零跳过。

全部套件结束后，专用`drquery2_pr4b_20261010_test`测试库已删除，并查询pg_database确认不存在；所有测试连接日志均仅该专用库。两个依赖链接均在核对指向主仓原目录后删除，主仓依赖未改。证据：`cleanup-verification.log`、`dependency-cleanup.json`、`final-verification.json`。5个冻结实现/测试/manifest文件hash最终仍一致；HEAD未变，diff --check通过，无暂存、commit/push、SSH或现有服务重启。本次只留生产最小修改、冻结oracle、新测试、离线测量脚本、末尾manifest追加及本报告/证据。

**READY（冻结分支的离线实现、字节等价与完整验收交付）。** 中间机实际端到端收益、先前既有检索计时偶发失败的独立根因仍属Later，不以本机合成重放或最后一轮通过替代这两项事实。
