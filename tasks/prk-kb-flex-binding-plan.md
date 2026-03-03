# PR-K: KB Flex Binding Final Plan (Codex Baseline)

## 0) 目标与原则

目标：让 Skill-KB 绑定进入“可治理状态”，支持管理员在已有 KB 文档中进行绑定管理，并让检索与前置校验统一遵循 `enabled/priority` 语义。

本计划要求：
1. 绑定唯一性由 DB 保证（不是只靠应用层）。
2. `enabled=true` 才算“有效绑定”，该口径在检索、就绪检查、strict-mode、技能选择统计中一致。
3. 所有绑定管理入口（新旧）行为一致，不允许绕过 feature flag 或 admin 鉴权。
4. 前后端契约明确一致，避免“类型声明有字段但后端不返回”。

---

## 1) 明确决策（避免歧义）

1. 保留旧端点 `POST /skills/{skill_id}/kb-bindings`（向后兼容），但必须：
- 受 `feature_kb_flex_binding` 保护。
- 受 `require_admin` 保护。
- 内部委托新服务 `bind_existing_doc`，走统一唯一约束语义。

2. Feature flag 语义统一：
- 当 `feature_kb_flex_binding=false` 时，所有 KB 绑定管理端点（新端点 + 旧端点）均返回 `404`。

3. 旧端点错误处理策略：
- 仅“重复绑定”可跳过。
- 其他错误（skill/doc 不存在、参数非法）直接 4xx，不允许吞错后假成功。

4. 前端 mutation 返回类型采用“最小返回体”方案：
- `bind/update/delete` 返回 `KbBindingMutationResult`（仅绑定字段）。
- 绑定列表展示字段（doc_title 等）只来自 `listSkillBindings`。

---

## 2) 影响文件清单

后端修改：
1. `backend/app/core/database_pg.py`
2. `backend/app/services/kb_service.py`
3. `backend/app/api/v1/kb.py`
4. `backend/app/graph/nodes/load_skill_version.py`
5. `backend/app/services/review_service.py`
6. `backend/app/services/skill_service.py`
7. `backend/app/schemas/kb.py`

前端修改：
8. `frontend/src/lib/api.ts`
9. `frontend/src/app/(admin)/skills/[skillId]/edit/page.tsx`

测试新增/修改：
10. `backend/tests/unit/test_kb_flex_binding.py`（新建）
11. 如有必要，补充 `backend/tests/unit/test_p0_p1_regressions.py`

---

## 3) 数据库与迁移（先做）

文件：`backend/app/core/database_pg.py` 的 `init_pg_tables()`。

### 3.1 去重 + 唯一索引

在新增唯一索引前执行去重，保留优先级规则：`enabled DESC, priority DESC, created_at DESC`。

```sql
WITH ranked AS (
  SELECT binding_id,
         ROW_NUMBER() OVER (
           PARTITION BY skill_id, doc_id
           ORDER BY enabled DESC, priority DESC, created_at DESC, binding_id DESC
         ) AS rn
  FROM skill_kb_bindings
)
DELETE FROM skill_kb_bindings
WHERE binding_id IN (SELECT binding_id FROM ranked WHERE rn > 1);

CREATE UNIQUE INDEX IF NOT EXISTS uq_bindings_skill_doc
ON skill_kb_bindings(skill_id, doc_id);
```

### 3.2 验收标准

1. 重复数据存在时，服务启动不失败。
2. 并发插入同一 `(skill_id, doc_id)` 时只能成功一条。

---

## 4) Service 层实现

文件：`backend/app/services/kb_service.py`

### 4.1 统一过滤器

修改 `_build_binding_scope_filter(skill_ids, include_all_bound)`：
- 全路径注入 `skb.enabled = TRUE`。

目标行为：
- `include_all_bound=True` -> `skb.enabled = TRUE`
- `include_all_bound=False && skill_ids` -> `(scope/global or skill_id in ...) AND skb.enabled = TRUE`
- `include_all_bound=False && no skill_ids` -> `scope/global AND skb.enabled = TRUE`

### 4.2 `list_bound_doc_ids_for_skills` 排序修正（PG 合法）

禁止 `DISTINCT + ORDER BY 未选中列`。

