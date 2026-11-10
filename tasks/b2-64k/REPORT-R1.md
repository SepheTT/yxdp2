# R1 第一切片交付记录

**结论：R1_SLICE1_READY。创建时语义建议、按方面看原文确认、版本冻结和运行时确定性读取已接通。真实建议调用 1 次；原样接受建议后，三例首问及全缺项补问 U 均低于 47,616。后端 24 个相关模块 303 个不同测试、前端 87 项及类型检查通过，可交 Claude 独立审查。**

这表示第一切片已准备好，不代表三例真实判断或临床质量已验收。按用户给出的“Claude 代作者确认＝按建议勾选原样确认、不手工增删”执行了离线确认；没有冒称另一个 Claude 已独立看原文或完成代码审查。

分支 `feat/b2-r1-refscope`，基线 HEAD `66b9375dd286ce521846b4292377ac74ca1896da`。未 commit、stage、push、merge；未改主仓、业务数据或服务状态，已有未跟踪 `output/` 保留。测量使用强制只读事务；真实调用审计重定向到本地实验文件，测试写入仅在隔离 `_test` 库及私有 schema。未跑后端全量，未触碰两机。

## 目标与因果链

旧桥接只编译 `doc_id`，运行时按各方面检索后合并；每页参考块约 21,423 token，MC03844 最大 U=51,724，超过 47,616。指南的粗目录不能表达已确认细条款，正文数字标题也不能冒充现有 `section_path`。

前一轮字面建议扩大至 81 组 / 158 单元、参考块 29,612 token，三例均超限。用户随后明确批准创建时语义建议。本轮删除字面选材算法，避免把无语义保证的兜底当成建议；模型不可用时保留草稿并提示重试，不自动替换结果。冻结/读取/确认卡继续复用，运行时没有新增语义选材。

本次建议为 13 条方面绑定、11 个不同原文组，结构闭包后 53 个完整规范单元。运行材料保留全部对象、背景原行及四方面分母，只改变作者确认的参考范围。

## 复用核对表

以下为当前工作区的现场代码锚点。

| 能力 | 文件:行 | 判断与接法 |
|---|---|---|
| 章节选择声明 | `backend/app/services/per_check_packet_contract.py:139` | 小扩展：保留原 `section_path`，新增可选 `confirmed_scope`；缺字段的旧序列化不变。 |
| 资料精确版本冻结/核权 | `backend/app/services/per_check_packet_retrieval.py:19`、`:109` | 直接复用；确认范围额外核文件、IR/投影及原文身份。 |
| 完整续读 | `backend/app/services/per_check_packet_retrieval.py:249` | 小扩展：确认单元直接交原 reader，不进 search/query/embedding；旧分支保留。 |
| 有序单元、整表/整图 | `backend/app/services/tool_runtime/read_skill_kb_section_tool.py:77`、`:51` | 直接复用 `ordered_children`、`container_read`；同来源单元多窗口形成结构闭包。 |
| 授权开读规范原文 | `backend/app/services/document_retrieval_gateway.py:1414` | 直接复用 `open_canonical_children`，不新建检索服务。 |
| IR/投影/结构注解身份 | `backend/app/services/document_section_organize.py:58` | 直接复用 `identity`，补文件 ID/hash。 |
| 物理材料去重 | `backend/app/services/packet_v2_input.py:236` | 直接复用，相同原区间合并方面绑定；同页仍取并集。 |
| 消息、manifest、分页、补问 | `backend/app/services/packet_v2_input.py:459`、`:710`、`:746` | 直接复用；失效范围进入未完成，分母不变。 |
| 创建助手精确调用 | `backend/app/llm/client.py:756` | 小扩展：同一 `call_structured_exact` 的独立输出 schema/提示；增加最终请求准入回调，不改既有调用行为。 |
| token 分页 | `backend/app/services/packet_material_selection.py:133`；`authoring_reference_scope.py:203` | 复用逐候选贪心分页思路；独立小函数计创建提示/schema/原文，避免带入旧运行时 keep/exclude 策略。 |
| 创建到版本桥接 | `backend/app/services/authoring_runtime_bridge.py:149`、`:581` | 小扩展：显式建议、草稿缓存、按方面确认、服务器冻结、现有版本生成链。 |
| 文档整理 `section_item` | `backend/app/services/document_section_organize.py` | 不能直接套用：绑定它自己的运行对象；只复用身份和原文 owner。 |

