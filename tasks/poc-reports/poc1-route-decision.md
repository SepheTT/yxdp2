# PoC-1：Route Decision 报告

> 日期：2026-05-08
> 验证 v2 P0-1：runtime_adapter 在 LangGraph 入口阶段的可用性
> 数据来源：Explore agent 扫码核对，每条带 file:line

## §0 codex 二轮修正记录（2026-05-08）

codex 实测代码后，主体结论成立，但路径 (c) 估时不可依赖：

### 修正 1：路径 (c) "+8 行最低风险" 不能依赖

PoC-1 §3 推荐路径 (c) 估时 +8 行——**只算了 state.py + create_run API 处的注入**。codex 核对发现还需修：

- `_resolve_selected_skill_snapshots`（review_service.py:1567-1615）只冻结 `capability_type` / `review_type`，**不冻结 runtime_adapter**
- `_build_workflow_state`（review_service.py:2437-2475）从 review_runs / selected_skills_json 重建状态时也无 adapter
- 重跑（retry / replay）时若不补这两处，`runtime_adapter` 无法稳定还原 → graph 启动后 `runtime_adapter` 字段为空

### 修正 2：路径 (c) 实际触面修订（与综合 §3.3 9 项口径对齐）

| # | 文件 | 行号 | 改动 |
|---|---|---|---|
| 1 | state.py | 25 | 加 `runtime_adapter: str` 字段（PoC-1 原识别） |
| 2 | review_service.py / skill_run_router_service.py | 创建 GraphState 处 | set runtime_adapter 到 GraphState（PoC-1 原识别，两个文件视为同一项动作的不同代码路径） |
| 3 | **review_service.py** | **1567-1615** | `_resolve_selected_skill_snapshots` 加 runtime_adapter 字段冻结（PoC-1 二轮） |
| 4 | **review_service.py** | **2437-2475** | `_build_workflow_state` 重建时读 runtime_adapter（兼容 retry / replay）（PoC-1 二轮） |

**PoC-1 实际触面 = 4 项独立文件触面**。与综合 §3.3 表中 PoC-1 相关 4 行（state.py / review_service.py 创建处 / review_service.py:1567 / review_service.py:2437）一致。

**配套实施约束（不计入触面表，但必须随触面 3、4 一起落地）**：
- `selected_skills_json` schema 字段定义补 runtime_adapter（PoC-1 二轮 schema 项）
- 历史数据兼容：已存在的 review_runs 行的 selected_skills_json 缺 runtime_adapter，需 fallback 到 skill_versions 表查询

### 修正 3：估时修订

PoC-1 §3 路径 (c) 风险评级 **低**（+8 行）→ 修正为**低-中**（含 retry / replay 兼容 + 历史数据 fallback，**实际半天到 1 天**）。

仍是三条路径中风险最低的，但不能算"+8 行小改动"。v3 §5.1 估时应明确含两处快照重建的同步修订。

### 修正 4：review_runs 表无 runtime_adapter 列的影响

PoC-1 §1.4 提到 review_runs 无 runtime_adapter 列。codex 核对：这本身**未必致命**（runtime_adapter 可从 selected_skills_json 重建），但**重跑时可稳定还原 adapter** 不成立——除非快照或状态来源补足（即修正 2 中两处）。

---

## §1 关键事实（V0/V1/V2 都没核到的）

### 1.1 GraphState 字段（state.py:14-95）

GraphState 共 47 字段，**不含 `runtime_adapter` / `runtime_metadata`**。
仅有相关字段：
- `runtime_options: dict[str, Any]`（line 25）—— v3 可借此通道传递

### 1.2 节点顺序（workflow.py:321-327）

```
ingest_case → parse_pdf → chunk_and_index → extract_patient_facts
→ extract_clinical_facts_v1 → load_skill_version → ...
```

**ingest_case 早于 load_skill_version 5 步**。中间 4 个节点（parse_pdf / chunk_and_index / extract_patient_facts / extract_clinical_facts_v1）都假定 PDF case 形态，无 runtime_adapter 读取需求。

### 1.3 load_skill_version 的 skill_meta_bundle（load_skill_version.py:811-825）

写入字段：skill_id / skill_code / skill_version_id / validation_result / bound_doc_count / row_source / actionable_rule_count / artifact_rule_count / skill_scope / capability_type / output_object_types / contract_metadata

**没有 runtime_adapter**！这一点修正了 v2 §5.2 触面清单的隐含假设。

### 1.4 review_run 创建（review_service.py:1567-1615）

`_resolve_selected_skill_snapshots()` 冻结 selected_skills_json 时**不冻结 runtime_adapter**。
review_runs 表（database_pg.py:620-663）有 `runtime_options_json` 但**无 runtime_adapter 列**。
general_runs 表（database_pg.py:1450-1509）也无该列。

### 1.5 skill_run_router 路由阶段（skill_run_router_service.py:91-131）

路由前从 `skill_versions.runtime_adapter` 列读取（line 100-104, 120）—— **此时确实能拿到**。问题是路由完成后才进入 graph，graph 入口已不知道。