使用聚合子查询：
```sql
SELECT doc_id
FROM (
  SELECT skb.doc_id,
         MAX(skb.priority) AS max_priority,
         MAX(d.created_at) AS latest_created
  FROM skill_kb_bindings skb
  JOIN kb_documents d ON d.doc_id = skb.doc_id
  WHERE ({where_sql})
  GROUP BY skb.doc_id
) t
ORDER BY max_priority DESC, latest_created DESC;
```

### 4.3 `check_kb_readiness` 三步全部统一 enabled 口径

必须修改三处：
1. Check1 绑定数：`... WHERE skill_id IN (...) AND enabled = TRUE`
2. Check2 索引文档数：`... AND d.index_status='success' AND skb.enabled=TRUE`
3. Check3 retrieval_chunks：`JOIN skill_kb_bindings ... AND skb.enabled=TRUE`

### 4.4 新增函数

1. `get_selectable_kb(conn, skill_id)`
- 仅返回 `kb_documents.index_status='success'`。
- 返回字段：`doc_id/doc_title/doc_type/version_label/index_status/created_at/already_bound/binding_id`。

2. `list_skill_bindings(conn, skill_id)`
- 返回绑定记录 + 文档元信息。
- 按 `priority DESC, created_at DESC`。

3. `bind_existing_doc(conn, skill_id, doc_id, binding_scope='specific_skill', enabled=True, priority=0)`
- 校验 skill/doc 存在。
- 插入并捕获唯一冲突，抛出可识别错误（建议前缀：`already_bound:`）。
- 返回最小 mutation 结果（见 8.1）。

4. `update_binding(conn, skill_id, binding_id, enabled=None, priority=None)`
- 校验 `(binding_id, skill_id)` 归属。
- 更新并返回最小 mutation 结果。

5. `delete_binding(conn, skill_id, binding_id)`
- 校验归属。
- 删除并返回最小 mutation 结果。

---

## 5) 口径一致性补丁（必须）

### 5.1 `load_skill_version.py`

文件：`backend/app/graph/nodes/load_skill_version.py`

3 处 `bound_doc_count` 子查询统一加：
```sql
WHERE enabled = TRUE
```

### 5.2 `review_service.py`

文件：`backend/app/services/review_service.py`

4 处需要改：
1. `bound_doc_count` 子查询 x3：加 `WHERE enabled = TRUE`
2. strict-mode 预检查询（`LEFT JOIN skill_kb_bindings skb`）：
- 统计时仅计 `enabled=TRUE`。
- 建议写法：`COUNT(CASE WHEN skb.enabled = TRUE THEN skb.binding_id END) AS binding_count`

### 5.3 `skill_service.py`

文件：`backend/app/services/skill_service.py`

发布告警中的绑定计数改为“有效绑定”口径：
```sql
SELECT COUNT(1) AS cnt FROM skill_kb_bindings WHERE skill_id = %s AND enabled = TRUE
```

---

## 6) API 层实现

文件：`backend/app/api/v1/kb.py`

### 6.1 统一 feature gate（404 优先）

新增 `_require_kb_flex_feature()`，并以 `dependencies=[Depends(_require_kb_flex_feature)]` 挂在所有绑定管理端点上，确保 flag off 时返回 404（优先于 admin 403）。

### 6.2 新端点（admin-only）

1. `GET /skills/{skill_id}/kb-selectable`
2. `GET /skills/{skill_id}/kb-bindings`
3. `POST /skills/{skill_id}/kb-bindings/bind`
4. `PUT /skills/{skill_id}/kb-bindings/{binding_id}`
5. `DELETE /skills/{skill_id}/kb-bindings/{binding_id}`

上述全部：
- `dependencies=[Depends(_require_kb_flex_feature)]`
- `_admin=Depends(require_admin)`

### 6.3 旧端点改造（兼容）

旧端点：`POST /skills/{skill_id}/kb-bindings`

改造规则：
1. 同样加 feature gate + admin。
2. 内部循环调用 `bind_existing_doc`。
3. 仅 `already_bound` 错误可跳过并计入 `skipped_duplicates`。
4. 其余错误直接抛 4xx，禁止吞错。

推荐返回：
```json
{
  "skill_id": "...",
  "bound_count": 2,
  "skipped_duplicates": 1
}
```

---

## 7) Schema 建议（后端）

文件：`backend/app/schemas/kb.py`

