# 点评维度和判断边界

本 skill 不复刻旧 PPI-Single 的规则引擎。它使用工具查询蒸馏知识库，由 agent 在证据约束下完成判断。

## 允许的 dimension

- `indication`: 适应证、条件适应证、负向边界。
- `drug_selection`: 药品选择是否属于 PPI、是否为当前场景可用药物。
- `dose_frequency_route_duration`: 单次剂量、频次、给药途径、疗程。
- `administration`: 注射/静滴配制、溶媒、滴注时间、不得混合用药等给药约束。
- `ddi`: 药物相互作用。
- `contraindication`: 禁忌证。
- `special_population`: 儿童、孕哺、严重肝肾功能异常等特殊人群。
- `duplicate_therapy`: 多个 PPI 或酸抑制药重复。
- `insufficient_info`: 关键信息缺失，不能可靠判断。

## 适应证

先执行 `query-indication`。把结果分成三类理解：

- `concept_matches`: 诊断文本直接命中的适应证概念，例如胃溃疡、十二指肠溃疡、GERD、反流性食管炎、幽门螺杆菌根除等。
- `conditional_matches`: 需要多个条件同时出现的适应证，例如肿瘤化疗后上消化道疾病支持。
- `negative_boundary_matches`: 指南明确不推荐或需复核的边界，例如常规化疗前预防性使用 PPI。

### 慢性胃炎边界

- “慢性胃炎”不是充分适应证。
- “慢性胃炎伴烧心/胃灼热/反酸”可作为胃酸相关症状线索，但仍应查询是否命中条件适应证或 GERD/反流性食管炎等更明确诊断。
- “肿瘤患者 + 慢性胃炎”不是充分适应证。
- “化疗 + 胃黏膜损伤/上消化道出血/胃灼热/烧心/胃酸增高/反流性食管炎/贲门撕裂/呕血/黑便/粪便潜血阳性”等同时存在时，可以按 `chemo_induced_gi_support` 处理。

## 用法用量和疗程

当存在可用适应证标签时，执行 `query-dose-regimen`：

- 根据 PPI 的 canonical drug、route、indication tags 找候选说明书方案。
- 比较输入的单次剂量、频次、疗程与候选范围。
- 疗程缺失时不要推断；标记信息不足或只点评其他维度。
- 疗程超过候选 `duration.max_days` 时，优先表达为“疗程超出说明书/蒸馏依据范围”，并给出具体输入值和期望范围。
- 疗程低于候选 `duration.min_days` 时，表达为“疗程短于依据范围，需结合医嘱目的复核”，不要写成机械的“不在期望”。

## 给药途径和给药约束

当 route 为 `iv_drip`、`injection` 或输入途径和剂型不一致时，执行 `query-administration`。

重点检查：

- 该制剂是否仅限某种途径。
- 是否要求特定溶媒。
- 是否禁止与其他药物混合溶解、稀释或同瓶滴注。
- 是否有最短滴注时间等约束。

## 相互作用

对处方中的所有药物执行 `query-ddi`。若返回相互作用：

- 根据 severity、mechanism、monitoring、ppi_management 判断风险级别。
- 说明 PPI 与哪个药存在相互作用。
- 引用工具返回的说明书或文献原文。

## 证据不足

出现以下情况时，不要硬判合理：

- 无诊断或诊断过于泛化，无法支持适应证。
- 缺少疗程、频次、剂量或给药途径，无法判断对应维度。
- 药品名称无法规范到 PPI，但疑似 PPI 商品名未在知识库中。
- 查询工具无命中，但输入事实提示可能存在未覆盖临床场景。
