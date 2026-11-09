#!/usr/bin/env python3
"""Zero-model reproduction of the exact-reference sharing gap; no SQL writes.

The optional API probe is sent only after OpenAPI proves visibility_scope is
not an accepted PATCH field. It must be rejected and leave all source rows
unchanged. Never uploads/reparses a substitute or alters a product predicate.
"""
import argparse
import json
import logging
from pathlib import Path
import sys
import urllib.error
import urllib.request

from common import API, HERE, PRIVATE, REPO, ROOT, api, digest, install_env, login, save
from admin_evidence import assert_runtime_identity, load, now, readonly, require, safe_usage, usage_snapshot


def reference_snapshot():
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.general_authoring_service import bindable_file_where, _resolve_resources
    from app.services.library_access_service import resolve_readable_doc_ids
    receipt = load(PRIVATE/'reference-receipt.json')
    accounts = load(PRIVATE/'accounts.json')
    with readonly() as conn:
        doc = conn.execute('SELECT * FROM kb_documents WHERE doc_id=%s',(receipt['doc_id'],)).fetchone()
        file = conn.execute('SELECT * FROM files WHERE file_id=%s',(doc['source_file_id'],)).fetchone()
        parsed = conn.execute('SELECT * FROM document_parse_runs WHERE parse_run_id=%s',(doc['active_parse_run_id'],)).fetchone()
        ir = load_document_ir(conn,doc['active_parse_run_id'])
        roles = {}
        for role in ('admin','member'):
            uid = accounts[role]['user_id']
            predicate, params = bindable_file_where(user_id=uid,is_admin=role=='admin')
            bindable = conn.execute('SELECT EXISTS(SELECT 1 FROM files f WHERE file_id=%s AND '+predicate+') AS allowed',
                (file['file_id'],*params)).fetchone()['allowed']
            try:
                resolved = _resolve_resources(conn,resources=[dict(file_id=file['file_id'],role='reference')],user_id=uid,is_admin=role=='admin')
                resource_allowed = len(resolved) == 1
            except ValueError:
                resource_allowed = False
            roles[role] = dict(bindable=bindable,resource_resolver_allowed=resource_allowed,
                readable=resolve_readable_doc_ids(conn,user_id=uid,is_admin=role=='admin',requested_doc_ids=[doc['doc_id']])==[doc['doc_id']])
        assets = {p:digest((ROOT/'storage'/p).read_bytes()) for p in receipt['files']}
        require(doc['active_parse_run_id']==receipt['parse_run_id']
            and ir['document_ir']['ir_hash']==receipt['document_ir_hash']
            and file['file_sha256']==receipt['source_pdf_sha256']
            and digest(Path(file['stored_path']).read_bytes())==receipt['source_pdf_sha256']
            and all(sha==receipt['files'][p]['sha256'] for p,sha in assets.items()),'exact_seed_reference_changed')
        baseline = HERE/'e3-evidence/reference-before.json'
        if baseline.exists():
            require(file['file_id']==load(baseline)['file_id'],'exact_seed_file_identity_changed')
        return dict(doc_id=doc['doc_id'],file_id=file['file_id'],parse_run_id=doc['active_parse_run_id'],
            document_ir_hash=ir['document_ir']['ir_hash'],pdf_sha256=file['file_sha256'],
            pdf_bytes_sha256=digest(Path(file['stored_path']).read_bytes()),asset_hashes=assets,
            rows_sha256=digest(dict(file=file,doc=doc,parse=parsed)),
            file_scope=file['visibility_scope'],kb_tier=doc['kb_tier'],roles=roles,
            usage=safe_usage(usage_snapshot(conn)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe-unsupported-patch',action='store_true')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    install_env()
    def local_only(event, values):
        if event == 'socket.connect':
            address = values[1]
            require(isinstance(address,tuple) and address[0]=='127.0.0.1' and address[1] in (8111,5432,6391),'isolated_loopback_required')
    sys.addaudithook(local_only)
    assert_runtime_identity()
    require(load(ROOT/'pids/effective-backend.json')['models_enabled'] is False,'zero_model_stack_required')
    before = reference_snapshot()
    with urllib.request.urlopen(API.removesuffix('/api/v1')+'/openapi.json',timeout=30) as response:
        schema = json.load(response)
    patch_fields = sorted(schema['components']['schemas']['FilePatchBody']['properties'])
    result = dict(checked_at=now(),before=before,patch_fields=patch_fields,
        inspected_owners={p:digest((REPO/p).read_bytes()) for p in (
            'backend/app/api/v1/library.py','backend/app/services/library_file_service.py',
            'backend/app/services/upload_service.py','backend/app/services/visibility_policy.py')},
        probe=None)
    if args.probe_unsupported_patch:
        require('visibility_scope' not in patch_fields,'api_changed_reassess_before_probe')
        try:
            api('PATCH','/library/files/'+before['file_id'],token=login('admin'),body=dict(visibility_scope='system'))
            raise RuntimeError('unexpected_patch_success_reassess')
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            detail = json.loads(raw).get('detail')
            require(exc.code==400 and detail=='NO_CHANGES','unexpected_patch_rejection')
            result['probe'] = dict(status=exc.code,code=detail,response_sha256=digest(raw))
    after = reference_snapshot()
    result.update(after=after,source_unchanged=all(before[k]==after[k] for k in before if k!='usage'),
        shared_binding_ready=all(r['bindable'] and r['resource_resolver_allowed'] and r['readable'] for r in after['roles'].values()))
    require(result['source_unchanged'],'source_changed_during_probe')
    save(HERE/'e3-evidence/reference-blocker.json',result)
    print(json.dumps(dict(shared_binding_ready=result['shared_binding_ready'],source_unchanged=result['source_unchanged'],
        roles=after['roles'],patch_fields=patch_fields,probe=result['probe']),ensure_ascii=False))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        import traceback
        save(PRIVATE/'e3-reference-probe-error.json',dict(exception_type=type(exc).__name__,
            frames=[dict(file=f.filename,line=f.lineno,name=f.name) for f in traceback.extract_tb(exc.__traceback__)]))
        print('E3_REFERENCE_PROBE_STOP: '+type(exc).__name__+'; inspect private error receipt')
        raise SystemExit(2)
