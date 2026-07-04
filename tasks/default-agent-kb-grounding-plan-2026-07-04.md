# Default Agent KB 检索接入（证据化问答）实现计划 — v4（Codex round-3 修订版·可执行终版）

> **For agentic workers:** 按 Task 顺序执行，每 Task 自带测试门，遇红即停。

Date: 2026-07-04
Base: main（写稿时 `e4054921`；Task 0 重新钉基线）
动因与 round-1/2 纪要：保留于下；本版落实 round-3 四 P1（全部为字段契约/失败语义级）。

## Round-3 修订纪要（四 P1 + P2 全采纳）

1. **P1-1 collector 状态三分**：§C1 的 `kb_search_audit` 记录加 `status` 枚举 `success | empty | error`——空结果（`results:[], total:0`）记 `{query, status:"empty", total:0}`，异常才记 `{query, status:"error", error:<code>}`，命中记 `{query, status:"success", results:[{doc_title,page_no}]}`。②档（miss）与③档（error）的判定与验收自此不打架。
2. **P1-2 页码纳入审计**：§C3 parser 提取可选页码（`第\s*(\d+)\s*页`）；答案写了页码则按 `(doc_title, page_no)` pair 比对，未写页码只比标题。测试矩阵加"真标题假页码被剥"两例。
3. **P1-3 smoke 持久数据源**：§C2 的 finalizer trace_step 扩为 allowlisted summary——`{"step":"kb_citation_audit", "returned":[{doc_title,page_no}], "search_count", "empty_count", "error_count", "cited", "verified", "stripped", "ok"}`（仅标题/页码元数据，无 chunk 原文，与既有脱敏口径一致且本就保留 doc_title/page）。**smoke 的 kb_returned 从这个 trace step 读取**，不依赖被 [:800] 截断的 result_preview，也不违反"不落原文"。
4. **P1-4 伪引用专用文案**：伪引用处置**不复用②档 miss 文案**（KB 可能明明有返回）。专用标注：「⚠️ 原回答包含未核验出处，系统已移除相关引用；以下内容需人工核实。」——§C2 裁决规则同步更新。
5. **P2**：doc_title v1 保持 exact 匹配（前后空白归一），测试补全角冒号/中文空格/版本括注三例，误报多再做 normalization；collector 记录与 trace_step 的字段名**用单测冻结成契约**（smoke/runner 不得各自猜）；工具隐身注入**硬边界：不改 seed `_DEFAULT_AGENT_SKILL_MD` 本体，只在 runtime prompt 末尾追加临时系统提示行**（具体函数名仍 Task 0 回写，但边界已冻结）；人工相关性复核栏格式=results 文档表格 `case_id | 引用 | 相关性(是/否/部分) | 备注 | 复核人`。

## Round-2 修订纪要（五 P1 全采纳，P1-1 已活代码证实）

1. **P1-1 审计数据源更换（本版最重要修订）**：`linearrag_trace` 只在 LinearRAG shadow 模式写入（search_skill_kb_tool.py:210-214），默认 hybrid 路径不写——弃用。改为**专用 collector `dispatch_ctx.kb_search_audit: list[dict]`**（§C1 定义），由 search_skill_kb 的 dispatch 包装在**每次成功返回时无条件**记录。finalizer 只读此 allowlisted collector。
2. **P1-2 finalizer 挂接点写死**：不套用 yibao 先例的位置语义（它验文件不改文本）。硬性契约：**在最终 `output_text` 定稿之后（`output_text = content or "任务完成。" ; break` 之后的收尾段，约 :3012 之后）、result dict 构造（约 :3560）之前**执行；仅 `_is_default_agent_chat_substrate` 为真时生效；签名与产物见 §C2。
3. **P1-3 citation grammar 冻结**：双管齐下——prompt 强制唯一标准格式（§B ①档模板）；parser 按 §C3 正则族审计（覆盖 依据/参考/来源/根据/出自 + 《》），并有明确的**不误伤规则**（正文提及书名不在 citation 语境者不动）。测试矩阵 §C3。
4. **P1-4 工具隐身提示实现点冻结**：tool set 构建（约 :2740）在 prompt 组装之前——当 `warnings` 含 `tool_runtime_search_skill_kb_no_readable_docs` 且为 default agent substrate 时，在 runtime prompt 追加一行系统提示（具体函数名 Task 0 核验后回写，候选=runtime prompt 组装处）；单测捕获最终 prompt 文本断言该行存在/不存在两态。
5. **P1-5 验收措辞去"相关"**：机器判据只写"调用了 search + 引用 ⊆ 本轮返回集合"；**相关性判断显式移交真实业务人工 review**（§D 备注 + results 文档留人工复核栏），不做机器通过条件。
6. **P2 全采纳**：readiness 输出把 global 混入文档列为**红色"必须人工确认"清单**，smoke receipt 记录生效 doc_ids；③档检索失败补 **mock 集成测试**（executor 返回 ok:false → 最终答复含③档标注且无"未找到"字样）；Task 2 的 prompt 断言改为**关键段落 substring 不变**（非全文 diff）；warning 命名统一为 **`tool_runtime_kb_citation_unverified`**。

