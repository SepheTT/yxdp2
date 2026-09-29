## 状态：READY FOR REVIEW（按用户要求保持草稿；不合并、不部署）

第二轮关闭原题结构校验超时门槛：完整 gateway **5.644秒**，图1第29、表15第30，均为 `exact`。20题无总deadline超时；16题完整hybrid，4题字面提前截止后以semantic_only完成并如实标记局部degraded。尚未验证生成答案或建索引后的线上性能。

## 改了什么、为什么

依据 `tasks/source-qa-semantic-timeout-diagnosis-20260929/report.md` 和本PR实现报告。

第一轮：字面SQL共享规范化/facet计算、保守评分上界剪枝、窄字段排序；修复嵌套deadline取更早值、savepoint及statement_timeout恢复。20题SQL候选ID/分数/顺序20/20完全一致，原题11.485→2.327秒。

第二轮：
- Source QA已完成query embedding和作用域解析后，字面SQL与Qdrant并行。SQL在调用线程、语义线程无DB连接；融合和顺序不变，单路异常不丢弃另一路。
- 字面截止点=总截止点−2秒，为候选整理/结构校验预留时间；依据此前0.861秒结构校验+0.843秒冷分词，加约0.3秒余量。取消后原连接仍可读取，单独记录lexical_deadline_exceeded。
- 线上Qdrant1.11集合60,251点，payload_schema为空。原过滤查询2.904秒，诊断中只消除冗余过滤后0.330秒，300条ID顺序完全一致；生产过滤条件未改。
- 在现有集合初始化/入库ensure中补幂等keyword索引创建，覆盖现有字符串过滤字段。没有在线上创建索引。
- jieba本来已进程常驻；20次同进程只有首题冷加载（0.917秒，包含在首题总耗时内），不改词典加载代码。

不改8秒预算、12/36/180名额、证据边界、提示词/模型/核验轮次，无新服务、全局配置或PG索引迁移。

## 实际验证

- 本轮新增17项、第一轮新增20项均全通过；固定20题双路输入在预算内完成时，当前并行结果与703e902c串行预期36条ID/顺序完全一致，含原postprocessor。
- 全部Source QA：178项，177通过、1既有跳过。
- 相关64模块：864项，858通过、2 failure、3 error、1 skip。失败/错误名称与第一轮/main基线完全一致，新增失败0（完整名称及日志在报告）。
- 线上只读完整gateway20题：总耗时中位数4.947秒，最大6.961秒；16 hybrid complete，4 semantic_only局部degraded（只有lexical_deadline_exceeded，总deadline未超）。Qdrant2.963–4.517秒。
- 原题：lexical2.591秒、Qdrant3.076秒（并行）、hydration0.878秒；图1和表15都进入36条且exact。没有运行最终12条选择或生成。
- 本轮调用：第一部分0 embedding+2 Qdrant search（另有只读metadata/count）；第二部分20 embedding+20 Qdrant search；**零生成、零重排序、零OCR、零线上业务数据/配置写入、零部署、零合并**。

## 上线仍需授权的步骤与风险

评审后另行授权合并/部署和首次payload索引创建；现有ensure读取payload_schema，仅对缺失字段PUT keyword索引，失败不缓存ready。60,251点/11字段粗估1–5分钟维护窗口，仅规划估计，未实测；需观察CPU/IO、optimizer和实际耗时。未清理旧点、不重建投影、不生成embedding。

索引后需再验收延迟与候选；0.330秒对照不是索引后性能承诺。并行增加瞬时资源竞争，尚无并发容量验证。长尾字面仍会截止（4/20），存在少一路召回覆盖风险；2秒预留不保证任意更大范围，真正耗尽总预算仍失败即拒。

完整中文报告与证据：`tasks/source-qa-lexical-perf-fix-20260929/report.md` 的“第二轮”。所有测量代码只加载到临时诊断解释器内存，未修改线上运行文件。
