# PR6: GitHub Skill Importer（Bug-fixed Canonical Plan）

## 1. 目标与范围

PR6 为管理员提供从 GitHub 仓库浏览、预览、导入 `SKILL.md` 到本系统技能市场的能力，且保证：

1. 导入后的 skill 可以真实执行（不出现“可导入不可用”）。
2. 同一 GitHub 源路径不会并发重复导入。
3. 记录可追溯（至少可追到导入时 commit SHA）。
4. 兼容嵌套目录技能（不是只支持一级 `skill_name`）。

> 说明：本文件替代旧版 PR6 讨论稿，按本文件实施。

---

## 2. 现状与已发现问题（已修正到本方案）

1. 旧方案复用 `create_skill_from_markdown()` 但未覆盖 `execution_profile` 透传，且该函数会把非四类 `review_type` 回退到医疗类型，导致通用 skill 导入语义错误。
2. 旧方案只做“查询后去重”，并发导入时会重复写入。
3. 旧方案使用 `{skill_name}` 路由，不支持 `skills/foo/bar/SKILL.md` 这类嵌套路径。
4. 旧方案 frontmatter 解析过于脆弱，真实仓库高概率失败。

---

## 3. 文件清单（2 新建 + 6 修改 + 2 测试）

### 新建

1. `backend/app/services/github_import_service.py`
2. `backend/app/schemas/github_import.py`

### 修改

3. `backend/app/core/config.py`  
新增 `github_token: str`（`GITHUB_TOKEN`）。

4. `backend/app/core/database_pg.py`  
`skill_market_listings` 增加 `source_ref`（commit SHA）；新增部分唯一索引约束（见 §5）。

5. `backend/app/services/skill_service.py`  
`create_skill_from_markdown()` 支持 `execution_profile` override，并修正通用 skill 的 `review_type` 回退逻辑。

6. `backend/app/services/market_service.py`  
`create_listing()` INSERT 增加 `source_repo/source_path/source_ref`。

7. `backend/app/api/v1/market.py`  
新增 GitHub Import 管理端点（admin-only，复用 market feature flag）。

8. `backend/pyproject.toml`  
新增 `PyYAML` 依赖（frontmatter 稳健解析）。

### 测试

9. `backend/tests/unit/test_github_import.py`（新增）
10. `backend/tests/unit/test_skill_market.py`（补 create_listing/source 字段相关断言）

---

## 4. API 契约（admin-only）

统一挂在 `/api/v1/market` 下，且全部 `Depends(_require_feature_flag)` + `Depends(require_admin)`：

1. `GET /market/github-sources`  
返回配置源列表（不返回 token）。

2. `GET /market/github-sources/{source_id}/skills`  
列出该源下可导入 skill（返回 `skill_path`，可含 `/`）。

3. `GET /market/github-sources/{source_id}/preview`  
Query: `skill_path`  
返回 frontmatter、正文摘要、`resolved_ref`（commit SHA）。

4. `POST /market/import-from-github`  
Body:
```json
{
  "source_id": "official",
  "skill_path": "skills/context/foo",
  "pin_ref": null
}
```
返回：`skill_id/version_id/listing_id/source_repo/source_path/source_ref`。

> 设计决策：用 `skill_path` 参数，不再用 `{skill_name}`，从根本上支持嵌套目录。

---

## 5. 数据模型与去重约束

### 5.1 `skill_market_listings` 新增字段

- `source_ref TEXT`（导入时解析到的 commit SHA）。

### 5.2 并发安全去重（数据库级）

在 `init_pg_tables()` migration 中追加：

```sql
ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS source_ref TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_listings_github_source
ON skill_market_listings(source_repo, source_path)
WHERE source_type = 'github' AND source_repo IS NOT NULL AND source_path IS NOT NULL;
```

服务层处理：

1. 导入前做一次显式查询（友好报错）。
2. `create_listing()` 写入时若触发唯一约束，捕获并转 `ValueError("github source already imported")` → API 422。

---

## 6. `skill_service` 必改（关键）

当前 `create_skill_from_markdown()` 需做两项改造：

1. 支持 `overrides.execution_profile` 并透传给 `create_skill(payload)`。
2. 调整 `applicable_review_type` 回退逻辑：
   - 当 `execution_profile == "medical_strict"`：`review_type` 必须是医疗四类之一（保持现有约束）。
   - 当 `execution_profile == "general_flexible"`：允许 `review_type` 为自定义字符串；若 frontmatter 未给，默认 `"general_task"`，不再强制回退到医疗四类。

否则 PR6 导入的通用 skill 会被错误“医疗化”。

---

## 7. Frontmatter 与 GitHub 拉取设计

### 7.1 frontmatter 解析

