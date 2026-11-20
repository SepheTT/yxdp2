# 里程碑 C 送达重放取数单

请在中间机作业锁内按同一只读快照取数，结果交付到本机 `/Users/ryan/.yxdp2/qa/label-feedback-20261120/evidence/delivery/`。本轮验收使用 65 道 `chunk_verified` 且非 D 类的题，共 349 条摘录。范围为这 65 道题的标准资料、摘录原文和 B 回放实际锁定资料的并集，共 100 个实际文档 ID。`none_in_library` 是缺口标记。

当前版本用于 C 的验收。第 5、8 行历史对比仅追踪登记及复测尝试中冻结的指定文档版本。冻结版本已清理、没有投影 ID 或找不到原始回执时，请保留缺项记录。保留源文档和版本哈希，不将较新的版次当成历史读回。

## SQL 1　精确版本和投影行

用 `psql -X -qAt -v ON_ERROR_STOP=1` 执行，将标准输出保存为 `document-versions.jsonl`。每行一个 JSON 对象。文档缺失时当前版本行仍保留，`document_present` 为 false。当前快照保留活跃指针及实际状态，由重放按真实入口判断可读性。历史行标为 `frozen_history`。

```sql
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

WITH wanted(doc_id) AS (VALUES
    ('001fa701-8b56-4955-b642-681c91e79bab'),
    ('020b71f6-51b1-4e77-bf85-4882e7896b66'),
    ('048d72c4-1974-4db2-a9de-ec3dc8f85ef9'),
    ('054f79e7-06ed-4c79-a813-5962d7598771'),
    ('066ba661-f854-4b87-9396-7367467cd34e'),
    ('085184ff-0056-4b5d-9f89-7facfdd0b5a4'),
    ('0aa77c17-b626-4407-9f7e-df63e26f8c6e'),
    ('10537c2b-4ea0-4358-b79f-4b05b2232e2a'),
    ('11329bf5-8827-497a-b5c6-a7c3be5323c9'),
    ('140d9619-35f2-4754-898c-f974bb6fdace'),
    ('197ac04e-1bf7-41f9-90a2-c24245981521'),
    ('1b1b2716-5434-4986-8942-c530a95f53ba'),
    ('1b359bd0-30ea-4d3c-bf5a-4dc1af717620'),
    ('1d0445f7-1ff1-4426-9d3b-2da966399d23'),
    ('1f30702a-bbac-46ae-a989-9abfa9ae08c3'),
    ('1f92b1ab-652b-4d9e-8b51-8120a4a2051b'),
    ('25d381d1-8a20-412f-b006-1a8e18b3aa10'),
    ('285fb7ec-f36d-44b6-be5d-84b48c6149cb'),
    ('2a161d5f-518b-4882-9cba-6d1999d78d1f'),
    ('2ac912eb-1a0f-4135-ad97-4d584801f8d3'),
    ('303c81ea-1951-4431-bd69-571cb93a61dd'),
    ('316d2dee-96a7-46f6-a596-6f71c3962c27'),
    ('32b980ba-816a-4530-8407-d781b7aa5e50'),
    ('370cd690-2006-456c-ae93-492ad3cd27cf'),
    ('3756cbf2-bdd1-4a79-b63a-d220bdd9c6eb'),
    ('394020d4-3d2b-4d27-ae2f-a9cd0bb27916'),
    ('3a1f99a0-b3bf-4a5e-a7f9-46ea9c4031c2'),
    ('3bf3f464-ce8e-4939-a2e4-5aafa9b07295'),
    ('3ca2ed93-83cb-4958-9925-0b1a80cc5b5e'),
    ('3d0f79a6-dcfa-4d47-a9b8-afc21b7d4415'),
    ('3f0ce62a-43bb-4c08-bc9b-23903572ff4e'),
    ('3f97b1b9-893e-455d-a652-4d6d44fdf73a'),
    ('3fb79318-c241-4f30-84b4-ae01a2308a87'),
    ('4ef59b4a-0f88-4b42-88ad-1685171b73eb'),
    ('52f72c8c-0dfa-4a70-ab62-4ba5a49cf0d1'),
    ('569e3eaa-5dc7-470b-bd12-bb9a9202c9eb'),
    ('57577ec7-20e8-4005-ab2e-ba1afd5cdf97'),
    ('57868be0-3ad6-4192-aff7-ae30d134ca7d'),
    ('5d9d2fb8-d9fd-4d4d-b216-41518f7e4106'),
    ('5f519bae-1082-480e-a3f0-e7c45e90560b'),
    ('6a405849-0879-42a8-b011-bebb227f5282'),
    ('6c364514-2830-483b-a557-a2eda8361f0e'),
    ('6e205b75-0602-40a5-a493-47efde47f2ac'),
    ('6f63cee7-8791-417c-a5de-fd37ca7074d2'),
    ('716382a8-3180-480b-96cf-11305bcd0efa'),
    ('72b616ca-b0c7-4f2b-b91b-bf3adf02e673'),
    ('7353d5be-aeac-4ecf-b01b-801b72e1d60a'),
    ('7658fd66-3568-440e-a55e-0bad492d9f3a'),
    ('766d50ef-87ce-43c3-8776-d8f855130845'),
    ('7776ee2d-4309-4f6d-b535-ccf73631e3ea'),
    ('7ba5e87b-d971-4393-affa-740d7d4f1974'),
    ('7ce29c5a-8418-495e-9053-f5aaef672d28'),
    ('7e4d2225-a303-478d-a064-3ab92aba772e'),
    ('809cdbca-9a6a-4fdd-9ff7-23139ab562df'),
    ('81367691-df53-4ffb-82c2-068d2d9b9b31'),
    ('873535cd-a654-46cf-a941-cfef5b016350'),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e'),
    ('920e1fd9-dc57-4e67-ae8c-7cfc7bc0cc3e'),
    ('92b370bb-b134-4cef-bafa-1e79dfd5f1ef'),
    ('9bed69c4-9823-4c5c-a9ae-31278b207d3f'),
    ('9d407353-2a27-40ab-873e-2adb40f328f3'),
    ('9e9213c0-e48d-4fc6-a535-72d60fc8aeb2'),
    ('9f89bee1-af8c-4dc8-9d3e-c572dde8f0fe'),
    ('a3c55d06-b10c-4924-850c-c92b099bcb1c'),
    ('a685b340-fb94-47ea-8f40-f795e59bc346'),
    ('a76d9709-5554-41da-b715-3c6f5621cb55'),
    ('a89a96d8-7385-4a31-a5f2-bc913b4cf671'),
    ('ade02e2a-a8b0-4b77-9952-914f6389521e'),
    ('b28fa159-5cde-413d-872f-002197b68a21'),
    ('b3dd975a-3924-41a3-90cb-aecf5d2dd466'),
    ('b98c2401-94eb-4da3-a963-2f97baa9f3b4'),
    ('c36e15ac-f13b-431e-8b90-796e27e8699e'),
    ('c544bac5-a048-4d41-a109-4aac78759bfc'),
    ('c549605d-29b7-40e9-a44d-3b0238105cc0'),
    ('c6277ece-ac05-4fb3-9ca0-e362037f57ef'),
    ('c9b9ff30-dd97-4e24-815c-6c2cb0c1fa6e'),
    ('cac4c115-0f74-49f4-bf45-92229adcfd34'),
    ('d1a2ace6-28c5-452a-811a-6b1005d21d47'),
    ('d26d64c0-ece4-4723-988a-104bc233a1af'),
    ('d2a64a26-3793-47b1-a6e7-d02485ac7ebd'),
    ('d8fb3d7c-6e3a-405a-a203-19ce003180d9'),
    ('dddcfc30-dd7f-4b49-9c10-2308bcafbd57'),
    ('de9bab2c-7370-4138-b7c7-7f53c5b43a2a'),
    ('df9f133c-8a93-44f0-a4e1-64c604821016'),
    ('e02870d1-2023-4969-8c6b-df416afb3772'),
    ('e2f6e545-26a9-4dae-82a0-df9ee3749a4a'),
    ('e37b87a6-78bd-44d3-b66b-26d677fe0669'),
    ('e4155821-6294-469d-9f13-a55656f53659'),
    ('e470af12-192a-4c83-9812-713e33d0ed97'),
    ('e4e62d36-ee8d-41f4-ac11-e5737006131a'),
    ('e608a2ad-7f52-4d78-acd5-0f27a3504ea7'),
    ('e927d420-5927-480b-adfc-a96689270938'),
    ('e946e1e0-c256-4e54-8cec-9fbad8264e6a'),
    ('ebd4d4a3-83e3-4676-bf85-2230eaf2e4a4'),
    ('eed5bd79-a9c6-49ab-8dc2-6ded838b4dec'),
    ('eefe872e-4622-4dec-b1e1-3cd43f804d49'),
    ('f17e7e9a-6306-4e6e-a376-386c248a35a1'),
    ('f2043dd6-3143-404c-a78e-3b7a90c17635'),
    ('f63ba106-37da-436a-ab4e-b5c220b908a1'),
    ('f6b31ad1-7278-4a7c-8025-92a64bc1ff97')
),
probe(ledger_row, session_id, seq, doc_id) AS (VALUES
    (5, '22e5b3d1-e662-4026-b574-b75e78a49415', 9, '066ba661-f854-4b87-9396-7367467cd34e'),
    (5, '7cb695c2-0925-4197-a754-fc564c30054e', 1, '066ba661-f854-4b87-9396-7367467cd34e'),
    (5, '7cb695c2-0925-4197-a754-fc564c30054e', 17, '066ba661-f854-4b87-9396-7367467cd34e'),
    (5, '7cb695c2-0925-4197-a754-fc564c30054e', 21, '066ba661-f854-4b87-9396-7367467cd34e'),
    (5, 'f964a28f-a8e1-40f0-8fa5-f505330494b0', 81, '066ba661-f854-4b87-9396-7367467cd34e'),
    (8, 'f75ec3ae-e0d5-4f1c-88ab-0db682a4896a', 53, '9f89bee1-af8c-4dc8-9d3e-c572dde8f0fe'),
    (8, '7cb695c2-0925-4197-a754-fc564c30054e', 13, '9f89bee1-af8c-4dc8-9d3e-c572dde8f0fe')
),
history AS (
    SELECT h.ledger_row, h.session_id, h.seq, h.doc_id, t.turn_id, t.error_code,
           t.dispatch_context_json->'source_qa' AS frozen,
           t.dispatch_context_json->'source_qa_execution' AS execution,
           picked.doc
      FROM probe h
      LEFT JOIN chat_messages m ON m.session_id=h.session_id AND m.seq=h.seq AND m.role='user'
      LEFT JOIN chat_agent_turns t ON t.chat_session_id=m.session_id AND t.user_message_id=m.message_id
      LEFT JOIN LATERAL (
          SELECT x AS doc
            FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(t.dispatch_context_json#>'{source_qa,context,documents}')='array'
                     THEN t.dispatch_context_json#>'{source_qa,context,documents}'
                     ELSE '[]'::jsonb END
            ) x
           WHERE x->>'source_document_id'=h.doc_id
      ) picked ON true
),
history_pins AS (
    SELECT h.*, nullif(h.doc->>'parse_run_id','') AS parse_run_id,
           nullif(h.doc->>'retrieval_projection_id','') AS projection_id
      FROM history h
),
versions AS (
    SELECT w.doc_id, d.active_parse_run_id AS parse_run_id,
           d.active_retrieval_projection_id AS projection_id, 'active'::text AS origin
      FROM wanted w LEFT JOIN kb_documents d ON d.doc_id=w.doc_id
    UNION
    SELECT h.doc_id, h.parse_run_id, h.projection_id, 'frozen_history'::text
      FROM history_pins h
      LEFT JOIN kb_documents d ON d.doc_id=h.doc_id
     WHERE h.parse_run_id IS NOT NULL AND h.projection_id IS NOT NULL
       AND (h.parse_run_id,h.projection_id)
           IS DISTINCT FROM (d.active_parse_run_id,d.active_retrieval_projection_id)
)
SELECT jsonb_build_object(
    'doc_id', v.doc_id, 'parse_run_id', v.parse_run_id, 'projection_id', v.projection_id,
    'version_origin', v.origin, 'document_present', d.doc_id IS NOT NULL,
    'document', CASE WHEN d.doc_id IS NULL THEN NULL ELSE jsonb_build_object(
        'doc_title', d.doc_title, 'doc_type', d.doc_type, 'version_label', d.version_label,
        'source_file_id', d.source_file_id, 'original_name', f.original_name,
        'file_sha256', f.file_sha256, 'file_lifecycle_status', f.lifecycle_status,
        'active_parse_run_id', d.active_parse_run_id,
        'active_retrieval_projection_id', d.active_retrieval_projection_id,
        'active_projection_hash', d.active_projection_hash, 'index_status', d.index_status,
        'is_searchable', d.is_searchable, 'availability_state', d.availability_state,
        'source_version_state', d.source_version_state,
        'default_retrieval_excluded', d.default_retrieval_excluded,
        'retrieval_tier', d.retrieval_tier, 'lifecycle_identity', d.lifecycle_identity,
        'lifecycle_hash', d.lifecycle_hash
    ) END,
    'parse', CASE WHEN pr.parse_run_id IS NULL THEN NULL ELSE jsonb_build_object(
        'source_document_id', pr.source_document_id, 'source_file_id', pr.source_file_id,
        'source_file_sha256', pr.source_file_sha256, 'parse_status', pr.parse_status,
        'parser_backend', pr.parser_backend, 'document_ir_hash', pr.document_ir_hash,
        'document_ir_path', pr.artifact_paths_json::jsonb#>>'{files,document_ir.json}',
        'document_ir_file_hash', pr.artifact_paths_json::jsonb#>>'{hashes,document_ir.json}'
    ) END,
    'projection', CASE WHEN rp.projection_id IS NULL THEN NULL ELSE jsonb_build_object(
        'source_document_id', rp.source_document_id, 'parse_run_id', rp.parse_run_id,
        'projection_id', rp.projection_id, 'projection_identity_hash', rp.projection_identity_hash,
        'projection_hash', rp.projection_hash, 'schema_version', rp.schema_version,
        'status', rp.status, 'chunk_count', rp.chunk_count, 'parent_count', rp.parent_count,
        'stats_json', rp.stats_json, 'structure_annotation_id', rp.structure_annotation_id,
        'artifact_path', rp.artifact_path
    ) END,
    'annotation', CASE WHEN a.annotation_id IS NULL THEN NULL ELSE jsonb_build_object(
        'annotation_id', a.annotation_id, 'annotation_identity_hash', a.annotation_identity_hash,
        'annotation_hash', a.annotation_hash, 'document_ir_hash', a.document_ir_hash,
        'schema_version', a.schema_version, 'ruleset_version', a.ruleset_version,
        'status', a.status, 'artifact_path', a.artifact_path
    ) END,
    'chunks', coalesce((
        SELECT jsonb_agg(to_jsonb(c) ORDER BY c.chunk_order,c.kb_chunk_id)
          FROM (
            SELECT k.kb_chunk_id, k.doc_id, k.parse_run_id, k.projection_id,
                   k.chunk_order, k.chunk_kind, k.page_no, k.page_order_index,
                   k.paragraph_id, k.unit_index, k.source_unit_id, k.source_ref_json,
                   k.window_index, k.window_count, k.semantic_parent_id, k.child_order_in_parent,
                   k.structure_annotation_id, k.section_path_json, k.structure_source_kind,
                   k.evidence_text, k.evidence_text_hash, k.chunk_text, k.text_hash,
                   k.projection_hash, k.projection_status, k.retrieval_tier,
                   k.lifecycle_identity, k.lifecycle_hash
              FROM kb_chunks k
             WHERE k.doc_id=v.doc_id AND k.parse_run_id=v.parse_run_id AND k.projection_id=v.projection_id
          ) c
    ), '[]'::jsonb),
    'blocks', coalesce((
        SELECT jsonb_agg(to_jsonb(b) ORDER BY b.page_no,b.order_index,b.block_id)
          FROM (SELECT block_id,source_block_id,page_no,order_index,block_kind,role_hint,
                       locator,text_hash,block_hash,source_ref_json
                  FROM document_blocks WHERE parse_run_id=pr.parse_run_id) b
    ), '[]'::jsonb),
    'tables', coalesce((
        SELECT jsonb_agg(to_jsonb(t) ORDER BY t.page_no,t.order_index,t.table_id)
          FROM (SELECT table_id,page_no,page_numbers_json,order_index,caption_json,footnote_json,
                       header_rows_json,structure_status,matrix_status,slot_map_hash,
                       source_block_ids_json,table_asset_hash,row_count,column_count
                  FROM document_tables WHERE parse_run_id=pr.parse_run_id) t
    ), '[]'::jsonb),
    'table_row_index', coalesce((
        SELECT jsonb_agg(to_jsonb(i) ORDER BY i.table_id,i.row_id)
          FROM (SELECT DISTINCT table_id,row_id FROM document_table_cells
                 WHERE parse_run_id=pr.parse_run_id) i
    ), '[]'::jsonb),
    'structure_nodes', coalesce((
        SELECT jsonb_agg(to_jsonb(n) ORDER BY n.start_page_number,n.start_page_order_index,n.structure_node_id)
          FROM (SELECT annotation_id,structure_node_id,parent_node_id,node_kind,label,level,
                       path_json,source_kind,source_provenance_json,eligibility,heading_block_id,
                       start_page_number,end_page_number,start_page_order_index,end_page_order_index,
                       start_source_unit_id,end_source_unit_id
                  FROM document_structure_nodes WHERE annotation_id=a.annotation_id) n
    ), '[]'::jsonb),
    'figure_index', coalesce((
        SELECT jsonb_agg(g.figure_id ORDER BY g.figure_id)
          FROM document_figures g WHERE g.parse_run_id=pr.parse_run_id
    ), '[]'::jsonb),
    'figure_reviews', coalesce((
        SELECT jsonb_agg(to_jsonb(g) ORDER BY g.reviewed_at DESC,g.review_id DESC)
          FROM (SELECT review_id,figure_id,graph_hash,decision,reviewed_at,reviewer_user_id
                  FROM document_figure_structure_reviews WHERE parse_run_id=pr.parse_run_id) g
    ), '[]'::jsonb),
    'has_text_supplement_repair', EXISTS (
        SELECT 1 FROM document_structure_repairs s
        WHERE s.source_document_id=v.doc_id AND s.repair_kind='text_supplement'
    ),
    'historical_probes', CASE WHEN v.origin='active' THEN coalesce((
        SELECT jsonb_agg(jsonb_build_object(
            'ledger_row', h.ledger_row, 'session_id', h.session_id, 'seq', h.seq,
            'turn_id', h.turn_id, 'error_code', h.error_code,
            'parse_run_id', h.parse_run_id, 'projection_id', h.projection_id,
            'source_file_sha256', h.doc->>'source_file_sha256',
            'target_document_ids', h.frozen#>'{context,delivery_requirement,target_document_ids}',
            'whole_document_policy', h.frozen->>'whole_document_policy',
            'whole_document_scope_policy', h.frozen->>'whole_document_scope_policy',
            'budget', h.execution->'budget',
            'target_source_pointers', coalesce((
                SELECT jsonb_object_agg(x.key, jsonb_build_object(
                    'doc_id', x.value->>'doc_id', 'parse_run_id', x.value->>'parse_run_id',
                    'projection_id', x.value->>'projection_id', 'chunk_id', x.value->>'chunk_id',
                    'source_type', x.value->>'source_type', 'evidence_text_hash', x.value->>'evidence_text_hash'))
                  FROM jsonb_each(CASE WHEN jsonb_typeof(h.execution->'sources')='object'
                                      THEN h.execution->'sources' ELSE '{}'::jsonb END) x
                 WHERE x.value->>'doc_id'=h.doc_id
            ), '{}'::jsonb)
        ) ORDER BY h.ledger_row,h.session_id,h.seq)
          FROM history_pins h WHERE h.doc_id=v.doc_id
    ), '[]'::jsonb) ELSE '[]'::jsonb END
)::text
FROM versions v
LEFT JOIN kb_documents d ON d.doc_id=v.doc_id
LEFT JOIN files f ON f.file_id=d.source_file_id
LEFT JOIN document_parse_runs pr ON pr.parse_run_id=v.parse_run_id AND pr.source_document_id=v.doc_id
LEFT JOIN document_retrieval_projections rp ON rp.projection_id=v.projection_id
      AND rp.parse_run_id=v.parse_run_id AND rp.source_document_id=v.doc_id
LEFT JOIN document_structure_annotations a ON a.annotation_id=rp.structure_annotation_id
      AND a.parse_run_id=v.parse_run_id AND a.source_document_id=v.doc_id
ORDER BY v.doc_id,v.origin,v.parse_run_id,v.projection_id;

COMMIT;
```

