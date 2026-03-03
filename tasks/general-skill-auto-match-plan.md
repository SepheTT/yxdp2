# General Skill 智能匹配方案（v6 — final）

## Context

系统已支持多个 `general_flexible` skill（如 pdf-text-extractor、canvas-design），但 `_resolve_general_skill()` 仅按 `updated_at DESC LIMIT 1` 返回最新的一个，完全不看用户输入内容。用户希望 nanobot 能根据问题自动选对 skill。

## 方案：轻量级关键词匹配

用 BM25 风格的关键词评分对候选 skill 排序，零新依赖、<1ms 延迟、mock 模式友好。

---

## Step 1：修改 `_resolve_general_skill()`

**文件**: `backend/app/services/general_task_service.py`

```python
def _resolve_general_skill(conn, input_text: str = "") -> tuple[Optional[str], str]:
    candidates = fetch_all(conn, """
        SELECT DISTINCT ON (s.skill_id)
               s.skill_id, s.skill_name, s.updated_at,
               sv.clinical_intent,
               l.display_name, l.display_description, l.tags
        FROM skills s
        JOIN skill_installs si ON si.installed_skill_id = s.skill_id
        -- LATERAL 确保取该 skill 最新 published version 的 clinical_intent
        JOIN LATERAL (
            SELECT clinical_intent FROM skill_versions
            WHERE skill_id = s.skill_id AND is_published = 1
            ORDER BY created_at DESC, skill_version_id DESC LIMIT 1
        ) sv ON true
        LEFT JOIN skill_market_listings l
            ON l.skill_id = s.skill_id AND l.listing_id = si.listing_id
        WHERE s.execution_profile = 'general_flexible'
          AND s.status = 'published'
          AND si.user_id = 'system' AND si.status = 'active'
        ORDER BY s.skill_id, si.installed_at DESC
    """, ())
    # LATERAL subquery 保证 clinical_intent 来自最新 published version（修 P2 v4）
    # DISTINCT ON + si.installed_at DESC 保证同 skill 多安装取最新 listing 元数据

    if not candidates:
        return None, "auto"
    if len(candidates) == 1:
        return candidates[0]["skill_id"], "auto_single"
    if not input_text or not input_text.strip():
        return _newest(candidates), "auto_recency"

    ranked = _rank_skills(candidates, input_text)
    if ranked[0]["_score"] == 0:
        return _newest(candidates), "auto_recency"
    return ranked[0]["skill_id"], "auto_keyword"


def _newest(candidates: list[dict]) -> str:
    return max(candidates, key=lambda x: x.get("updated_at", ""))["skill_id"]
```

**设计决策**：

| 问题 | 解决 |
|------|------|
| 去重 | `DISTINCT ON (s.skill_id)` |
| 多安装不稳定（P2 v3） | DISTINCT 行内排序 `si.installed_at DESC` → 取最新安装的 listing |
| Gate 5 前置 | `JOIN skill_versions`（INNER），无 published version 直接排除 |
| 零分回退 | `_score == 0` → `auto_recency` |

## Step 2：`_rank_skills()` + 工具函数

**文件**: `backend/app/services/general_task_service.py`

以下是**唯一的、可直接执行的实现**（无伪代码、无多版本）：

