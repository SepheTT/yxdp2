# PoC-3：Case Input Contract 报告

> 日期：2026-05-08
> 验证 v2 P0-2：clinical_table_batch 走 case scope 是否被现有输入校验阻断
> 数据来源：Explore agent + 二次精校（agent 对 5 种形态的部分判断需校正）

## §0 codex 二轮修正记录（2026-05-08）

codex 实测后，5 种形态判断里 **a / c / d 全部需要改判**，且 PoC-3 漏了关键触面。

### 修正 1：5 种形态实际结果（重新精确判定）

| # | 形态 | PoC-3 原判断 | codex 修正 | 证据 |
|---|---|---|---|---|
| a | case + `input_files=[xlsx_id]`，无 case_id | ✓ 通过 | **半通过**：`_validate_case_request` 校验通过；但进入 graph 后 `parse_pdf` 把 xlsx 当 PDF 解析失败 | parse_pdf.py:21-41 |
| b | case + `table_ids`，无 input_files / case_id | ✗ 422 | ✓ 422 成立 | skill_run_router_service.py:304-314 |
| c | case + table_ids + input_files | ✓ 通过但 table_ids 被忽略 | **错**：table_ids 实际进入 `runtime_options.data_source_scope`；后续 `case_runner_resource_service` 会解析 | skill_run_router_service.py:344-370 + case_runner_resource_service.py:262-293, 413-438 |
| d | general + table_ids | ✓ 通过 | **错**：general 仍要求 `input_text` / `general_input` | skill_run_router_service.py:260-265 |
| e | general + input_files | (PoC-3 不明) | 不是因 file 被拒，而是缺 general 输入失败 | skill_run_router_service.py:260-265 |

### 修正 2：PoC-3 漏关键触面

v3 §5.2 触面清单必须补加：

| 文件 | 行号 | 漏点 |
|---|---|---|
| `backend/app/graph/nodes/ingest_case.py` | 11-20 | `REVIEW_TYPE_SET` 白名单——新 review_type（`clinical_table_batch_review`）会被这里挡住 |
| `backend/app/graph/nodes/parse_pdf.py` | 21-41 | parse_pdf 对 xlsx 文件的现有失败路径——必须在 route_input_kind 之前阻断或绕过 |

### 修正 3：现有 case_runner_resource_service 已解析 table_ids（积极发现）

`case_runner_resource_service.py:262-293, 413-438` 实测：case scope 在 runtime_options.data_source_scope.table_ids 里收到的 table_ids **会被现有代码解析**——这是 v2 / PoC-3 都没意识到的"积极复用点"。

意味着 v3 §5 实施时不需要从 0 写"case + table_ids 解析"，可以**复用 case_runner_resource_service**。但仍需补：
- _validate_case_request 让 table_ids 满足"二选一"约束
- ingest_case 让 state["files"] 空时不 blocked
- parse_pdf 跳过非 PDF 文件（或 route_input_kind 在更早阻断）

### 修正 4：方向 A 触面实际增加

v2 §5.2 触面清单从 PoC-3 §3 给的"3 处"修订为：

| 文件 | 行号 | 改动 |
|---|---|---|
| skill_run_router_service.py | 304-314 | _validate_case_request 加 table_ids 分支（保留） |
| ingest_case.py | 39-42 | files 校验加 table_ids 分支（保留） |
| skill_run_router_service.py | ~432 | _build_case_review_request 处理 table-only input（保留） |
| **ingest_case.py** | **11-20** | **新增**：REVIEW_TYPE_SET 加 `clinical_table_batch_review` |
| **parse_pdf.py** | **21-41** | **新增**：识别 xlsx 文件类型，跳过或抛 blocked |

实际触面 **5 处**，不是 PoC-3 §3 写的 3 处。

---

## §1 关键代码事实

### 1.1 _validate_case_request 完整逻辑（skill_run_router_service.py:304-314）