不在 SQL 内替片段推定 `source_type`。`kb_chunks` 存的是 `chunk_kind`、位置与引用信息。真实网关结合所导出的 `document_blocks`、`document_tables`、行索引和原文文件判型及核验。请保留整份投影的原始行，包括标题、表标题、脚注、不可用单元和非规范层标记，便于核对缺段发生在哪一步。

## 文件原件与校验

按 SQL 1 的每个文档版本，从同一已发布版本的路径取以下原件，分别按 `artifacts/<doc_id>/<parse_run_id>/<projection_id>/` 保存，保持内容与文件名。

- `parse.document_ir_path` 对应的 `document_ir.json`，同时保留 SQL 中的 `document_ir_file_hash` 和 `document_ir_hash`。
- `projection.artifact_path` 对应的 `retrieval_projection.json` 和同目录的 `retrieval_projection_manifest.json`。保留投影哈希和 `stats_json` 中的表页安全回执。
- `annotation.artifact_path` 对应的 `structure_annotation.json` 和同目录的 `structure_annotation_manifest.json`。正文边界和完整章节需要其中的结构节点与原文单元映射。
- 另附 `missing-artifacts.jsonl`。每条给 `doc_id`、`parse_run_id`、`projection_id`、`artifact` 和缺失原因。正常完成时可为空。第 5、8 行若历史冻结文档数组已没有这些版本指针，附记这两个案例即可。

