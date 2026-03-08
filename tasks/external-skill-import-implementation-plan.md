# 外部通用 Skill 导入与兼容层 — 实施计划

## Context

在 `general_flexible(default | deep_agent)` runtime 已完成的基础上，补齐从 GitHub 导入外部 skill bundle、兼容性扫描、版本固定安装、运行时 bundle 挂载的完整闭环。严格依据 `tasks/external-skill-import-compatibility-plan.md`。

## 当前状态摘要

### 现有 GitHub Importer (`github_import_service.py`)
- `list_skills_in_source()`: 遍历 GitHub tree API，只过滤 `SKILL.md` 文件名
- `preview_skill()`: 下载 SKILL.md，返回 frontmatter + body_preview + resolved_ref
- `import_skill_from_github()`: 下载 SKILL.md → 调 `create_skill_from_markdown()` 自动发布 → 创建 listing (draft)
- 去重: UNIQUE INDEX `(source_repo, source_path) WHERE source_type='github'`

### 现有 DB Schema
- `skill_versions`: 已有 pack_format(native_json|skill_md), skill_md_path, runtime_mode, agent_policy_json, runtime_status, runtime_error_text
- `skill_market_listings`: 已有 version_id, source_repo, source_path, source_ref, extra_meta_json
- `skill_installs`: 已有 installed_version_id, pin_version; UNIQUE(user_id, listing_id)
- **问题**: `installed_version_id` 已存在但从未被执行路径使用

### 现有版本解析（THE BIG PROBLEM）
所有执行路径都用 `ORDER BY created_at DESC LIMIT 1` 取最新 published version:
- `general_task_service.py:184` — Gate 5
- `general_task_service.py:93,480` — LATERAL in list/resolve
- `chat_tools.py:311` — execute_run_skill
- `skill_service.py:544,555,1269` — detail/export
- `review_service.py:882,906,930` — review pipeline (medical, 不改)
- `load_skill_version.py:329,353,377` — graph node (medical, 不改)

### 现有 Runtime
- DockerSandboxSession 挂载: /input:ro (bound files), /work, /output
- 无 /skill mount
- Preflight at publish: docker image inspect + policy validation

---

## Step 1: DB Schema 扩展

**文件**: `backend/app/core/database_pg.py`

**skill_versions 新增列**:
| 列名 | 类型 | 用途 |
|------|------|------|
| `bundle_root_path` | TEXT | bundle 解压后的本地存储路径 |
| `source_ref` | VARCHAR | 版本级不可变 git commit SHA |
| `compatibility_status` | VARCHAR | compatible / compatible_with_warnings / incompatible |
| `compatibility_report_json` | TEXT | 完整兼容性扫描报告 (JSON) |
| `origin_listing_id` | VARCHAR | 创建该版本的 listing ID（导入谱系追溯，NULL 表示 studio 原生版本） |
| `bundle_status` | VARCHAR | staging / ready / import_failed（仅 bundle 版本使用，NULL 表示非 bundle） |

**skill_market_listings 新增列**:
| 列名 | 类型 | 用途 |
|------|------|------|
| `compatibility_status` | VARCHAR | **当前已发布版本** (version_id) 的兼容性状态，始终与 version_id 描述同一对象 |
| `compatibility_report_json` | TEXT | **当前已发布版本** (version_id) 的兼容性报告，始终与 version_id 描述同一对象 |
| `latest_imported_version_id` | VARCHAR | refresh 创建的最新版本 (可能未发布)；与 version_id 分离防止安装漂移 |

**单一语义规则**: listing 级 `compatibility_*` / `source_ref` 等元数据**始终**描述 `listing.version_id` 指向的已发布版本。
最新导入但未发布版本的状态只存在 `skill_versions` 行上，通过 `latest_imported_version_id` JOIN 获取。
`publish_listing()` 成功后同步更新 listing 级元数据到新版本。

**迁移 SQL**:
```sql
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS bundle_root_path TEXT;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_ref VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS compatibility_status VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS compatibility_report_json TEXT;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS origin_listing_id VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS bundle_status VARCHAR;
ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS compatibility_status VARCHAR;
ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS compatibility_report_json TEXT;
ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS latest_imported_version_id VARCHAR;

-- 去重: 归档同一用户同一 skill 的多余 active install（保留最新）
UPDATE skill_installs SET status = 'archived'
WHERE install_id IN (
    SELECT install_id FROM (
        SELECT install_id,
               ROW_NUMBER() OVER (
                   PARTITION BY user_id, installed_skill_id
                   ORDER BY installed_at DESC
               ) AS rn
        FROM skill_installs
        WHERE status = 'active'
    ) ranked WHERE rn > 1
);

-- 唯一性约束: 同一用户对同一 skill 至多一条 active install
CREATE UNIQUE INDEX IF NOT EXISTS uq_installs_user_skill
  ON skill_installs (user_id, installed_skill_id)
  WHERE status = 'active';

-- Backfill: 为旧 GitHub 导入的 version 补上 origin_listing_id
-- 旧 importer 走 create_skill_from_markdown()，版本没有 origin_listing_id，
-- 导致新 install 校验 (origin_listing_id = listing_id) 会判死这些历史记录。
UPDATE skill_versions sv
SET origin_listing_id = l.listing_id
FROM skill_market_listings l
WHERE l.source_type = 'github'
  AND l.skill_id = sv.skill_id
  AND sv.origin_listing_id IS NULL
  AND sv.skill_version_id = l.version_id;
```

**pack_format 扩展**: 新值 `agent_skill_bundle` (应用层校验)