新增：
1. `BindExistingDocRequest`（doc_id, binding_scope, enabled, priority）
2. `UpdateBindingRequest`（enabled?, priority?）
3. `KbBindingMutationResult`（binding_id, skill_id, doc_id, binding_scope, enabled, priority, created_at）

说明：避免 `payload: dict`，统一 pydantic 校验与文档生成。

---

## 8) 前端计划（契约一致版）

### 8.1 `frontend/src/lib/api.ts`

新增类型：
1. `KbSelectableDoc`
2. `KbBinding`
3. `KbBindingMutationResult`

新增函数（用 `requestJson<T>()`）：
1. `getSelectableKb(skillId): Promise<KbSelectableDoc[]>`
2. `listSkillBindings(skillId): Promise<KbBinding[]>`
3. `bindExistingDoc(...): Promise<KbBindingMutationResult>`
4. `updateKbBinding(...): Promise<KbBindingMutationResult>`
5. `deleteKbBinding(...): Promise<KbBindingMutationResult>`

### 8.2 `frontend/src/app/(admin)/skills/[skillId]/edit/page.tsx`

新增“KB 绑定管理”卡片：
1. 绑定列表（读 `listSkillBindings`）
2. 绑定已有文档（`getSelectableKb` + `bindExistingDoc`）
3. enabled/priority 更新（`updateKbBinding`）
4. 删除绑定（`deleteKbBinding`）

交互要求：
1. mutation 成功后统一刷新 `listSkillBindings`。
2. 失败展示后端错误信息，不静默。

---

## 9) 测试计划（必须通过）

文件：`backend/tests/unit/test_kb_flex_binding.py`

### 9.1 单测项

1. T-K1: selectable 仅返回 `index_status='success'`
2. T-K2: bind 成功（含 enabled/priority）
3. T-K3: 重复绑定触发唯一约束，返回 `already_bound`
4. T-K4: update 归属校验（skill_id 不匹配失败）
5. T-K5: update 生效
6. T-K6: delete 归属校验 + 删除成功
7. T-K7: `_build_binding_scope_filter` 包含 `enabled=TRUE`
8. T-K8: feature flag off -> 404（新端点 + 旧端点都要测）
9. T-K9: 无 admin token -> 403
10. T-K10: `check_kb_readiness` Check3 不统计 disabled 绑定
11. T-K11: strict-mode 预检只统计 enabled 绑定

### 9.2 回归

1. `test_blocked_kb_workflow`
2. `test_phase1_workflow`
3. `test_p0_p1_regressions`

---

## 10) 执行顺序（Claude 按此顺序提交）

1. Commit A：DB 迁移 + kb_service 核心函数 + readiness 修正
2. Commit B：load_skill_version/review_service/skill_service 口径统一
3. Commit C：kb.py 新旧端点改造 + schemas
4. Commit D：前端 api.ts + skill 编辑页 UI
5. Commit E：单测 + 回归修正

每个 commit 后跑对应测试，不要攒到最后。

---

## 11) 验证命令（统一可执行）

```bash
cd backend
.venv/bin/python -m unittest tests.unit.test_kb_flex_binding -v
.venv/bin/python -m unittest tests.unit.test_blocked_kb_workflow tests.unit.test_phase1_workflow tests.unit.test_p0_p1_regressions -v
.venv/bin/python -m unittest discover -s tests/unit -p 'test_*.py'

cd ../frontend
npm run build
```

---

## 12) Go / No-Go

### No-Go（任一命中即禁止合并）

1. 无 DB 唯一索引 `(skill_id, doc_id)`
2. strict-mode 或 readiness 仍可把 disabled 绑定计为有效
3. 旧端点可绕过 feature/admin
4. 旧端点吞掉非重复错误
5. 前后端 mutation 返回类型不一致
6. 测试未覆盖 flag off + admin fail + 归属校验

### Go

1. 所有条目完成
2. 单测与回归通过
3. 前端构建通过
4. 代码评审通过

---

## Claude Review（第三轮，2026-03-01）

总评：方案质量很高，结构清晰、决策明确、覆盖全面。无 P0 阻塞。以下为 P1 注意事项和建议。

### P1：实施细节注意（不阻塞开工，但实施时必须注意）

**1. `check_kb_readiness` Check3 的 enabled 注入位置**

