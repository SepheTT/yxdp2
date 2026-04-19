# NL Clinical Method Authoring v1 — 收敛备忘（2026-04-19）

> 本文是 2026-04-17 四份 plan 经过 5 轮 Codex/Claude 交叉评审后的**收敛决策集**。
>
> 四份 plan：
> - `tasks/nl-clinical-method-authoring-v1-roadmap-2026-04-17.md`（主纲）
> - `tasks/nl-clinical-method-authoring-adr-appendix-2026-04-17.md`（ADR）
> - `tasks/nl-clinical-method-authoring-v1-impl-sketch-2026-04-17.md`（impl sketch）
> - `tasks/nl-clinical-method-authoring-v1-execution-backlog-2026-04-17.md`（backlog）
>
> 本文的作用：把已经达成共识的修订集中成一份，用于**批量更新四份原文档**。本文通过后即按表执行，不再开新一轮评审。

---

## 0. 使用说明

- 本文不是新的 plan，是**对四份原 plan 的 diff 说明书**
- 每项决策带「决策 / 落点 / why」三字段：
  - 决策 = 最终形态
  - 落点 = 要改四份文档的哪一节
  - why = 收敛依据（用于防止下一轮同一问题再被提出）
- 若要新增评审意见，**只接受两类**：
  1. **执行级错误**：决策与代码事实矛盾（必须带 file:line 证据）
  2. **真新风险**：本文未触及且会导致 PR 返工的具体风险
- **不再接受**：风格性优化、"可以更稳一点"的抽象层建议、基于脑补业务目标的边界提醒

---

## 1. 决策总表

