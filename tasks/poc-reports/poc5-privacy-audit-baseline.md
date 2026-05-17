# PoC-5：Privacy / Audit Baseline 报告

> 日期：2026-05-08
> 验证 v2 P1-5：现有审计 / 隐私 / 数据保留基础设施 baseline
> 数据来源：Explore agent 扫描

## §0 codex 二轮修正记录（2026-05-08）

codex 实测后，PoC-5 主体事实成立，但 audit_service.py 的角色判断需要修正。

### 修正 1：audit_service.py 是查询服务，不是通用写入器

PoC-5 §1.1 写"audit_service.py ✓ 存在"——成立，但**角色判定不准**。codex 实测：

- `backend/app/services/audit_service.py:31-86` 主要是**审计查询 / 列表服务**（`list_audits` / `get_audit_detail` 等读取型方法）
- **真正写 audit_runs 的是 graph 节点 `audit_persist`**（audit_persist.py:48-75）—— 已确认
- **没有"通用操作审计写入器"**（即"非 graph 路径的操作日志写入"）

### 修正 2：v3 §5.10 D.10.1 修订

PoC-5 §2.2 D.10.1 写"`audit_log_service.py` 新建（复用 audit_service.py 核心逻辑，独立操作日志服务）"——**复用** 字眼不准。修正为：

- 新建 `backend/app/services/operation_audit_log_service.py`：**独立**操作审计写入器
- 现有 `audit_service.py` 仅作为读取层（list / detail 查询），**不能被复用为写入端**
- 新增 `operation_audit_log` 表（独立于 audit_runs）：`audit_id / actor_user_id / action_type / target_kind / target_id / outcome / created_at / metadata_json`
- 写入端：上传 / 创建 run / 导出 / 替换 skill 这 4 类操作必须调 `write_operation_audit()` 写入

工作量从"扩展 audit_service" 改为"新建 operation_audit_log_service + 表 + 写入路径接入"，**估时 +0.5 天**（D.10.1 从 1 天 → 1.5 天）。

### 修正 3：其他事实成立 ✓

- audit_runs 缺 actor / user_id / action_type 字段（database_pg.py:986-1005）✓
- tasks/golden-cases/ 不在 .gitignore（.gitignore:47-55 实际忽略 storage/upload 一类）✓
- ROLE_HIERARCHY = `{viewer:0, member:1, admin:2}`（backend/app/api/deps.py:190-204）✓

---

## §1 关键代码事实（颠覆 v2 / reviewer 双方假设）

### 1.1 审计基础设施部分存在（**已应用 §0 修正 1**）

**reviewer 的"audit_log_service.py 不存在"判断的精确判定**：
- `backend/app/services/audit_service.py` 存在，但**仅是审计查询/列表服务**（`list_audits` / `get_audit_detail` 等读取型方法，audit_service.py:31-86）—— **不是通用操作审计写入器**
- 真正写 `audit_runs` 表的是 graph 节点 `audit_persist`（audit_persist.py:48-75）—— **仅在 graph 路径触发**
- **缺通用操作审计写入端**（非 graph 路径的 upload / export / replace 操作日志）—— 这是 v3 §5.10 真正缺口

`audit_runs` 表完整字段（database_pg.py）：
```
audit_id, run_id (→ review_runs.run_id), 
skill_version_bundle_json, kb_snapshot_id,
model_name, model_version, prompt_hash,
retrieval_trace_json, final_report_hash,
insufficient_judgement_count, evidence_link_rate,
error_type, evidence_status_breakdown_json,
config_version, created_at
```

**关键缺口**：表中**无 `actor` / `user_id` / 操作类型**字段——只记录 run 结果维度，不是"谁做了什么"操作日志。

### 1.2 隐私脱敏现状

- `patient_id_masked`：用户**输入字段**（review_service.py:109），不是系统强制脱敏
- API 响应再次 pop（review_service.py:207）：API 中移除该字段返回前端
- **无现成 desensitize helper**：grep 未找到 `mask_*` / `desensitize_*` / `redact_*` 工具函数
- 脱敏仅在请求解析层做（用户先脱敏好再上传）

### 1.3 数据保留 / 清理框架

**已有部分**：
- arq 任务框架在用：`worker.py` + `scheduler_main.py`
- `purge_llm_call_audit_retention_job`：chat_session / general_run **≥18 个月** 删除；admin_test / sandbox **≥6 个月** 删除
- `janitor_cleanup_stale_review_runs`：清理僵尸 review_runs
- `cleanup_stale_uploads`：启动时清理 >1h 的 .part 文件 + orphan finalized files

**缺口**：
- review_runs / cases **无保留策略**（只清理"僵尸"，不清理"过期"）
- 失败的 parse 临时文件无明确清理机制
- 导出文件（GET /export）**无审计追踪**

### 1.4 上传权限 ✓ 存在

`POST /api/v1/files`（files.py:52）：检查 `require_role("member")` ✓

ROLE_HIERARCHY（backend/app/api/deps.py）：
```
viewer: 0
member: 1
admin: 2
```