## §2 验证 P0-1：v2 设计能否成立？

**P0-1 完全成立**。v2 §5.1 的 `route_input_kind` 节点要按 `runtime_adapter` 分流，但当前 GraphState 无该字段——graph 入口拿不到。

如果 v3 想保留"在 graph 入口分流"的设计，必须先解决 runtime_adapter 在 GraphState 的可用性。

## §3 三条路径评估（**已应用 §0 修正 1-3**）

| 路径 | 改动文件 | 实际改动 | 风险 |
|---|---|---|---|
| (a) 前移 load_skill_version | workflow.py | +12 行 | **高**：跳过文档解析；review_types 初始化依赖前序步骤 |
| (b) runtime_options_json 冻结 | review_service.py + workflow.py | +15 行 | **中**：路径间接，依赖 selected_skills 已确定 |
| (c) GraphState 加字段 | state.py + review_service.py（4 处）+ create_run API + selected_skills_json schema | **~半天到 1 天**（含 retry/replay 兼容 + 历史数据 fallback） | **低-中**：原 GraphState 加字段简单，但 `_resolve_selected_skill_snapshots` / `_build_workflow_state` 同步修订是必须的（§0 修正 2） |

## §4 推荐路径：(c) GraphState 加 runtime_adapter 字段

### 4.1 具体改动（**已应用 §0 修正 2**）

**`state.py:25` 后追加**：
```python
runtime_adapter: str  # 创建 run 时注入，graph 入口分流依据
```

**review_service.py 创建 GraphState 时**：从 skill_versions 查询的 runtime_adapter 直接 set 进去（路由阶段已查过，但仍需为 retry/replay 路径预留 fallback 查询）。

**review_service.py:1567-1615 `_resolve_selected_skill_snapshots`**：增加 runtime_adapter 字段冻结到 selected_skills_json。

**review_service.py:2437-2475 `_build_workflow_state`**：从 selected_skills_json 重建 GraphState 时读 runtime_adapter；缺失时 fallback 到 skill_versions 查询。

**selected_skills_json schema**：字段定义补 runtime_adapter。

**历史数据兼容**：已存在的 review_runs 行 selected_skills_json 缺 runtime_adapter，重跑时走 fallback 路径。

**`route_input_kind` conditional edge**：在 ingest_case 之后读 `state.get("runtime_adapter")`，按值分支：
- `clinical_case` / `clinical_event` → parse_pdf 路径
- `clinical_table_batch` → parse_table 路径

### 4.2 为什么 (c) 比 (b) 好

(b) 走 runtime_options_json 看似更"通用"，但：
- 需要在多处冻结/读取（review_service 写、ingest_case 读）
- 与现有 runtime_options 语义混杂（其内含 stream / safe_mode / case_name / debug_override 等运行时选项，不是路由决策字段）
- 增加未来 schema 演进的歧义

(c) 显式 GraphState 字段：
- 路由决策字段独立、可读、有类型
- 与 case_id / review_types 等"初始化注入字段"一致
- 语义最清晰，但**需要补 retry/replay 兼容**（§0 修正 2）；不再算"+8 行小改动"，实际半天到 1 天

## §5 对 v3 的影响（**已应用 §0 修正 1-3**）

### 必须修订的章节

- **v3 §5.1**：`route_input_kind` 实现路径明确为路径 (c)。删除"reasoning_mode = batch_table"残留语义。
- **v3 §5.2 触面清单**（与综合 §3.3 PoC-1 4 项对齐）：
  - `state.py:25` 加 `runtime_adapter: str` 字段
  - `review_service.py` / `skill_run_router_service.py` 创建 GraphState 处注入 runtime_adapter（合并算 1 项独立触面）
  - **`review_service.py:1567-1615` `_resolve_selected_skill_snapshots` 冻结 runtime_adapter**（PoC-1 二轮 / 必须）
  - **`review_service.py:2437-2475` `_build_workflow_state` 重建时读 runtime_adapter（含 retry/replay 兼容）**（PoC-1 二轮 / 必须）
  - **`selected_skills_json` schema 加 runtime_adapter 字段 + 历史数据 fallback**（PoC-1 二轮 schema 项的实施约束，与上两项绑定，非独立触面）
- **v3 §13 评审重点**：删 "load_skill_version 前移"风险条目，改为：
  - GraphState 字段添加是否影响所有 graph 测试 fixture
  - 历史 review_runs 数据缺 runtime_adapter 时 retry 行为是否符合预期

### 不需要的改动

- 不需要前移 load_skill_version（路径 a 弃用）
- 不需要新加 runtime_options_json 子字段（路径 b 弃用）
- 不需要新加 review_runs / general_runs 表列

## §6 残留疑问（需要 PoC-2 / PoC-3 进一步确认）

- runtime_adapter 在路由前能拿到，但具体路由失败时回退路径如何？skill_versions 行删除/未发布时是否有 fallback runtime_adapter？
- 现有所有 graph 测试 fixture 是否需要补 `runtime_adapter` 字段？