| # | 项 | 决策 | 落点 |
|---|---|---|---|
| D1 | `method_compile_hash` 范围 | 纳入 `reasoning_schema + mappings_snapshot + section_schema_json + facts_contract_json`；**不含 `report_template_json`**；v1 不做 `report_template_hash` | impl sketch §5.5；ADR-13 |
| D2 | draft 存储 | 复用 `skill_versions`；**不加 visibility_scope 新字段** | impl sketch §2.2、§5.1、§5.4 |
| D3 | 版本可见性 | 新建 view `visible_skill_versions` = `WHERE is_published = 1`；所有非作者消费点走 view | impl sketch §6 之后新增 §6a |
| D4 | 版本解析 resolver | 新增 3 个函数：`resolve_latest_published(skill_id)` / `resolve_latest_for_authoring(skill_id, viewer)` / `resolve_version_for_run(version_id, include_draft)`；热点消费点切过去 | impl sketch §6a；backlog 新增 PR1-T4a |
| D5 | 版本列表 API | `/skills/{skill_id}/versions` 按角色过滤——非 owner/admin 默认不看 unpublished authoring drafts | backlog PR1-T4 的 acceptance |
| D6 | dry-run 入口 | 新增 `POST /skill-normalize/dryrun`（接 `draft_version_id`），**不复用 `POST /skill-runs`** | impl sketch §3.4 新增；§5.2 改写；backlog PR2-T3 |
| D7 | `PublishReadiness` 形态 | `kind: 'sandbox_required' \| 'dryrun_required' \| 'general_skip'` / `approved: bool` / `source_run_id: str \| None`；purpose 不外露 | impl sketch §4.6 重写；新增 §4.7 |
| D8 | publish 主路径改动 | `publish_version()` 里 `if not is_general: fetch sandbox_runs` 段改为调 `resolve_publish_readiness()`；承认主路径要改 | impl sketch §4.6；主纲 §3.2 不修改列表**删掉** `skill_service.py` |
| D9 | publish 时 KB binding 物化（**2026-04-19 修订**）| publish readiness 通过后、调 `publish_version()` 前，把 `source_doc_ids_json` 每个 doc_id **幂等**写入 `skill_kb_bindings`：`binding_scope='specific_skill'`（NOT NULL，`database_pg.py:461`）、`binding_role='reference'`、`enabled=true`；**捕获 UniqueViolation** 视为已绑定继续（唯一索引 `database_pg.py:1703`；`kb_service.py:1450-1469` 已抛 `already_bound`）；**republish/retry**：已存在则保持；若 `enabled=false` 则 UPDATE 回 true；**doc 集合缩减**（旧绑定要删）v1 不做 | impl sketch §5.3 补；backlog PR1-T5 acceptance |
| D10 | run 审计分流（**2026-04-19 修订**）| `review_runs` 加 `run_purpose VARCHAR DEFAULT 'production_review'`；**`general_runs` 同样加** `run_purpose VARCHAR DEFAULT 'production_review'`（`skill_runs_view` 是 `review_runs UNION ALL general_runs` 的联合视图 `database_pg.py:2585-2641`，只给 review_runs 加字段会让 view 一半没字段）；`skill_runs_view` 原样保留并在两个 UNION 分支都 SELECT `run_purpose`；新增 `production_skill_runs_view` = `SELECT * FROM skill_runs_view WHERE run_purpose='production_review'` 作默认；非 authoring 消费点切默认 view；**不加 `audit_runs.audit_scope`**（冗余） | impl sketch §2.3 新增；§7.5 SQL 改写；backlog PR3-T2 |
| D11 | `_load_skill_route_meta` 的 draft fallback | 去掉 `CASE WHEN is_published = 1 THEN 0 ELSE 1 END` 的 fallback draft 逻辑；没 published 就拒绝路由 | backlog 新增 PR1-T4b |
| D12 | Gate 0 | 只留 **G0-T1 mapping spike** + **G0-T2 真跑 smoke**，两条并行；G0-T3 trust baseline 移出 Gate 0、下沉为 PR3 前置 | backlog §Gate 0 改写 |
| D13 | G0-T2 smoke 签收项 | smoke 必须证明：① draft dry-run 入口能跑未发布 version；② publish_readiness 能替代 sandbox gate；③ dry-run run 不污染 production 列表和监控；④ method_compile_hash 在 draft 阶段被标记为"非稳定指纹" | backlog G0-T2 改写 |
| D14 | 契约决策时点 | source doc 权限规则 + 数值阈值政策 → **PR1-T3 前**拍板；applicable_review_type 枚举 + 推断规则 → **PR1-T4/T5 前**拍板 | backlog §"各 PR 范围边界守则" 前加新节 |
| D15 | 数值阈值 publishable 矛盾 | 主纲 §0.3 line 68 "上列'产不出'的 skill 不允许发布" 改为**只指 `insufficient_mapping_coverage` 一类**；`numeric_threshold_downgraded` 保持 publishable=true + rubric 强制红标 | 主纲 §0.3 改写 |
| D16 | publish 竞态 | `publish_version()` 的 `UPDATE ... is_published=0 WHERE skill_id=%s` + `UPDATE ... is_published=1` 两步加 optimistic lock 或事务级锁；至少补单测覆盖"同 skill 并发 publish" | backlog PR1-T5 acceptance 加一条 |
| D17 | "强版需求"提醒 | 降为对外**沟通备注**；不作为四份 plan 的评分判据 | 无需改文档，评审协议变更 |
| D18 | source doc 权限（**2026-04-19 修订**）| source_binder 复用现有权限栈 `library_access_service.py` / `visibility_policy.py`，**不发明新谓词**。production publish（source_type ∈ {guideline_doc, hospital_protocol}）要求 source doc 对 viewer 可读且满足下列**任一**：① `kb_tier='system'`；② `kb_tier='department' AND department_id=viewer.department`（`library_access_service.py:67`）；③ `kb_tier IS NULL AND visibility_scope IN ('system','shared')`（legacy fallback，对齐 `kb_service.py:851`）。**`kb_tier='personal'` 或 `visibility_scope='user'` 的文档拒绝作为 production source**。`clinical_experience` 不校 doc。viewer 身份由 API 层注入 | impl sketch §4.2 改写；backlog PR1-T3 acceptance 加一条 |

---

## 2. 四份文档逐节修订映射

### 2.1 主纲（roadmap）