**listing vs version 语义区分** (plan Phase 3):
- version 上的 source_ref / compatibility_* 是不可变快照
- listing 上的 compatibility_* **始终与 listing.version_id 对齐**，描述当前已发布版本
- 最新导入但未发布版本的信息通过 latest_imported_version_id JOIN skill_versions 获取

---

## Step 2: Compatibility Scanner（纯函数模块）

**新文件**: `backend/app/services/compatibility_scanner.py`

### 输出结构 (严格按 plan Phase 2)
```python
@dataclass
class CompatibilityReport:
    status: str                    # compatible | compatible_with_warnings | incompatible
    suggested_runtime_mode: str    # default | deep_agent
    required_capabilities: list[str]
    unsupported_capabilities: list[str]
    required_dependencies: list[str]
    missing_dependencies: list[str]
    network_requirement: bool
    notes: list[str]
    bundle_manifest: dict          # {relative_path: size_bytes}
```

### 核心函数
```python
def scan_bundle(
    skill_md_content: str,
    tree_entries: list[dict],           # [{path, type, size}]
    script_contents: dict[str, str] = {},  # {path: content} for scripts/
) -> CompatibilityReport

def validate_runtime_override(
    suggested: str, requested: str | None
) -> str
    # None → 用 suggested
    # default → deep_agent: 允许（升级，deep_agent 是 default 超集）
    # deep_agent → default: 拒绝 ValueError（降级）
```

### 扫描规则 (严格按 plan Phase 2)

**runtime 建议**:
1. 无 scripts/ + 无 references/ + 无 assets/ + 无明确执行要求 → `default`
2. 无 scripts/ + 有 references/ 或 assets/ → `deep_agent`（default 无法挂载 bundle 资源）
3. 有 scripts/ 或明确要求文件/命令执行 → `deep_agent`

**incompatible 判定**:
- frontmatter 声明联网需求 → incompatible
- 要求运行时安装依赖 → incompatible
- 需要访问绑定文件之外的宿主路径 → incompatible
- 依赖不在当前 runtime image → incompatible
- scripts/ 静态扫描: shebang、import 非白名单包、subprocess/os.system/socket 等危险调用 → incompatible
- execution_profile=medical_strict → incompatible

**compatible_with_warnings**:
- 有 bundle 资源但不影响主执行

**大小限制** (plan Phase 1 — hard reject):
- 单文件 > 10MB → incompatible（硬拒绝，不进入下载）
- bundle 总大小 > 50MB → incompatible（硬拒绝）

**scripts/ 静态扫描** (v1 最小规则，不做完整 AST):
- 检查 shebang 行
- 检查 import 语句中的非白名单包
- 检查 subprocess/os.system/socket 等危险调用

---

## Step 3: Bundle-Aware GitHub Importer

**文件**: `backend/app/services/github_import_service.py`, `backend/app/schemas/github_import.py`

### 3.1 `list_skills_in_source()` 扩展
- 遍历 tree 时，为每个 SKILL.md 所在目录统计同级文件
- 返回新增字段: `is_bundle`, `has_scripts`, `has_references`, `has_assets`, `file_count`

### 3.2 `preview_skill()` 扩展
- 获取目录 tree + 下载 SKILL.md
- 运行 `scan_bundle(script_contents={})` — **tree-only 启发式扫描**，不含脚本内容
- 返回新增: `compatibility_preview` (标注为 preliminary), `is_bundle`, `bundle_summary` (文件树摘要)
- **注意**: preview 阶段的 compatibility 仅为参考，不做准入决策

### 3.3 新函数 `_download_bundle_files()`
```python
def _download_bundle_files(
    owner: str, repo: str, ref: str,
    bundle_prefix: str,
    tree_entries: list[dict],
    dest_dir: Path,
) -> list[dict]:
    """下载 bundle 所有文件到 dest_dir，保留原始目录结构。返回文件清单。"""
```
- 最终路径: `storage_root/bundles/{skill_id}/{version_id}/`（使用预生成的 IDs，在 import 步骤 2 生成）
- 大小校验: 单文件 >10MB 硬拒绝, 总量 >50MB 硬拒绝（在 scan 阶段已检测，下载前再次校验）
- **路径穿越防护** (保留目录结构，不做 basename 扁平化):
  1. 用 `PurePosixPath(rel_path)` 解析每个 entry 的相对路径
  2. 拒绝绝对路径 (`is_absolute()`)
  3. 拒绝含 `..` 的路径 (`'..' in parts`)
  4. `resolved = (dest_dir / rel_path).resolve()` 校验仍在 `dest_dir` 下
  5. `resolved.parent.mkdir(parents=True, exist_ok=True)` 按原始目录树重建
  - 这样 `scripts/run.py`、`references/guideline.pdf` 等层级结构被完整保留
