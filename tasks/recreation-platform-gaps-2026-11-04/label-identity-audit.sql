SELECT json_build_object(
      'total_labels',count(*),
      'with_confirmed_card',count(*) FILTER (WHERE has_card),
      'stored_needs_review',count(*) FILTER (WHERE identity_card_state='needs_review'),
      'pending_without_card',count(*) FILTER (WHERE NOT has_card),
      'old_invalid_confirmed_cards',count(*) FILTER (WHERE has_card AND NOT old_valid),
      'old_snapshot_mismatch',count(*) FILTER (WHERE has_card AND NOT old_snapshot_matches),
      'same_file_proven',count(*) FILTER (WHERE has_card AND file_matches),
      'automatic_only_review',count(*) FILTER (WHERE has_card AND automatic_review),
      'new_confirmed',count(*) FILTER (WHERE new_valid),
      'recoverable_confirmations',count(*) FILTER (WHERE has_card AND NOT old_valid AND new_valid),
      'recoverable_readable_catalog_entries',count(*) FILTER (WHERE has_card AND NOT old_valid AND new_valid
        AND source_version_state='current' AND NOT default_retrieval_excluded AND is_searchable AND index_status='success'),
      'still_invalid_confirmed_cards',count(*) FILTER (WHERE has_card AND NOT new_valid),
      'file_identity_unproven',count(*) FILTER (WHERE has_card AND NOT file_matches))
    FROM (SELECT d.*, d.identity_card_json IS NOT NULL AS has_card,
      COALESCE(d.identity_card_json->'source_snapshot'->>'parse_run_id'=d.active_parse_run_id
        AND d.identity_card_json->'source_snapshot'->>'projection_id'=d.active_retrieval_projection_id
        AND (d.identity_card_json->'source_snapshot'->>'file_sha256') IS NOT DISTINCT FROM f.file_sha256
        AND (d.identity_card_json->'source_snapshot'->>'projection_hash') IS NOT DISTINCT FROM d.active_projection_hash,false)
        AS old_snapshot_matches,
      COALESCE(d.identity_card_state='confirmed'
        AND d.identity_card_json->'source_snapshot'->>'parse_run_id'=d.active_parse_run_id
        AND d.identity_card_json->'source_snapshot'->>'projection_id'=d.active_retrieval_projection_id
        AND (d.identity_card_json->'source_snapshot'->>'file_sha256') IS NOT DISTINCT FROM f.file_sha256
        AND (d.identity_card_json->'source_snapshot'->>'projection_hash') IS NOT DISTINCT FROM d.active_projection_hash,false)
        AS old_valid,
      COALESCE((d.identity_card_json->'source_snapshot'->>'file_sha256') IS NOT NULL
        AND f.file_sha256 IS NOT NULL AND d.source_file_id IS NOT NULL
        AND d.identity_card_json->'source_snapshot'->>'file_sha256'=f.file_sha256
        AND (CASE WHEN d.identity_card_json->'source_snapshot' ? 'source_file_id'
            THEN d.identity_card_json->'source_snapshot'->>'source_file_id'=d.source_file_id
            ELSE EXISTS (SELECT 1 FROM document_retrieval_projections ip
                JOIN document_parse_runs ir ON ir.parse_run_id=ip.parse_run_id
                WHERE ip.source_document_id=d.doc_id
                  AND ir.source_file_id=d.source_file_id
                  AND ir.source_file_sha256=f.file_sha256
                  AND ip.parse_run_id=d.identity_card_json->'source_snapshot'->>'parse_run_id'
                  AND ip.projection_id=d.identity_card_json->'source_snapshot'->>'projection_id'
                  AND ip.projection_hash=d.identity_card_json->'source_snapshot'->>'projection_hash') END), false) AS file_matches,
      EXISTS (SELECT 1 FROM kb_document_identity_events ie
        WHERE ie.doc_id=d.doc_id AND ie.after_revision<=d.identity_card_revision
          AND ie.action IN ('extract','extract_reuse') AND ie.actor='system'
          AND ie.reason='canonical activation'
          AND ie.payload_json->'metadata'=d.identity_card_draft_json
          AND EXISTS (SELECT 1 FROM kb_document_identity_events ic
              WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
          AND d.identity_card_revision=(SELECT max(it.after_revision)
              FROM kb_document_identity_events it WHERE it.doc_id=ie.doc_id)
          AND (SELECT count(*) FROM kb_document_identity_events it WHERE it.doc_id=ie.doc_id
              AND it.after_revision > (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                  WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')) =
            d.identity_card_revision - (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
          AND NOT EXISTS (SELECT 1 FROM kb_document_identity_events im
              WHERE im.doc_id=ie.doc_id AND im.after_revision >
                (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                 WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
              AND NOT (im.action='preference' OR (im.action IN ('extract','extract_reuse')
                  AND im.actor='system' AND im.reason='canonical activation')))) AS automatic_review,
      (d.identity_card_json IS NOT NULL
        AND COALESCE((d.identity_card_json->'source_snapshot'->>'file_sha256') IS NOT NULL
        AND f.file_sha256 IS NOT NULL AND d.source_file_id IS NOT NULL
        AND d.identity_card_json->'source_snapshot'->>'file_sha256'=f.file_sha256
        AND (CASE WHEN d.identity_card_json->'source_snapshot' ? 'source_file_id'
            THEN d.identity_card_json->'source_snapshot'->>'source_file_id'=d.source_file_id
            ELSE EXISTS (SELECT 1 FROM document_retrieval_projections ip
                JOIN document_parse_runs ir ON ir.parse_run_id=ip.parse_run_id
                WHERE ip.source_document_id=d.doc_id
                  AND ir.source_file_id=d.source_file_id
                  AND ir.source_file_sha256=f.file_sha256
                  AND ip.parse_run_id=d.identity_card_json->'source_snapshot'->>'parse_run_id'
                  AND ip.projection_id=d.identity_card_json->'source_snapshot'->>'projection_id'
                  AND ip.projection_hash=d.identity_card_json->'source_snapshot'->>'projection_hash') END), false)
        AND (d.identity_card_state='confirmed' OR
            (d.identity_card_state='needs_review' AND EXISTS (SELECT 1 FROM kb_document_identity_events ie
        WHERE ie.doc_id=d.doc_id AND ie.after_revision<=d.identity_card_revision
          AND ie.action IN ('extract','extract_reuse') AND ie.actor='system'
          AND ie.reason='canonical activation'
          AND ie.payload_json->'metadata'=d.identity_card_draft_json
          AND EXISTS (SELECT 1 FROM kb_document_identity_events ic
              WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
          AND d.identity_card_revision=(SELECT max(it.after_revision)
              FROM kb_document_identity_events it WHERE it.doc_id=ie.doc_id)
          AND (SELECT count(*) FROM kb_document_identity_events it WHERE it.doc_id=ie.doc_id
              AND it.after_revision > (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                  WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')) =
            d.identity_card_revision - (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
          AND NOT EXISTS (SELECT 1 FROM kb_document_identity_events im
              WHERE im.doc_id=ie.doc_id AND im.after_revision >
                (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                 WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
              AND NOT (im.action='preference' OR (im.action IN ('extract','extract_reuse')
                  AND im.actor='system' AND im.reason='canonical activation'))))))) AS new_valid
      FROM kb_documents d LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_type='drug_label') checked;