- **§0.3**：line 68 只指 `insufficient_mapping_coverage`（D15）
- **§3.2 "v1 薄链路不修改文件" 列表**：**删掉** `backend/app/services/skill_service.py`；加注 "publish_version 内会新增 `resolve_publish_readiness()` 调用点，属可控改动"（D8）
- **§0.4 开工门槛**：Gate 0 段改为 G0-T1 + G0-T2 并行，G0-T3 移出（D12）
- **§7 Review 挑战邀请**：删掉 #2 `_source_unit` 那条的"v1 已知限制"模糊措辞——保留限制，但把监控方案的落地版本指向 D10（本文）

### 2.2 ADR appendix

- **ADR-13 `method_compile_hash` 组成**：Decision 段改写为 D1 范围（增补 section_schema + facts_contract，明示不含 report_template）
- **新增 ADR-18** `visible_skill_versions 不加新字段`：记录 D2/D3 理由（防止"为什么不加 visibility_scope"在后续评审里再被提出）
- **新增 ADR-19** `run_purpose 字段 + production_skill_runs_view`：记录 D10
- **新增 ADR-20** `PublishReadiness 形态`：记录 D7（防止"为什么不加 source_run_purpose 出参"再被提出）

### 2.3 impl sketch

- **§2.2 skill_versions 新字段**：保留现有清单（不加 visibility_scope）（D2）
- **§2.3 新增** `review_runs.run_purpose` DDL + `production_skill_runs_view` 建视图 SQL（D10）
- **§3 API 设计**：§3.4 新增 `POST /skill-normalize/dryrun` 完整 spec（D6）
- **§4.2 source_binder**：加权限校验规则（D18）
- **§4.6 publish_gate**：重写为"调用 `resolve_publish_readiness()` + NL-authored 专属 audit invariants"（D7、D8）
- **§4.7 新增** `resolve_publish_readiness()` 函数 spec（D7）
- **§5.2 Dryrun 流程**：全段改写——不再复用 `POST /skill-runs`，走 `POST /skill-normalize/dryrun`（D6）
- **§5.3 Publish 流程**：补充 D9 的 KB binding 物化步骤
- **§5.5 `compute_method_compile_hash`**：扩 payload 为 D1 四项
- **§6 Canonical 装配**：不变
- **§6a 新增** Resolver 层：3 个函数签名 + `visible_skill_versions` view（D3、D4）
- **§7.5 `_source_unit` 监控 SQL**：改写为基于 `production_skill_runs_view`（D10）

### 2.4 execution backlog

- **Gate 0**：改为 G0-T1 + G0-T2 并行；G0-T2 签收项按 D13 列 4 条；删 G0-T3（D12）
- **新增"契约决策时点"节**：D14 两档
- **PR1-T3 acceptance**：加"source_binder 权限校验"（D18）
- **PR1-T4**：加"版本列表按角色过滤"acceptance（D5）
- **新增 PR1-T4a**：实现 `visible_skill_versions` view + 3 个 resolver + 热点消费点切换（D3、D4）
- **新增 PR1-T4b**：改 `_load_skill_route_meta` 去掉 draft fallback（D11）
- **PR1-T5 acceptance**：加 D9（KB binding 物化）+ D16（publish 竞态测试）
- **PR2-T3**：`DryRunPanel` 改调 `POST /skill-normalize/dryrun`（D6）
- **PR3-T2**：`production_skill_runs_view` 建表 + 现有消费点切换；监控 SQL 基于此（D10）
- **依赖图**：更新

---

## 3. 显式反 Scope（v1 不做的清单）

下列为评审过程中被提议、讨论后明确**不做**的项。再被提出时可直接引用本节拒绝：

