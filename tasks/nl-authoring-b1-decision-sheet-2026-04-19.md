# NL Authoring v1 — B1 契约决策单（2026-04-19）

> **状态**：✅ 已签字 + 已统一回填（2026-04-19）。本单 3 项决策全部通过 Codex 多轮评审；§回填任务 表 19 条落点全部落地（ADR 附录 + impl sketch + backlog + roadmap 主纲）。
>
> 本决策单对应收敛备忘 §14 "契约决策时点"里的三项。本文只做 **B1**（不需要临床医生参与的决策），**B2**（数值阈值政策临床确认）推迟到有临床配合时再开。
>
> **本决策单签收后回填**：主纲 §0.3 / ADR appendix / impl sketch §4.2 / backlog PR1-T3 & PR1-T4 & PR1-T5 acceptance。
>
> 签字方：**项目 owner（Ryan）**。本单不涉及临床签核，无需等临床医生配合。

---

## 决策 #1：source doc 权限规则

### 现状（代码事实核实）

真实 `kb_documents` 表有三个独立维度（`database_pg.py:346-382`）：
- `visibility_scope` 取值 `{'user', 'shared', 'system'}`
- `kb_tier` 取值 `{'system', 'department', 'personal'}` 或 NULL（legacy）
- `department_id` 字符串

现有 `library_access_service` 模块的公开接口（`library_access_service.py`）。**注意：`conn` 之后全是 keyword-only 参数**（`*` 之后），实现时必须用关键字传参：

```python
# 单 doc 校验（line 144）
check_user_can_read_doc(conn, *, user_id: str, is_admin: bool = False, doc_id: str) -> bool

# 批量返回可读 doc（line 84）
resolve_readable_doc_ids(conn, *, user_id: str, is_admin: bool = False) -> list[str]

# 可读且绑定到某 skill 的 doc（line 117）
resolve_readable_doc_ids_for_skill(conn, *, user_id: str, is_admin: bool = False, skill_id: str) -> list[str]
```

- `_build_kb_tier_visibility(...)` 是**下划线内部函数**，不对外调（line 42）
- **不存在** `visibility_where_for_docs`；下游实现若发明此名即为错误
- **下游调用必须 kwargs**：`check_user_can_read_doc(conn, user_id=..., is_admin=..., doc_id=...)`；位置参数调会 `TypeError`

权限逻辑（由 `_build_kb_tier_visibility` 内部实现，通过 `check_user_can_read_doc` 使用）：
- admin → `TRUE`
- `kb_tier='system'` → 所有用户可读
- `kb_tier='department' AND department_id=viewer.department` → 同部门
- `kb_tier='personal' AND owner_user_id=viewer` → 仅 owner
- `kb_tier IS NULL` → fallback 到 legacy `visibility_scope` 规则（system/shared 可读）

### 决策（默认推荐，2026-04-19 修订——修正 helper 调用错误）

**NL authoring v1 的 source doc 权限分 "viewer 可读" + "可作为 production source" 两层检查**：

1. **viewer 可读**：对每个 doc_id 调 **`library_access_service.check_user_can_read_doc(conn, user_id=..., is_admin=..., doc_id=...)`**（`library_access_service.py:144`；**conn 之后 keyword-only，必须 kwargs**）。不发明新谓词，也不调下划线开头的 `_build_kb_tier_visibility`（那是内部实现）。
   - 若所有 doc_ids 可读 → 通过
   - 任一 doc 不可读 → 422 `source_doc_not_accessible`