```python
def _validate_case_request(payload: SkillRunCreateRequest) -> None:
    if not str(payload.case_id or "").strip() and not payload.input_files:
        raise SkillRunRouteError(422, "case scope 的 /skill-runs 请求必须提供 case_id 或 input_files")
    if str(payload.case_id or "").strip() and payload.input_files:
        raise SkillRunRouteError(422, "已有 case_id 时请不要再传 input_files")
```

校验只看两件事：
- 缺少 `case_id` **且** 缺少 `input_files` → 422
- 同时有 `case_id` **和** `input_files` → 422
- **`data_source_scope.table_ids` 完全不参与该校验**

### 1.2 ingest_case 节点的 files 校验（ingest_case.py:39-42）

```python
if not state.get("files"):
    flags["blocked"] = True
    errors.append({"node": "ingest_case", "message": "missing uploaded files"})
```

**state["files"] 必须非空**——空则 blocked，进入 finalize。无"仅 table_ids，没有 files"的合法路径。

### 1.3 SkillRunCreateRequest schema（skill_runs.py:28-38）

- `case_id`: Optional[str]
- `input_files`: list[str]（默认空）
- `data_source_scope`: SkillRunDataSourceScope（含 `table_ids: list[str]`）
- `general_input`: dict
- **schema 不强制互斥**——互斥由 _validate_case_request 运行时检查

## §2 5 种请求形态实测结果（**已应用 §0 修正 1**）

| # | 形态 | _validate_case_request | 进入 graph 后 | 整体可达 |
|---|---|---|---|---|
| a | case + `input_files=[xlsx_id]`，无 case_id | ✓ 通过 | ✗ `parse_pdf.py:21-41` 把 xlsx 当 PDF 解析失败 | **半通过**：校验 OK 但 graph 失败 |
| b | case + `table_ids=[t1,t2]`，无 input_files，无 case_id | ✗ **422** | - | ✗ **v2 期望路径，当前不通** |
| c | case + table_ids + input_files，无 case_id | ✓ 通过 | table_ids 实际进入 `runtime_options.data_source_scope`（skill_run_router_service.py:344）；`case_runner_resource_service.py:413` 已解析 | ✓ table_ids **不被忽略**，是积极复用点 |
| d | general + table_ids（无 input_text / general_input） | ✗ 拒绝 | - | ✗ general 仍要求 `input_text` / `general_input`（skill_run_router_service.py:260-265） |
| e | general + input_files（无 input_text / general_input） | ✗ 拒绝 | - | ✗ 不是因 file 被拒，而是缺 general 输入 |

**关键事实**：
- v2 期望的"b 形态"（case + table_ids 无 input_files）**当前 422**——P0-2 完全成立
- **积极发现**：c 形态的 table_ids 已被 `case_runner_resource_service` 解析——v3 实施时不需要从 0 写"case + table_ids 解析层"

## §3 触面清单：让 case 接受 table_ids 输入需要改的精确位置（**已应用 §0 修正 2-4**）

### 方向 A：扩展 case scope 接受 table_ids（v2 选定方向）

| # | 文件 | 行号 | 改动 |
|---|---|---|---|
| 1 | skill_run_router_service.py | 304-314 | `_validate_case_request` 加分支：当 `data_source_scope.table_ids` 非空时，允许 `input_files==[]` |
| 2 | ingest_case.py | 39-42 | files 校验加分支：当 `state["data_source_scope"]["table_ids"]` 非空时，允许 `state["files"]==[]` |
| 3 | skill_run_router_service.py | ~432 (`_build_case_review_request`) | file_ids 来源：原来从 input_files 取，要支持从 table_ids 衍生伪 file 引用 或 直接传空让 graph 处理 |
| **4** | **ingest_case.py** | **11-20** | **REVIEW_TYPE_SET 加 `clinical_table_batch_review`**（PoC-3 二轮 / 必须） |
| **5** | **parse_pdf.py** | **21-41** | **识别 xlsx 文件类型，跳过或抛 blocked**（PoC-3 二轮 / 必须） |