| 不做 | 为什么 |
|---|---|
| `report_template_hash` | report 模板属呈现层；v1 作者也不改 report 模板。YAGNI |
| `skill_versions.visibility_scope` 新列 | `is_published` 已承载公开语义；加列是重复 |
| `skill_versions.is_authoring_draft` 新列 | 同上 |
| `authoring_source = 'manual' OR is_published = 1` 的 view 谓词 | 把语义绑死在一个来源值上；收严到 `is_published=1` 更干净 |
| 独立 `skill_authoring_drafts` 表 | runtime 读 skill_versions，drafts 表最终要物化回来，"干净"被打破 |
| `audit_runs.audit_scope` 字段 | `audit_runs.run_id → review_runs.run_purpose` 可 join，冗余 |
| `PublishReadiness.source_run_purpose` 出参 | purpose 可从 kind 推断；内部校验不暴露 API |
| publish readiness 的 plugin/registry 架构 | v1 只有两路（sandbox / dryrun），等第三路出现再抽象 |
| 自动 revoke / 超时自动降级 | v1 明确"告警 → 人工复核"；避免误伤在途生产 run |
| `skills.status='suspended'` 枚举值 | 跟 lifecycle / market / 生命周期多处消费冲突；用独立 `publish_restricted` flag（已在原方案内） |

---

## 4. Gate 0 新形态

### G0-T1（保留）mapping coverage spike

与原方案一致。10-15 条医生样本，60% 过 happy path；"数值阈值 / 逐项遍历 / 派生字段"三类合计 > 40% → 暂停 PR1。

### G0-T2（改写）真跑 smoke

**输出**：一段能跑的端到端 smoke 代码 + 一份备忘。

**smoke 必须证明**（4 条签收项）：

1. 新 `POST /skill-normalize/dryrun` 能跑起一个 `is_published=0` 的 NL-authored draft version，run 完成并产出 findings
2. `resolve_publish_readiness()` 能以"上一步 dry-run 的批准"作为 source，让 `publish_version()` 通过（不需要 `sandbox_runs.passed=1`）
3. 该 dry-run run 的 `run_purpose='authoring_dryrun'`，**不出现**在 `production_skill_runs_view`、不出现在 `list_skill_runs` 默认列表、不计入 `v_nl_authoring_evidence_link_monitor`
4. Draft 与 production run 在 `review_runs.run_purpose` 字段上可明确分类区分（dry-run 的 row `run_purpose='authoring_dryrun'`，production 的 row `run_purpose='production_review'`），作为 method_compile_hash 稳定性的**代理信号**。**不依赖** `audit_runs.trace_json`（该列不存在，真实是 `retrieval_trace_json`，且其语义是 retrieval trace，不承担 method 状态）；最终字段级 `method_hash_stable` 设计推迟到 ADR-14 / PR3 范围。对齐 smoke 备忘 §2 签收项 ④ + backlog G0-T2 line 92

**smoke 失败 → PR1-T4/T5 不得开工**。

### G0-T3（移出）

trust baseline / reviewer rubric 下沉为 **PR3 前置**，不阻断 PR1 开工。

---

## 5. 集中 rationale（防后续评审返工）

### 5.1 为什么 view 谓词是 `is_published=1` 而不是加字段

- `is_published` 已经表达"公开"
- "未发布版本对非作者隐藏"本就是应有语义，NL authoring 只是放大了这个问题
- 加 `visibility_scope` / `is_authoring_draft` = 重复 `is_published` 的语义，写入点要维护两份
- 作者编辑场景由 `resolve_latest_for_authoring(skill_id, viewer)` 直查原表 + owner 校验，不走 view

### 5.2 为什么 `PublishReadiness` 不加 `source_run_purpose` 出参

- `kind` 已经唯一决定 source 类型（sandbox_required → sandbox_runs；dryrun_required → authoring_dryrun）
- 防"误拿 production run 当 dryrun 批准"是 resolver 内部不变式：查 `review_runs.run_purpose` 和 `kind` 一致，不一致就 `approved=False`
- 不暴露给调用方，减少 API 面

### 5.3 为什么不加 `audit_runs.audit_scope`

- `audit_runs.run_id` 是 `review_runs.run_id` 的 FK
- 任何按审计范围过滤的查询 `JOIN review_runs ON run_id` 即可取 `run_purpose`
- 冗余字段 = 同步维护责任 + 一致性漂移风险
- 若未来发现 join 性能瓶颈再冗余，不前置投入

### 5.4 为什么 `publish_version` 主路径要改（放弃"单行 dispatch 不改主逻辑"承诺）