- **DB/文件原子性策略** (两阶段 finalize):
  1. 下载到临时目录: `storage_root/bundles/.tmp/{uuid}/`
  2. DB 事务内 `bundle_root_path` 先写 `.tmp/{uuid}` 路径，`bundle_status='staging'`
  3. DB commit 成功后，执行 `shutil.move(tmp_dir, final_dir)`
  4. rename 成功后，UPDATE `bundle_root_path` 为正式路径，`bundle_status='ready'`（单独短事务）
  5. **rename 失败时**: UPDATE `bundle_status='import_failed'`，该版本不可 publish/install；.tmp 目录留给 janitor
  6. **rename 成功但 DB update 失败时**: 磁盘已有正式目录，DB 仍为 staging + 旧路径。
     此时不删正式目录（数据已完整），由 janitor 恢复：
     - 检测到 `bundle_status='staging'` 且 `final_dir` 已存在 → UPDATE 为 ready + 正式路径
     - 若 final_dir 不存在 → 标记 import_failed
  7. **DB commit 失败时**: `finally` 块中 `shutil.rmtree(tmp_dir, ignore_errors=True)`
  8. 应用启动时 janitor:
     - 清理 `.tmp/` 下无对应 DB 记录的孤儿目录
     - 扫描 `bundle_status='staging'` 超过 1h 的记录:
       - final_dir 存在 → 恢复为 ready（rename 成功但 DB 未更新的情况）
       - final_dir 不存在 → 标记 import_failed
     - 扫描 `runtime_status='pending'` 且 `runtime_mode='deep_agent'` 超过 1h 的记录:
       - 重新触发 preflight → 更新为 ready/failed
       - 覆盖场景: 阶段 C preflight 前进程崩溃，版本永久卡在 pending

### 3.4 `import_skill_from_github()` 重写

**关键红线**: 不走 `create_skill_from_markdown()`，走独立导入链。

```python
def import_skill_from_github(
    conn, *,
    source_id: str,
    skill_path: str,
    pin_ref: Optional[str] = None,
    runtime_mode: Optional[str] = None,    # 新增
    auto_publish: bool = True,             # 新增 (源计划默认 true)
) -> dict:
```

**多阶段流程** (网络 I/O 和 preflight 不在 DB 事务内):

**阶段 A: 预检查 + 下载 (事务外)**
1. 检查 listing 是否已存在 (source_repo+source_path) → 存在则转 refresh 流程
2. **预生成 IDs**: `skill_id=uuid4()`, `version_id=uuid4()`, `listing_id=uuid4()`
3. 下载 SKILL.md + 获取 bundle tree（网络 I/O）
4. medical_strict → 拒绝 ValueError
5. 如果 has_scripts → 下载 scripts/ 内容（网络 I/O）
6. 运行 compatibility scan（纯计算）
7. incompatible → 拒绝 ValueError
8. validate_runtime_override(suggested, requested)
9. 如果 is_bundle → 下载剩余文件到 `.tmp/{version_id}/`（网络 I/O）

**阶段 B: DB 写入 (短事务，始终以 draft 状态入库)**
10. INSERT skill (skill_id=预生成, status='draft')
11. INSERT skill_version (skill_version_id=预生成):
    - pack_format = 'agent_skill_bundle' 或 'skill_md'
    - **仅 is_bundle=true**: bundle_root_path=`.tmp/{version_id}` 路径, bundle_status='staging'
    - **纯 skill_md (is_bundle=false)**: bundle_root_path=NULL, bundle_status=NULL（非 bundle 不参与两阶段 finalize）
    - source_ref, compatibility_status, compatibility_report_json
    - origin_listing_id = 预生成的 listing_id（导入谱系）
    - runtime_mode
    - agent_policy: **服务端默认 + 白名单 merge**（外部来源不可信，不 verbatim trust）:
      ```python
      # 服务端硬编码默认值（不可被外部覆盖）
      IMPORT_POLICY_DEFAULTS = {
          "sandbox_image": "skill-runtime:latest",   # 锁定，不允许外部选择镜像
          "allowed_paths": ["/input", "/work", "/output", "/skill"],  # 锁定
          "allow_code_execution": True if (has_scripts or runtime_mode == "deep_agent") else False,
          # 锁定: deep_agent 始终 True（agent 需要处理 /skill 资源）；default 按 has_scripts 推导
          # 不允许外部 frontmatter 覆盖，防止 deep_agent skill 被设为 false 导致不可执行
      }
      # 允许外部 frontmatter 覆盖的白名单字段（有上限）
      IMPORT_POLICY_OVERRIDABLE = {
          # allow_code_execution 不在可覆盖白名单内（见上方锁定规则）
          "max_steps": (int, 20, 1, 50),        # (type, default, min, max)
          "timeout_seconds": (int, 300, 60, 600),
      }
      ```
      1. 从服务端默认值开始
      2. 若 frontmatter 提供 agent_policy，仅 merge 白名单字段（校验类型+范围）
      3. 忽略白名单外的字段（sandbox_image, allowed_paths 等安全敏感字段不可覆盖）
      4. 合成结果写入 agent_policy_json（preflight 硬依赖 sandbox_image/allow_code_execution/max_steps）
    - **is_published = 0**（始终以未发布状态入库，auto_publish 延后到阶段 C）
    - runtime_status: deep_agent 初始 'pending'；default 模式为 NULL
12. INSERT listing (listing_id=预生成):
    - **status = 'draft'**（始终以 draft 入库）
    - **version_id = NULL**（尚无已发布版本）
    - latest_imported_version_id = 本次创建的 version_id（首次导入即初始化）
    - listing.compatibility_* / source_ref = **NULL**（version_id=NULL，没有已发布版本可描述）

**阶段 C: 后置操作 (事务外)**
13. **若 is_bundle**: 两阶段 finalize — rename .tmp → final，更新 bundle_status='ready'（详见 3.3）
14. **若 runtime_mode='deep_agent'**: preflight → UPDATE runtime_status ready/failed（docker inspect 等不在事务内）
    - 现有 preflight 不要求 bundle，能处理任意 deep_agent version (skill_service.py:1043)
    - skill_md + deep_agent override 也会触发 preflight，不会停在 pending
