# 里程碑 C 正文补录确认凭据

本次需要补做 SQL 2。第 5、8 行的当前版投影已有需要送达的原文，其中三条摘录落在补录过的原文块里。源读取器按每个目标版次在库中的实际确认事件核验全部生效操作。原件中嵌入的回执是校验对象，数据库中的草稿哈希和确认事件才是对照来源。

按 SQL 1 的 `has_text_supplement_repair` 标记核对了 10 个版本记录。7 个当前文档有生效补录，`effective_operations(document_ir)` 取出的去重结果为以下 17 个元组。3 份历史版的有效操作数均为 0。

请在中间机作业锁内使用 `psql -X -qAt -v ON_ERROR_STOP=1` 执行，将标准输出保存到本机 `/Users/ryan/.yxdp2/qa/label-feedback-20261120/evidence/delivery/supplement-confirmations.jsonl`。每行一个 JSON 对象。请保留空结果行及原样的确认 JSON。活跃版次若已改变，仍按以下冻结元组取凭据。

```sql
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

WITH wanted(doc_id, draft_id, revision) AS (VALUES
    ('066ba661-f854-4b87-9396-7367467cd34e', 'tsd_55a0ba12191e40aa9982537bb3c742b6', 1),
    ('0aa77c17-b626-4407-9f7e-df63e26f8c6e', 'tsd_04d84f9869e84cb0a8133772df3247c5', 1),
    ('3a1f99a0-b3bf-4a5e-a7f9-46ea9c4031c2', 'tsd_59607e018ddf4fc4af60f4268d7d26f8', 1),
    ('3fb79318-c241-4f30-84b4-ae01a2308a87', 'tsd_15db794929ff4ddda4e0595724f752d8', 1),
    ('3fb79318-c241-4f30-84b4-ae01a2308a87', 'tsd_382d650b2a004be3b6605af32cd73724', 1),
    ('3fb79318-c241-4f30-84b4-ae01a2308a87', 'tsd_ec4fc19a30e94cfaacf5d08050571d37', 1),
    ('3fb79318-c241-4f30-84b4-ae01a2308a87', 'tsd_ff775b4ef710425aa516ff1bdf3c31b6', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_1234e18945f14ea3a16e9de704be62a2', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_2a8aec3dbfd04d629eb95ac0513f07ac', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_412896f2c1284385863154ef6b6ed666', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_4d1ebc6f72f34bbd95d4d2582753ace3', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_4e4df23ce9aa4e6782b7d58958465adc', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_5e9b424ac42544958cd37530b3345a18', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_a867601e63d84658ad2a049555e73d75', 1),
    ('879a5c27-ddc8-4c5d-8d29-673bbf84e30e', 'tsd_f7f033f22a374282b52fd499dfdecfc0', 1),
    ('9f89bee1-af8c-4dc8-9d3e-c572dde8f0fe', 'tsd_4a6560fdf06848ae980e25c5b6f6402b', 1),
    ('c36e15ac-f13b-431e-8b90-796e27e8699e', 'tsd_916b4e6744504f9a97bc8f2f4c2f4557', 1)
)
SELECT jsonb_build_object(
    'doc_id', w.doc_id,
    'draft_id', w.draft_id,
    'revision', w.revision,
    'draft_present', d.draft_id IS NOT NULL,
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
LEFT JOIN text_supplement_drafts d
    ON d.doc_id=w.doc_id AND d.draft_id=w.draft_id AND d.revision=w.revision
ORDER BY w.doc_id,w.draft_id,w.revision;

COMMIT;
```

范围仅限上述 17 个草稿修订号和它们的确认事件。无需草稿正文、图片或会话记录。取回后逐项核对数据库草稿哈希及确认 JSON 与相应 IR 回执一致，再走真实原文读取路径。
