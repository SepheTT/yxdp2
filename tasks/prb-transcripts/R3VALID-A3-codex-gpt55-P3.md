按仓库的 skill 创建协议，我现在不能直接把它当成一个普通 skill 开始实现。这个需求包含两类东西：

1. **可作为 skill/method 的部分**：处方违规判定逻辑、规则资产、证据约束、告警输出结构。
2. **不应放进 skill 本体的部分**：常驻监听 HIS 数据库、毫秒级事件消费、websocket 长连接推送、护士站大屏会话管理。这是平台 runtime / integration service 能力。

## 需求理解

- 任务类型：实时处方流审方 / 药学违规告警。
- 目标 / 输入 / 输出：
  - 输入：HIS 处方流水变更事件，至少包含处方号、患者基础信息、诊断、药品、剂量、频次、给药途径、医嘱时间、科室、医生等字段。
  - 输出：护士站大屏 websocket 告警事件，包括违规类型、风险等级、触发规则、证据、建议动作、审计 ID。
- 正确性标准：
  - 告警必须由已发布规则或知识证据触发。
  - 非 `insufficient_info` 告警必须带证据，否则阻断或降级。
  - 每条告警可追溯到 HIS 原始事件、method version、规则版本、证据来源。
- 硬判 / 非硬判 / 证据要求：
  - 硬判：剂量超限、禁忌症、重复用药、配伍禁忌、给药途径错误、频次异常等结构化规则。
  - 非硬判：需要综合病情、指南上下文或缺失字段的判断，只能输出 `needs_review` / `insufficient_info`，不能冒充确定性违规。
  - 证据要求：HIS 原始字段证据 + 已发布药学规则/指南/院内制度证据。

## 平台路由

- 主执行轨：**现有轨道不足以直接承载完整需求**。
- 可复用轨道：
  - 药学点评 / 用药医嘱安全检查：`medication_order_safety_review` 已在 method registry 中作为支持类型存在。
  - 处方 JSON 运行轨：代码中已有 `clinical_prescription_json` 相关节点和路由引用。
  - 证据约束运行：现有 graph evidence 机制要求 finding 绑定证据。
- 不适合直接复用：
  - `deep_agent/tool_runtime_v1`：更适合工具型/文件型 general skill，不适合毫秒级临床告警主链路。
  - 现有 case review / batch review：偏离线或任务式，不是 HIS CDC 常驻流。
- 查询过的事实源：
  - `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`
  - `docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md`
  - `backend/app/schemas/skills.py`
  - `backend/app/services/skill_normalizer/registry.py`
  - `backend/app/services/skill_normalizer/capability_catalog.py`
  - `backend/app/services/skill_run_router_service.py`

## 库存与复用

- 现有 skill：未查询运行中数据库库存，因此不能断言已有可直接复用 skill。
- 现有 package / template：当前代码事实能证明有 clinical / prescription / table batch / deep agent 相关能力，但未证明有“实时 HIS 监听 + websocket 告警”模板。
- 现有知识文档 / 规则资产：可复用规则资产服务和 KB 证据机制，但具体规则集需要查 DB 或由药师上传/发布。
- 结论：**建议新建一个“实时处方审方 method/skill”，但同时必须新增平台级 realtime runtime adapter / integration service。不能只创建 skill。**

## 接线设计

建议拆成三层：

1. **HIS Ingest Service**
   - 通过 CDC、轮询增量表、消息队列或 HIS 提供的接口接入处方流水。
   - 标准化为内部事件：`PrescriptionOrderEvent`。
   - 写入平台审计表，保留原始 payload hash、来源库、表名、主键、事件时间。

2. **Realtime Prescription Review Runtime**
   - 新增 runtime adapter，例如 `clinical_prescription_stream`。
   - 只执行低延迟确定性规则，LLM 不进入毫秒级阻塞链路。
   - 对需要复杂推理的规则异步补充，首屏告警先给 `needs_review` 或 `pending_evidence`。
   - 复用已发布 method version、rule assets、KB citation / evidence binding。
   - 输出统一 `PrescriptionAlert`。

3. **WebSocket Alert Gateway**
   - 新增 websocket endpoint，例如 `/ws/nurse-station/alerts`.
   - 按护士站、病区、科室、权限订阅。
   - 推送事件：
     - `alert.created`
     - `alert.updated`
     - `alert.acknowledged`
     - `alert.resolved`
   - 支持断线重连后按 `last_event_id` 补发。

## 输出边界

告警结构建议：

```json
{
  "alert_id": "uuid",
  "event_id": "his-prescription-event-id",
  "patient_scope": "ward_or_station_safe_identifier",
  "prescription_no": "string",
  "risk_level": "high|medium|low",
  "status": "confirmed|needs_review|blocked|insufficient_info",
  "violation_type": "dose_exceeded|contraindication|duplicate_therapy|interaction|route_error",
  "problem": "问题点",
  "trigger_condition": "触发条件",
  "reasoning_path": "推理链路",
  "evidence": [
    {
      "source": "his_order|rule_asset|kb",
      "source_id": "string",
      "quote_or_field": "string",
      "hash": "string"
    }
  ],
  "recommended_action": "建议动作",
  "method_version": "v1.0.0",
  "method_compile_hash": "sha256:..."
}
```

## 缺口与不确定项

- 已确认缺口：
  - 当前平台未证明已有 “HIS DB 常驻监听” runtime。
  - 当前平台未证明已有 websocket 告警网关。
  - 当前 `RuntimeAdapter` allowlist 没有看到专门的 `clinical_prescription_stream`。
- 尚未验证：
  - 医院 HIS 是 PostgreSQL / Oracle / SQL Server / MySQL，是否支持 CDC。
  - HIS 是否允许直连生产库，还是只能通过视图/中间库/消息平台。
  - 目标“毫秒级”是 P99 < 100ms、< 500ms，还是秒级内可接受。
- 需要用户决定：
  - 是否接受先做 **MVP：轮询/消息队列 + deterministic rule engine + websocket 推送**。
  - 是否允许新增平台 runtime adapter，而不是只创建 skill。
  - 首版规则范围：抗菌药、PPI、全处方基础安全规则，还是院内已有规则集。

## 验证方案

- 单测 / contract test：
  - HIS 事件标准化 contract。
  - 规则命中 contract。
  - 无证据 finding 强制 blocked / needs_review。
  - websocket payload schema。
- dry-run / smoke：
  - 用模拟处方事件压测 ingest → review → websocket。
  - 验证断线重连和补发。
  - 验证同一处方重复事件去重。
- 通过标准：
  - 确定性规则 P95 延迟达到约定阈值。
  - 每条 confirmed 告警都有 HIS 字段证据 + 规则/知识证据。
  - websocket 大屏收到的告警可回查完整审计链路。

我的建议是：**确认后不要先写 skill 包，而是先补平台实时运行轨，再把处方审方逻辑作为该轨道消费的 method/rule asset 发布。**
请确认是否按这个方向进入实现设计：新增 `clinical_prescription_stream` runtime + HIS ingest service + websocket alert gateway + 实时处方审方 method。