主轨仍为 `tool_runtime_v1` / `per_check_packet/v2`。本任务扩展平台接线，不创建或发布新 skill/package/template，相关内容库存项为 N/A；样例资产来自现存 PPI 准确率版保存 checkpoint 和其绑定指南。已读创建协议和能力来源索引，沿用户已明确批准的接法执行。优先文档引用的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在本工作区缺失，没有猜测其中能力。

## 语义建议

创建页点击“建议参考范围”才调用模型；GET、保存、刷新和生成都不调用。使用已核准 packet runtime 的 `qwen3.6-35b-a3b`，由创建助手既有封装按该模型精确解析 provider；未修改当前通用创建路由或全局配置。真实调用走本机现有配置中的网关 `aiapi.chocwell.com`，不是新建 localhost 服务。

输入为作者 C1 标签、C3 各方面方法与资料用途原话，以及绑定指南全部目录和本页完整候选原文；没有患者输入。模型只返回本页编号、方面、理由和依赖候选，原文身份/区间由宿主编回。逐页校验候选全覆盖、方面全覆盖、成员唯一和资料归属；格式异常不回填选中项。

完整候选按 token 分页，不切碎候选；每页输出预留沿原创建封装为 8,000，最终 HTTP payload 经宿主准入后才发送，输入上界与输出预留之和必须 ≤64,000。单候选过大或超过 10 页明确失败，不截原文。每页仅一次请求；成功结果以目录/方法/提示 hash 缓存，同一草稿重试和刷新复用，方法或资料变化后重新建议。

| 实调用证据 | 结果 |
|---|---:|
| 模型/HTTP 请求次数 | qwen3.6-35b-a3b / **1**（限额 ≤10） |
| 候选覆盖 | 96 组、181 个规范单元，1 页完整送入 |
| 最终请求保守输入 U | 34,012 |
| 输出预留 / 总准入上界 | 8,000 / **42,012 ≤64,000** |
| provider 实际输入 / 输出 token | 31,009 / 1,478 |
| HTTP / finish reason / 单请求耗时 | 200 / tool_calls / 11.042 秒 |
| 建议方面绑定 / 不同组 | 13 / **11** |
| 可能相关项数 | **0** |

当前网关的既有 Qwen 定向结构工具调用要求关闭思考，沿用封装行为；用户允许开思考，但本轮未为它改变全局策略。生产仍使用原审计链；本机只读实验用局部替身把审计记录写到 `R1-semantic-calls.jsonl`，未写业务审计表，未改生产审计 owner。

模型结果只存创建草稿 `generation_json.runtime_bridge.reference_suggestion`，生成记录复制本次建议作追溯；不变成运行时规则。建议 hash 进入 `reference_scope.proposal_hash`，连同逐方面选择进入现有确认 hash、generation key。默认仅选 suggested；possible 折叠且不选，作者可看原文勾选或另加内容。本轮 0 个 possible 是实际输出，未手工补造。

证据：`R1-semantic-suggestion.json`、`R1-semantic-calls.jsonl`。最终发送 payload hash 与保存的准入回执一致：`aeed40a4da1dbd29996272278e9855707e83608de197a4f8380571b6ee1dcc0d`。

## 冻结格式与版本隔离

客户端只交建议身份、并集及按方面选择，不交原区间：

```json
{"reference_scope":{"proposal_hash":"<建议 hash>","selected_ids":["<原文组身份>"],"by_aspect":{"<方面身份>":["<原文组身份>"]}}}
```

服务器重读可授权规范原文，核建议 hash、方面归属、所选成员及并集一致性。暂存可留空，生成时每个方面使用的每份资料至少选一处。服务端编译进对应检查项的 `ReferenceSelector.confirmed_scope`：

```text
schema_version: confirmed_reference_scope/v1
identity:
  exact: doc_id + active_parse_run_id + active_projection_id + retrieval_tier
  file_id + file_hash
  document_ir_hash + projection_identity_hash + projection_hash
  structure_annotation_id + annotation_identity_hash + annotation_hash
ranges[]: chunk_id + unit_id + order + start + end + text_hash + page_no
title: 文档展示名称
clauses[]: 展示标题 + 页码 + chunk_ids
scope_hash
```

第一切片只收完整规范单元。数字标题仅作展示分组；整表/整图、表头表注、同源单元多窗口由现有结构归属补齐。定义、例外和交叉引用的语义关系只来自模型建议及作者选择，平台没有医学词表或业务依赖规则。

