Warning: no stdin data received in 3s, proceeding without it. If piping from a slow command, redirect stdin explicitly: < /dev/null to skip, or wait longer.
## 需求理解

- **任务类型**:判断型(处方合规检测 + 告警),涉及创建新的常驻服务能力
- **目标 / 输入 / 输出**:
  - 目标:处方违规实时告警
  - 输入:HIS 数据库处方流水(声称"实时监听")
  - 输出:websocket 推送 → 护士站大屏
- **正确性标准**:未说明(什么算"违规"?阈值检查、配伍禁忌、剂量超限、还是需要引用知识库的复杂判断?)
- **硬判 / 非硬判 / 证据要求**:未说明,且与平台核心不变量直接冲突(见下方"缺口"),**需要用户先决定,不能 N/A**

在查库存之前,先说明为什么不能直接给"实现方案"——查证后发现这个需求和现有 skill 架构在根上不兼容,继续往下走会变成我替你发明一套平台机制,这正是协议禁止的。

## 平台路由

- **主执行轨**:查不到匹配"直连数据库监听 + 毫秒级 + 常驻 websocket 推送"的现有主轨
- **查询过的事实源**(委托 Explore 现场读取,结论有 file:line 依据):
  - `backend/app/schemas/skills.py:32-43`、`skill_run_router_service.py:62-75,180-194` — 真正有 dispatch 实现的 runtime adapter 只有 `clinical_event / clinical_table_batch / clinical_prescription_json / clinical_case`,都是"提交一次 → 处理一次"的请求/响应模型,没有持续监听型 adapter
  - `launch_contract_service.py:27-31` — 支持的 surface 只有 `job→review_detail/artifact_preview/table_batch_report`、`chat→chat_session`、`workspace→workspace_editor`,**没有 websocket 或任何持续推送 surface**
  - 全仓库 grep `websocket/WebSocket/ws:\/\//EventSource` — **零命中**;`StreamingResponse` 只是绑定单次请求的 HTTP chunked 输出(聊天 token 流),不是多订阅者持久推送通道
  - `graph/progress.py:82-90,488-536` + `api/v1/skill_runs.py:215-256` — 现有"实时"机制是**游标轮询**(`after_seq`),不是 push
  - `worker.py`、`kb_worker.py` — 所有后台循环(`_review_reaper_loop` 等)只维护本应用自己的 Postgres 表,**没有任何轮询/订阅外部系统的模式**
  - 全仓库 grep `HIS/HL7/FHIR/Kafka/Debezium/binlog/logical replication/change data capture/处方流水` — 除了 `tasks/need-to-do-canonical-facts-20260518.md` 等规划文档明确写着"**不要凭空搭建 HIS/LIS/PACS/CDC 占位**",**代码里完全没有**
  - `docker-compose.yml` — 基础设施只有 postgres/redis(仅作 arq 队列)/qdrant,**没有 Kafka/RabbitMQ/任何 CDC 组件**
  - `notify_service.py:1-4` 原文写明:"Webhook support deferred to future version"

## 库存与复用

| 项 | 结论 | 依据 |
|---|---|---|
| 现有 skill / runtime adapter | 不可直接复用 | 最接近的是 `clinical_prescription_json`(`POST /external/skill-runs`,`external.py:129`),但语义是"外部系统主动推一条处方 JSON 给我们、我们异步跑完 LLM+检索后回执",不是我们去监听 HIS 库,也不是毫秒级 |
| 常驻推送通道 | 平台缺失 | 无 websocket;仅有轮询式进度查询 |
| DB 实时监听/CDC | 平台缺失 | 规划文档明确写"不要臆造 CDC" |
| 毫秒级规则引擎(无 LLM) | 平台缺失(域不符) | 唯一的确定性无 LLM 校验器 `catalog_verifier.py` 是病历结构 QC(签名/时间戳),与处方用药规则无关 |
| 大屏前端 | 平台缺失 | 现有前端只有 `(admin)` / `(reviewer)` 两类路由,无护士站大屏页面 |

## 缺口与不确定项(这是本次的核心结论,请先决策)

1. **"毫秒级"与"证据强制"直接冲突**。仓库的核心不变量是"非 insufficient_info 的 finding 必须有证据,否则 blocked"(`00_READ_FIRST_FOR_CODER_CLAUDE.md:10`),而现有推理链路是 LLM 结构化输出 + BM25/Qdrant 混合检索 + reranker(`run_skill_reasoning.py:478` → `llm_skill_reasoning` → `call_structured`),这条链路是秒级甚至更慢,不可能做到毫秒。**要毫秒级,就必须放弃证据链路,做一套纯规则引擎**——这不再是"skill",而是平台之外的另一套系统,超出 SKILL_CREATION_PROTOCOL 的适用范围。
2. **"直连 HIS 数据库监听"本身是否可行需要你先确认**,这不是技术选型问题而是业务/合规边界问题:大多数医院 HIS 生产库不允许外部系统直连读取(供应商锁定、等保合规、数据主权),现实做法通常是 HIS 侧通过接口引擎(HL7/接口平台)主动推送处方事件给下游,而不是下游反向监听 HIS 库表或 binlog。仓库的规划文档也明确写着这个方向的集成"尚未建设,不要臆造"。
3. **websocket 常驻推送到大屏是全新基础设施**,不存在可复用的推送通道,需要新建(且 `notify_service.py` 明确写着 webhook 能力"deferred to future version",说明团队已经决定过暂不做这类推送,这个决定是否已经变化需要你确认)。

## 我的建议(路径,不是最短路怎么走)

在你告诉我"为什么必须毫秒级"、"HIS 侧是否真的允许/愿意做实时推送而不是我们轮询"之前,我不建议直接进入实现。按第一性原理拆解,这个需求其实是三个独立问题被捆在一起了:

- **处方合规判断**——这部分**可以**复用现有 evidence-constrained 架构(`clinical_prescription_json` 路径),但代价是秒级延迟,换取证据可追溯这个不可动摇的核心不变量;
- **数据接入方式**——建议改成"HIS/中间件主动推事件到我们的外部 API",而不是我们监听 HIS 库,这样避免直连生产库的合规风险,也是仓库现有 `POST /external/skill-runs` 唯一支撑的方向;
- **护士站大屏展示**——这是纯前端/推送基础设施问题,和"skill"无关,可以做成一个新的轻量通知服务(哪怕先用轮询摸底 + 之后再上 websocket),不需要也不应该塞进 skill 框架里。

## 需要你确认的问题

1. "毫秒级"是真实的临床/运营要求,还是初始设想?能接受"秒级(LLM+检索完成后)"吗?
2. HIS 那边是否有能力/权限主动推送处方事件给我们(接口引擎/消息队列),还是必须由我们去连他们的库?
3. 告警内容是否也要满足"每条 finding 必须有证据"这个不变量,还是这类实时告警可以是无证据的确定性规则提醒(不算作正式 finding)?
4. 护士站大屏是新建一个前端应用/页面,还是要接入现有 `(reviewer)` 或 `(admin)` 路由?

在你回答以上问题、明确方向之前,我不会修改任何生产文件。你更倾向于哪个方向,或者对以上判断有不同意见?