PHI 访问控制：`case_processing_inspector_service._can_view_raw_phi()` —— 仅 owner / admin 可见原文。

### 1.5 金标集存储

- `tasks/golden-cases/` 存在（含 phase0 子目录）
- 根 `.gitignore` **不忽略 tasks/**（可被 git 追踪）
- 现有 fixture：`backend/tests/fixtures/` 是合成数据（PHI-safe）

## §2 v3 §5.10 起点修订

### 2.1 不能照搬 v2 §5.10 的"约 3 天"估时

v2 §5.10 假设需要从 0 起。事实是：
- 审计：现有 audit_persist + audit_runs 是**结果级审计**（run 维度），需要**扩展为操作级日志**（user × action × time × target × outcome）
- 脱敏：从 0 写 helper，但要在 patient_id / patient_name / 表格行 raw_value 多处接入
- 保留：现有 arq 框架可复用，加 review_runs retention job
- 上传：现有 require_role("member") 已是基线，补 owner_user_id 写入即可

### 2.2 v3 §5.10 实施建议（修订估时：4-5 天）

**Phase D.10.1**（1.5 天，**已应用 §0 修正 2**）：审计扩展
- `backend/app/services/operation_audit_log_service.py` **新建**（独立操作审计写入器，**不复用 audit_service.py**——后者仅查询）
- 新表 `operation_audit_log`：`audit_id / actor_user_id / action_type / target_kind / target_id / outcome / created_at / metadata_json`
- 上传 / 创建 run / 导出 / 替换 skill 这 4 类操作必须调 `write_operation_audit()` 写入
- 现有 `audit_service.py` 仍作为读取层（list / detail 查询），新写入端独立

**Phase D.10.2**（1 天）：脱敏 helper
- `backend/app/services/privacy_desensitize.py` 新建
- 函数：`mask_patient_id` / `mask_name` / `mask_address` / `mask_id_card`
- 接入点：表格批量点评的 cell_value 中识别到 PHI 字段时强制脱敏；UI 展示前再脱敏一遍
- 失败 parse 文件清理：复用 cleanup_stale_uploads 模式扩展

**Phase D.10.3**（1 天）：数据保留
- arq 任务：`purge_review_runs_retention_job`（建议 24 个月）
- 失败 parse_table 临时文件 24h 清理
- 导出文件审计：GET /export 写 operation_audit_log

**Phase D.10.4**（1-2 天）：金标集存储 + 测试
- 决定：`tasks/golden-cases/ppi-table-batch-v1/` 必须**全部去标识化**才允许 git-track
- 添加 `.gitignore` 规则：`tasks/golden-cases/raw/`（原始数据，不入库）
- `tasks/golden-cases/desensitized/`（脱敏后数据，git-tracked）
- 测试覆盖：upload → mask → run → audit → export 端到端

### 2.3 金标集存储推荐：选项 4 修订版

```
tasks/golden-cases/
├── ppi-table-batch-v1/
│   ├── desensitized/         # git-tracked，脱敏数据
│   │   ├── golden_set.json
│   │   └── README.md
│   └── raw/                  # .gitignore，原始 PHI 不入库
│       └── (本地，由用户管理)
```

`.gitignore` 加：
```
tasks/golden-cases/*/raw/
```

去标识化使用 §2.2 Phase D.10.2 的 mask_* helper，由用户产品负责人在标注前 mask 一次。

## §3 对 v3 的影响

### 必须修订的章节

- **v3 §5.10**：估时 3 天 → 4-5 天，明列 D.10.1 / D.10.2 / D.10.3 / D.10.4
- **v3 §5.10**：分两层处理（**已应用 §0 修正 1-2**）：
  - **写入端 audit_service 不可复用**——`audit_service.py:31-86` 仅是查询/列表服务，必须**新建** `operation_audit_log_service.py` 写入端
  - **arq 框架可复用**——现有 `purge_llm_call_audit_retention_job` 模式可扩展到 `purge_review_runs_retention_job` 等清理任务（仅这一项算"扩展现有"）
  - **patient_id_masked 脱敏**——必须新建 `privacy_desensitize.py` helper，现无脱敏函数
- **v3 §8.1 金标集**：
  - 必须先去标识化（用 mask_* helper 处理 patient_id / name 等 PHI 字段）
  - 存储路径：`tasks/golden-cases/ppi-table-batch-v1/desensitized/`
  - 原始数据 .gitignore 不入库

### 必须新增的章节内容

- **v3 §13 评审重点**：补 "金标集去标识化是否覆盖所有 PHI 字段类型"
- **v3 §12 默认假设**：补 "金标集 git 入库前必须去标识化"

## §4 残留疑问

- audit_persist 节点的现有 audit_runs 表是否够支撑导出审计？还是必须新建 operation_audit_log？需要 PoC-2 / PoC-4 完成后做 design review
- 现有 ROLE_HIERARCHY 中"member" 是否细分（如 reviewer / pharmacist / admin）？查 backend/app/api/deps.py 完整定义
- `_can_view_raw_phi` 的 owner 判定逻辑（review_run 的 owner 字段确切位置）