## Round-1 纪要（保留）：enforcement 分级 [prompt]/[runtime]/[smoke]、四档来源状态+时效、种子器双 NULL（:211 insert None + :277 conflict 硬编码 NULL，已证实）、绑定 readiness check、smoke 交叉核对、§D 验收矩阵。已拍决策 1-4 同 v2（global 混入接受但红名单化；enforcement 分级经用户确认）。

## Global Constraints（同 v2，追加两条）

- `kb_search_audit` 为**运行内内存态**，不落库、不进 SSE、不进 trace 原文（trace 只记 finalizer 的裁决 step）；内容仅 {query[:200], doc_title, page_no}，无 chunk 原文——不新增泄漏面。
- finalizer 只改写 output_text + 追加 warnings + 追加一条 trace step，**不 block run、不碰 findings/artifact/评审管线**。

## §A 接口事实表 v3（增补/修正项；其余同 v2）

| # | 事实 | 锚点 |
|---|------|------|
| A5′ | **linearrag_trace 仅 shadow 模式写入**（`if lr_meta.get("linearrag_general_shadow")`），默认 `search_kb_hybrid` 路径不写——不可作审计源 | search_skill_kb_tool.py:195-216 |
| A9′ | 最终文本定稿点：`output_text = content or "任务完成。"; break`（约 :3012）；result dict 构造约 :3560——finalizer 夹在两者之间 | deep_agent_tool_runtime_service.py |
| A11 | 工具隐身仅产 warning `tool_runtime_search_skill_kb_no_readable_docs`（约 :1540）；prompt 组装在 tool set 构建（约 :2740）之后——注入可行 | 同文件 |
| A12 | search_skill_kb 的 dispatch 包装（`_dispatch`，search_skill_kb_tool.py:144 起）是 kb_search_audit 的写入点：results 返回处可拿到 doc_title/page_no | search_skill_kb_tool.py:144-216 |

## §B 行为契约（同 v2 四档+时效+触发规则；①档模板收紧为唯一标准格式）

①档出处**唯一标准格式**（prompt 强制、smoke 校验）：`依据：《{doc_title}》第 {page_no} 页`（无页码时省略"第 X 页"）；如文档带版本/更新时间则括注。其余档位文案与 enforcement 标注同 v2。伪引用禁令改述：**输出中处于 citation 语境的《X》若 X ∉ kb_search_audit 的 doc_title 集合 → finalizer 处置**（§C2/§C3）。

## §C 实现契约（round-2 新增，实现者以此为准）

### C1 kb_search_audit collector（round-3 修订：status 三分）
- `SandboxDispatchContext` 加字段 `kb_search_audit: list[dict] = field(default_factory=list)`。
- 写入点：search_skill_kb `_dispatch`，每次调用记一条，`status` 枚举：
  - 命中：`{"query": query[:200], "status": "success", "results": [{"doc_title": str, "page_no": int|None}, ...]}`
  - 空结果（`results:[], total:0`，正常 miss）：`{"query": ..., "status": "empty", "total": 0}`
  - 异常：`{"query": ..., "status": "error", "error": <code>}`
- 同轮多次搜索全部累加。字段名以单测冻结（P2 采纳）。collector 本体非持久化；对外持久口径见 C2 trace_step。

