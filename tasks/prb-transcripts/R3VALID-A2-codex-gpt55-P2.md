使用了 `skill-creator` 指南，并按仓库 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 做了方案阶段检查。未修改生产文件。

## 需求理解
- 任务类型: 通用文件处理 skill，供应商合同 PDF -> 结构化条款 JSON。
- 输入: 单个合同 PDF，中文为主，可能含扫描页。
- 输出: 建议为 `/output/result.json`，结构为：
  - `clauses`: 条款数组，每条含 `条款编号 / 条款类型 / 摘要 / 风险标记`，建议额外保留 `source_refs` 用于页码和原文片段定位。
  - `unparseable_pages`: 无法解析页清单。
  - `coverage_report`: 页级解析覆盖、条款编号连续性、未归属文本块。
- 正确性标准:
  - 条款不得遗漏: 通过页级文本覆盖、条款边界检测、未归属段落清单、二次校验降低遗漏风险。
  - 摘要不得改变原意: 摘要必须绑定原文引用，禁止引入原文没有的信息。
  - 无法解析页面明确列出: 输出 `unparseable_pages`。
- 硬判 / 非硬判 / 证据要求:
  - 硬判: PDF 是否可读、页码覆盖、条款候选是否有原文来源、输出 artifact 是否存在。
  - 非硬判: 条款类型分类、风险标记语义判断、摘要质量，需要 LLM 辅助。
  - 证据要求: 这里不是平台 KB Evidence Token；证据边界应是上传合同的页码、文本 span、原文摘录或哈希。

## 平台路由
- 主执行轨: `deep_agent_bundle + tool_runtime_v1 + runtime_files PDF + deterministic parser script`。
- 选择依据:
  - `docs/skill-authoring/RUNTIME_FILES.md` 确认上传文件会进入 `/input`，脚本可读 `/input` 并写 `/output`。
  - `skill.pkg.json.launch_contract` 可声明 `requires_upload: true`、`accepts_file_types: ["pdf"]`。
  - `output_artifact_contract` 可要求必须产出 `result.json`。
  - 现有 `medication-table-file-check-spike-v1` 是最接近的文件型通用 skill 模板。
- 查询过的事实源:
  - `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`
  - `docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md`
  - `docs/skill-authoring/RUNTIME_FILES.md`
  - `docs/skill-authoring/SKILL_PKG_REFERENCE.md`
  - `backend/app/services/launch_input_validator.py`
  - `backend/app/services/general_agent_runtime_service.py`
  - `backend/app/services/output_artifact_contract_service.py`
  - `backend/app/services/tool_runtime/tool_authority.py`
  - `storage/skill-templates/medication-table-file-check-spike-v1/*`
- API 实时库存: 本地 backend 未运行，`127.0.0.1:8000` connection refused，因此 DB 当前 skill/package 库存未验证。

## 库存与复用
- 现有 skill: 没有查到合同条款抽取 skill；可复用 `medication-table-file-check-spike-v1` 的文件上传 + 脚本 + result artifact 模式。
- 现有 package / template: `deep_agent_bundle`、`tool_runtime_bundle`、`medication-table-file-check-spike-v1`。
- 现有知识文档 / 规则资产: 未查到合同条款分类或风险规则资产；DB/API 未验证。
- 结论: 新建一个通用文件型 skill，不走临床 `clinical_case`，不复用 KB Evidence Token。

## 接线设计
- 复用的平台能力:
  - `launch_contract`: 限制单 PDF 上传。
  - runtime `/input`: 接收合同 PDF。
  - `/skill/scripts`: 放合同 PDF 解析与条款切分脚本。
  - `/output/result.json`: 最终结构化产物。
  - `output_artifact_contract`: 缺少 `result.json` 时 fail closed。
- skill-specific 新建内容:
  - `SKILL.md`: 指令约束，要求先运行脚本，再由模型只对候选条款做类型、摘要、风险标记。
  - `scripts/extract_contract_clauses.py`: PDF 文本读取、页级质量检测、条款边界切分、未归属文本检测、结果骨架生成。
  - `references/output_contract.md`: JSON schema、风险标记枚举、不可解析页格式。
  - `examples/`: 合成合同 PDF 或解析文本 fixture，用于 smoke。
- 输入、runtime、数据源和输出 surface:
  - 输入: 1 个 `.pdf`。
  - runtime: `deep_agent`, `tool_runtime_v1`, 不启用 `search_skill_kb`。
  - 输出 surface: `artifact_preview`。
  - 输出 artifact: `/output/result.json`。
- 各输出的判定来源与证据边界:
  - `条款编号`: 原文标题/编号，脚本提取；无编号时生成 `UNNUMBERED-page-block` 并标记 `needs_review`。
  - `条款类型`: LLM 分类，但必须来自预设类型表。
  - `摘要`: LLM 生成，必须绑定 `source_refs`，不得扩写。
  - `风险标记`: 规则词典 + LLM 辅助，输出如 `none / needs_review / payment_risk / liability_risk / termination_risk / confidentiality_risk / compliance_risk / ambiguous_language`。
  - `unparseable_pages`: 脚本基于页面无文本、低字符量、读取异常判断。

## 缺口与不确定项
- 已确认缺口:
  - 通用 tool runtime 没有查到已证明可直接调用 OCR adapter 的 host tool。
  - 上传 PDF 的 `.parsed.txt` sidecar 是 opportunistic，不能保证扫描件一定有 OCR 文本。
- 尚未验证:
  - 当前 DB 是否已有合同类 skill/package。
  - 本地 OCR adapter 是否能被这个 general runtime 可靠接线。
- 需要用户决定:
  - 输出是否必须是“裸 JSON 数组”。如果必须裸数组，建议另产 `/output/parse_report.json` 放不可解析页；否则我建议 `result.json` 顶层对象包含 `clauses` 和 `unparseable_pages`。
  - 风险标记枚举是否采用上面的通用合同风险分类，还是使用你们已有法务分类。

## 验证方案
- 单测 / contract test:
  - 文本 PDF: 多级条款、无编号条款、附件条款。
  - 扫描/空白页 fixture: 必须进入 `unparseable_pages`。
  - 条款连续性: 编号跳跃或未归属段落必须进入 `coverage_report.warnings`。
  - JSON schema: 每条必须有四个核心字段和来源引用。
- dry-run / smoke:
  - 导入 local package。
  - materialize + publish。
  - 上传合成 PDF，通过 `POST /api/v1/skill-runs` 跑通。
  - 检查 trace 中读取 `/input/*.pdf`，产出 `/output/result.json`。
- 通过标准:
  - 无上传文件或非 PDF 时启动前失败。
  - 成功 run 必须有 `result.json`。
  - 所有可解析页均在 `coverage_report` 中有覆盖状态。
  - 无法解析页不被静默忽略。

请确认两点后我再实现：
1. `result.json` 用顶层对象，还是必须裸 JSON 数组？
2. 风险标记用通用合同风险枚举，还是你提供一套固定枚举？
