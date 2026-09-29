# M2 R1–R4 后端读取修复

## 范围与依据

只改后端页面内容接口并新增纯读取投影服务；`patient_record_pages.py`、`patient_record_processing.py` 不改动。M2-A 质量分级、M2-B 编排、落库单元与原始 artifact 均保持原样。采用读取时计算，是为了让已经保存的 M2-B 历史记录无需迁移或重新 OCR 即生效。

已阅读 `m1-browser/FINDINGS.md` 的 M2 一节、`63-p40-highlight.txt`，并查看 `p40-bbox-check.png` 和 `p58-bbox-check.png`。正立页与内容横向扫描页的框线均贴合原图；内容方向不等于 PDF 坐标失效。

## 前端接口契约

`GET /api/v1/patient-records/versions/{version_id}/pages/{page_no}/content`

- `view`: `reading`（默认）或 `all`；不支持的值返回 422。
- `selected_source`: `text_layer` 或 `ocr`，沿用原页来源选择。
- `units: Unit[]`: 默认仅为选定来源的阅读单元，按原块阅读顺序；表格结构记录替换对应块/行，放回原块位置。`view=all` 返回所有存储单元，保持 ID、原顺序、`full_text`、原始 `content`。
- `other_text: Unit[]`: 未选来源的阅读单元，独立展示。不会把扫描页 PDF 嵌入整页图片作为另一份正文。
- `other_text_description`: `页面上的其他文字（可能是水印或页眉）`。
- `other_text_collapsed_by_default`: `true`。
- 表格 `related_unit_ids: string[]`: 对应原块、原表格单元；电子页若有匹配的 OCR 结构，也包含该结构单元 ID。
- `table_ref.raw_structure`: 该表的原结构，OCR 表含原 HTML；原生表保留原 rows/cells。
- 电子页 `table_ref.ocr_structure_reference`: `{unit_id, raw_structure, values_authoritative:false}`，仅为结构参考，不能以这里的 OCR 数值替代文字层原值。电子页表格 `full_text` 是关联原生文字块的原文。
- `coordinates`: 继续提供 `bbox`（未旋转 PDF 点坐标）、`visual_bbox`（展示点坐标）、`geometry`；新增 `can_highlight: boolean`、`location_reason`。无法定位时 bbox 为 null，仅定位到页。
- `quality.location_quality`: `exact` / `unavailable`，与 `can_highlight` 一致。
- `quality.structure_quality`: `available` / `needs_review`；结构可用不代表医疗数值已核验。
- 表格 `quality.numeric_alignment`: `not_aligned` / `not_applicable`。
- `usage_restrictions`、阅读单元 `content.structure_issues`: 扫描页去除两条“数值尚未对齐”历史误标，真实结构问题保留。电子页保留限制。
- `transcript` 仍是完整原始审计转录，包含历史元数据；不是当前阅读/定位判定。页面级 `page.quality_grade` 不变。`view=all` 的 `content` 同样保留原始历史限制，当前展示判断使用顶层 `quality` 与 `coordinates`。

R4 逐单元检查原始 OCR bbox 位于 0–1000、页号及批内页映射一致、无映射异常信号、转换矩阵有效、换算后的 native/display bbox 都在页内。表格复用其原块的坐标证据。没有因 OCR、扫描正文横向、PDF rotation 本身降级。原始坐标与全部单元仍可审计回放。

## 验证

先写 8 个回归测试，旧实现出现 4 failure、7 error（含 subtest），记录在 `tests-before.txt`。其中全量内容相等断言随后按 JSON 存储语义统一 tuple/list，异常坐标断言由硬编码数组下标改为 `ocr:0` 原块 ID，避免依赖回放与现场水印块数量一致。新增电子页原值保持与真实旋转矩阵换算测试，共 10 个专项用例。

测试只使用 `pharmacy_review_prp_test` 和真实 PDF + 已捕获 OCR 回放；网络传输被 mock/测试隔离机制阻断。最终统计见 `targeted-final.txt`、`full-final.txt`、`baseline-comparison.json`。

最终结果：定向 57/57 通过（31.019 秒）；全量 10406 个测试（216.575 秒），91 failures、219 errors、63 skipped。按失败身份去重后基线 305 项、本次 309 项：新增只有已知 ps 沙箱 5 项，未知新增 0 项；基线 readiness 偶发失败 1 项本次未出现。两次测试的数据库连接日志均仅为 pharmacy_review_prp_test。代码哈希在全量完成后核对无漂移。READY。