这里只需要精确入库原文和可核验投影，无需 PDF、原始 OCR 包、会话正文、模型输入或密钥。留存的历史资料若只剩检索切片，请单独标注，勿与当前投影混合。

## SQL 2　正文补录确认凭据

仅当 SQL 1 中 `has_text_supplement_repair=true`，且该导出版本的原文有已生效补录操作时运行。按原文中的 `effective_operations`（见代码）填入具体 `(doc_id,draft_id,revision)` 元组，保存为 `supplement-confirmations.jsonl`。这些行用于原阅读器重新核验补录投影。其余文档无需此文件。

```sql
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
WITH wanted(doc_id, draft_id, revision) AS (
    SELECT doc_id, draft_id, revision
      FROM jsonb_to_recordset(:'supplement_operations'::jsonb)
           AS p(doc_id text, draft_id text, revision integer)
)
SELECT jsonb_build_object(
    'doc_id', w.doc_id, 'draft_id', w.draft_id, 'revision', w.revision,
    'draft_payload_hash', d.payload_hash,
    'confirmations', coalesce((
        SELECT jsonb_agg(e.payload_json::jsonb ORDER BY e.created_at,e.event_id)
          FROM text_supplement_events e
         WHERE e.doc_id=w.doc_id AND e.subject_id=w.draft_id
           AND e.event_kind='confirm'
           AND e.payload_json::jsonb->>'revision'=w.revision::text
    ), '[]'::jsonb)
)::text
FROM wanted w
LEFT JOIN text_supplement_drafts d ON d.doc_id=w.doc_id AND d.draft_id=w.draft_id AND d.revision=w.revision;
COMMIT;
```

SQL 2 的 `supplement_operations` 是 psql 参数，值为 JSON 数组，例如 `[{"doc_id":"…","draft_id":"…","revision":1}]`。两次查询都只读，按同一作业锁取数。补录回执中参与哈希的字段按原样保存于取证目录。