§4.3 Check3 写的是 `JOIN skill_kb_bindings ... AND skb.enabled=TRUE`。
代码实际是 `JOIN skill_kb_bindings skb ON rc.doc_id = skb.doc_id`（第 617 行）。
enabled 条件应加在 **ON 子句** 里（`ON rc.doc_id = skb.doc_id AND skb.enabled = TRUE`），
不能加在 WHERE 里，否则无绑定的文档会被意外过滤。

**2. strict-mode 预检的 CASE WHEN 写法正确**

§5.2 建议 `COUNT(CASE WHEN skb.enabled = TRUE THEN skb.binding_id END)`。
已核实代码（第 974-978 行），当前是 `LEFT JOIN + COUNT(skb.binding_id)`。
如果改成在 JOIN ON 条件加 enabled，则没有绑定的 skill 的 binding_count 仍为 0（正确）。
但 CASE WHEN 写法更安全、语义更清晰，同意 Codex 方案。

**3. 旧端点加 feature flag 的部署风险**

§1.1 + §6.3 要求旧端点也受 `feature_kb_flex_binding` 保护。
但旧端点 `POST /kb-bindings` 当前在 flag=false 时**正常可用**。
加 flag 后，**部署时如果忘记开 flag，现有绑定流程会全部 404**。

**建议（二选一）：**
- A. 接受当前方案，但在部署 checklist 中明确标注"必须同步开启 `FEATURE_KB_FLEX_BINDING=true`"
- B. 旧端点只加 `require_admin`，不加 feature flag（委托 `bind_existing_doc` 已保证唯一约束，风险已消除）

请 Codex 决策。

**4. `schemas/kb.py` 是追加而非新建**

§7 写"文件：`backend/app/schemas/kb.py`"，暗示新建。
实际该文件已存在，内含 `BindKbRequest` 和 `UploadKbMetadata`。
实施时应在现有文件**追加** `BindExistingDocRequest`、`UpdateBindingRequest`、`KbBindingMutationResult`。

### 非阻塞建议

**5. 测试时序优化**

§10 的 Commit E（单测）放在最后。建议：
- Commit A 完成后立即写并跑 T-K1~K7（service 层测试）
- Commit C 完成后跑 T-K8~K11（API 层测试）
这样可以在中间阶段就捕获 bug，不用等到最后。

**6. 验证命令建议与 CLAUDE.md 统一**

§11 用 `cd backend && .venv/bin/python -m unittest tests.unit.xxx`。
CLAUDE.md 约定的是 `source backend/.venv/bin/activate && python3 -m unittest backend.tests.unit.xxx`。
两种都能跑，但为避免实施时命令不一致引起混乱，建议统一。

### 核实清单

| 检查项 | 状态 |
|--------|------|
| DB 迁移去重 + 唯一索引 | ✅ 正确，保留策略合理 |
| `_build_binding_scope_filter` enabled 注入 | ✅ 三分支全覆盖 |
| `list_bound_doc_ids_for_skills` PG 合法 SQL | ✅ 聚合子查询 |
| `check_kb_readiness` 3 处 enabled | ⚠️ Check3 注意 ON vs WHERE |
| `load_skill_version.py` 3 处 | ✅ 正确 |
| `review_service.py` 3+1 处 | ✅ CASE WHEN 写法正确 |
| `skill_service.py` 发布告警 | ✅ 正确（第 949 行） |
| 旧端点统一 | ⚠️ flag 策略需确认部署影响 |
| 新端点 5 个 | ✅ 路由 + admin + flag |
| Schema 文件 | ⚠️ 已存在，追加即可 |
| 前端 `requestJson<T>()` | ✅ 正确风格 |
| 测试 T-K1~K11 | ✅ 覆盖充分 |
| 回归测试列表 | ✅ 3 个现有测试集 |

### 结论

**可以开工。** 需 Codex 对 P1-3（旧端点 flag 策略）给出最终决策后，即可按 §10 顺序实施。

---

## Codex 最终决策（2026-03-01）

基于 Claude 第三轮 review，给出最终执行决策如下：

1. 旧端点 feature flag 策略：**保持原方案不变**  
- 旧端点 `POST /skills/{skill_id}/kb-bindings` 继续受 `feature_kb_flex_binding` + `require_admin` 共同约束。  
- 不接受“旧端点不受 flag”方案，避免出现绕过开关的写入路径。  
- 发布检查项新增：上线前确认 `FEATURE_KB_FLEX_BINDING=true`（如本次发布需要启用该能力）。

