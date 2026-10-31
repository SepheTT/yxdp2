"""Verify artifact identities and absence of complete record IDs or returned excerpts."""
import hashlib
import json
import reproof as r


def main():
    report = r.OUT.with_suffix('.md')
    draft_path = r.OUT.with_suffix('.registration-draft.json')
    draft = json.loads(draft_path.read_text())
    baseline = json.loads(r.OUT.with_name('record-real-acceptance-2026-10-30.evidence').with_suffix('.registration-draft.json').read_text())
    assert draft.keys() == baseline.keys()
    snap = json.loads((r.OUT / 'snapshot-after.json').read_text())
    live = r.snapshot('snapshot-final.json')
    assert live == snap
    assert len(draft['records']) == 8
    report_hash = hashlib.sha256(report.read_bytes()).hexdigest()
    for item, old in zip(draft['records'], baseline['records']):
        assert item.keys() == old.keys()
        assert item['result_hash'] == report_hash
        assert item['implementation_hash'] == live['bindings'][item['binding_ref']]['implementation_hash']
        assert item['dependencies'] == live['dependencies']
        assert item['approved_by'] is None and item['approved_at'] is None
    assert r.api('/health')[0] == 200
    inventory = json.loads((r.OUT / 'inventory.json').read_text())
    run_ids = [x['run_id'] for x in inventory if x.get('run_id')]
    original = json.loads((r.OLD / 'dataset-identity.json').read_text())
    version_ids = list(original['mapping'].values())
    with r.db() as c:
        records = c.execute('SELECT encounter_id,version_id FROM encounter_versions WHERE version_id=any(%s)', (version_ids,)).fetchall()
        sources = c.execute("SELECT payload_json FROM patient_record_returned_sources WHERE payload_json::jsonb->>'general_run_id'=any(%s)", (run_ids,)).fetchall()
        assert c.execute('SHOW default_transaction_read_only').fetchone()['default_transaction_read_only'] == 'on'
        assert c.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
    identifiers = {str(v) for row in records for v in row.values()}
    excerpts = {r.obj(row['payload_json']).get('excerpt', '') for row in sources}
    excerpts = {x for x in excerpts if len(x) >= 40}
    paths = [report, draft_path] + sorted(x for x in r.OUT.iterdir() if x.is_file())
    for path in paths:
        text = path.read_text()
        assert not any(value in text for value in identifiers), 'record identifier leakage'
        assert not any(value in text or json.dumps(value, ensure_ascii=False)[1:-1] in text
                       or json.dumps(value, ensure_ascii=True)[1:-1] in text for value in excerpts), 'record excerpt leakage'
    protected = json.loads((r.OUT / 'protected-before.json').read_text())
    assert all(hashlib.sha256((r.ROOT / p).read_bytes()).hexdigest() == digest for p, digest in protected.items())
    r.dump('privacy-verification.json', dict(checked_files=len(paths), checked_record_identifiers=len(identifiers),
        checked_distinct_record_excerpts=len(excerpts), complete_record_identifiers_found=0,
        returned_record_excerpts_found=0, draft_format_matches_1030=True, result_hash_matches=True,
        implementation_hash_matches_current_catalog=8, approval_fields_null=True, protected_files_unchanged=True))
    paths = [report, draft_path] + sorted(x for x in r.OUT.iterdir() if x.is_file() and x.name != 'manifest.json')
    r.dump('manifest.json', dict(files=[dict(path=str(p.relative_to(r.ROOT)), bytes=p.stat().st_size,
        sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths]))
    print(json.dumps(dict(artifacts=len(paths), privacy_check='passed', current_implementation_hashes=8,
        formal_registration_unchanged=True)))


if __name__ == '__main__':
    main()