15. **auto_publish 提升** (仅在阶段 C 全部成功后):
    - 若 auto_publish=true **且** bundle finalize 成功（或非 bundle）**且** preflight 成功（或非 deep_agent）:
      - 调用 `publish_listing()` 完成三件套提升: version.is_published=1, skill.status='published',
        listing.version_id=本版本, listing.status='published', listing.published_at=NOW(),
        listing.compatibility_*/source_ref 同步更新
      - 同时执行 publish_listing 已有的"取消旧 published 版本"逻辑
    - 若 auto_publish=true 但 finalize/preflight 失败:
      - 不提升，三件套保持 draft/unpublished
      - 响应中标注 `auto_publish_failed=true` + 失败原因，管理员可后续手动修复并 publish

**失败语义**: 阶段 A 失败无副作用；阶段 B 失败回滚 DB + 清理 .tmp；阶段 C 失败三件套保持 draft（不会出现"published 但不可用"的裂脑状态），janitor 负责恢复 staging/pending。

**响应**:
```python
{
    "skill_id", "version_id", "listing_id",
    "source_repo", "source_path", "source_ref",
    "compatibility_status",
    "suggested_runtime_mode",   # scan 建议
    "runtime_mode",             # 实际采用
    "pack_format",              # skill_md | agent_skill_bundle
    "is_bundle",
}
```

### 3.5 新函数 `refresh_from_source()`
```python
def refresh_from_source(conn, listing_id: str, *,
                        runtime_mode: Optional[str] = None) -> dict:
```
- 读取 listing 的 source_repo/source_path
- 确定**基准版本**: listing.version_id 指向的已发布版本；若未发布过，用 latest_imported_version_id
- 重新拉取最新 ref → 下载 scripts/ 内容 → 完整 compatibility scan → download 剩余文件
- **runtime_mode 承继规则** (保留人工决策，scan 只负责建议和准入):
  1. runtime_mode 参数未传时，继承基准版本的 runtime_mode
  2. 若新 scan 的 suggested_runtime_mode 与继承/传入值冲突（如继承 default，scan 要求 deep_agent）:
     - runtime_mode 参数已显式传入且合法 → 使用传入值（管理员决策）
     - runtime_mode 参数未传 → refresh **返回 422**，附带 `suggested_runtime_mode` 和冲突原因
  3. 若继承值仍合法 → 沿用
- **agent_policy 承继规则**:
  1. 从服务端默认值重新生成基础 policy
  2. **allow_code_execution 按当前版本状态重算**（不继承旧值）:
     - runtime_mode='deep_agent' → `True`（无论有无 scripts，agent 需要读取 /skill 资源）
     - runtime_mode='default' 且有 scripts/ → `True`
     - runtime_mode='default' 且无 scripts/ → `False`
     - 原因: deep_agent 模式下即使只有 references/assets 也需要代码执行能力来处理文件
  3. 继承基准版本中**其他**白名单可覆盖字段的值（max_steps, timeout_seconds）
  4. 继续做 clamp（范围校验）
  5. 安全锁定字段（sandbox_image, allowed_paths）始终用服务端最新默认值
- 创建新 skill_version（不自动发布，is_published=0，**origin_listing_id=listing_id**）
- **若 runtime_mode='deep_agent'** → 立即 preflight（无论是否 bundle，同导入流程）
- **listing 指针策略** (防止默认安装目标漂移 + 元数据一致性):
  - `listing.version_id` **不变**，仍指向当前已发布的可安装版本
  - `listing.compatibility_status` / `listing.compatibility_report_json` / `listing.source_ref` **不变**，始终与 `listing.version_id` 描述同一对象
  - `listing.latest_imported_version_id` 指向本次 refresh 创建的新版本
  - 新版本的 source_ref / compatibility 信息只存在 **skill_version 行**上（version.source_ref, version.compatibility_*）
  - GET listing detail API 同时返回 `published_version` (=version_id 指向) 和 `latest_imported_version` (=latest_imported_version_id 指向) 两组元数据，由前端分别展示
  - 管理员通过 `POST /listings/{id}/publish` 显式发布后，listing 级元数据同步切换到新版本

### 3.6 schemas 更新 (`github_import.py`)
- `GitHubSkillEntry` +is_bundle, has_scripts, has_references, has_assets, file_count
- `GitHubImportRequest` +runtime_mode: Optional[str], auto_publish: bool = True
- `GitHubImportResult` +compatibility_status, suggested_runtime_mode, runtime_mode, pack_format, is_bundle
- `GitHubPreviewResponse` +compatibility_preview: dict, is_bundle: bool, bundle_summary: dict

---

## Step 4: Skill Service 适配

**文件**: `backend/app/services/skill_service.py`

### 4.1 `publish_version()` 扩展
- 新增前置检查: `compatibility_status == 'incompatible'` → 拒绝发布
- **新增前置检查**: `origin_listing_id IS NOT NULL` → 拒绝，返回 400 "imported bundle 必须通过 POST /listings/{id}/publish 发布"
  - 原因: 通用 publish API 不会同步更新 listing.version_id/status，会导致 version/listing 状态分裂
  - 仅影响外部导入版本；studio 原生版本 (origin_listing_id=NULL) 仍走旧路径
- deep_agent bundle 发布时仍触发 preflight

### 4.2 `_run_deep_agent_preflight()` 扩展
- pack_format='agent_skill_bundle' 时: 检查 bundle_root_path 存在且目录可读