2. **可作为 production source**（`source_type ∈ {guideline_doc, hospital_protocol}` 时附加 predicate）：每个 doc_id 额外查 `kb_documents.kb_tier` + `visibility_scope`，必须满足下列**任一**：
   - `kb_tier = 'system'`
   - `kb_tier = 'department'`（`check_user_can_read_doc` 已校 department 匹配，这里只需确认 tier）
   - `kb_tier IS NULL AND visibility_scope IN ('system', 'shared')`（legacy fallback，对齐 `kb_service.py:851`）

   **明确拒绝**作为 production source（返回 422 `source_doc_not_allowed_as_production`）：
   - `kb_tier = 'personal'`（用户私有）
   - `kb_tier IS NULL AND visibility_scope = 'user'`（legacy 用户私有）

   理由：production method 的审计链不能依赖用户私有文档——作者离职 / 换岗 / 权限调整都会让审计断链。

3. **`clinical_experience` 模式**：不校 doc（本来就 doc_ids=[]）

### Publish-time 二次校验（2026-04-19 修订，Codex P1 反馈）

**source_binder 在 preview 阶段的一次校验不充分**。从 preview 到 publish 之间，source doc 的 `kb_tier` / `visibility_scope` 可能被改（作者自己或管理员动作）。如果 preview 时合法但 publish 时已变（如从 `shared` 改成 `personal`），publish 不重校会把不合规的审计链放出去。

**strict 要求**：`publish_gate`（impl sketch §4.6 `validate_nl_authored_publish`）里新增一步：对 `source_type != 'clinical_experience'` 的 version，**重跑** "可读 + production source" 两层检查，不变性违反 → `audit_invariant_violation: source_doc_access_changed` 422。

### 签字

- [x] 默认推荐可接受 → **采纳**
- [ ] 需要修改（说明）：__________
- 签字：Ryan / 2026-04-19

---

## 决策 #2：数值阈值 skill 发布政策（**2026-04-19 修订为 A + 定位前提**）

### 上下文

主纲 §0.3 对 `numeric_threshold_downgraded`（NL 含数值阈值如 `eGFR < 60`，系统退化为 `contains "eGFR"`）的最终政策有两种选择：

- **选项 A**：`publishable=true + rubric 红标`（退化可发，reviewer 必须重点核对）
- **选项 B**：`publishable=false`（等同 `iterate_required` / `insufficient_mapping_coverage`，不允许发布）

### 项目定位事实（2026-04-19 补充）

**v1 的 `publish` 不等于临床生产使用**。每个 skill 在真正投入临床前必须经过独立的"医生 1:1 打磨 + 验收"流程（不在本 v1 方案 scope 内）。`publish` 的真实语义是：

1. skill 进 library
2. method 审计链完整（compile_hash / source_doc / method_version 齐）
3. 可进入 demo / 内部测试
4. **不直接对患者使用**

基于这个定位，选项 A 的"临床误报"风险被"打磨流程"兜底，变成"沟通风险"——可以通过文档明示管理。

### 决策

**v1 走选项 A**：`numeric_threshold_downgraded` → `publishable=true`，rubric 标红。

**前提条件（强制）**：

1. 主纲 §0.1 或 §3.1 **必须**明确写清 "v1 publish ≠ 临床使用"（见 §回填任务，作为 A 方案的门禁配套；定位不写清就退回 B）
2. rubric 红标的真实受众是后续"医生打磨流程"，不是 v1 终端用户——这个定位也要在 validation lane 文档里明示
3. demo/宣介材料里必须同步写 "阈值类 skill 为退化呈现，临床正式使用前需打磨"

### rubric 红标的实际作用（明确）

- v1 阶段：红标 = "这条规则是 `contains` 退化产出的，打磨时重点核对阈值语义"
- 没有临床药师参与 rubric 打分的阶段，红标**仅为视觉提示**，不作为发布门禁
- 等临床打磨流程建立后，红标作为重点关注锚点被打磨环节消费

### B2 触发条件（2026-04-19 修订）

- 首位临床药师加入打磨流程 → 评估 rubric 红标的打磨命中率，决定是否保留/调整退化路径
- `numeric_threshold_downgraded` warnings 累计**≥ 3 次**（从原 5 次收紧——既然是放开发布，反倒需要更早评估放开边界是否合理）→ 触发 ADR-05a（DSL 数值比较 ops 扩展）评审