使用 `yaml.safe_load`（`PyYAML`）解析 `--- ... ---` 区块，不再使用脆弱行解析。

支持字段（最小集）：

- `name`（必填）
- `description`（必填）
- `category`（可选，默认 `drug`）
- `review_type`（medical 必填；general 可选）
- `execution_profile`（可选，默认 `medical_strict`，取值 `medical_strict|general_flexible`）
- `tags`（可选）

### 7.2 GitHub API

使用 Contents API + Trees API（递归列目录）：

1. 先解析源配置得到 `owner/repo/branch/path`。
2. 解析 `branch -> commit SHA`（`resolved_ref`）。
3. 基于 `resolved_ref` 列出 `path` 下所有 `*/SKILL.md`，构造 `skill_path`。
4. 下载指定 `skill_path` 的 `SKILL.md`（base64 decode）。

安全限制：

- `skill_path` 拒绝 `..`、绝对路径、空路径。
- 文件大小上限 50KB。
- 仅允许 `api.github.com`。

---

## 8. 导入流程（Service）

`import_skill_from_github(conn, source_id, skill_path, pin_ref=None)`：

1. 读取 source config。
2. 解析并固定 `resolved_ref`（`pin_ref` 优先，否则 source branch 最新 commit）。
3. 下载 `SKILL.md`。
4. 解析 frontmatter + validate。
5. 映射 overrides 并调用 `create_skill_from_markdown()`。
6. 调用 `create_listing()`，强制：
   - `source_type="github"`
   - `trust_level="untrusted"`
   - `source_repo=f"{owner}/{repo}"`
   - `source_path=skill_path`
   - `source_ref=resolved_ref`
7. 返回导入结果。

---

## 9. 测试矩阵（最少）

### 9.1 Frontmatter / 语义

1. `T-FM1` 正常 frontmatter 解析。
2. `T-FM2` 缺必填字段报错。
3. `T-FM3` 非法 YAML 报错。
4. `T-FM4` `execution_profile=general_flexible` 时允许非医疗 review_type。
5. `T-FM5` `execution_profile=medical_strict` + 非医疗 review_type 报错。

### 9.2 GitHub API / 路径

6. `T-GH1` 列技能返回嵌套 `skill_path`。
7. `T-GH2` preview 返回 `resolved_ref`。
8. `T-GH3` 404/403 错误映射正确。
9. `T-GH4` 带 token 认证头（若配置 token）。
10. `T-SEC1` `skill_path` 含 `..` 被拒绝。

### 9.3 导入与去重

11. `T-IMP1` 全链路 mock 导入成功（skill+listing）。
12. `T-IMP2` `create_skill_from_markdown` 失败透传 422。
13. `T-DUP1` 同 `source_repo+source_path` 重复导入返回 422。
14. `T-DUP2` 模拟并发唯一约束冲突，返回 422（而不是 500）。
15. `T-TRC1` listing 持久化包含 `source_ref`。

### 9.4 API 端点

16. `T-API1` flag off → 404。
17. `T-API2` 无 admin token → 403。
18. `T-API3` `/github-sources` 成功。
19. `T-API4` `/github-sources/{source_id}/skills` 列表成功（嵌套路径）。
20. `T-API5` `/preview`（query skill_path）成功。
21. `T-API6` `/import-from-github` 成功。

---

## 10. 实施顺序（推荐）

1. `config.py` + `pyproject.toml`（`github_token` + `PyYAML`）。
2. `database_pg.py`（`source_ref` + unique index migration）。
3. `market_service.py`（create_listing 支持 source 三元组）。
4. `skill_service.py`（execution_profile/review_type 语义修正）。
5. `schemas/github_import.py`。
6. `github_import_service.py`。
7. `api/v1/market.py` 新端点接线。
8. 单测：`test_github_import.py` + `test_skill_market.py` 增补。

---

## 11. 验证命令

```bash
source backend/.venv/bin/activate

# PR6
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python -m unittest backend.tests.unit.test_github_import -v

# 受影响回归
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python -m unittest backend.tests.unit.test_skill_market -v
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python -m unittest backend.tests.unit.test_general_engine -v

# 全量回归（可选）
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python -m unittest discover -s backend/tests -p 'test_*.py' -v

# 前端（无改动也跑一次）
cd frontend && npm run build
```

---

## 12. Go / No-Go

### No-Go 条件

1. `skill_service` 未完成 execution_profile 语义修正。
2. 未加 DB 级唯一索引，仅靠查询去重。
3. 仍使用 `{skill_name}` 而非 `skill_path`。
4. 未记录 `source_ref`。

### Go 条件

以上 4 项全部满足，且 §11 测试通过后，PR6 可进入代码开发与合并流程。