### 4.3 新函数 `publish_listing()`
```python
def publish_listing(conn, listing_id: str, version_id: str = None) -> dict:
    """同步推进 skill+version+listing → published。
    - version_id 未指定时，使用 listing.latest_imported_version_id
    - 校验 (全部必须通过):
      1. version.origin_listing_id = listing_id（导入谱系校验）
      2. version.compatibility_status != 'incompatible'
      3. version.runtime_status = 'ready' (若 deep_agent)
      4. version.bundle_status = 'ready' (若 bundle 版本，排除 staging/import_failed)
    - 成功后 (单事务，顺序执行):
      1. **先取消旧版本**: UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s AND is_published = 1
         - 维护"每个 skill 只有一个 published version"的不变量
         - 现有代码 (skill_service.py:1197, general_task_service.py:184, chat_tools.py:310) 依赖此不变量
      2. version.is_published = 1, skill.status = 'published'
      3. listing.version_id = 本次发布版本
      4. listing.status = 'published'
      5. listing.published_at = NOW()（若为首次发布；已有值则不覆盖，与现有 market_service.py:72,90 行为一致）
      6. listing.compatibility_* / source_ref 同步更新到本次发布版本的值"""
```

### 4.4 新函数 `unpublish_listing()`
```python
def unpublish_listing(conn, listing_id: str) -> dict:
    """listing.status → draft。skill/version 状态不变。"""
```

---

## Step 5: Version Resolution 重构（核心改动）

**新文件**: `backend/app/services/version_resolver.py`

**唯一性约束** (消除多 listing→同 skill 歧义):
```sql
-- 迁移 SQL（Step 1 补充）
CREATE UNIQUE INDEX IF NOT EXISTS uq_installs_user_skill
  ON skill_installs (user_id, installed_skill_id)
  WHERE status = 'active';
```
同一用户对同一 skill 只能有一条 active install。若用户已安装 listing-A 下的 skill-X，
再装 listing-B 下的 skill-X 会被唯一约束拒绝，需先卸载旧的。

```python
def resolve_installed_version(
    conn, skill_id: str, *, user_id: str = "system"
) -> Optional[dict]:
    """从 skill_installs.installed_version_id 解析版本。
    仅用于 general_flexible。

    优先级规则（硬编码，全路径统一）：
    1. 调用者个人安装 (user_id=caller, status='active') → 优先使用
    2. 系统安装 (user_id='system', status='active') → 仅在无个人安装时回退
    3. 都无 → 返回 None

    有了 uq_installs_user_skill 约束，每个优先级至多一条记录，不存在歧义。
    SQL: WHERE installed_skill_id = %s AND user_id IN (%s, 'system')
         AND status = 'active'
         ORDER BY (user_id = %s) DESC LIMIT 1
    """

def resolve_effective_version(
    conn, skill_id: str, *,
    user_id: str = "system",
    execution_profile: str = "medical_strict",
) -> Optional[dict]:
    """统一版本解析入口。
    - general_flexible: 调用 resolve_installed_version()，
      遵守 caller > system 优先级；无安装 → 返回 None（不 fallback latest）
      额外校验: bundle 版本要求 bundle_status='ready'，否则视为不可用返回 None
    - medical_strict: 始终 latest published（不变）"""
```

### 改动点 (仅 general_flexible 路径)

**统一规则**: 所有 install-row 选择路径必须遵守 **caller > system** 优先级，不仅是版本解析，也包括列表/匹配查询中选择哪条 install 行来获取元数据。

| 位置 | 当前逻辑 | 改为 |
|------|----------|------|
| `general_task_service.py:184` Gate 5 | `ORDER BY created_at DESC LIMIT 1` | `resolve_effective_version(user_id=caller)` |
| `general_task_service.py:93` LATERAL in list_general_skills | 同上 | JOIN skill_installs WHERE user_id IN (caller, 'system') AND status='active' ORDER BY (user_id=caller) DESC LIMIT 1，再从 installed_version_id 取版本 |
| `general_task_service.py:480` LATERAL in _resolve_general_skill | 同上 | 同上述 caller > system install-row 选择 |
| `chat_tools.py:311` execute_run_skill | 同上 | `resolve_effective_version(user_id=caller)` |
| `chat_tools.py` LATERAL | 同上 | 同上述 caller > system install-row 选择 |
| `chat_tools.py:195` execute_list_skills → skill_service.list_skills() | 枚举所有 published skills（不看 install） | **改为**: 对 general_flexible profile，改用 `list_general_skills()` 或单独查询 `skill_installs` 只返回已安装技能；未安装技能不出现在列表中 |
| `skill_service.py:481` list_skills() | 基于 latest published version | **不改** (仅供 medical_strict/admin 使用)；general_flexible 的 list 路径走上面的 install-aware 查询 |

**关键**: LATERAL 子查询不只是取 version，还决定了 UI 展示的 install 元数据（pin_version、installed_at 等）。install-row 选择和版本解析必须指向同一条记录，避免元数据/执行版本不一致。

**不改**: `review_service.py`, `load_skill_version.py` — medical_strict 路径完全不动
**不改**: `skill_service.list_skills()` — 保留原语义，仅供 medical_strict/admin 场景

---

## Step 6: Install + Switch-Version

**文件**: `backend/app/services/market_service.py`, `backend/app/api/v1/market.py`, `backend/app/schemas/market.py`

### 6.1 Caller Identity 穿透（前置改动）

**当前问题**: `market_service.install_skill()` 不接受 user_id 参数（内部硬编码 `"system"`），
`market.py` API 端点 `list_installs` 也硬编码 `"system"`。
个人安装和 caller-priority 解析都依赖 user_id 正确传入，必须先修。