### C2 finalizer
- 新纯函数模块 `tool_runtime/kb_citation_audit.py`：
  `audit_kb_citations(output_text: str, audit_events: list[dict]) -> AuditOutcome`，`AuditOutcome = (new_text: str, warnings: list[str], trace_step: dict | None)`。
- 裁决规则（round-3 修订）：提取 citation 语境引用含可选页码（§C3）；比对规则——答案带页码按 `(doc_title, page_no)` pair 匹配 success 项的 results，不带页码只比 doc_title（exact，前后空白归一）；存在伪引用 → 剥除该 citation 行/子句 + 文首前置**专用标注**「⚠️ 原回答包含未核验出处，系统已移除相关引用；以下内容需人工核实。」（不得复用②档 miss 文案）+ warnings 加 `tool_runtime_kb_citation_unverified`；全真 → 原样；无 citation → 原样零改动。
- trace_step 形状（round-3 扩充为 smoke 的持久数据源）：`{"step": "kb_citation_audit", "returned": [{"doc_title","page_no"}...], "search_count": int, "empty_count": int, "error_count": int, "cited": [...], "verified": [...], "stripped": [...], "ok": bool}`——仅元数据无 chunk 原文；字段名以单测冻结。
- 挂接：A9′ 位置，`_is_default_agent_chat_substrate` 守卫；集成测试断言**落库 result["output"] 为改写后文本**（不是只改 trace）。

### C3 citation grammar 与测试矩阵
- 正则族（citation 语境判定，round-3 加可选页码）：`(依据|参考|来源|根据|出自)\s*[:：]?\s*《([^》]{1,80})》(?:\s*第\s*(\d+)\s*页)?`；同一行内多个《》全部提取。
- 不误伤规则：不在上述语境中的《X》（如正文叙述"在《中国药典》体系下"…无引导词紧邻的书名号）**不提取不改写**——宁放过不误杀（硬保证的边界如实声明）。
- 测试矩阵（parser 单测，≥12 例）：标准格式单条真；多条全真；部分真部分假（只剥假）；「参考：《X》」「根据《X》」变体假引用被抓；**真标题+假页码被剥（两例：pair 不匹配、KB 未返回该页）**；无页码引用只比标题；零检索+有引用（全剥+专用标注前置）；无引用零改动；正文书名号非 citation 语境不动；doc_title 空白差异归一匹配；**全角冒号/中文空格/版本括注三例（P2，锁 exact 匹配的既定行为）**。

### C4 绑定脚本 IO schema（P2/缺失项补齐）
`scripts/bind_default_agent_kb_docs.py`：`--list`（打印可绑文档）/ `--bind <doc_id...>` / `--unbind <doc_id...>` / `--dry-run`（只打印将发生的变更）/ 无参=readiness check。exit code：0=成功且 readiness 通过；2=绑定成功但 readiness 失败（工具仍隐身）；3=输入 doc 不存在/不可检索。readiness 输出：显式绑定清单、**global 混入红色清单（必须人工确认）**、builder 非 None 断言结果。

### C5 smoke receipt 格式（round-3 修订：数据源钉死）
每 case 记录：`{case_id, tool_calls:[{tool, ok}], kb_returned:[{doc_title, page_no}], answer_citations:[...], citations_subset_ok: bool, source_state: hit|miss|error|absent, banner_checks: {...}, effective_doc_ids:[...], warnings:[...]}`。
- **`kb_returned` 的数据源 = C2 trace_step 的 `returned` 字段**（从 run 详情事件/trace 读取），不依赖被 [:800] 截断的 result_preview。
- source_state 判定依据 = trace_step 的 search_count/empty_count/error_count 组合，与 C1 status 三分一一对应。
- **相关性不做机器判据**——results 文档设人工复核栏，格式：`case_id | 引用 | 相关性(是/否/部分) | 备注 | 复核人`。

---

### Task 0: 基线与锚点复核
- [ ] 钉基线 + 回归基线。复核 §A（v2 全表 + v3 增补 A5′/A9′/A11/A12 逐条对活代码），**回写**：④档 prompt 注入的确切函数与插入行；A9′ 收尾段的准确挂接行号；`_dispatch` 成功分支的准确插入位置。
- [ ] Commit `docs: record kb-grounding v3 baseline and anchor verification`

