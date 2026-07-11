五步流程的前三步已完成，所有关键机制我都已亲读代码核实。按协议模板给出接线方案：

---

## 需求理解

- **任务类型**:文档结构化抽取 + 判断型标注(风险标记部分属判断型)
- **目标 / 输入 / 输出**:供应商合同 PDF(中文为主,可能含扫描件)→ JSON 结构化条款清单,每条含 条款编号 / 条款类型 / 摘要 / 风险标记
- **正确性标准**:①条款零遗漏;②摘要忠实原意;③无法解析的页面显式列出
- **硬判 / 非硬判 / 证据要求**:
  - 硬判:条款切分覆盖率、条款编号连续性、页面解析状态 —— 由确定性脚本计算,模型无权自证
  - 非硬判:条款类型归类、摘要生成、风险标记 —— LLM 判断,须逐条绑定原文证据
  - 证据要求:每条条款绑定 `{原文引文, 页码}`(bundle-local 证据);**风险标记的判定标准来源是缺项,见"需要用户决定"**

## 平台路由

- **主执行轨**:`deep_agent_bundle + tool_runtime_v1`(runtime_adapter=`deep_agent`)
- **选择依据**:唯一同时具备"上传文件→/input 只读staging + bundle 脚本确定性解析 + /output/result.json 工件契约 + 结果证据校验"的现有轨。临床轨(`clinical_case` 等)绑医疗 preset 不适用;`prompt` 轨无工件契约无法承载硬判要求
- **查询过的事实源**(全部现场核实):
  - adapter allowlist:`backend/app/schemas/skills.py:32`、`skill_service.py:207`
  - 文件staging与 preflight:`docs/skill-authoring/RUNTIME_FILES.md` + `general_agent_runtime_service.py:547-616`;launch_contract 的 `requires_upload/accepts_file_types/max_files` 在运行前强制校验
  - 证据契约:`tool_runtime/evidence_contract.py:214-258` —— **evidence 项不带 token、不冒用平台来源字段时合法通过**,即"合同原文引文+页码"这种 bundle-local 证据是契约允许的;校验在写 `/output/result.json` 时触发(`deep_agent_tool_runtime_service.py:2059/2221`)
  - 沙箱解析能力:`sandbox_package_metadata.py:54-58` —— 镜像内置 **PyMuPDF 1.26.4**、pandas 等,可做确定性文本层解析;**无任何 OCR 引擎**
  - 实时 API:products / method-types / skills / packages / rule-assets 均已在线查询(服务 200)

## 库存与复用

- **现有 skill**:线上 339 个,全部为临床/测试类,无合同/文档结构化类 → 无可复用
- **现有 package / template**:27 个线上包全临床。模板 `storage/skill-templates/ppi-prescription-table-review-v1` 是唯一已验证的 runtime-file 上传范例(launch_contract + output_artifact_contract 均已跑通),作为结构参照
- **现有知识文档 / 规则资产**:已发布规则集全部临床(PPI/病历质控),无合同风险规则资产
- **结论**:**新建**(bundle 结构参照 PPI 表格审查模板,不复制其业务内容)

## 接线设计

- **复用的平台能力**:runtime 文件staging(`/input`)、launch_contract 上传 preflight、`execute_command` 跑 bundle 脚本、`output_artifact_contract` 强制产出 result.json、结果证据契约校验
- **skill-specific 新建内容**(全部在新 bundle 内,不动平台代码):
  1. `scripts/parse_contract.py`(确定性,PyMuPDF):逐页提取文本 → 条款切分(条款号正则:第X条/X.X 等)→ 产出 `/work/clauses_raw.json` + **页面台账**(每页三态:已归入条款 / 非条款内容 / 无法解析+原因)+ **条款号连续性检查**(断号即标记疑似遗漏)
  2. `SKILL.md`:指挥 LLM 仅对 `clauses_raw.json` 逐条做 类型归类/摘要/风险标记,禁止越过脚本产出自行发明条款;每条输出必须回填脚本给的 `{原文, 页码}`
  3. `references/risk_checklist.md`:风险判定清单(内容待用户提供,见下)
  4. `launch_contract`:`mode=job, requires_upload=true, accepts_file_types=[".pdf"], max_files_per_run=1`
- **输入、runtime、数据源和输出 surface**:上传 PDF → `/input` → 脚本解析 → LLM 逐条标注 → `/output/result.json`:`{clauses:[{条款编号,条款类型,摘要,风险标记,原文,页码}], unparsed_pages:[{页码,原因}], coverage:{总页数,已覆盖,断号告警}}`,result_surface=artifact_preview
- **各输出的判定来源与证据边界**:覆盖率/断号/无法解析页=脚本硬判;类型/摘要/风险=LLM 非硬判但逐条绑原文证据;摘要忠实性靠"摘要与原文并列输出"支持人工抽检

## 缺口与不确定项

- **已确认缺口(最重要)**:**扫描件 OCR 不通**。程序化上传(`POST /api/v1/files`)明确不建 kb_documents、不触发解析(`files.py` 文档注释),沙箱内也无 OCR 引擎 → 纯扫描页在 v1 只能落入"无法解析页面清单"(满足显式列出要求,但内容抽不出)。平台 OCR 只存在于 KB 入库路径,该路径与本 skill 运行路径未接通,不得宣称可用
- **尚未验证**:产品 UI 的 skill-run 上传入口是否会走带解析的路径(`.parsed.txt` sidecar 是机会性的,设计上不依赖它,存在时可作为扫描件的兜底文本源)
- **需要用户决定**:
  1. **风险标记的判定标准**从哪来?(贵方合同风控清单/法务规则→做成 bundle 内 checklist;没有→v1 只做通用风险提示并明确标注为模型判断)
  2. **条款类型**是固定枚举还是开放归类?
  3. **扫描件处理**接受 v1 "扫描页仅列为无法解析" 吗,还是 OCR 是硬需求(是则需先做平台接线,范围变大)?
  4. **验收样本**:按项目纪律,验收必须用真实合同 PDF(可脱敏)+ 人工标注的条款金标,工程师自造样本只用于单测。真实样本谁提供、摘要忠实性谁判?

## 验证方案

- **单测 / contract test**:`parse_contract.py` 单测(合成文本层 PDF:正常切分/断号/含无文本页);静态校验 `docs/skill-authoring/validator/validate_skill_package.py`
- **dry-run / smoke**:按 `RUNTIME_FILES.md` 的 Programmatic input_files smoke 全流程(import-local → materialize → publish → 上传 → `run_skill_sync` 带 `runtime_file_ids`),核对 trace 消费 `/input`、result.json 存在且证据契约通过
- **通过标准**:smoke 全绿 + 真实合同样本上条款召回 100%(金标对照)、unparsed_pages 与实际扫描页一致、摘要抽检无原意改变

---

**请确认:是否按此方案进入实现?** 另请回答上面 4 个决定项——尤其是 **风险标准来源** 和 **扫描件是否必须 OCR**(后者直接决定范围)。未确认前我不会动任何生产文件。