**PoC-3 总触面 5 处**（不是原 PoC-3 写的 3 处）。

**协同（不算 PoC-3 触面）**：GraphState 上下游节点的改造（route_input_kind 走 parse_table 等）属于 PoC-1 graph 章节范围，不重复计入 PoC-3 触面表。

### 方向 A 的连锁影响

PoC-1 已确认必须给 GraphState 加 `runtime_adapter` 字段。配合 PoC-3 的输入校验改造，**两改动协同**：
- create_run API 知道 runtime_adapter（来自 skill_versions.runtime_adapter）
- 当 runtime_adapter == "clinical_table_batch" 时：
  - _validate_case_request 允许 input_files 空 + table_ids 非空
  - 进入 graph 后 ingest_case 允许 state["files"] 空
  - route_input_kind 走 parse_table 路径

## §4 方向 B 评估（P1-1 PoC 对比）

| 维度 | 方向 A（修 case 输入） | 方向 B（走 general scope） |
|---|---|---|
| 输入校验 | 改 3 处 | ✓ 现成 |
| LangGraph 27 节点 | ✓ 保留 | ✗ general 不走 LangGraph |
| evidence_binding 节点 | ✓ 保留（bind_evidence node） | ✗ **不可用**（仅 case path 有） |
| publish_gate | ✓ 保留 | ✗ 现 publish_gate 主要走 chart_qc 域 |
| 5 个 blocked 节点保护 | ✓ 保留 | ✗ general 无 blocked |
| 与 v2 §3.2 黑名单 | 不冲突 | 不冲突（clinical_table_batch 无黑名单标记） |
| 工程量 | 中（3 处输入改动 + GraphState 字段 + 新节点） | 大（要在 general 域实现 evidence binding 等价物） |

**结论**：方向 B 失去 evidence binding 是临床证据约束的硬伤——v2 选方向 A 是对的。

但前提是 PoC-2（cell provenance）能在 case path 上落地。如果 cell provenance 数据模型与现有 retrieve_evidence / bind_evidence 不兼容，方向 A 仍会卡。**PoC-2 是方向 A 真正可行性的最后验证。**

## §5 对 v3 的影响（**已应用 §0 修正 2-4**）

### 必须新增的章节内容

- **v3 §5.2 触面清单补加（实际 5 处）**：
  - `_validate_case_request:304-314` 加 table_ids 分支
  - `ingest_case.py:39-42` 加 table_ids 分支
  - `_build_case_review_request:~432` 处理 table-only input
  - **`ingest_case.py:11-20` REVIEW_TYPE_SET 加 `clinical_table_batch_review`**（PoC-3 二轮）
  - **`parse_pdf.py:21-41` 识别 xlsx 文件类型，跳过或抛 blocked**（PoC-3 二轮）
- **v3 §5.1 协同 PoC-1**：runtime_adapter 注入 GraphState + ingest_case 读取分流的双向闭环
- **v3 §5.4 复用积极发现**：c 形态的 `case_runner_resource_service.py:262-293, 413-438` 已解析 table_ids，不需从 0 写
- **v3 §13 评审重点**：补 "case 输入校验扩展会不会被现有 chart_qc / medication_review 调用路径误命中"

### 必须澄清的语义边界

- 当 `runtime_adapter==clinical_table_batch` 时：
  - input_files 是否仍允许？（如用户既上传 xlsx 又选 table_ids）
  - **建议：互斥**——table batch 模式只接受 table_ids，禁止 input_files（避免 xlsx 进入 case file 语义）

## §6 残留疑问

- 形态 e（general + input_files）的实际校验需要再读 line 204-208，agent 报告不够精确
- _build_case_review_request 在 file_ids 空时下游怎么处理？需要扫一遍其调用方