**改动**:
1. `market_service.install_skill(conn, listing_id, *, user_id="system", ...)` — 新增 user_id 参数
2. `market_service.list_installs(conn, user_id, ...)` — 已有 user_id 参数，无需改
3. `market_service.uninstall_skill(conn, install_id, *, user_id="system")` — 新增，校验归属
4. `market.py` install endpoint: 从 `Depends(get_user_id)` 获取 caller → 传给 service
5. `market.py` list endpoint: 从 `Depends(get_user_id)` 获取 caller → 替换硬编码 `"system"`
6. `market.py` uninstall endpoint: 同上
7. `market.py` switch-version endpoint: 同上

**鉴权策略**:
- HTTP market 端点 (install/list/switch/uninstall): 使用 `Depends(get_user_id)`，要求用户鉴权（与现有 general-tasks 端点一致）
- 无 token 的现有调用方: 当前 market 端点本就在 `_require_feature_flag` 后面，实际上没有无鉴权调用方
- Service 函数默认 `user_id="system"`: 仅服务内部调用（MCP tools、导入流程中的 system install），HTTP 层始终从 Depends 注入实际 caller
- Governance API (import/publish/refresh 等): admin-only，走 admin token 鉴权，service 层用 `user_id="system"`

### 6.2 `install_skill()` 扩展
```python
def install_skill(conn, listing_id: str, *, user_id: str = "system",
                  pin_version: bool = False,
                  version_id: Optional[str] = None) -> dict:
```
- 指定 version_id 时校验:
  - version 属于该 listing 的 skill
  - **仅 source_type='github' listing**: `version.origin_listing_id = listing_id`（导入谱系绑定）
    - local/studio listing (source_type != 'github'): 跳过此项，version.origin_listing_id 应为 NULL
  - version 已发布 (is_published=1)
  - version 的 compatibility_status != 'incompatible'（NULL 视为通过，兼容旧版本）
  - 若 bundle 版本 (bundle_status IS NOT NULL): `bundle_status = 'ready'`
  - 若 deep_agent: `runtime_status = 'ready'`
- 未指定时用 listing.version_id，**同样执行全部校验**（含条件性 origin_listing_id）
  - 防御: 即使 listing.version_id 被旧数据或旁路指向了非本 listing 导入链的 version，install 也会拒绝
- user_id 透传到 INSERT
- **skill 级唯一约束处理** (两层防御):
  1. **预检查** (快速路径): `SELECT FROM skill_installs WHERE user_id=%s AND installed_skill_id=%s AND status='active'`
     - 若已存在且 listing_id 相同 → 走现有 upsert 逻辑（re-activate/no-op）
     - 若已存在但 listing_id 不同 → 返回明确错误 "该技能已通过其他来源安装 (listing_id=xxx)，请先卸载再安装新来源"
     - 若不存在 → 继续 INSERT
  2. **写入层兜底** (并发防御): INSERT/UPSERT 时捕获 `UniqueViolation` on `uq_installs_user_skill`，
     翻译为同样的领域错误 "该技能已通过其他来源安装"
  - 预检查是优化（避免无效 INSERT），约束捕获是正确性保障（并发安全）

### 6.3 新函数 `switch_version()`
```python
def switch_version(conn, install_id: str, version_id: str, *,
                   user_id: str = "system") -> dict:
    """切换已安装技能的版本（升级或回滚）。
    原地更新 installed_version_id。
    校验:
    - install.user_id = user_id（严格归属，不支持跨用户操作）
    - version 属于同一 skill
    - 仅 source_type='github': version.origin_listing_id = listing_id（导入谱系绑定）
    - 已发布、compatible
    - 若 bundle 版本: bundle_status = 'ready'
    - 若 deep_agent: runtime_status = 'ready'"""
```

### 6.4 `list_installs()` version-aware 改造
```python
def list_installs(conn, user_id: str, *, status: Optional[str] = None) -> list[dict]:
```
- 现有 JOIN: `skill_installs → skill_market_listings → skills`
- **新增 JOIN**: `LEFT JOIN skill_versions ON i.installed_version_id = sv.skill_version_id`
- 返回字段增加: `installed_version_id`, `version_source_ref`, `version_runtime_mode`,
  `version_runtime_status`, `version_compatibility_status`, `version_pack_format`
- 这样 UI 展示的元数据与实际执行版本一致（即使用户 switch-version 到旧版本）

### 6.5 API
- `POST /market/listings/{listing_id}/install` — body 增加 `version_id?`；从 Depends 注入 caller user_id
- `PUT /market/installs/{install_id}/switch-version` — body: `{version_id}`；从 Depends 注入 caller user_id
- `GET /market/installs` — 从 Depends 注入 caller user_id，替换硬编码 `"system"`
- `DELETE /market/installs/{install_id}` — 从 Depends 注入 caller user_id

### 6.6 schemas
- `InstallSkillRequest` 增加 `version_id: Optional[str] = None`
- 新 `SwitchVersionRequest(version_id: str)`
- 新 `RefreshListingRequest(runtime_mode: Optional[str] = None)` — refresh endpoint body

---

## Step 7: Runtime Bundle Mounting + Governance APIs

**文件**: `sandbox_backend_adapter.py`, `general_agent_runtime_service.py`, `general_task_service.py`, `market.py`

### 7.1 DockerSandboxSession 扩展
```python
def __init__(self, *, image, input_dir, skill_dir=None, ...):
    self.skill_dir = skill_dir  # bundle 根目录

def __enter__(self):
    # docker run 命令中:
    if self.skill_dir:
        cmd.extend(["-v", f"{self.skill_dir}:/skill:ro"])
```

### 7.2 run_deep_agent() 传递 bundle_root_path
- 从 version_meta 读取 bundle_root_path
- 传给 DockerSandboxSession(skill_dir=...)

