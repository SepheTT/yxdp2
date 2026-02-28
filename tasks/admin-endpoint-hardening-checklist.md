# Admin Endpoint Hardening Checklist

> PR3 输出物。列出所有需要 `Depends(require_admin)` 保护的管理端点，供后续 PR 逐步加固。

## ADMIN-ONLY 端点（16 个，后续加固）

| # | 路由文件 | 方法 | 路径 | 风险 |
|---|---------|------|------|------|
| 1 | `skills.py` | GET | `/skills` | 低 |
| 2 | `skills.py` | POST | `/skills` | 中 — 创建技能 |
| 3 | `skills.py` | POST | `/skills/import-markdown` | 中 — 导入技能 |
| 4 | `skills.py` | GET | `/skills/{id}` | 低 |
| 5 | `skills.py` | GET | `/skills/{id}/versions` | 低 |
| 6 | `skills.py` | POST | `/skills/{id}/versions` | 中 — 创建版本 |
| 7 | `skills.py` | POST | `/skills/{id}/versions/{vid}/compile` | 中 |
| 8 | `skills.py` | POST | `/skills/{id}/versions/{vid}/validate` | 中 |
| 9 | `skills.py` | POST | `/skills/{id}/versions/{vid}/publish` | **高** — 影响生产 |
| 10 | `skills.py` | POST | `/skills/{id}/versions/{vid}/rollback` | **高** — 影响生产 |
| 11 | `skills.py` | GET | `/skills/{id}/kb-recommendations` | 低 |
| 12 | `kb.py` | POST | `/kb/documents` | 中 — 上传知识库 |
| 13 | `kb.py` | GET | `/kb/documents` | 低 |
| 14 | `kb.py` | POST | `/kb/documents/{id}/reparse` | 中 |
| 15 | `kb.py` | POST | `/kb/documents/{id}/reindex` | 中 |
| 16 | `kb.py` | POST | `/kb/reindex-all` | **高** — 全量重建 |
| 17 | `kb.py` | GET/POST | `/kb/bindings` | 中 |
| 18 | `sandbox.py` | POST | `/sandbox/runs` | 中 — LLM token 消耗 |

## USER-FACING 端点（不加锁）

| 路由文件 | 端点 | 说明 |
|----------|------|------|
| `reviews.py` | 8 个端点 | 点评流程（创建/查看/流式） |
| `files.py` | 1 个端点 | 文件上传 |
| `audits.py` | 1 个端点 | 审计日志查看 |

## 加固方式

```python
# 示例：在路由函数中添加依赖
from app.api.deps import require_admin

@router.post("/skills")
def create_skill(..., _role: str = Depends(require_admin)):
    ...
```

## 状态

- [x] PR3: `require_admin` 依赖函数 + 单测
- [ ] PR4/PR6: 逐步给上述端点加 `Depends(require_admin)`