两者任一到达 → 重开 B2 决策单。

### 签字

- [ ] 默认 B（`publishable=false`）
- [x] 采纳 A（`publishable=true + rubric 红标`）+ 强制前提 **v1 publish ≠ 临床使用必须写清**
- 签字：Ryan / 2026-04-19

---

## 决策 #3：`applicable_review_type` 枚举与 NL authoring v1 允许子集

### 现状（代码事实核实）

`applicable_review_type` 在现有代码里不是严格 enum，是自由字符串。现存的字面值（盘点自 `backend/app/services/bootstrap.py` + 测试 + 其他 service）：

| 值 | 来源 | 使用语义 |
|---|---|---|
| `general_task` | `skill_studio.py:1250` default、`skill_service.py:840`、`mcp/tools.py:498`、`review_service.py:1174,1199` | **排除标记**：不是 analysis skill，不能走 medical review pipeline |
| `medication_analysis_case_review` | `bootstrap.py:21` SEED 值 | 用药分析 case 级点评 |
| `chart_qc_case_review` | `bootstrap.py:22` SEED 值、`test_deep_agent_runtime.py:768` | 病历质控 case 级点评 |
| `stroke_medication_review` | `bootstrap.py:15` DEFAULT_SKILLS、`test_dual_skill_model.py:60` | 脑卒中专项 |
| `pneumonia_medication_review` | `bootstrap.py:16` DEFAULT_SKILLS | 肺炎专项 |
| `ppi_medication_review` | `bootstrap.py:17` DEFAULT_SKILLS | PPI 专项 |
| `antibiotic_medication_review` | `bootstrap.py:18` DEFAULT_SKILLS | 抗菌药专项 |
| `clinical_event_review` | `chart_studio.py:220`（`clinical_mode=clinical_event` 分支）| 临床事件专项 |
| `general` / `medical` / `review_type_val` | 仅 `test_chat_skill_tool.py` 测试用 | 不是生产值，**忽略** |

### 关键观察

`review_service.py:1174,1199` 的**唯一强约束**是：`applicable_review_type != 'general_task'` 才算 analysis skill。其他值都能进 analysis pipeline。

`review_service.py:1203-1204` 还有一条：**同一次 review 不允许两个 skill 有同样 applicable_review_type**（去重约束）。

### 决策

**v1 scope 下 NL authoring 的 `applicable_review_type` 允许子集**：

| 值 | v1 是否允许 | 推断规则 |
|---|---|---|
| `chart_qc_case_review` | ✓ | NL intent 指向"病历质量/结构/规范"检查 → 推到此值 |
| `medication_analysis_case_review` | ✓ | NL intent 指向"全量用药评估"且不限定病种 → 推到此值 |
| `stroke_medication_review` / `pneumonia_medication_review` / `ppi_medication_review` / `antibiotic_medication_review` | ⚠️ 允许但需显式指定 | NL intent 指向特定病种/药物 → 要求作者在 UI 显式选，Normalizer 不自动推断（避免病种误匹配）|
| `clinical_event_review` | ✗ **v1 不允许** | clinical_event 是独立 runtime_adapter，v1 canonical 契约固定 `clinical_case`（ADR-02） |
| `general_task` | ✗ **v1 不允许** | 由 ADR-02 明确"v1 固定 case"排除 |

### 推断规则（给 Normalizer `ir_generator`）

```
1. NL 描述包含【病历质控/质量/规范】关键词 → chart_qc_case_review（自动推断）
2. NL 描述包含【用药分析/合理性/综合评估】关键词且不限定病种 → medication_analysis_case_review（自动推断）
3. NL 描述显式包含特定病种/药物名（"脑卒中"/"肺炎"/"PPI"/"抗菌药"）→ 4 个 *_medication_review 之一
   **但不自动推断**——作为候选提示回给作者，要求作者在 UI 显式确认或改选
4. 无法确定 → warning `applicable_review_type_undetermined` + `publishable=false`，要求作者在 UI 显式选
5. 作者在 UI 显式指定了 `applicable_review_type_hint` → Normalizer 优先采纳作者选择，不做自动推断
```