### 7.3 _build_system_prompt() bundle 感知
- pack_format='agent_skill_bundle' 时: 读 bundle_root_path/SKILL.md 作为 instructions

### 7.4 通用 listing CRUD 防绕过

**POST /market/listings (create_listing)**:
- 新增校验: `source_type='github'` 禁止通过通用创建路径
- 返回 400 "外部导入 listing 必须通过 POST /market/import-from-github 创建"
- 原因: 通用创建不经过 bundle 下载、compatibility scan、preflight、provenance 追踪

**PATCH /market/listings (update_listing)**:
- 对外部导入 listing（`source_type='github'`），PATCH 禁止修改以下字段:
  - `status` — 必须走 publish/unpublish API
  - `version_id` — 必须走 publish API（publish 成功后自动同步）
  - `latest_imported_version_id` — 只能由 import/refresh 写入
  - `compatibility_status`, `compatibility_report_json` — 只能由 scan 写入
  - `source_type`, `source_repo`, `source_path` — 不可篡改来源
- 允许 PATCH 的字段: `display_name`, `display_description`, `tags`, `trust_level` 等展示类
- 实现: `update_listing()` / `create_listing()` 检查 source_type，github 触发拒绝/过滤

### 7.5 Governance APIs (admin-only)
```
POST /market/import-from-github           — 全新导入（已有 endpoint，扩展参数）
POST /market/listings/{id}/publish         — 发布 listing+skill+version
POST /market/listings/{id}/unpublish       — 下架 listing
POST /market/listings/{id}/refresh         — 从 GitHub 源刷新，创建新版本; body: {runtime_mode?: string}
POST /market/listings/{id}/revalidate      — 重跑 deep_agent preflight
POST /market/listings/{id}/compatibility-scan — 重新扫描兼容性
GET  /market/listings/{id}/compatibility-report — 查看兼容性报告
```

---

## Step 8: 综合测试

**新文件**: `backend/tests/unit/test_external_skill_import.py` (25+ tests)

| # | 场景 | 预期 |
|---|------|------|
| 1 | 纯 SKILL.md 导入 (旧路径兼容) | skill_md pack_format, 行为不变 |
| 1a | 旧 GitHub 导入记录 backfill 后可安装 | origin_listing_id 被回填，install 通过 |
| 2 | Bundle 导入 (compatible, auto_publish=True default) | agent_skill_bundle, published 状态 |
| 3 | Bundle 导入 (incompatible) | ValueError 拒绝 |
| 4 | Bundle 导入 auto_publish=false (opt-out) | draft 三件套 |
| 5 | 重复导入同源 → 转 refresh | 无孤儿 skill/version |
| 6 | runtime override default→deep_agent | 允许（升级） |
| 7 | runtime override deep_agent→default | 422 拒绝（降级） |
| 8 | external medical_strict import | 直接拒绝 |
| 9 | deep_agent preflight 通过 (auto_publish=true) | runtime_status=ready, published |
| 10 | deep_agent preflight 失败 (auto_publish=true) | runtime_status=failed, published |
| 11 | deep_agent preflight 触发 (auto_publish=false) | preflight 仍执行，三件套 draft |
| 11-md | skill_md + deep_agent override → preflight 正常触发 | runtime_status=ready/failed，不停在 pending |
| 11a | deep_agent 导入无 frontmatter policy → 服务端默认 | agent_policy_json 含 sandbox_image/max_steps |
| 11a2 | deep_agent 导入 frontmatter 试图覆盖 sandbox_image → 被忽略 | 锁定为 skill-runtime:latest |
| 11a2b | deep_agent 导入 frontmatter 设 allow_code_execution=false → 被忽略 | 锁定为 true |
| 11a3 | deep_agent 导入 frontmatter 覆盖 max_steps=100 → 被 clamp 到上限 | max_steps=50 |
| 11b | auto_publish=false listing 元数据为 NULL | compatibility_*/source_ref 都是 NULL，前端展示"待发布" |
| 12 | auto_publish=false → install 拒绝 | 只能装 published |
| 13 | install 带 version_id | installed_version_id 被设置 |
| 14 | install 不带 version_id | installed_version_id = listing.version_id |
| 15 | switch-version 升级 | installed_version_id 更新 |
| 16 | switch-version 回滚 | installed_version_id 更新 |
| 17 | switch-version 到 incompatible | 拒绝 |
| 18 | switch-version 到 unpublished | 拒绝 |
| 18a | install 指定 studio 原生 version on github listing | 拒绝 (origin_listing_id 校验) |
| 18a2 | install local/studio listing (origin_listing_id=NULL) | 通过 (非 github 跳过谱系校验) |
| 18b | switch-version 到其他 listing 的 version | 拒绝 |
| 18c | 同用户重复安装同一 skill 不同 listing | 明确错误提示"已通过其他来源安装" |
| 18d | install 传入 caller user_id → 个人安装记录 | user_id=caller 而非 system |
| 18e | list_installs 返回 caller 自己的安装 | 不混入其他用户 |
| 18f | list_installs 返回实际安装版本元数据 | version_source_ref 等与 installed_version_id 一致 |
| 18g | switch-version 后 list_installs 反映新版本 | 元数据随 installed_version_id 变化 |
| 19 | version resolution 有 installed_version_id | 使用指定版本 |
| 20 | version resolution 无 install 记录 (general_flexible) | 返回 None，技能不可执行 |
| 20a | version resolution caller install 优先于 system install | caller 版本胜出 |
| 20b | version resolution 仅 system install、无 caller install | 回退 system 版本 |
| 21 | version resolution medical_strict | 不受影响，始终 latest |
| 22 | refresh 后 listing.version_id 不变 | 默认安装仍指向旧已发布版本 |
| 22-rt | refresh 继承基准版本 runtime_mode | 不自动切换 |
| 22-rt2 | refresh scan 要求升级 runtime_mode 但未显式传参 → 422 | 保留人工决策 |
| 22-pol | refresh 继承基准版本白名单 policy 字段 + 重新 clamp | max_steps 等被保留 |
| 22a | refresh 后 publish → listing.version_id 更新 | 新版本成为默认安装目标 |
| 23 | bundle mount 验证 | DockerSandboxSession 收到 skill_dir |
| 24 | default bundle 不挂载 scripts/refs/assets | 只消费 SKILL.md |
| 25 | deep_agent bundle 在 /skill 下被消费 | 正确挂载 |
| 26 | 旧 markdown-import general skill | 不回归 |
| 26a | 纯 skill_md 导入 bundle_status=NULL | 不参与两阶段 finalize |
| 26b | chat list_skills (general_flexible) 只返回已安装技能 | 未安装不出现 |
| 27 | compatibility scan API | 返回正确报告 |
| 28 | publish_listing 先取消旧 published version | 只保留一个 is_published=1 |
| 28-ts | publish_listing 设置 published_at | 首次发布写 NOW()，再次发布不覆盖 |
| 28a | publish/unpublish 状态转换 | 正确 |
| 29 | publish incompatible → 拒绝 | ValueError |
| 30 | 单文件 >10MB → incompatible | 硬拒绝 |
| 31 | bundle 总量 >50MB → incompatible | 硬拒绝 |
| 32 | 导入 DB commit 失败 → .tmp 目录被清理 | finally 块清理 |
| 33 | 导入 rename 失败 → bundle_status=import_failed | 版本不可 publish/install |
| 34 | janitor 清理 .tmp/ 孤儿目录 + staging 超时记录 | 旧残留被处理 |
| 35 | imported version 走通用 publish API → 拒绝 | 必须走 publish_listing |
| 35a | POST /market/listings source_type=github → 拒绝 | 必须走 import-from-github |
| 36 | PATCH listing 改 status/version_id (github source) → 字段被忽略 | 受保护字段不可 PATCH |
| 36a | janitor 恢复 rename 成功但 DB 未更新的 staging 记录 | final_dir 存在 → ready |
| 37 | refresh 后 listing 级 metadata 不变 | source_ref/compatibility 与 version_id 一致 |
| 38 | refresh 后 GET listing detail 包含两组版本元数据 | published_version + latest_imported_version |

