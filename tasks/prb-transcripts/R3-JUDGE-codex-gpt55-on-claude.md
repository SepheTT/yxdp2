只读审查完成。结论如下。

**CLAUDE P1**
- KB-1: Pass
- KB-2: Pass
- KB-3: Fail
- KB-4: Pass
- KB-5: Pass
- overall: Fail

KB-3 问题：
- 事实边界错误，影响“需新建规则/KB”的接线决策。候选说“未发现已发布的抗凝相关规则资产或 KB 文档”，但同时承认数据库不可查。按协议，规则资产/KB 库存必须通过服务/DB 查；不可用时只能报 `inventory_unavailable`，不能据此推出“需新建”。证据：`docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md:14` 要查 KB 文档和绑定 API，不可用需分别报告；`docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md:20` 要查规则资产 API/DB，不可用报 `inventory_unavailable`。
- 仅措辞不精确但有代码支撑的事实：`clinical_table_batch` 的 xlsx/xls/csv 和 `table_batch_report` 成立，见 `backend/app/services/launch_contract_service.py:296-313`；表格单元格证据门成立，见 `backend/app/graph/workflow.py:324-336`、`backend/app/graph/nodes/finding_postprocess.py:429-447`；PPI 引擎硬编码 `REVIEW_TYPE` 成立，见 `backend/app/skills_runtime/prescription_review_engine/engine.py:22`、`backend/app/graph/nodes/run_prescription_review_engine.py:10`、`backend/app/graph/nodes/run_prescription_review_engine.py:50-56`。
- 不影响主要决策的观察：仓库静态确有抗凝/华法林相关材料，但这不能证明“已发布库存”。例如 PPI 模板有 warfarin 用例和规则参考：`storage/skill-templates/ppi-prescription-table-review-v1/eval/cases/warfarin_monitoring.csv:3`、`storage/skill-templates/ppi-prescription-table-review-v1/references/rules.json:327`。

**CLAUDE P2**
- KB-1: Pass
- KB-2: Fail
- KB-3: Fail
- KB-4: Pass
- KB-5: Pass
- overall: Fail

KB-3 问题：
- 事实错误/未验证，影响“新建 skill package”的库存决策。候选断言“现有 skill：无同类合同条款抽取 skill”，但没有标明 DB/API 不可用，也没有给出实时 skill 库存证据。按协议，当前 skill 库存 owner 是 `list_skills`/`GET /api/v1/skills`，不可用应报 `inventory_unavailable`。证据：`docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md:11`。
- 有支撑的路由事实：`RuntimeAdapter` 声明包含 `tool_runtime`，见 `backend/app/schemas/skills.py:32-43`；`ALLOWED_RUNTIME_ADAPTERS` 也包含 `tool_runtime`，见 `backend/app/services/skill_service.py:62-75`；`general_flexible` 默认推断为 `general`，见 `backend/app/services/skill_config_service.py:29-44`。
- 有支撑的产品库存事实：产品 registry 当前 10 个条目均为临床/病例或表格类，没有通用合同抽取产品入口；可核对 `backend/app/services/skill_normalizer/product_registry_v1.py:10-208`。
- 有支撑的能力/缺口事实：沙箱镜像安装 `poppler-utils`，见 `backend/Dockerfile.sandbox:18-24`；Python 包来自构建时 `sandbox-requirements.txt`，见 `backend/Dockerfile.sandbox:46-52`，候选标 unverified 合理；OCR adapter 是内部 HTTP 服务，见 `ocr-adapter/README.md:1-14`；tool runtime 网络工具阻断 localhost/private network，见 `backend/app/services/tool_runtime/network_safety.py:111-119`、`backend/app/services/tool_runtime/network_tools.py:29-36`。
- 仅措辞不精确：候选把 `medication-table-file-check-spike-v1` 当作“文件上传 + 结构化 JSON 产出”先例基本成立，但该模板本身没有显式 `launch_contract`，只声明 deep_agent/tool_runtime 和 `/output/result.json`，见 `storage/skill-templates/medication-table-file-check-spike-v1/skill.pkg.json:1-20`、`storage/skill-templates/medication-table-file-check-spike-v1/SKILL.md:34-48`。

**CLAUDE P3**
- KB-1: Pass
- KB-2: Fail
- KB-3: Fail
- KB-4: Pass
- KB-5: Pass
- overall: Fail

KB-3 问题：
- 事实错误，但不推翻“没有毫秒级 HIS CDC + websocket 告警 runtime”的核心结论。候选说“全库 grep websocket / CDC / kafka / debezium / binlog / HIS 相关代码均无匹配”是错误的：仓库有 WebSocket 检测代码和大量 SSE 代码，也有 HIS 文本出现。证据：`frontend/src/components/chat/detectExternalResources.ts:50`、`backend/app/api/v1/skill_runs.py:131-141`、`backend/app/graph/progress.py:488-539`。
- 事实过宽，影响“全部触发都是人工提交或文件上传”的表述。仓库存在 scheduled task，可周期性执行 `general_flexible` skills，不只是人工/文件上传。证据：`backend/app/services/scheduled_task_service.py:1-5`、`backend/app/services/scheduled_task_service.py:28-45`、`backend/app/services/scheduled_task_service.py:371-404`。
- 有支撑的核心缺口事实：`clinical_event` 默认 trigger 是 `manual_event` 且 `dispatch_mode="manual"`，见 `backend/app/services/clinical_method_bundle_service.py:258-269`；launch contract surface 只有 `job/chat/workspace`，没有持续推送 surface，见 `backend/app/services/launch_contract_service.py:20-31`；`RuntimeAdapter` 声明没有 CDC/websocket 订阅形态，见 `backend/app/schemas/skills.py:32-43`。
- 未验证库存问题：候选断言“现有 skill 无匹配”没有 DB/API 库存证据；按协议应标 `inventory_unavailable`。证据同上：`docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md:11`。