- 现有 `skill_service.py:2242-2292` 的 sandbox gate 对非 general skill 是硬门
- 不改主路径 = NL-authored skill 发布系统性失败
- 用 `resolve_publish_readiness()` 替换 `fetch sandbox_runs`，改动面是**函数替换**，不是大重构
- 回归测试覆盖现有 manual/imported path：gate 继续看 sandbox_runs（resolver 对 authoring_source='manual' 返回 `kind='sandbox_required'`）

### 5.5 为什么"强版需求"不做方案判据

- 用户给出的是 thin slice plan（主纲 §0.2 已明确不覆盖"自由 NL 自动产出")
- 用推演的强版目标评方案 = 造不可证伪的判据
- 能力边界作为**对外沟通备注**合理，作为方案评分尺子不合理

---

## 6. 下一步

- [ ] 本文经 Ryan 签收
- [ ] （可选）抛给 Codex 做"执行级错误扫描"——仅接受两类反馈（见 §0）
- [ ] 按 §2 逐节改四份原文档
- [ ] 启动 Gate 0：G0-T1 + G0-T2 并行开工
- [ ] G0-T2 smoke 通过后启动 PR1-T1

---

## 7. 评审历史摘要

| 轮次 | Codex 焦点 | 收敛结果 |
|---|---|---|
| 1 | P0/P1/P2 共 10+ 条 | 核实代码后：5 条真 blocker（P0-1、P0-2、P1-2、P1-3、P1-5）+ 5 条部分正确 |
| 2 | 6 条必改 | 合并为 A（链路咬合）/B（契约冻结）/C（安全政策）；补 method_compile_hash 过窄、draft 污染 |
| 3 | 分层 hash / 独立 drafts 表 / 第 4 组 D | 接受分层 hash；反对独立表（runtime 读 skill_versions 反推回来不干净）；提 view + resolver |
| 4 | `audit_runs.audit_scope` / `PublishReadiness.source_run_purpose` / run_purpose 要落到中心视图 | 反对两条冗余设计；接受 `production_skill_runs_view` 具体化 |
| 5 | view 谓词 `manual OR published` 脆 / T3 vs T4-T5 拆细 / run_purpose 切中心视图 | 接受后两条；反对新字段，主张 `is_published=1` 为 view 谓词 |
| 6 | D18 部门维度混淆 / D10 会过滤 general_runs / D9 缺幂等语义 | **三条全部核实成立并采纳**；D9/D10/D18 已就地修订（见各条"2026-04-19 修订"标签）|

## 8. 第 6 轮修订摘要（2026-04-19）

Codex 第 6 轮命中 3 条执行级错误，全部采纳：

- **D18**：原写 `visibility_scope ∈ {system, shared, department}` 是维度混淆。真实 schema 里 `visibility_scope` 取值只有 `{user, shared, system}`（`review_access_policy.py:62`、`kb_service.py:864`、`skill_run_router_service.py:1298`），部门访问控制走独立字段 `kb_tier='department' AND department_id=?`（`library_access_service.py:67`）。已改为复用现有权限栈，不发明新谓词。
- **D10**：`skill_runs_view` 是 `review_runs UNION ALL general_runs`（`database_pg.py:2585-2641`）。原方案只给 `review_runs` 加 `run_purpose` 会让 view 一半缺字段，`production_skill_runs_view` 过滤后 general_runs 被整段清空，PR3-T2 会返工。已改为 **两张底表都加 `run_purpose VARCHAR DEFAULT 'production_review'`**，view 两个 UNION 分支都 SELECT 该字段。
- **D9**：`skill_kb_bindings.binding_scope` NOT NULL（`database_pg.py:461`），`(skill_id, doc_id)` 唯一索引（`database_pg.py:1703`）。原方案没指定 `binding_scope` 取值也没写 republish 幂等规则，二次发布同 doc 集合必撞唯一键。已补：`binding_scope='specific_skill'` + 捕获 UniqueViolation 视为已绑定 + republish/retry 语义 + doc 集合缩减 v1 不做。

第 6 轮后 = 真正最终收敛态。