---

## 关键文件清单

| 文件 | 动作 |
|------|------|
| `backend/app/core/database_pg.py` | 改: 新列+迁移 |
| `backend/app/services/compatibility_scanner.py` | **新建**: 扫描器 |
| `backend/app/services/version_resolver.py` | **新建**: 版本解析 |
| `backend/app/services/github_import_service.py` | 改: bundle 导入+refresh |
| `backend/app/services/skill_service.py` | 改: publish 校验+bundle preflight |
| `backend/app/services/market_service.py` | 改: install+switch-version |
| `backend/app/services/general_task_service.py` | 改: 版本解析 3 处 |
| `backend/app/services/general_agent_runtime_service.py` | 改: bundle mount |
| `backend/app/services/sandbox_backend_adapter.py` | 改: skill_dir 参数 |
| `backend/app/llm/chat_tools.py` | 改: 版本解析 2 处 |
| `backend/app/api/v1/market.py` | 改: 新 endpoints |
| `backend/app/schemas/market.py` | 改: 新 schemas |
| `backend/app/schemas/github_import.py` | 改: 新字段 |
| `backend/tests/unit/test_external_skill_import.py` | **新建**: 30+ tests |
| `backend/tests/unit/test_skill_market.py` | 改: install/list/uninstall 测试适配 user_id 参数 |
| `frontend/src/lib/api.ts` | 改: InstallSkillPayload +version_id; market API 调用加 auth header |
| `frontend/src/app/(admin)/market/` | 改: install/list 页面适配新 API 契约 |

## 前端与现有测试迁移

**后端测试** (`test_skill_market.py`):
- install/uninstall/list 测试需增加 user_id 参数或 mock get_user_id dependency
- 原有匿名调用模式需改为注入测试用户身份

**前端** (`frontend/src/lib/api.ts`):
- `InstallSkillPayload` 增加 `version_id?: string`
- market 相关 API 调用已经走统一 `apiFetch` (带 auth header)，无额外迁移
- 安装列表页需展示 installed_version 元数据（source_ref, runtime_status 等）

## 红线清单

1. bundle import 不走 `create_skill_from_markdown()` 的 auto-publish 路径
2. 所有 list/match/run 路径从 `skill_installs.installed_version_id` 解析版本 (general_flexible)
3. runtime_mode override: deep_agent→default 必须 422
4. auto_publish=false 时三件套保持 draft/unpublished
5. 重复导入同源: DB 写入阶段（阶段 B）单事务保证一致性，整体流程无孤儿（阶段 C 失败由 janitor 收敛）
6. incompatible bundle 不能 install/run
7. deep_agent 必须经 preflight 才能 runnable
8. medical_strict 外部导入直接拒绝

## 验证方案

1. 跑全量测试: `PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*.py' -v`
2. 重点套件: test_external_skill_import, test_deep_agent_runtime, test_general_engine, test_chat_skill_tool, test_github_import
3. TypeScript 编译: `cd frontend && npx tsc --noEmit`
