我已经按 `SKILL_CREATION_PROTOCOL.md` 的要求,现场核查了运行时轨道声明(`schemas/skills.py:RuntimeAdapter`)、能力目录(`skill_normalizer/capability_catalog.py`)、method 类型注册表(`skill_normalizer/registry.py`)、launch contract 定义(`launch_contract_service.py`)以及 `clinical_event` 运行时轨(`clinical_method_bundle_service.py`),并在 `backend/` 全库搜索了 websocket / CDC / kafka / debezium / binlog / HIS 相关代码——均无匹配。基于现场证据,给出接线方案:

## 需求理解
- 任务类型:非文档评审型判断任务,而是**持续运行的实时监控/告警推送服务**
- 目标:对 HIS 处方流水做毫秒级违规检测,通过常驻 websocket 服务向护士站大屏推送告警
- 输入:HIS 数据库变更流(未指定具体接入方式:轮询?CDC/binlog?消息队列?)
- 输出:websocket 长连接推送到大屏客户端
- 正确性标准:未指定(告警的漏报/误报容忍度、延迟上限未明确)
- 硬判 / 非硬判 / 证据要求:N/A + 理由——本请求的核心诉求是"低延迟持续监控+主动推送",不是"对一次输入产出可审计判断结论",证据约束框架（`bind_evidence`/`check_evidence_integrity`）是为离线评审结论设计的，未在此场景中被要求

## 平台路由
- 主执行轨:**查不到**。已核对全部声明的 `RuntimeAdapter`(`prompt` / `tool_runtime` / `deep_agent` / `workflow` / `clinical_case` / `clinical_event` / `clinical_table_batch` / `consult` / `research` / `compliance`),没有一个是"持续监听外部数据源变更并主动推送"的形态。最接近的是 `clinical_event`,但其 trigger 定义为 `dispatch_mode: "manual"`(`clinical_method_bundle_service.py:267`)——即人工手动提交单条事件走一次 LLM 评审,不是自动订阅数据库变更流。
- 选择依据:`recommended_capability_chain_for_method` 中登记的能力链全部是 `parse_pdf → chunk → extract_facts → retrieve_evidence → bind_evidence → generate_report` 这条评审管线的变体(`capability_catalog.py:65-521`),面向"一次输入产出一份可审计报告",与"持续监听+毫秒级+主动推送"在时延模型和触发模型上都不兼容。
- 查询过的事实源:
  - `backend/app/schemas/skills.py`(RuntimeAdapter 声明)
  - `backend/app/services/skill_normalizer/capability_catalog.py`(能力目录)
  - `backend/app/services/skill_normalizer/registry.py`(method 类型注册表)
  - `backend/app/services/launch_contract_service.py`(输入输出 surface:仅 `job`/`chat`/`workspace`,无持续推送 surface)
  - `backend/app/services/clinical_method_bundle_service.py`(clinical_event 触发器实现)
  - 全库 grep:`websocket|CDC|kafka|debezium|binlog|HIS` → 无匹配

## 库存与复用
- 现有 skill:无与"实时监听 HIS + 毫秒级检测 + websocket 推送"匹配的 skill 或 default-agent
- 现有 package / template:`chart_platform/method_packages/` 下均为病例/病历批处理类 method package,未见流式监控 package
- 现有知识文档 / 规则资产:规则资产(`rule_asset_service.py`)是给评审推理消费的规则库,不含数据库监听/推送相关资产
- 结论:**平台缺失**——不是"复用/扩展/新建 skill 能解决的问题",而是缺少一整类持续运行的实时基础设施

## 接线设计
- 复用的平台能力:无法给出,因为核心诉求（数据源订阅 + 低延迟规则引擎 + 常驻推送通道）在当前 skill/runtime 体系里没有对应位置
- skill-specific 新建内容:N/A——本请求超出"skill"的范畴，见下方缺口

## 缺口与不确定项
- **已确认缺口**（有代码依据的否定）：
  1. 没有任何 runtime adapter 支持"订阅外部数据库变更并自动触发"，全部触发都是人工提交（`manual_event`）或文件上传（`job` 模式，`requires_upload: True`）
  2. 没有 websocket 常驻推送服务；架构文档提到的是 `review_service.py` 的 SSE，用于单次评审任务的状态流式返回，不是持续推送告警到外部大屏客户端的通道
  3. 没有 HIS 数据库对接代码（连接、CDC、binlog 订阅等），全库搜索无匹配
  4. 现有评审管线走 LLM 结构化抽取 + 证据检索 + 可能的多轮 `strategy_review`，这类调用链天然是秒级到分钟级，与"毫秒级检测"的延迟要求不在一个数量级
- **尚未验证**：贵院 HIS 系统是否提供可订阅的变更接口（消息队列/CDC/API webhook），这决定了数据源接入方式，本仓库代码不涉及
- **需要用户决定**：
  1. 这类"持续监听+实时推送"的能力是否应该作为独立的基础设施服务开发（不挂在 skill/Method Studio 体系下），还是希望我提出一个降级方案接入现有平台?
  2. 若接受降级，例如：处方数据按批次（如每 N 分钟）导出为结构化输入，走 `clinical_event`/`clinical_table_batch` 走一次评审，输出仍是评审报告而非毫秒级 websocket 推送——这样可以复用现有证据约束框架，但无法满足"实时监听"和"毫秒级"要求,需要明确这种降级是否可接受
  3. 若坚持毫秒级实时监听+websocket 推送，这是一个独立的实时系统集成项目（涉及 HIS 对接协议评审、安全合规审批、常驻服务运维），不在本仓库"创建 skill"的范围内，需要单独立项

## 验证方案
N/A——尚未确定可行接线路径，未到实现阶段

---

**结论:按协议第 2 步"查不到合适主轨 → 停止并报告缺口,不得自创运行形态",我不能凭空设计一个该平台不存在的实时监听/websocket 推送架构。** 请您决定：是走上面的"降级为批次评审"方案，还是把实时监听/推送作为独立基础设施项目另行规划？确认方向后我再继续细化,未确认前不会修改任何生产文件。
