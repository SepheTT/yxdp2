# A3 翻书检索机制 + 沙箱 smoke + 重建/迁移记录（2026-06-14）

## 检索机制：Python 全表子串（实测否决设计 R14 的 FTS5）

`search-kb` 在 241 行的 `evidence_refs` 上做 **Python 全表子串**检索 + **CJK 2-字 bigram** 切词，**不依赖 SQLite FTS5**。

**为什么不用 FTS5（实测）**：在真实 KB 上建临时 FTS5 表测召回，中文 2 字角度词 `肠溶`/`禁忌`/`重复`（真实 LIKE 命中 49/22/7）在 `unicode61` 与 `trigram` tokenizer 下召回**均为 0**，只有子串匹配 100% 正确。bigram 切词解决自然短语（`老年禁忌`→拆 `老年`/`年禁`/`禁忌`→27 候选）。241 行小表全表扫，无 SQL OR / escape / expression-depth / 截断，长查询尾部意图不丢。

## lead / resolve 契约

- `search-kb --query "关键词" --limit N` → `leads[]`，每个 lead：`lead_id`（= `"lead:" + sha256(ref_id)[:32]`，作用是**让 search 输出里不直接出现 ref_id**——沙箱内 KB 可读，故这只是输出层隐藏、**不是密码学防绕过边界**）、`channel=search_kb_lead`、`doc_title`/`section`/`snippet`/`matched_tokens`/`score`。**lead 不是可引用证据。**
- `resolve-lead --lead-id <lead_id>` → `resolved`，真实 `evidence_refs` 行 + `provenance{channel=search_kb_resolved, resolved_from_lead_id, ref_id}`。
- channel 枚举：`search_kb_lead`（未解析，A4 的 G6 拒）/ `search_kb_resolved`（已解析，可引用）。**硬拒 G6 在 A4**；A3 只把契约 + opaque lead_id 铺好，降低绕过。

## 沙箱 smoke（合并门：本轮已非 skip 通过）

`search-kb` 必须能在真实运行镜像 `skill-runtime:latest` 内跑（Python 子串无 FTS5/版本依赖，预期任意 sqlite 都过）。

- 镜像 id：`sha256:b68263ae3ae73e348564c2b727f4a145ed060c26b9ea203137c905646be97560`
- 命令：
  ```bash
  docker run --rm -v "<bundle>:/skill:ro" skill-runtime:latest \
    python /skill/scripts/ppi_review_tools.py search-kb \
    --query 肠溶 --limit 2 --db /skill/references/ppi_distilled_kb.sqlite
  ```
- 结果：exit 0，输出含 `"channel": "search_kb_lead"` 的 leads（泮托拉唑.md / 用法用量 命中）。`PPI相互作用` 同样 exit 0。
- 测试：`tests/integration/test_ppi_v2_search_kb.py::test_search_kb_runs_inside_sandbox_image`（`@skipUnless(docker)`；本地无 docker 可 skip，但合并门要求一次非 skip 通过——本记录即证据）。

## 重建 / 迁移（"加规则"的真实代价）

知识库是**只读、build-time 蒸馏**的：要新增/修改规则证据，不是运行时插行，而是：
1. 改蒸馏源 dict（`backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries`）；
2. 重跑 `build_ppi_distilled_kb.py` 重建 `ppi_distilled_kb.sqlite`（KB 被 `.gitignore`，重提交用 `git add -f`）；
3. **重发布生成新的不可变快照版本**（A3.S：`publish` 拷 bundle 到 `storage_root/skill-bundles/<version_id>`，老版本快照不受影响）。

> 注：A3 用 LIKE/Python 子串、**不改 KB schema 也不重建 KB**；上面是 Phase B/后续真要扩库时的流程。