```python
import json as _json
import re as _re
from collections import Counter

_TOKEN_RE = _re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")


def _tokenize(text: str) -> list[str]:
    """小写化 → 提取英文单词和中文单字。"""
    return _TOKEN_RE.findall(text.lower())


def _bm25_score(query_tokens: list[str], doc_tokens: list[str]) -> float:
    """简化 BM25：sum(tf/(tf+1.2)) for matching tokens. No IDF (few docs)."""
    if not doc_tokens:
        return 0.0
    doc_freq = Counter(doc_tokens)
    score = 0.0
    for qt in set(query_tokens):
        tf = doc_freq.get(qt, 0)
        if tf > 0:
            score += tf / (tf + 1.2)
    return score


def _parse_tags(raw) -> list[str]:
    """DB 中 tags 可能是 JSON 字符串或已解析的 list，统一返回 list[str]。

    元素强制 str() 归一化，防止非字符串元素导致 join TypeError。
    """
    items = []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        try:
            parsed = _json.loads(raw)
            items = parsed if isinstance(parsed, list) else []
        except (ValueError, TypeError):
            items = []
    return [str(t) for t in items]


def _rank_skills(candidates: list[dict], query: str) -> list[dict]:
    """按 input_text 与 skill 元数据的关键词重叠度排序。

    始终为每个候选写入 _score（含 0.0 兜底），确保上层读取不会 KeyError。
    排序规则：score 降序，同分按 updated_at 降序。
    """
    query_tokens = _tokenize(query)

    for c in candidates:
        if not query_tokens:
            c["_score"] = 0.0
            continue

        tags_text = " ".join(_parse_tags(c.get("tags")))
        doc = " ".join([
            c["skill_name"] or "",
            c["skill_name"] or "",          # 名称权重 x2
            c.get("display_name") or "",
            c.get("display_description") or c.get("clinical_intent") or "",
            tags_text,
        ])
        c["_score"] = _bm25_score(query_tokens, _tokenize(doc))

    # 排序：score 降序，同分按 updated_at 降序
    # updated_at 是 ISO 8601 字符串，字典序 == 时间序，reverse=True 即降序
    candidates.sort(key=lambda x: (x["_score"], x.get("updated_at", "")), reverse=True)
    return candidates
```

**排序说明（修 P2 v3）**：不再用 `cmp_to_key` 或 `-ord()` hack。`(score, updated_at)` 组成 tuple，`reverse=True` 一次性实现双字段降序。这在两字段都是"越大越优先"时天然正确。

## Step 3：透传 input_text

**文件**: `backend/app/services/general_task_service.py`

`create_general_task()` 第 42-43 行：

```python
if not skill_id:
    skill_id, skill_match_method = _resolve_general_skill(conn, input_text=payload.get("input_text", ""))
```

## Step 4：记录匹配方法到 general_runs

**修 P1 v3**：必须回写到 `payload`，否则下游 `dumps_json(payload.get("options", {}))` 取到的是原始对象。

```python
# 在 create_general_task() 中，skill_match_method 确定后、写库前：
task_options = dict(payload.get("options") or {})
task_options["_match_method"] = skill_match_method
# 写库时用 task_options 而非 payload.get("options", {})
execute(conn, """INSERT INTO general_runs ... """, (
    ...,
    dumps_json(task_options),   # ← 替换原来的 dumps_json(payload.get("options", {}))
    ...,
))
```

不新增 DB 列，塞进已有的 `options_json` 字段。

## Step 5：清理测试残留数据（仅限本地 dev）

容器内直接执行，精确匹配 `skill_name = 'test-general_flexible'`：

```bash
docker compose exec backend python -c "
from app.core.database import get_conn, fetch_all, execute
with get_conn() as conn:
    targets = fetch_all(conn, \"\"\"
        SELECT skill_id FROM skills
        WHERE skill_name = 'test-general_flexible'
          AND execution_profile = 'general_flexible'
    \"\"\", ())
    ids = [r['skill_id'] for r in targets]
    print(f'Found {len(ids)} test skills')
    if not ids:
        import sys; print('Nothing to clean'); sys.exit(0)
    ph = ','.join(['%s'] * len(ids))
    # 查出关联的 version_id 用于清理 sandbox_runs（FK 到 skill_versions）
    ver_rows = fetch_all(conn, f'SELECT skill_version_id FROM skill_versions WHERE skill_id IN ({ph})', tuple(ids))
    ver_ids = [r['skill_version_id'] for r in ver_rows]
    ver_ph = ','.join(['%s'] * len(ver_ids)) if ver_ids else None
    for table, col, use_ids in [
        ('sandbox_runs', 'skill_version_id', (ver_ph, ver_ids)),  # FK → skill_versions
        ('general_runs', 'skill_id', (ph, ids)),
        ('skill_kb_bindings', 'skill_id', (ph, ids)),             # FK → skills
        ('skill_installs', 'installed_skill_id', (ph, ids)),
        ('skill_market_listings', 'skill_id', (ph, ids)),
        ('skill_versions', 'skill_id', (ph, ids)),
        ('skills', 'skill_id', (ph, ids)),
    ]:
        placeholders, id_list = use_ids
        if not placeholders or not id_list:
            continue
        execute(conn, f'DELETE FROM {table} WHERE {col} IN ({placeholders})', tuple(id_list))
        print(f'  cleaned {table}')
    conn.commit()
    print('Done')
"
```

