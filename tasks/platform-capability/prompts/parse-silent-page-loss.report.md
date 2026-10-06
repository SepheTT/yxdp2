# 知识库解析丢页修复报告

结论：READY。旧产物精确复现根因；覆盖检查、页级修复、失败落库及只读审计已实现，检查结果见下文。

分支：`fix/parse-silent-page-loss`；基线 `origin/main` / HEAD：`120419d4703b2eaf2ee4d6dc8ef09e82924d1821`。

目标：有源内容的物理页在解析或 IR 转换后变成零内容时，必须有页号、失败原因、失败计数及文档警告；仅重试缺内容页；真正空白页不误报。没有 commit/push、服务重启或本机文档 reparse。

## 已确认的根因

对文档 `b3b9e47d-d713-479c-8ad5-545ccd80c28a` 的旧 run `prun_9246ac9c03ca4c55159162542196f23b`，数据库连接先执行 `SET default_transaction_read_only=on`，读取数据库指向的产物并按仓库的 **canonical JSON hash** 验证。原始 OCR、IR、source packet、coverage ledger、table safety 等 7 个产物哈希全部匹配。

- 源 PDF 第 5 页有 2269 个文本字符，非空白页。
- 原始 OCR 第 5 页（`page_idx=4`）有 5 个 items，包括表 7、表 8；两表也都在顶层 `tables`。14 页页号齐全。**MinerU 此次没有丢该页。**
- `table_page_safety.json` 的 `excluded_page_numbers=[5]`、`reason_codes=["table_alignment_failed"]`、`minimum_similarity=0.8333333333333334`、`threshold=0.9`。
- 转换后的旧 IR 第 5 页 blocks/tables/figures 均为 0；该 run 没有 `document_parse_pages` 行，run 仍为 success。
- 历史 ingest 的 activation receipt 实际是 **`ready_with_warnings`**，请求仍 success。因此“完全无警告”不准确；真实缺口是没有页级失败记录、没有失败页数，泛化的表结构警告未揭示具体丢页。

因果链：表格单元与 PDF 文本层的相似度低于阈值 → 历史准入规则排除整页 → 过滤清空页文本、页 items 与表格 → IR/chunks 不再包含第 5 页 → 没有针对最终产物的物理页覆盖校验 → 失败计数没有反映这次过滤。

文件定位（本次最终工作树）：

- `backend/app/services/document_parse_orchestrator_service.py:449`：旧逐格相似度判断；`:469` 记录低于阈值的页，`:479` 转为排除原因，`:489` 建整页排除 receipt。
- `backend/app/services/document_table_page_safety_service.py:235`：执行整页过滤；`:239` 清文本，`:250` 清 items，`:252` 去掉该页表。
- `backend/app/services/document_parse_orchestrator_service.py:725`：原来的页数/页号完整性判断不能证明该页最终有内容；本次只允许有明确 coverage 失败 receipt 的 partial 结果，仍拒绝坏分页、重复页号、跨页错误及跳过页。

基线已有 `kb_parser/v15` 的 source-bound 准入：PDF 文本层差异只作诊断，坏表按对象隔离。该修复已经消除了本例错误整页排除，本次保留其语义，并以 v16 加入覆盖兜底，没有重新放松其他证据边界。

## 原始产物离线复现

使用旧 run 的原始 OCR、原始 PDF 和校验后的文件/产物哈希调用 `replay_mineru_payload`，不连接 OCR、不调用模型、不落生产数据库。当前规则输出：

```text
canonical_raw_hash_valid True
artifact_hashes_valid: 7 / 7
current_contract kb_parser/v16
page5_counts: blocks=5, tables=2, table_cells=98
parse_failed_pages=0
missing_page_numbers=[]
```

同一旧 run 原始产物按历史 `kb_parser/v14` 规则离线回放，**精确复现** `excluded_page_numbers=[5]`、相似度 `0.8333333333333334`、阈值 `0.9`；过滤后第 5 页 `text_chars=0, items=0, tables=0`。合成单测另验证覆盖检查会把被过滤的页记为失败；对应当前准入规则单测保留该页的表。

对其他候选原因的结论：此次旧产物不支持缺失页结果、分页偏移、跨页表合并或超时部分返回导致第 5 页消失。已验证的直接原因是准入过滤。现有空 OCR 页旋转重试只返回文本，存在结构化结果不随文本恢复的问题（`backend/app/parsing/vlm_ocr_parser.py:1112`、`:1184`）；本次缺内容页修复使用现有单页 `_ocr_batch`，同时替换文本、items、顶层 tables，按原始页号映射，不以文本恢复冒充结构恢复。

## 改动