### 显式指定的承载位（2026-04-19 修订，Codex P1 反馈）

"显式指定" 要同时有 **API 契约** 和 **UI 组件** 承载，否则 PR1-T4 先实现后还要回头改：

1. **Preview/Revise API 请求体扩展**：`POST /skill-normalize/{preview,revise}` 请求体新增可选字段
   ```json
   "applicable_review_type_hint": "chart_qc_case_review" | "medication_analysis_case_review" | "stroke_medication_review" | "pneumonia_medication_review" | "ppi_medication_review" | "antibiotic_medication_review" | null
   ```
   - 作者不指定（null）→ Normalizer 按规则 1-4 推断
   - 作者指定 → Normalizer 验证值在白名单内，采纳为 `applicable_review_type`，不再推断

2. **Preview Response 扩展**（2026-04-19 补充，Codex P1 反馈）：Response body 新增 4 个字段，承载"推断结果 / 来源 / 候选待确认"三态：
   ```json
   "applicable_review_type": "<final value or null>",
   "review_type_source": "auto_inferred" | "author_hint" | "candidate_pending_confirmation" | "undetermined",
   "candidate_review_types": ["stroke_medication_review"],
   "needs_review_type_confirmation": false
   ```
   - `source='candidate_pending_confirmation'` 时 `publishable=false`（同 `undetermined`），UI 必须让作者确认才能发
   - 没有这些字段 UI 做不到"预填候选 + 作者确认"，PR1-T4 API schema 会回头改

3. **前端 UI 组件**（**归属 PR2-T2**；PR2-T1 明确"不显示 preview 内容"，review_type 下拉需要读 preview response 的 4 个字段，属 T2 preview 展示阶段）：新建 `ReviewTypeSelector.tsx` 下拉（默认 "auto" + 6 个允许值）
   - Response `review_type_source='auto_inferred'` / `'author_hint'` → 下拉显示已确定值，不强制作者动
   - Response `review_type_source='candidate_pending_confirmation'` → 下拉预填 `candidate_review_types[0]`，UI 标红/"请确认"提示
   - Response `review_type_source='undetermined'` → 下拉空，UI 要求作者选
   - 作者改下拉 → revise 时一并传 `applicable_review_type_hint`

### 发布时约束

- publish_gate 校验：skill.applicable_review_type 必须在上表"允许"的值集合里
- skill.applicable_review_type = `clinical_event_review` / `general_task` 的 draft 走其他 authoring path（不走 NL authoring v1）

### 签字

- [x] 枚举子集和推断规则可接受 → **采纳**
- [ ] 要求修改（说明）：__________
- 签字：Ryan / 2026-04-19

---

## 回填任务（决策签字后执行；2026-04-19 修订补完 Codex P1 反馈）