## Step 6：测试

### 6a. 新建匹配逻辑单测

**新建** `backend/tests/unit/test_general_skill_matching.py`

纯函数测试（不需要 DB mock）：

| 测试 | 场景 |
|------|------|
| test_tokenize_english | "PDF extractor" → ["pdf", "extractor"] |
| test_tokenize_chinese | "提取文本" → ["提", "取", "文", "本"] |
| test_tokenize_mixed | "PDF文本" → ["pdf", "文", "本"] |
| test_tokenize_symbols_only | "!!!" → [] |
| test_bm25_exact_match | query 全命中 → 高分 |
| test_bm25_no_match | 无命中 → 0 |
| test_parse_tags_json_string | JSON 字符串 → list |
| test_parse_tags_already_list | list → 直接返回 |
| test_rank_pdf_vs_canvas | "提取PDF" → pdf-extractor 排第一 |
| test_rank_canvas_vs_pdf | "设计海报" → canvas-design 排第一 |
| test_rank_empty_query_all_zero | 空 query → 所有 _score = 0.0 |
| test_rank_symbols_only_all_zero | "!!!" → 所有 _score = 0.0 |
| test_rank_tie_prefers_newer | 同分时 updated_at 更新的排前 |

### 6b. SQL 集成测试（需 PostgreSQL）

在 `backend/tests/unit/test_general_skill_matching.py` 中新增一个 DB-backed 测试类（复用 `test_profile_router.py` 的 setUp/tearDown 模式：临时目录 + init_db + ensure_seed_data）：

| 测试 | 场景 |
|------|------|
| test_resolve_no_candidates | 无 installed skill → (None, "auto") |
| test_resolve_single | 仅 1 个 installed skill → (skill_id, "auto_single") |
| test_resolve_keyword_picks_correct | 2 个 skill，输入匹配其中一个 → auto_keyword |
| test_resolve_dedup_multi_listing | 同 skill 有 2 个 listing+install → 候选不重复 |
| test_resolve_latest_version_used | 同 skill 有 2 个 published version → clinical_intent 来自最新 |

### 6c. 适配现有测试

**修改** `backend/tests/unit/test_mcp_general_task.py`

直接 mock `_resolve_general_skill` 函数本身（不依赖内部 SQL 实现），避免 fetch_one → fetch_all 变更导致 mock 失配。

---

## 文件变更清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `backend/app/services/general_task_service.py` | 修改 | `_resolve_general_skill` + `_rank_skills` + `_tokenize` + `_bm25_score` + `_parse_tags` + `_newest` |
| `backend/tests/unit/test_general_skill_matching.py` | 新建 | 纯函数单测（13 cases） |
| `backend/tests/unit/test_mcp_general_task.py` | 修改 | mock `_resolve_general_skill` 函数级别 |

---

## 验证

```bash
# 新增单测
source backend/.venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_general_skill_matching -v

# 现有测试回归
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_mcp_general_task -v

# E2E（容器内，清理测试数据后）
docker compose exec backend python -c "
from app.services.general_task_service import _resolve_general_skill
from app.core.database import get_conn
with get_conn() as conn:
    sid, m = _resolve_general_skill(conn, '提取PDF文本')
    print(f'{m}: {sid}')     # → auto_keyword: pdf-text-extractor-id
    sid, m = _resolve_general_skill(conn, '设计一张海报')
    print(f'{m}: {sid}')     # → auto_keyword: canvas-design-id
    sid, m = _resolve_general_skill(conn, '')
    print(f'{m}: {sid}')     # → auto_recency: newest-id
    sid, m = _resolve_general_skill(conn, '!!!')
    print(f'{m}: {sid}')     # → auto_recency: newest-id
"
```
