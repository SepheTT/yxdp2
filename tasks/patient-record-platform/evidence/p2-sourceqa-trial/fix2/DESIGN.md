# fix2：文书父级索引

目标：合并物理碎片并保留第二层文书身份；离线验证 s1 p28 长期医嘱、p29 临时医嘱不串读。Now：切片、文书阅读、v2 projection、评分继承行。Later：Claude 真实重建与复跑、决定是否扩展中文名称检查。Not needed：提示词、生成循环、第三层事实、KB、模型策略及新门禁。

## 实施前核实

- `backend/app/services/patient_record_structure.py:388`：节点有 start/end_unit_id、unit_ids、start/end_page；跨页是同一节点的有序 unit_ids。`:349` 校验无遗漏/重叠及页范围。`:412` 写 document_type，没有独立标题字段，显示名使用 document_type。
- `backend/app/services/patient_record_structure_storage.py` 的 publish 将 structure_id:序号写为 document_id；directory 仅返回当前 manifest 对应的 complete 结果，并校验 artifact。roles 标识 page_header/page_number/represented_by 等非正文或被表示单元。索引只读取物理 selected_source，不使用第三层。
- `backend/app/services/patient_record_sourceqa_index.py:53`（修改前）一物理单元一候选，标题为上传版本；`patient_record_sourceqa_reading.py:67`（修改前）同页邻居未过滤文书。标题占位和文书错配的链路成立。
- `backend/app/services/document_dual_layer_rag_service.py:921`：_rerank_text 拼 doc_title + text。
- `backend/app/services/agent_controlled_excerpt_tool_service.py:3192`：_public_units 将 doc_title 映射成 document_title；`source_qa_service.py:396` 的 model_sources 使用该映射。
- `backend/app/services/source_qa_contract.py:144`、`:160`：名称检查只匹配含数字或连字符的 Latin name，supported 仅来自 text，不读取 doc_title。`source_qa_service.py:488` 有可用纠正机会则请求一次纠正，否则标注；`:703` 与既有格式纠正共享机会。患者发布器对残余 name_citation_violations 拒绝正文。
- **Q03 结论：即使 doc_title 正确，中文“长期医嘱单[S1]”引用临时医嘱 S1 仍不会触发这个名称检查或纠正。** 本次提高检索/模型可见身份，不声称解决中文语义校验；不新增门禁。
- `backend/app/services/document_source_reading_service.py:36`：原预算是 24,000 字节（不是 24,576）、3 次读取，保持。

## 实现约束

文书归属优先精确 unit_ids，represented_by 映射回所属节点；明确标注的页眉/页码等无归属单元附着本页最近正文的文书，不能用页范围覆盖未知正文。未知正文或失败页按页回退并记录。片段不跨文书/页，约 600–1500 字；超长表逐行拆，单行超限保留完整并记录。表头是检索上下文，不复制进后续片段的证据 text；原文原本存在的表头仍是原文。每片保存 physical_spans（unit_id、representation、原单元字符区间、片段字符区间）。

索引 construction 和读取共用确定性切片；projection 升 v2 并绑定目录内容。旧索引保留，ready/检索三元组只接受当前 v2。阅读从命中片段按同文书距离展开，预算外片段记 omitted。定位收据保留组合物理范围及扫描提示。评分只将发布正文内合规继承列表/表格数据行算作条目，不将表头/分隔线或来源全文算作事实。

## 已实现接入与核验

- `backend/app/services/patient_record_structure_storage.py:122` 发布节点 ID；`:228` 读取当前 complete 目录。固定 s1 的 document_type 实际为“医嘱单（长期）”与“医嘱单（临时）”，展示别名映射为“长期医嘱单／临时医嘱单”；前者 p28，后者 p29–30。
- `backend/app/services/patient_record_sourceqa_index.py:48` 调用 directory；`:56` 构造索引上下文；`:41` v2 projection 将 items/roles/failed_pages 纳入身份；`:153` ready 读取同时检查当前目录是否变化。`:64` 索引和 hydrate 使用同一切片函数。`:149` 重建输出记录 fallback_pages 和 oversized_row_chunks。
- `backend/app/services/patient_record_sourceqa_chunks.py:15` 精确文书成员与 represented_by 映射，页眉等按最近正文归属，未匹配正文回退，未使用页范围猜测正文归属。`:46` 同页内物理行拆分；`:75` 约 1000 字聚合、一般上限 1500；短文书/页可以小于 600。单个超长行不截断，超预算记录缺口。`:91` physical_spans 是原单元 [start,end) 与片段 [chunk_start,chunk_end) 的映射。`:97` 标题包含物理页码及跨页文书内页序。
- 表头上下文取物理表的前导行（最多四行，后续含数字或过长行终止），覆盖 s1 的“起始/停止 + 日期/时间/内容”等多行表头；没有可验证列结构时不声称精确列操作。拆分优先原表 rows/HTML tr 边界，单元格内部换行不拆成独立行。每片 search_text 附同表上下文；复制上下文不混入 evidence_text/text。
- `backend/app/services/source_qa_service.py:419` 仅患者来源增加 table_header_context（citable=false）；text、既有提示词/循环/名称检查不变。表头上下文也计入 24,000 字节预算。
- `backend/app/services/patient_record_sourceqa_reading.py:55` 命中片段优先，其后按同文书内片段距离展开，允许同文书跨页；缺目录仅同回退页。不跨 record_document_id。预算之外记录 omitted_chunk_ids，无可读原文页记录 unread_pages；这些 trace 通过既有 `source_qa_service.py:662` reading_scope 送模型。
- `backend/app/services/patient_record_sourceqa_service.py:179` 收据使用组合片段 ID/representation=sourceqa_fragment，避免将合并文字伪称为第一个物理单元；physical_spans 保留真实单元区间，原页链接及扫描提示维持。
- `tasks/patient-record-platform/evaluation/phase2/prescore.py:17` 继承带冒号引导句最后一组引用，允许首次一空行，连续列表/表格数据行继承；开始继承后的空行、新段落或新显式引用重置。表头/分隔线不算事实；只评分已发布正文，不把来源全文算答案。

已知限制：中文文书名称错配仍不被现有名称检查识别；此次没有新增中文检查。真实召回/回答改善必须由 Claude 复跑证明。没有修改 KB 逻辑、第三层、qwen3.8-27b/思考关闭、180 秒上限及 fix1 发布条件。