| 决策 | 回填到 | 什么改 | 状态 |
|---|---|---|---|
| #1 | `impl sketch §4.2` source_binder | **修正**：helper 调用改为 `library_access_service.check_user_can_read_doc(conn, user_id=..., is_admin=..., doc_id=...)`（**conn 之后 keyword-only**）；不使用不存在的 `visibility_where_for_docs`；production source 额外 predicate 查 `kb_tier` / `visibility_scope` | ✓ 已落地（impl sketch §4.2 已用 kwargs 写法）|
| #1 | `backlog PR1-T3 acceptance` 第 5 条 | 同上，acceptance 引用真实函数名 `check_user_can_read_doc`（conn 之后 kwargs）；额外说 production source predicate 由 source_binder 自己查 kb_tier/visibility_scope | ✓ 已落地（backlog line 243-245 已用 kwargs 写法）|
| **#1（新增 P1）** | `impl sketch §4.6 publish_gate` 签名 | **签名扩身份参数**：`validate_nl_authored_publish(conn, skill_id, version_id, *, user_id, is_admin)`（对齐 `check_user_can_read_doc` 真实需求）；publish-time source-doc 二次校验逻辑 | ✓ 已落地（impl sketch §4.6 已更新）|
| **#1（新增 P1）** | `impl sketch §4.6` publish_version 调用链 | **publish_version 签名扩身份参数**（keyword-only 可选，默认 `"system"/False` 向后兼容）；API 层（/skill-normalize/publish）显式传 current_user | ✓ 已落地 |
| **#1（新增 P1）** | `backlog PR1-T4 acceptance` | publish_gate 单测加"source doc 权限 preview→publish 期间变化"的回归 + **publish_version 所有真实直连调用点**的兼容性回归（不传 user_id/is_admin 时等价原行为）。真实直连调用点核实清单（2026-04-19 补）：`backend/app/api/v1/chart_studio.py:921`、`backend/app/api/v1/skills.py:433`（`save_and_publish_version`）、`backend/app/api/v1/skills.py:460`、`backend/app/api/v1/skill_studio.py:1408`（AI 对话创建）、`backend/app/api/v1/skill_studio.py:1611`（AI 对话迭代）、`backend/scripts/phase4_persist_chart_qc_authoring.py:151`、`backend/scripts/publish_stroke_review_*.py`（4 个迁移脚本）；测试调用点见 `test_phase3_launch_contract.py:244` / `test_skill_editor_backend.py:136,175` / `test_skill_import_pipeline.py:164` / `test_external_skill_import.py:985` / `test_workflow_skill_runtime.py:388` | ✓ 已落地（2026-04-19 回填） |
| **#1（新增 P1）** | `backlog PR1-T5 acceptance` | `/skill-normalize/publish` endpoint 必须传 current_user 到 `publish_version`；单测验证非 system 身份路径 | ✓ 已落地（2026-04-19 回填） |
| #2 | `roadmap §0.1 或 §3.1` | 新增 "v1 publish ≠ 临床使用" 定位段（A 方案的强制前提） | ✓ 已落地 |
| #2 | `roadmap §0.3` | 保留现有"退化可发"表述，补"publish 语义见 §0.1"的交叉引用 | ✓ 已落地 |
| #2 | `主纲 §4.2 Validation Lane` | 说明 rubric 红标在无临床药师阶段为"视觉提示"，打磨流程到位后消费 | ✓ 已落地 |
| #2 | `backlog PR1-T3 acceptance` 第 2 条 | 保持 `publishable=true`（原设计即为此）；warnings 返回 `numeric_threshold_downgraded`，rubric 红标交 PR3-T1 fixture schema 承载 | ✓ 已落地（2026-04-19 回填）——backlog PR1-T3 acceptance 第 2 条已补 `degraded_markers` 字段断言 |
| #2 | `ADR-05a` | 触发重评估信号从 "累计 5 次" 改为 "累计 3 次"（放开发布反而需要更早评估退化边界合理性） | ✓ 已落地（2026-04-19 回填） |
| #2 | `impl sketch §4.5 preview_renderer` | preview 输出里把 `warnings` 含 `numeric_threshold_downgraded` 的 skill 标红（rubric 打分界面的视觉提示锚点） | ✓ 已落地（2026-04-19 回填） |
| #3 | `impl sketch §3.1 preview API 请求体` | **新增可选字段** `applicable_review_type_hint`（6 个允许值 + null）| ✓ 已落地（2026-04-19 回填） |
| #3 | `impl sketch §3.1 preview API 响应体` | **新增 4 个字段** `applicable_review_type` / `review_type_source` / `candidate_review_types` / `needs_review_type_confirmation`（承载 UI 预填候选 + 作者确认语义；2026-04-19 Codex P1 补）| ✓ 已落地（impl sketch §3.1 Response 块已更新）|
| #3 | `impl sketch §3.2 revise API 请求体` | 同步新增 `applicable_review_type_hint`（允许作者 revise 时改 review type） | ✓ 已落地（2026-04-19 回填） |
| #3 | `impl sketch §3.2 revise API 响应体` | 同 preview 响应，加 4 个 review_type 字段 | ✓ 已落地（2026-04-19 回填） |
| #3 | `impl sketch §3.4 dryrun API` | 无需加（dryrun 是跑已存在的 draft version，review_type 已定） | N/A |
| #3 | `impl sketch §4.3 ir_generator` | 按决策 #3 "推断规则"5 条写；作者显式指定 hint 时跳过推断直接采纳 | ✓ 已落地（2026-04-19 回填） |
| #3 | `impl sketch §6 canonical 装配` | 读取 hint 或推断结果作为 skill.applicable_review_type；校白名单 | ✓ 已落地（2026-04-19 回填） |
| #3 | `backlog PR1-T4 acceptance` | 加 "preview/revise API 支持 applicable_review_type_hint 请求参数 + 白名单校验 + **响应体返回 4 个 review_type 字段并断言联动 publishable**（2026-04-19 补：response 契约必须跟 request 一起在 T4 落地，避免 PR2 回头改 API）" | ✓ 已落地（2026-04-19 回填） |
| #3 | `backlog PR1-T5 acceptance` | 加 "publish_gate 校验 applicable_review_type 在允许子集里（6 个值白名单）" | ✓ 已落地（2026-04-19 回填） |
| **#3（2026-04-19 修正：任务挂位）** | `backlog PR2-T2 acceptance`（**不是 PR2-T1**）| **新增 UI 组件 `ReviewTypeSelector.tsx`**：挂在 PreviewPanel/RevisionPanel 旁（PR2-T1 明确"不显示 preview 内容"，review_type 下拉需要读 preview response 的 4 个字段，属于 T2 的 preview 展示阶段）；下拉选项 auto + 6 个允许值；`review_type_source='candidate_pending_confirmation'` 时预填候选并标"请确认"；作者改下拉 → revise 时带 `applicable_review_type_hint` 重跑 | ✓ 已落地（2026-04-19 回填） |
| **#3（新增 P1）** | `frontend/src/app/(admin)/skills/nl-author/components/` 目录结构（impl sketch §1.2）| 文件列表加 `ReviewTypeSelector.tsx`，归类为 PR2-T2 产出 | ✓ 已落地（2026-04-19 回填） |
| #3 | `ADR-02` | `Escape hatch` 段补"clinical_event_review 走未来 `nl_clinical_event_v1` 分支" | ✓ 已落地（2026-04-19 回填） |