运行时按冻结单元直接走原 reader、receipt、去重和 manifest；每次续读复核权限、精确版本、文件/IR/投影/注解、成员顺序及原文 hash。变化后提示重新确认、丢弃部分已读集合、不搜索同名新条款，也不按标题漂移匹配。相关项标为未完成，分母不变。老版本按自身冻结范围读取；没有 `confirmed_scope` 的旧版本继续原分支，缺字段的旧确认/hash 不新增空字段。

## 零模型容量复测

按用户授权原样接受这次建议，不手工增删；确认标识为 `CLAUDE_AUTHORIZED_UNMODIFIED_SUGGESTIONS`，只在离线测量中构造新冻结声明，不写业务库。沿 N1.5 原文优先、超限才选现有无损表示的 owner：MC00761 用已保存实际病程准备；MC01674、MC03844 使用原文上界，未借其他版本摘要。作者规则、平台角色、背景原行和对象×方面不变，不拆同一对象的方面。

固定 `W=64,000`、`O=16,384`、输入门 47,616；`L=Σtokenizer(message.content)+64`，`U=ceil(1.02L)+2048`。tokenizer SHA-256：`5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`。本段组包/读资料/计数的模型调用均为 0，前述创建建议另计 1 次。

| 病案号 | 对象×方面 | N1.5 最大 U | 本轮参考块 token | 本轮最大 U | 全缺项补问最大 U | 首问余量 |
|---|---:|---:|---:|---:|---:|---:|
| MC00761 | 10×4=40 | 45,489 | 5,892 | 44,711 | 45,256 | 2,905 |
| MC01674 | 7×4=28 | 47,426 | 5,892 | 32,478 | 33,019 | 15,138 |
| MC03844 | 19×4=76 | 51,724 | 5,892 | 42,919 | 43,468 | 4,697 |

实际参考块 **5,892 token**：比 21,423 少 **15,531（72.5%）**，比 R0 估计 15,290 少 **9,398（61.5%）**。完整原文纯文本为 3,349 token；5,892 已包含消息中的引用和方面绑定包装，比较使用后者。MC00761 因原文优先表示随容量变化，整体 U 不按参考差额线性减少，未强制编码美化数据。

53 个规范单元 / 53 个物理材料完整读取；逐方面核连续原区间及全文 hash，禁止 search builder，search/embedding 调用为 0。每对象首问及用现有 `repair_targets` 构造的全缺项补问均验证 manifest，历史 5 页 messages 与 manifest 逐字相等。逐页 U、身份、标题和 hash 在 `R1-offline-counts.json`，无患者正文。

## 原样接受的建议条款清单

文档：《质子泵抑制剂临床应用指导原则(2020年版).pdf》，以下页码为 PDF 物理页。标题压短以便查阅，完整原文标题及模型一句理由保存在证据 JSON。下表为 11 个不同原文组、13 条方面绑定；未加入手工挑选项。

| 方面 | 建议条款标题 | 页码 | 模型标出的依赖候选 |
|---|---|---:|---|
| 适应证 | 1.1.1 严格遵循适应证用药 | 1 | 直接条款 |
| 适应证 | 表1-1 不同质子泵抑制剂口服剂的适应证 | 2 | 定义 |
| 适应证 | 表1-2 不同质子泵抑制剂注射剂的适应证 | 2 | 定义 |
| 适应证 | 表4-1 NSAIDs溃疡并发症的风险等级及预防建议 | 6 | 交叉引用 |
| 适应证 | 表4-4 预防SRMD的药物使用指征 | 9 | 定义 |
| 剂量频次 | 1.1.2.2 用法用量 | 1 | 直接条款 |
| 剂量频次 | 表3-1 质子泵抑制剂口服剂的标准剂量 | 4 | 定义 |
| 剂量频次 | 表4-3 质子泵抑制剂用于上消化道出血的治疗方案 | 8 | 定义 |
| 静脉转口服 | 1.1.2.2 用法用量 | 1 | 直接条款 |
| 静脉转口服 | 2.3 质子泵抑制剂临床管理措施 | 3 | 例外 |
| 疗程 | 1.1.2.3 疗程 | 1 | 直接条款 |
| 疗程 | 使用质子泵抑制剂超过6个月的患者，应逐渐减量至停药 | 4 | 定义 |
| 疗程 | 表4-3 质子泵抑制剂用于上消化道出血的治疗方案 | 8 | 定义 |