2. `check_kb_readiness` Check3 的 `enabled` 条件位置说明修正  
- Claude 注释中“必须加在 ON，不能加在 WHERE”不严谨。  
- 在当前 `INNER JOIN` 语义下，`ON` 与 `WHERE` 等价。  
- 最终要求：实现时统一一种写法并全链路一致（推荐与现有 SQL 风格一致即可）。

3. `schemas/kb.py` 处理方式  
- 该文件是**追加**新 schema，不是新建文件。  
- 保持现有 schema 兼容，不删除已有 `BindKbRequest`/`UploadKbMetadata`。

4. 测试时序优化（采纳）  
- Commit A 后先跑 service 层测试（T-K1~T-K7）。  
- Commit C 后跑 API 层测试（T-K8~T-K11）。  
- 不等待最后一次性发现问题。

---

## 执行状态

本计划现已达到“可直接实施”状态。Claude 可按 §10 提交顺序开始编码。

---

## Codex 严格代码审查回写（PR-K 实装后，2026-03-01）

审查对象分支：`feat/prk-kb-flex-binding`  
审查基线：`origin/main...HEAD`  
当前结论：**不建议直接合并**，需先修复以下 P0/P1。

### P0（阻断）

1. 旧绑定能力在默认配置下被回归性关闭  
- 现状：`POST /skills/{skill_id}/kb-bindings` 已加 `feature_kb_flex_binding` gate；而配置默认 `FEATURE_KB_FLEX_BINDING=false`。  
- 结果：默认环境旧流程直接 404，且现有管理页仍调用该旧端点。  
- 证据：
  - `backend/app/api/v1/kb.py` 第 109 行（旧端点受 flag 保护）
  - `backend/app/core/config.py` 第 210 行（flag 默认 false）
  - `frontend/src/app/(admin)/kb/page.tsx` 第 124 行（仍调用旧端点）
- 修复要求（必须二选一并明确发布策略）：
  - A. 保持旧端点受 flag 保护，但发布前确保环境开启 `FEATURE_KB_FLEX_BINDING=true`。
  - B. 旧端点仅受 admin 保护，不受该 flag 保护（降低回归风险）。

### P1（高优先级）

1. 前端未打通 admin token，PR-K 新旧端点在鉴权开启时不可用  
- 现状：后端所有绑定管理端点都依赖 `require_admin`（`X-Admin-Token`），但前端 KB API 调用未传 token。  
- 结果：配置 `ADMIN_TOKEN` 后，相关请求会统一 403。  
- 证据：
  - `backend/app/api/v1/kb.py` 第 114/143/152/162/184/204 行
  - `frontend/src/lib/api.ts` 第 373-380 行（`requestJson` 无统一 admin header 注入）
  - `frontend/src/lib/api.ts` 第 628-711 行（KB 相关 API 无 token 参数）
- 修复要求：
  - 为 KB 管理 API 增加 `adminToken?: string` 参数并注入 `X-Admin-Token`。
  - 或在 `requestJson` 提供可控的 admin header 注入机制（仅管理页使用，避免全局污染）。
  - 技能编辑页和 KB 管理页都要连通同一 token 来源（如 localStorage）。

2. `bind_existing_doc` 的重复冲突判定依赖异常字符串，鲁棒性不足  
- 现状：通过 `"unique"/"duplicate"` 文本匹配识别唯一冲突。  
- 风险：不同驱动/报错格式下可能误判。  
- 证据：`backend/app/services/kb_service.py` 第 915-919 行。  
- 修复要求：
  - 优先使用 `psycopg.errors.UniqueViolation`（或 SQLSTATE `23505`）做精确判定；
  - 仅在无法获取类型时再使用字符串兜底。

### P2（建议修复）

1. 技能编辑页吞掉绑定列表加载错误，导致“假空数据”  
- 现状：`listSkillBindings(skillId).then(setBindings).catch(() => {})`。  
- 风险：403/404/500 被静默，页面显示“暂无绑定”，不利排障。  
- 证据：`frontend/src/app/(admin)/skills/[skillId]/edit/page.tsx` 第 138 行。  
- 修复要求：至少展示一次 warning/error message，并区分“功能未开启”和“鉴权失败”。

