# Claude Code 执行简报（按优先级落地）

1. 目标：先修结果正确性与可用性，再做性能和治理；禁止一次性大改。  
2. 统一枚举：finding 统一为 `issue/needs_plan/ok/insufficient`，前后端类型与展示一致。  
3. 修复 `final_outcome`：全不足（`insufficient` 或 `insufficient_info`）必须输出 `insufficient_info`。  
4. 修复状态机：仅“致命错误”标记 `failed`；可恢复异常记为 `warnings`，任务可 `success`。  
5. 修复医生报告契约：前端 counts/items 改读 canonical 字段，不再依赖 legacy 字段。  
6. 修复 SSE 竞态：`progress is None` 时先查 run 状态；`queued/running` 不得立即 `complete`。  
7. 重跑异步化：`retry` 改为后台执行并快速返回；`reason` 写入审计。  
8. 修复部署配置：`NEXT_PUBLIC_API_BASE_URL` 必须包含 `/api/v1`。  
9. 性能 PR-1：消除 `get_review_detail` 的 evidence N+1（批量查询后分组装配）。  
10. 性能 PR-2：消除 `list_skills` 的版本查询 N+1（单 SQL 拿 latest/published）。  
11. 异步语义修正：KB 上传接口只入库+入队，parse/index 全下沉 worker，避免重复 parse。  
12. 数据模型治理：时间字段逐步迁移到 `TIMESTAMPTZ`，兼容读写并补索引。  
13. 代码健康：清理或补齐 `strategy_review` 残留依赖，不保留不可运行模块。  
14. 每个 PR 必须附最小回归测试：枚举映射、状态判定、SSE 时序、接口契约。  
15. 提交要求：每个 PR 只做一类问题，附“变更点 + 风险 + 回滚方式”。  

