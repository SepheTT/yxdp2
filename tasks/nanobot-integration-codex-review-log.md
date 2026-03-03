# Codex 评审记录（2026-03-01）

> 从 `nanobot-integration-plan.md` 第十三节迁出。所有 P0/P1/P2 约束已写入正文对应章节，此处仅留存历史追溯记录。

## 结论

- 允许阶段性采用：**医疗拦截先走 Prompt 级**（用户已明确同意）。
- 项目可进入开发，所有硬约束已纳入正文 + DoD + 验收测试。

## 关于"Prompt 级医疗拦截"的阶段性说明

- 当前接受 Prompt 级拦截作为阶段方案（临时控制，非强安全边界）。
- 升级触发条件：外网部署 / 多租户 / 跨机构 → 代码级策略拦截（pre-intent + post-response guard）。

## 已落地的硬约束（全部已写入正文）

1. ~~**路径 C 统一走 MCP（P0）**~~ → 已修订：第二节路径 C + 红线 #7（禁止直连业务 API）
2. ~~**对象级授权（P0）**~~ → 已修订：第七节 §4 + 第八节验收测试（IDOR 用例）
3. ~~**HMAC 签名规范（P1）**~~ → 已修订：第七节 §3 完整 canonicalization 规范（传输无关，嵌入 MCP `_meta`）
4. ~~**Redis 前置到 Phase 1（P1）**~~ → 已修订：第七节 §6 + Phase 1 前置依赖
5. ~~**传输方式锁定（P0）**~~ → 已修订：第七节 §2 锁定 HTTP + SSE（`mcp` SDK Streamable HTTP）
6. ~~**残留"直连 API"表述（P1）**~~ → 已修订：架构图、skill 示例、路径描述统一为 MCP 术语
7. ~~**Prompt 拦截效果描述过强（P1）**~~ → 已修订：改为"可降低风险，但不能构成强保证"
8. ~~**验收缺 IDOR + canonicalization 测试（P1）**~~ → 已修订：第八节补 5 条安全验收用例
9. ~~**source_skill → allowed_tools 强制矩阵（P1）**~~ → 已修订：第八节 MCP Server 层新增矩阵表 + `SKILL_TOOL_MISMATCH` 错误码 + 2 条验收测试
10. ~~**create_review 参数契约与现有 API 不一致（P1）**~~ → 已修订：第二节 §2 skill 匹配协议改用 `runtime_options.selected_skill_ids: list[str]`，与 `schemas/reviews.py` 对齐
11. ~~**mcp_audit_log 缺 matched_skill_id/skill_match_method 字段（P1）**~~ → 已修订：第七节 §6 表定义补 2 列
12. ~~**source_skill 信任边界不明确（P1）**~~ → 已修订：第八节补充完整威胁模型（外部伪造/网关内部冒充/矩阵兜底），明确当前方案边界和演进方向
13. ~~**MCP 错误 HTTP 状态码与 JSON-RPC 兼容性冲突（P1）**~~ → 已修订：第七节 §3 拆分两层错误策略（验签=HTTP 401，授权/业务=HTTP 200 + JSON-RPC error），验收测试同步更新
14. ~~**owner_im_user_id 迁移兼容性未定义（P1）**~~ → 已修订：第七节 §5 改为 `owner_im_subject`（复合标识），补充 nullable 约束、迁移 SQL、不回填策略、NULL 语义
15. ~~**Prompt 级未绑定用户引导缺数据源（P1）**~~ → 已修订：路径 A 不再由 LLM 判断绑定状态，改为 MCP Server 确定性拦截 + 错误透传
16. ~~**白名单默认值与路径 1 不对齐（P2）**~~ → 已修订：第八节改为全局启用列表（5 工具）+ 角色门控双层，初始部署即覆盖三个 skill 所需工具
17. ~~**对象级授权跨平台 ID 碰撞（P1）**~~ → 已修订：第七节 §5 改用 `owner_im_subject`（`{platform}:{user_id}` 复合标识），迁移列名同步更新
18. ~~**验签错误返回描述自相矛盾（P1）**~~ → 已修订：第七节 §3 验签逻辑段落删除"统一 JSON-RPC"措辞，明确为 HTTP 中间件层 + 纯 JSON body
19. ~~**验收 checklist 数量不一致（P2）**~~ → 已修订：升级回归处 13 项 → 17 项（经多轮递增）
20. ~~**tools/call 缺硬校验条款（P1）**~~ → 已修订：第八节 MCP Server 层新增强制条款，tools/call 执行前必须重新校验白名单+角色+矩阵，禁止仅依赖 list_tools 隐藏
21. ~~**签名错误码混入 JSON-RPC 示例（P1）**~~ → 已修订：第七节 §3 错误响应结构拆分为两个独立示例（HTTP 401 纯 JSON + HTTP 200 JSON-RPC），签名错误码从 JSON-RPC 示例中移除
22. ~~**审计字段 requester_im_subject 与表结构不对齐（P2）**~~ → 已修订：第七节 §5 IDOR 拒绝日志描述改为引用 `im_platform` + `im_user_id` 两列
23. ~~**验签失败缺审计落库（P1）**~~ → 已修订：第七节 §3 新增验签失败必须写 `mcp_audit_log` 的硬性条款（`result_status='auth_failed'`）
24. ~~**JSON-RPC error.code 使用保留码 -32600（P2）**~~ → 已修订：改为应用自定义码 `-32001`（授权失败）/ `-32002`（业务错误），避免与 JSON-RPC 标准保留码冲突
25. ~~**result_status 取值不含 auth_failed（P1）**~~ → 已修订：表定义注释扩展为 `'ok' | 'forbidden' | 'auth_failed' | 'error'` + CheckConstraint
26. ~~**验签失败审计缺验收用例（P1）**~~ → 已修订：签名三条测试均补充 `mcp_audit_log` 落库断言（`result_status='auth_failed'`）
27. ~~**params_hash 语义不一致（P2）**~~ → 已修订：表定义注释区分两种场景（正常调用用 canonical arguments，验签失败用 raw request body）
28. ~~**验签审计反向阻断风险（P1）**~~ → 已修订：第七节 §3 明确所有尽力提取字段失败时填 `'unknown'`，审计写入失败不改变鉴权结果（仍返回 401 + 写应用日志）
29. ~~**JSON-RPC 示例授权/业务混杂（P2）**~~ → 已修订：拆为两个独立示例（`-32001` 授权失败 + `-32002` 业务失败），error_code 枚举各归其位
30. ~~**缺畸形请求体回归用例（P2）**~~ → 已修订：第八节 checklist 补充非 JSON body 测试（401 + 审计落库 unknown 字段）
31. ~~**缺审计容错回归用例 + result_status 无 DB 约束（非阻塞）**~~ → 已修订：补 mock DB fail 测试（仍返回 401），`result_status` 列加 `CheckConstraint`，总计 9+6+2 = 17 项