- `backend/app/parsing/page_coverage.py`：共享源页判定。文字层非空即有源内容；向量/注释保守视为有内容；其余页面用 PyMuPDF 灰度渲染检查。无文字/向量/注释且像素最小值 ≥245、灰度范围 ≤8 才视为近白空页，包含近白扫描图。扫描失败保守视为可疑，不能豁免。
- `document_parse_orchestrator_service.py:761`：解析返回后检查物理页覆盖；非空页缺内容时，通过已有单页 OCR 路径作一次额外修复，文本与结构同步更新。继承现有 HTTP/表结构修复机制，不建立第二队列。外部传输须已授权且 OCR 已配置，页数不得绕过既有 OCR 上限。`fast` 和保存产物回放不发起外部修复。失败页保留物理页槽，成功页不移位。
- `canonical_ingest_service.py:289`：表过滤、IR 转换和跨页合并之后、产物落库之前，再检查真正会落库的 blocks/tables/cells/figures。合并表的 `page_numbers` 和单元格页号都计入覆盖。转换造成的缺页也按同一单页机制修复，并一次性重建 source packet、IR、覆盖与结构派生层。仍缺时记录为 partial。
- `document_parse_orchestrator_service.py:857`：将每页状态写入 `document_parse_pages`，缺页为 `failed` / `page_content_missing`，保留 attempts/retry_count；空白为 `suspected_blank`。失败计数由实际缺页数产生。
- `canonical_ingest_service.py:190`：未恢复的最终缺页投射成 `ingest_warning_codes_json` 的 `page_content_missing`，现有激活流程产生 `ready_with_warnings`。全部内容失败时维持 failed，不升级为成功；初次入库同步失败页数和警告。已有 active 版本失败时仍保持旧版可用。
- `document_ingest_contract.py:33`：仅全页 OCR 解析身份升级为 `kb_parser/v16`，确保后续请求不会把旧全页解析结果当作本次新规则的结果直接复用；不主动创建请求。

## 只读诊断脚本

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/dev/kb_page_coverage_audit.py \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review
```

连接建立时即设置 libpq read-only，首个 SQL 再 `SET default_transaction_read_only=on`；不加载 app settings / `.env`，只 SELECT，无 OCR/模型/reparse。stdout 是 JSON lines，仅文档 ID、active run、页号、分类和覆盖布尔值，没有正文或源文件路径。缺 chunks 与缺 IR 分开标记；源文件不可读时输出 unavailable，不猜成空白。每份 active-run PDF 按源 PDF 实际页数检查，不只信任数据库 total_pages。

本机扫描快照：13 份文档，43 个候选页；其中 36 页既无 chunks 又无 IR 单元，其他 7 页有 IR 但无 chunks。按源 PDF 检查均为非空页；PPI 当前 active run 不在缺页清单中。Claude 的 reparse 仍可能推进，此数量与此前 17 份清单不构成同一冻结时点对比。明细仅留 `/private/tmp/pagegap-audit.jsonl`，没有把用户的历史清单复制到仓库。

## 验证

执行使用独立的本机 `*_test` 库和仓库 unittest isolation bootstrap；没有复制生产数据。

最终相关测试：**247 tests，OK（2.997s）**，包含 18 个新增回归。数据库 `pharmacy_review_pagegap_20261007_test`。隔离日志 `nonlocal-attempts.log` 0 行。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_pagegap_20261007_test \
TEST_ISOLATION_REPORT_DIR=/private/tmp/pagegap-focused-isolation \
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/private/tmp/pagegap-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_kb_page_coverage \
  backend.tests.unit.test_document_partial_ingest \
  backend.tests.unit.test_document_parse_orchestrator_service \
  backend.tests.unit.test_mineru_content_admission \
  backend.tests.unit.test_canonical_ingest_v3 \
  backend.tests.unit.test_document_distillation_ir_service \
  backend.tests.unit.test_document_distillation_pipeline
```

全量从仓库根执行，使用新库 `pharmacy_review_pagegap_full_20261007_test`：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_pagegap_full_20261007_test \
TEST_ISOLATION_REPORT_DIR=/private/tmp/pagegap-full-isolation \
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/private/tmp/pagegap-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

全量结果：**12,821 tests，OK（skipped=114，553.646s）**；exit code 0；隔离日志 `nonlocal-attempts.log` 0 行。日志 `/private/tmp/pagegap-full.log`。全量覆盖运行启动时的实现快照；期间补充的图像单元、上限和全部 IR 丢失分支等最后改动，已由上述最终 **247** 项验证（日志 `/private/tmp/pagegap-final-focused.log`），没有把它们描述成另一次全量执行。

- 新增回归：空 slots / 整个页结果缺失、重试文本与结构同步、文本-only 不冒充结构恢复、真空白/近白扫描、非空图像/向量/注释、跨页合并覆盖、IR 转换后丢页与重建、全部 IR 内容丢失标记 failed、历史准入过滤根因、当前准入保留、OCR 未配置/页数上限、只读 audit 不输出正文、真实 test PG 页失败及恢复 upsert。除独立 test PG upsert 外，这些是离线单测；真实 OCR 页重试以 mock 输出验证逻辑，没有执行生产 OCR/reparse。
- `git diff --check`：通过。

## 边界

覆盖兜底针对“整页没有内容单元”，不能证明有单元的页没有少行、少字或页内表格缺值。近白判定有明确保守阈值；有文字层或向量/注释的页不会因渲染浅色而被豁免。现有文档不会因代码修改自动重解析，部署与存量 reparse 不属于本次执行。