---

## B2 占位（临床到位后再做）

- [ ] #2 是否放开到 `publishable=true + rubric 红标`
- [ ] `_source_unit` evidence bypass 可接受性临床评估（ADR-14 关联）
- [ ] reviewer rubric 5 维度的临床语言化 / 分项权重调整（主纲 §4.2）
- [ ] golden-cases fixture 临床签核
- [ ] trust baseline 四项指标临床确认（主纲 §4.3）

B2 触发信号：首位临床药师加入评审流程 → 重开 B2 决策单。

---

## 签收

**本决策单经 Ryan 签字后**：

1. 回填 §回填任务 表格列的全部落点（我来做，只改 `tasks/*.md` 和 ADR，不动 backend/）
2. 解锁 PR1-T3/T4/T5 开工前置条件（#1/#2 已在 T3 前，#3 已在 T4/T5 前）
3. B2 作为 follow-up 追踪到 B2 occurrence

**签字**：
- 项目 owner：Ryan / 2026-04-19
- 技术 lead：（同上）
- 产品：（同上）
- 临床（B2 用）：**pending**

---

## 失效/更新机制

- 本单 3 个决策任一需要变更 → 不改本文件，新建 `nl-authoring-b1-decision-amendment-<date>.md` 并更新受影响的四份原 plan
- B2 开启时新建 `nl-authoring-b2-decision-sheet-<date>.md`