这些分类是实际模型输出，不是平台独立认定的医学关系。容量通过不能证明专业范围没有漏选。

## 改动文件

| 文件 | 改动 |
|---|---|
| `backend/app/services/authoring_reference_scope.py`（新增） | 规范原文候选、语义分页/准入、结果校验、草稿建议身份、结构闭包及精确冻结。 |
| `backend/app/llm/prompts/tasks/authoring_reference_scope_v1.md`（新增） | 通用范围建议提示，明确 possible 默认不选、依赖候选由作者确认。 |
| `backend/app/llm/client.py`、`backend/app/schemas/authoring_assist.py` | 原创建调用封装接新 schema/工具名和最终请求容量准入。 |
| `backend/app/api/v1/general_authoring.py`、`backend/app/schemas/authoring_form.py` | 显式建议 API、按方面确认 DTO；旧字段缺失时序列化不变。 |
| `backend/app/services/authoring_runtime_bridge.py` | 建议保存/复用、确认 hash/生成键、服务端重核、逐方面版本绑定、已保存版去重标题页码。 |
| `backend/app/services/per_check_packet_contract.py` | 冻结范围合同，限定新字段走 v2。 |
| `backend/app/services/per_check_packet_retrieval.py` | 确认范围零检索读取、完整续读、漂移后重新确认。 |
| `backend/app/services/tool_runtime/read_skill_kb_section_tool.py` | 宿主私有范围参数，复用原读取/引用循环。 |
| `backend/app/services/packet_v2_input.py` | 新失效原因进入相关判断未完成和原分母。 |
| `frontend/src/lib/api.ts` | 新请求与类型。 |
| `frontend/src/components/skill-studio/authoring-v3/BridgeReferenceScopeCard.tsx`（新增） | 按方面默认勾选、可能相关折叠、理由/原文展开、增删查找和数量提示。 |
| 同目录 `BridgeGeneratePanel.tsx`、`BridgeWorkspace.tsx`、`bridge-model.ts` | 显式建议状态、去重点击、保存刷新、生成校验、旧版清单及更新后显式重新采用。 |
| `frontend/src/components/skill-run/packet-result-presentation.ts` | 范围失效未完成原因的界面文案。 |
| `backend/tests/unit/test_authoring_reference_scope.py`（新增）、`test_authoring_runtime_bridge_pg.py`；前端 `BridgeWorkspace.dom.test.tsx` | 分页/调用/草稿/冻结/版本/原文/失效/manifest/补问及 DOM 回归。 |
| `tasks/b2-64k/measure_r1.py`、`suggest_r1_real.py`、`R1-*.json`、`R1-semantic-calls.jsonl`、本报告 | 可重放测量与只读真实调用证据；`R1-lexical-counts.json` 保留已否决字面方案计数，不作为最终验收。 |

## 界面文案清单

- “参考资料范围”“本技能参考这些内容。请对照原文增减，生成时随这一版保存。”
- “建议参考范围”“正在建议参考范围…”；刷新和生成沿用保存的建议。
- “创建助手按各方面的判断方法和资料用途建议范围。请核对定义、例外和关联说明是否齐全；没有勾选的内容运行时不会再自动加入。”
- “大约参考 N 处内容（表格和图示保留完整）。”
- 各方面标题、条款标题、文档名、页码、“展开原文”。
- “需要一起看的定义”“需要一起看的适用条件或例外”“需要一起看的关联引用”。
- “可能相关（N 处）”“这些内容还拿不准，默认没有勾选，请展开原文后决定。”
- “添加其他内容”“只看建议内容”“查找资料内容”；查找不会取消已选内容。
- “每个方面使用的资料请至少选择一处内容。”
- “资料或判断方法已更新，请重新查看原文并确认范围。之前保存的版本保持原样。”
- “查看并采用新的范围建议”；不能取得原文时提示核对资料是否可用。
- 保存版：“本版参考资料范围（N 处）”，读取本版冻结标题/页码。
- 运行未完成：“参考资料范围需要重新确认”；提示创建页重新确认后生成新版本试跑。

作者不填写编号、段号、技术字段或 token。采用默认勾选后仍需看原文；确认沿现有“确认并生成”，没有新增审批流程。

## 测试结果与证据边界