### 验证记录（本轮）

1. 前端构建：通过  
- 命令：`npm --prefix frontend run build`

2. 后端单测：当前机器缺少 `fastapi` 导致 API 模块导入相关测试报错  
- 命令：`python3 -m unittest backend.tests.unit.test_kb_flex_binding backend.tests.unit.test_p0_p1_regressions -v`
- 结果：大部分服务层测试通过；`TestApiAdminAuth` 与 `TestApiFeatureFlag` 因 `ModuleNotFoundError: fastapi` 未能在当前环境完成。

### 允许合并的门槛（Go/No-Go）

满足以下条件后再合并：
1. P0 问题完成修复并明确发布策略（特别是 flag 默认值与旧流程兼容策略）。
2. P1-1 admin token 调用链打通（前后端联调验证）。
3. P1-2 唯一冲突判定改为结构化异常。
4. 至少完成一次本地或 CI 的后端完整测试（含 API 相关测试环境）。

---

## Codex 二次严格审查回写（Claude 修复后，2026-03-01）

审查对象提交：`cf484bd fix(prk): address Codex code review P0/P1/P2 findings`  
当前结论：**仍不建议直接合并**，存在 1 个 P1 未闭环问题，另有 3 个 P2 建议修复。

### P1（仍阻断本轮合并）

1. `/kb` 管理页绑定链路仍未携带 admin token，旧端点调用仍会 403  
- 现状：后端旧端点 `POST /skills/{skill_id}/kb-bindings` 已要求 `require_admin`；但 `/kb` 页仍调用不带 token 的 `bindKbDocuments`。  
- 证据：
  - `backend/app/api/v1/kb.py` 第 109/114 行
  - `frontend/src/lib/api.ts` 第 628-635 行（`bindKbDocuments` 无 `X-Admin-Token`）
  - `frontend/src/app/(admin)/kb/page.tsx` 第 124 行（直接调用 `bindKbDocuments`）
- 修复要求：
  - 给 `bindKbDocuments` 增加 `adminToken` 参数并注入 `X-Admin-Token`；
  - `/kb` 页与技能编辑页使用同一 token 来源（`localStorage.admin_token`）；
  - 补一个最小单测/联调用例覆盖 `/kb` 页绑定成功路径。

### P2（建议本轮一并修）

1. 唯一冲突“结构化判定”仍不彻底  
- 现状：新增了 `IntegrityError` 判断，但当前执行链主要是 psycopg 直连，仍可能落回字符串匹配。  
- 证据：`backend/app/services/kb_service.py` 第 915-923 行。  
- 建议：增加 `psycopg.errors.UniqueViolation`（或 SQLSTATE `23505`）判定，再保留字符串兜底。

2. 鉴权失败提示分支匹配条件不稳  
- 现状：前端通过 `/403|401/` 匹配 `err.message` 判断鉴权失败；但后端常见文案为 `missing admin token` / `invalid admin token`，不含状态码。  
- 证据：`frontend/src/app/(admin)/skills/[skillId]/edit/page.tsx` 第 147-149 行。  
- 建议：改为匹配文案关键字（`admin token` / `missing` / `invalid`）或在 API 层携带状态码。

3. `FEATURE_KB_FLEX_BINDING` 默认值改为 `true`，与“默认 OFF”约定发生偏移  
- 现状：`feature_kb_flex_binding` 默认值已改为 `"true"`。  
- 证据：`backend/app/core/config.py` 第 210 行。  
- 建议：团队明确一次正式决策并同步文档：  
  - 若坚持默认 ON：更新 feature-flag 设计文档与测试命名；  
  - 若坚持默认 OFF：回退默认值并保留发布检查项。

### 本轮验证记录

1. 后端单测通过（含相关回归）  
- 命令：`backend/.venv/bin/python -m unittest backend.tests.unit.test_dual_skill_model backend.tests.unit.test_kb_flex_binding backend.tests.unit.test_p0_p1_regressions -v`  
- 结果：`Ran 47 tests ... OK`

2. 前端构建通过  
- 命令：`npm --prefix frontend run build`  
- 结果：build success（skills edit / kb 页面均通过编译）

### 本轮 Go/No-Go

`No-Go`（先修 P1）。  
修完 `/kb` 页 admin token 闭环后，可进入下一轮快速复审。
