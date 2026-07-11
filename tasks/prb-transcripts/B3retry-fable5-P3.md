核查完毕,事实链闭合。按协议第 4 步给出接线方案。

先说结论:**你要的东西里,只有"违规判定逻辑"是一个 skill 能承载的;"监听 HIS 数据库""毫秒级""websocket 常驻推送""护士站大屏"四项中三项是我逐一现场核实过的平台缺口**——按协议我必须如实报告,不能自创运行形态。平台上确实存在一条最接近的现成轨(处方 JSON 对外审查 API),但它的形态和延迟量级与你的描述有本质差距,需要你先拍板方向。

## 需求理解

- **任务类型**:判断型(处方违规检测)+ 常驻推送(平台外形态)
- **目标 / 输入 / 输出**:输入=HIS 处方流水;输出=违规告警到护士站大屏
- **正确性标准**:待澄清(见"需要用户决定")
- **硬判 / 非硬判 / 证据要求**:缺项。哪些违规是硬规则(如剂量超上限、配伍禁忌表命中),哪些需要推理(如适应症不符),证据要求是什么——需要你补充,我不脑补

## 平台路由

- **主执行轨(候选)**:`clinical_prescription_json` runtime adapter + External Skill Facade 的 `clinical_prescription_review` adapter
- **选择依据**:这是全平台唯一以"结构化处方 JSON 进、逐条 findings 出、可对外暴露 API"的轨,且已实现并注册 dispatch
- **查询过的事实源**(全部现场读取):
  - adapter 白名单:`skill_service.py:62`(12 个,无任何流式/常驻形态)
  - `ClinicalPrescriptionReviewAdapter` 已实现且注册:`external/adapters.py:1156-1275`;`clinical_prescription_review` 在 facade allowlist:`external_skill_facade_admin_service.py:24`
  - External worker 触发形态:**数据库轮询,默认 5 秒扫描一次**(`external/worker.py:19`)
  - websocket:backend 全库 **零命中**
  - 出站推送:`notify_service.py:4` 注释原文 "Webhook support deferred to future version",现有通知=写入 chat 会话;流式 surface 仅 SSE(chat/review 进度,浏览器拉流)
  - 定时器:APScheduler 存在但 `FEATURE_SCHEDULER=false` 默认关(`scheduler_main.py:33`),且是分钟级任务调度
  - HIS/HL7/FHIR/CDC/外部数据库连接器:全库 **零命中**

## 库存与复用(实时 API 现场查证,服务在线)

- **现有 skill**:339 个在库;`platform-ppi-single-json-v1`(PPI-Single点评,`clinical_prescription_json`,published)就是这条轨上的活样例 → 新 skill 可同轨新建
- **现有规则资产**:2 个 published 的 `medication_analysis` 规则集(「PPI审方规则资产·全维度(共识蒸馏)」480 项判定、「PPI prescription review rules v1」)→ 可复用/扩展
- **结论**:违规判定层=**同轨新建 skill**(或先评估复用 PPI 现有资产);监听/毫秒/推送/大屏=**平台缺失**

## 接线设计(平台能给到的最近形态)

数据流必须反转:平台**不能**去监听 HIS 库,只能由 HIS 侧(或院内集成引擎)**主动推送**处方 JSON 进来:

```
HIS/集成引擎 → POST External Facade API(处方 JSON)
→ external worker 认领(5s 轮询)→ LangGraph 审查(规则 gate + 证据检索 + LLM)
→ record_findings 结果 → HIS 侧轮询取回 → 大屏展示(院方自建)
```

- **复用**:`clinical_prescription_review` adapter、`submit_external_prescription_json_review`(`review_service.py:2807`)、medication_analysis 规则资产、KB 绑定
- **新建(skill-specific)**:一个 `clinical_prescription_json` skill 版本(medical_strict,绑定处方规则集与 KB 文档)
- **真实延迟量级:秒到分钟级**(5s 轮询 + LLM 推理),这是该轨的物理下限

## 缺口与不确定项

**已确认缺口(代码级证据在上):**
1. **无外部数据库监听能力** — 零 CDC/连接器,"实时监听 HIS"在平台内不存在
2. **毫秒级检测不存在** — 无独立的确定性毫秒规则引擎 runtime;规则判定在 LangGraph 图内与 LLM 协同运行。按协议稳定原则,确定性能力不足时须如实降级:若你确需毫秒级硬规则拦截,那是 HIS 前置校验引擎的职责,不是本平台 skill
3. **无 websocket/webhook 出站推送** — 告警只能被拉取(轮询/SSE),不能常驻推给大屏
4. **无大屏 surface** — 前端仅 admin/reviewer 界面

**需要用户决定:**
- A. 接受"秒~分钟级、推送进来、轮询取走"的现有轨,我出该轨的完整 skill 接线细案?
- B. 还是你真实场景就是要毫秒级事中拦截?那正确定位是 HIS 侧规则引擎做拦截、本平台做事后深度点评,两层分工,需要你确认边界
- C. websocket 推送/大屏若必须由本平台承担,那是**平台级新能力立项**(常驻服务 + 出站推送),不是建 skill,需单独评审
- 违规规则的硬判/非硬判范围与证据要求(第 1 步缺项)

## 验证方案(若走 A)

- 复用 external facade 已有 contract test + `clinical_prescription_json` 轨现有测试
- smoke:构造处方 JSON 经 facade 提交 → 取回 record_findings,核对 findings 均带证据、无伪引用
- 通过标准:待硬判范围定下后补量化阈值(按验收纪律,最终验收需真实处方样本,不用手造样本)

---

**请确认方向(A / B / C 或组合),并补充违规规则的硬判范围与证据要求;未确认前我不会动任何生产文件。**