| 验证 | 最终结果 | 能证明的事实 |
|---|---|---|
| 后端相关模块（非全量） | **303 个不同测试通过 / 24 个模块** | 定向 35、相关 267、末次定向 30，补跑资料漂移 1 项（有重跑，不相加为不同测试数）。 |
| 范围/语义定向 | **16 项通过** | 完整单元/表图、连续续读、无检索回退、漂移拒绝、语义分页覆盖、非法成员/归属拒绝、最终请求超限前拦截、可能相关不选、旧序列化/生成键、共享条款计数。 |
| 隔离 PG | **20 项通过** | 显式建议一次、重试缓存、保存刷新、真实生成/应用 owner、建议追溯、两个范围版本隔离、资料变化需重新确认；规范提案/建议为合成替身，无外网。 |
| `npm run test:b2-bridge` | **87/87** | 默认选中、可能相关默认不选/折叠、按方面独立增删、原文展开、显式调用/重复点击、失败保留、保存刷新和生成传入选择。 |
| `npx tsc --noEmit` | **通过** | 类型检查。 |
| 真实模型建议 | **1 次成功** | 同一批准模型完成全部候选及方面覆盖；不等于临床金标准。 |
| 真实指南 reader/manifest/补问 | **通过** | 53 单元全文 hash/连续原区间完整；旧请求 5/5 逐字回放；三例全部首问/全缺项补问组包过门。 |
| 独立 Claude 审查、三例真实判断、浏览器验收 | **未执行** | 留给交付后的审查与 N4；不以 DOM、容量或替身测试代替。 |

最终测试日志路径、hash 和不同测试统计见 `R1-tests.json`。其中旧字面阶段记录标记为 `before_semantic_suggestion`，最终结果取 `semantic_suggestion`。后端进程串行，仅跑指定相关模块；未启动服务或更改模型策略。测量没有持久化患者内容或运行记录。

复现命令：

```bash
# 只读离线复算，加载已保存建议，不调用模型。
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:tasks/b2-64k \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-64k/measure_r1.py

# 默认不调用；同目录/方法已有成功建议时直接复用。
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:tasks/b2-64k \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-64k/suggest_r1_real.py

# 多模块用 xargs；不依赖 zsh 拆未引号变量。
printf '%s\n' backend.tests.unit.test_authoring_reference_scope \
  backend.tests.unit.test_authoring_runtime_bridge_pg \
  backend.tests.unit.test_per_check_packet_retrieval | \
  xargs env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:. \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest -v
```

最终已跑模块：

```text
backend.tests.unit.test_authoring_assist_service
backend.tests.unit.test_authoring_bridge_f5
backend.tests.unit.test_authoring_form_describe
backend.tests.unit.test_authoring_reference_scope
backend.tests.unit.test_authoring_runtime_bridge
backend.tests.unit.test_authoring_runtime_bridge_pg
backend.tests.unit.test_b6b_background
backend.tests.unit.test_b6b_background_grouping
backend.tests.unit.test_b6b_background_pg
backend.tests.unit.test_llm_client_determinism
backend.tests.unit.test_llm_client_url
backend.tests.unit.test_llm_client_visual_exact
backend.tests.unit.test_packet_v2
backend.tests.unit.test_packet_v2_capacity
backend.tests.unit.test_packet_v2_fixes
backend.tests.unit.test_packet_v2_gate_contract
backend.tests.unit.test_packet_v2_pg
backend.tests.unit.test_packet_v2_projection
backend.tests.unit.test_packet_v2_publish_proof_pg
backend.tests.unit.test_packet_v2_transport_pg
backend.tests.unit.test_per_check_packet_contract
backend.tests.unit.test_per_check_packet_plain_query
backend.tests.unit.test_per_check_packet_reference_tools
backend.tests.unit.test_per_check_packet_retrieval
```

## 后续切片

**Now：**交 Claude 独立审查当前 diff、调用和计数证据；由 Claude 按原安排提交。没有额外架构决策阻塞这一片。

**Later：**N4 三例真实判断与代表页阅读/引用核对、商业界面验收；更细的标题层级/原文定位交互。当前仅收完整规范单元，不做单元内部业务裁剪。容量门通过不替代范围专业完整性和端到端完成率验收。

**Not needed：**额外运行时选材模型、背景语义分类、新检索/缓存服务、文档重建、业务词表、进一步容量过滤、大规模评测或本轮后端全量。已达到本切片容量条件，停止扩展。

verdict：R1_SLICE1_READY