**Task 0 回写记录（2026-07-04，main e4054921 核验）**
- ④档 prompt 注入点：`backend/app/services/deep_agent_tool_runtime_service.py` 的 `run_tool_runtime_agent(...)` 中，`runtime_tool_set = _build_tool_runtime_tool_set(...)` 已在约 2740 行先执行并可能写入 `dispatch_ctx.warnings`；`prompt = _build_tool_runtime_prompt(...)` 在约 2755-2764 行生成。实现时不改 `_DEFAULT_AGENT_SKILL_MD`，而是在该 call site 之后、`messages = [{"role": "system", "content": prompt}, ...]` 之前追加临时系统提示行。
- finalizer 挂接点：`backend/app/services/deep_agent_tool_runtime_service.py` 中 `output_text = content or "任务完成。"; break` 在约 3012 行；`result: dict[str, Any] = {"output": output_text, ...}` 在约 3560 行。实现时在 for-loop 正常产出 `output_text` 后、`authoring_bundle = _resolve_runtime_authoring_bundle(...)` 之前插入 KB citation finalizer，并用 `_is_default_agent_chat_substrate(version_meta)` 守卫。
- `search_skill_kb` collector 写入点：`backend/app/services/tool_runtime/search_skill_kb_tool.py` 的 `_dispatch(args, dispatch_ctx)` 中，`payload = execute(args)` 在约 145 行，随后立即分支处理 `"error" in payload`。实现时在 `payload` 返回后统一写 `dispatch_ctx.kb_search_audit`：error 写 `status:"error"`，成功且 `results` 非空写 `status:"success"`，成功空结果写 `status:"empty"`；再进入现有 error return / evidence token ledger 逻辑。

### Task 1: 种子器声明 enabled_tools（同 v2：insert :211 与 conflict :277 双改 + 连跑两次幂等专测）

### Task 2: prompt 行为契约（同 v2 六短语锁 + 追加式；断言改为关键段落 substring 不变；①档模板用 §B 唯一标准格式）

### Task 2b: kb_search_audit collector + 伪引用 finalizer（按 §C1/C2/C3）
- [ ] Step 1 失败测试：C3 测试矩阵 ≥12 例（纯函数）+ collector 写入单测（成功记 results、空结果记 empty、失败记 error 项、多轮累加）。
- [ ] Step 2 实现 collector（§C1）+ 纯函数（§C2）。
- [ ] Step 3 接线（A9′ 位置 + substrate 守卫）+ 集成测试：①伪引用 run 落库 output 已改写 + warning + trace_step；②真引用 run 原样；③**mock ③档**：search executor 返回 ok:false 后最终答复含"知识库检索失败"且无"未找到"（P2 采纳项）。
- [ ] Step 4 回归绿。Commit `feat: enforce kb citation authenticity via kb_search_audit finalizer`

### Task 2c: 工具隐身 prompt 注入（P1-4，从 Task 2 拆出独立小任务）
- [ ] 失败测试：substrate + no_readable_docs warning → 最终 runtime prompt 含"当前会话未接入药学知识库"行；工具正常时不含。
- [ ] 实现（Task 0 回写的注入点）。**硬边界（round-3）：不改 seed `_DEFAULT_AGENT_SKILL_MD` 本体，只在 runtime prompt 末尾追加临时系统提示行**。Commit `feat: surface kb-absent state to default agent prompt`

### Task 3: 绑定脚本（按 §C4 schema）+ 就绪清单（global 红名单步骤强化）

### Task 4: 真实 LLM smoke（§D 1-6 行；receipt 按 §C5；判据只用机械条件，"相关性"移交人工栏）

### Task 5: pilot C2/C5/C7 复验 + §D 九行销项 + results 文档（含人工相关性复核栏、用户对 enforcement 分级的确认记录）

## §D 验收矩阵（v3 修订第 1 行措辞）
第 1 行改为：「工具可用+返回非空：调用了 search；答案引用 ⊆ 本轮返回集合（机器判据到此为止；引用内容与问题的相关性由人工复核栏承接）」。其余 2-9 行同 v2。

## 明确不做（同 v2）+ 补一条
- 不做 citation 语境之外的书名号治理（宁放过不误杀，边界已在 §C3 声明）。

## 验收总门（同 v2 四条）+ 追加
5. §C3 parser 测试矩阵 ≥8 例全绿；C1 collector 的 error 项路径有测试。
