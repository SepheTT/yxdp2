## Closure Findings

**1. 链式修复 root identity — CLOSED**

`canonical_ingest_service.py:2901-2960`：结构修复分支读 base run 的 `base_parse_fact_identity_hash or parse_fact_identity_hash`，stale 比较使用 root fact identity；新 run 的 `base_parse_fact_identity_hash` 继续写 root。Routine ensure 在普通 existing 查询前复用活动 repair run，并返回 repair identity。回归测试覆盖第二次修复和 ensure 不回退。

**2. 并发 ingest → 409 — CLOSED**

`document_structure_repair_service.py` 捕获 `IngestRequestConflict` 并转成 `DocumentStructureRepairError("document_ingest_in_progress", status=409)`；queue 失败仍复用 canonical request 终态，没有第二状态真源。

**3. POST/GET 修复 API 错误映射 — CLOSED**

`library.py` 按 `DocumentStructureRepairError` / `ParsedContentError` 映射 404/409/422，`FILE_NOT_FOUND` 兜底为 404。候选消失和版本 hash 漂移均 fail closed。

**4. candidate crop 422 统一映射 — CLOSED**

`render_structure_candidate_asset` 把源文件解析和 bbox/render 失败统一映射为 `candidate_asset_unavailable` 422；客户端仍只能传 `file_id + source_item_id`，path/bbox/page 均来自活动版本。

**5. 修复面板原文显示完整 source item text — CLOSED**

前端使用 `structure_candidate.text`（MinerU raw source item 完整文本），不再只显示首个 derived block；回归断言覆盖两个 derived blocks 的情况。

## Remaining P0/P1

无。

以下保持 P2，不构成阻断：

- 前端专项测试目前手工用 `tsx` 运行，未扩展全局 test script。
- 活动 repair artifact 校验失败时选择硬失败而不是回退未修复版本，方向安全。
- `fitz` 缺失时的 `ImportError` 仍属部署依赖异常映射优化。

APPROVE
