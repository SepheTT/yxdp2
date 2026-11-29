"""Synthetic two-phase approval, tamper and local-scope boundary checks."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from datetime import datetime, timezone
from dataclasses import replace
import subprocess
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.schemas.runtime_capability_catalog import AcceptanceIndex, AcceptanceRef, EntryRef, LocalAcceptanceScope
from app.services import runtime_capability_catalog_service as catalog
from app.services.runtime_capability_catalog_sources import PACKET_V2_CAPABILITIES
from tests.unit import test_runtime_capability_catalog_acceptance as fixtures

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('c_acceptance_tool', ROOT / 'tasks/b2-runtime/offline/prepare_c_acceptance.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class AcceptanceToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.snapshot = dict(code_revision='synthetic', dependencies={'runtime': 'a' * 64},
            bindings=[dict(entry_ref=dict(id=c[1], version=c[2], variant='per_check_packet_v2'),
                           binding_ref=c[1]+':per_check_packet/v2', implementation_hash='b' * 64)
                      for c in PACKET_V2_CAPABILITIES],
            snapshot_hash='c' * 64)
        self.put('summary.json', dict(synthetic=True))
        self.scope = dict(environment='local_isolated', git_branch=tool.BRANCH, worktree=str(self.root),
            pg_database='yxdp2_b2_accept', pg_host='127.0.0.1', pg_port=5432,
            storage_root=str(self.root.parent / 'synthetic-isolated-storage'))
        self.evidence = dict(self.snapshot, phase='admin', dataset_ref='summary.json', runs=[
            dict(domain=domain, actor_role='admin', model_calls=1, mock=False, test_only=False,
                transport_stub=False, status='success', expected_pairs=2, completed_pairs=2,
                evidence_refs={k:[dict(path='summary.json', sha256=tool.file_hash(self.root, 'summary.json'))]
                               for k in tool.CATEGORIES}, **{k:'synthetic' for k in tool.RUN_FIELDS})
            for domain in ('medication', 'laboratory')])
        self.put('evidence.json', self.evidence)
        self.review = dict(decision='approve_member_validation', approved_by=tool.REVIEWER,
            approved_at=datetime.now(timezone.utc).isoformat(), scope=self.scope,
            snapshot_hash=self.snapshot['snapshot_hash'], evidence_ref='evidence.json',
            evidence_hash=tool.file_hash(self.root, 'evidence.json'),
            authorization_ref='user:2026-11-10:plan-C', review_basis='Synthetic test receipt only')
        self.put('review.json', self.review)

    def put(self, path, value):
        (self.root / path).write_text(json.dumps(value))

    def approve(self, **changes):
        args=dict(evidence_ref='evidence.json', review_ref='review.json', root=self.root, branch=tool.BRANCH)
        args.update(changes)
        return tool.approved_records(self.snapshot, self.evidence, self.review, self.scope, **args)

    def test_admin_evidence_opens_only_member_validation_after_review_receipt(self):
        self.assertEqual(tool.validate_evidence(self.evidence, self.snapshot, root=self.root), [])
        pending = tool.pending_records(self.snapshot)
        # Six packet v2 bindings, including material.record.fixed_calculation.
        self.assertEqual(len(pending), 6)
        self.assertTrue(all(r['status']=='pending' and r['approved_by'] is None for r in pending))
        records = self.approve()
        self.assertEqual(len(records), 6)
        self.assertTrue(all(r['status']=='passed' and r['approval_scope']==self.scope for r in records))
        record = AcceptanceRef.model_validate(records[0])
        self.assertEqual(record.status, 'passed')
        self.assertEqual(record.approved_by, 'Claude 代审')
        self.assertEqual(record.metrics['member_final_acceptance'], 'pending')
        self.assertEqual(record.approval_scope.model_dump(), self.scope)

    def test_member_evidence_is_separate_and_cannot_replace_admin_review(self):
        self.assertTrue(tool.validate_evidence(self.evidence, self.snapshot, phase='member', root=self.root))
        self.evidence['phase']='member'
        for run in self.evidence['runs']: run['actor_role']='member'
        self.assertEqual(tool.validate_evidence(self.evidence, self.snapshot, phase='member', root=self.root), [])
        with self.assertRaisesRegex(ValueError, 'admin_evidence_incomplete'):
            self.approve()

    def test_bad_transport_partial_or_missing_domain_is_not_approval(self):
        for field, value in [('mock', True), ('test_only', True), ('transport_stub', True),
                             ('actor_role','member'), ('model_calls',True), ('completed_pairs',1),
                             ('status','partial'), ('evidence_refs', [])]:
            changed=deepcopy(self.evidence);changed['runs'][0][field]=value
            with self.subTest(field=field):
                self.assertTrue(tool.validate_evidence(changed,self.snapshot,root=self.root))
        changed=deepcopy(self.evidence);changed['runs']=changed['runs'][:1]
        self.assertIn('both_author_domains_required',tool.validate_evidence(changed,self.snapshot,root=self.root))

    def test_hash_mismatch_path_escape_and_implementation_drift_are_rejected(self):
        old = deepcopy(self.snapshot)
        old['bindings'] = old['bindings'][:-1]
        old['snapshot_hash'] = tool.digest(old)
        self.assertIn('bindings_mismatch', tool.validate_evidence(self.evidence, old, root=self.root))
        self.assertIn('snapshot_hash_mismatch', tool.validate_evidence(self.evidence, old, root=self.root))
        for path in ('../escape.json', '/tmp/escape.json', 'missing.json'):
            changed=deepcopy(self.evidence)
            changed['runs'][0]['evidence_refs']['source'][0]['path']=path
            self.assertTrue(tool.validate_evidence(changed,self.snapshot,root=self.root))
        (self.root/'symlink.json').symlink_to(self.root.parent/'outside.json')
        with self.assertRaisesRegex(ValueError,'unsafe_repository_pointer'):
            tool.safe_path(self.root,'symlink.json')
        self.put('summary.json',dict(tampered=True))
        self.assertTrue(tool.validate_evidence(self.evidence,self.snapshot,root=self.root))
        changed=deepcopy(self.evidence);changed['dependencies']={}
        self.assertIn('dependencies_mismatch',tool.validate_evidence(changed,self.snapshot,root=self.root))

    def test_reviewer_scope_time_evidence_and_authorization_are_required(self):
        for field, value in [('approved_by','old-reviewer'), ('approved_at','2026-11-10'),
            ('approved_at','2099-01-01T00:00:00Z'), ('evidence_hash','wrong'), ('scope',{}),
            ('authorization_ref','historical'), ('decision','passed'), ('review_basis','')]:
            before=deepcopy(self.review);self.review[field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): self.approve()
            self.review=before
        with self.assertRaisesRegex(ValueError,'integration_branch_scope_required'):
            self.approve(branch='main')
        for field,value in [('pg_database','pharmacy_review'),('pg_host','192.0.2.1'),
                            ('storage_root',str(Path.home()/'.yxdp2/storage'))]:
            scope={**self.scope,field:value}
            with self.subTest(field=field),self.assertRaises(ValueError):
                tool.validate_scope(scope,root=self.root)

    def test_registration_preserves_other_records_and_refuses_approved_overwrite(self):
        records=tool.pending_records(self.snapshot)
        other=deepcopy(records[0]);other['record_id']='unrelated';other['binding_ref']='unrelated'
        index=dict(schema_version='runtime_capability_acceptance_v1',records=[other,*records])
        updated=tool.merge_records(index,self.approve())
        self.assertEqual(updated['records'][0],other)
        self.assertEqual(index['records'][1]['status'],'pending')
        with self.assertRaisesRegex(ValueError,'cannot_overwrite_reviewed_acceptance'):
            tool.merge_records(updated,records)

    def business_approval(self):
        scope = {**self.scope, 'environment':'local_business', 'git_branch':'main',
                 'pg_database':'pharmacy_review', 'storage_root':str(Path('/tmp/business-storage').resolve())}
        evidence = dict(self.evidence, approval_scope=scope,
                        authorization_ref=tool.AUTHORIZATIONS['local_business'])
        self.put('business-evidence.json', evidence)
        review = dict(self.review, scope=scope, evidence_ref='business-evidence.json',
            evidence_hash=tool.file_hash(self.root,'business-evidence.json'),
            authorization_ref=tool.AUTHORIZATIONS['local_business'])
        self.put('business-review.json', review)
        with patch.object(tool,'BUSINESS_WORKTREE',self.root):
            records = tool.approved_records(self.snapshot,evidence,review,scope,
                evidence_ref='business-evidence.json',review_ref='business-review.json',root=self.root,branch='main')
        return scope,evidence,review,records

    def test_two_scopes_coexist_without_migrating_or_overwriting_isolated_approval(self):
        isolated = self.approve()
        _,_,_,business = self.business_approval()
        index = dict(schema_version='runtime_capability_acceptance_v1',records=isolated)
        combined = tool.merge_records(index,business)
        self.assertEqual(len(combined['records']),12)
        self.assertEqual(combined['records'][:6],isolated)
        self.assertEqual(tool.merge_records(combined,business),combined)
        AcceptanceIndex.model_validate(combined)
        with self.assertRaisesRegex(ValueError,'duplicate acceptance record'):
            AcceptanceIndex.model_validate(dict(combined,records=combined['records']+[business[0]]))
        changed=deepcopy(business);changed[0]['approved_at']='2026-10-01T00:00:00Z'
        with self.assertRaisesRegex(ValueError,'cannot_overwrite_reviewed_acceptance'):
            tool.merge_records(combined,changed)

    def test_business_requires_its_own_evidence_authorization_and_review(self):
        scope,evidence,review,_ = self.business_approval()
        with patch.object(tool,'BUSINESS_WORKTREE',self.root):
            for candidate,receipt in ((self.evidence,review),(evidence,self.review),
                    (dict(evidence,authorization_ref=tool.AUTHORIZATIONS['local_isolated']),review),
                    (dict(evidence,completeness_errors=['missing_runtime_proof']),review)):
                with self.subTest(receipt=receipt['authorization_ref']),self.assertRaises(ValueError):
                    tool.approved_records(self.snapshot,candidate,receipt,scope,
                        evidence_ref='business-evidence.json',review_ref='business-review.json',root=self.root,branch='main')
            for field,value in [('worktree',str(self.root/'other')),('git_branch',tool.BRANCH),
                    ('pg_database','yxdp2_b2_accept'),('pg_host','192.0.2.1'),('storage_root','relative')]:
                with self.subTest(field=field),self.assertRaises(ValueError):
                    tool.validate_scope(dict(scope,**{field:value}),root=self.root,branch='main')
        with self.assertRaisesRegex(ValueError,'business_main_worktree_scope_required'):
            tool.validate_scope(scope,root=self.root,branch='main')
        for category in tool.CATEGORIES:
            incomplete=deepcopy(evidence);incomplete['runs'][0]['evidence_refs'].pop(category)
            with self.subTest(category=category):
                self.assertTrue(tool.validate_evidence(incomplete,self.snapshot,root=self.root,scope=scope))


class LocalApprovalCatalogTests(unittest.TestCase):
    def test_read_only_snapshot_supports_a_detached_head(self):
        # No commits/worktree registration in the source repository. A tiny
        # local clone shares objects and deliberately has no checked-out files.
        revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        with TemporaryDirectory() as directory:
            clone = Path(directory) / 'detached'
            subprocess.run(['git', 'clone', '--quiet', '--shared', '--no-checkout', str(ROOT), str(clone)], check=True)
            (clone / '.git' / 'HEAD').write_text(revision + '\n')
            with patch.object(tool, 'WORK', clone):
                snapshot = tool.collect_snapshot()
                self.assertEqual(snapshot['branch'], '')
                self.assertEqual(snapshot['code_revision'], revision)

    setUp = fixtures.CatalogAcceptanceTests.setUp
    proofs = fixtures.CatalogAcceptanceTests.proofs
    build = fixtures.CatalogAcceptanceTests.build

    def test_snapshot_contains_six_v2_and_two_unchanged_shared_bindings(self):
        snapshot = tool.collect_snapshot()
        records = tool.pending_records(snapshot)
        self.assertEqual(len(snapshot['bindings']), 8)
        self.assertEqual(len(records), 6)
        self.assertEqual({r['binding_ref'] for r in records}, {c[1]+':per_check_packet/v2' for c in PACKET_V2_CAPABILITIES})
        old = deepcopy(snapshot)
        old['bindings'] = [b for b in old['bindings'] if b['binding_ref'] != 'material.record.original_pages:per_check_packet/v2']
        self.assertNotEqual(tool.digest({k: old[k] for k in ('code_revision','dependencies','bindings')}), snapshot['snapshot_hash'])

    def test_scoped_records_only_open_in_exact_local_branch_database_and_storage(self):
        scope=dict(environment='local_isolated',git_branch=tool.BRANCH,worktree=str(ROOT),
            pg_database='yxdp2_b2_accept',pg_host='127.0.0.1',pg_port=5432,storage_root='/tmp/synthetic-storage')
        from app.schemas.runtime_capability_catalog import LocalAcceptanceScope
        records=[r.model_copy(update={'approval_scope':LocalAcceptanceScope(**scope)})
                 if r.entry_ref.variant=='per_check_packet_v2' else r for r in self.proofs()]
        for context in (None,{**scope,'git_branch':'main'},{**scope,'pg_database':'pharmacy_review'},
                        {**scope,'storage_root':'/tmp/other'},scope):
            with self.subTest(context=context),patch.object(catalog,'_local_approval_context',return_value=context):
                member=self.build(records,role='member')
                visible=any(e['id']=='input.record_source_rows' for e in member['entries'])
                self.assertEqual(visible, context==scope)
                original=next(e for e in member['entries'] if e['id']=='material.record.original_pages')
                availability={b['adapter']:b['availability']['available'] for b in original['bindings']}
                self.assertEqual(availability, {'material_plan_v1':True, 'per_check_packet/v2':context==scope})

    def test_scope_context_reads_current_git_and_effective_database_storage_without_connecting(self):
        settings = replace(self.settings, pg_dsn='postgresql://offline@127.0.0.1:5432/yxdp2_b2_accept',
                           storage_root=Path('/tmp/synthetic-storage'))
        with patch.object(catalog, 'get_settings', return_value=settings), \
             patch('subprocess.check_output', return_value=tool.BRANCH + '\n'):
            context = catalog._local_approval_context()
        self.assertEqual(context, dict(environment='local_isolated', git_branch=tool.BRANCH,
            worktree=str(ROOT), pg_database='yxdp2_b2_accept', pg_host='127.0.0.1',
            pg_port=5432, storage_root=str(Path('/tmp/synthetic-storage').resolve())))
        with patch('subprocess.check_output', side_effect=subprocess.CalledProcessError(1, ['git'])):
            self.assertIsNone(catalog._local_approval_context())

    def test_business_and_isolated_approvals_each_require_every_current_scope_field(self):
        scopes = [dict(environment=env,git_branch=branch,worktree=str(ROOT),pg_database=db,
            pg_host='127.0.0.1',pg_port=5432,storage_root='/tmp/' + env)
            for env,branch,db in [('local_isolated',tool.BRANCH,'yxdp2_b2_accept'),
                                 ('local_business','main','pharmacy_review')]]
        original = self.proofs()
        common = [r for r in original if r.entry_ref.variant != 'per_check_packet_v2']
        by_scope = [[r.model_copy(update={'approval_scope':LocalAcceptanceScope(**scope)})
            for r in original if r.entry_ref.variant == 'per_check_packet_v2'] for scope in scopes]
        changes = dict(environment='other',git_branch='other',worktree='/tmp/other',
                       pg_database='other',pg_host='127.0.0.2',pg_port=5433,storage_root='/tmp/other')
        for scope,proofs in zip(scopes,by_scope):
            with patch.object(catalog,'_local_approval_context',return_value=scope):
                self.assertTrue(any(e['id']=='input.record_source_rows'
                    for e in self.build(common+by_scope[0]+by_scope[1],role='member')['entries']))
            for field,value in changes.items():
                with self.subTest(environment=scope['environment'],field=field), \
                     patch.object(catalog,'_local_approval_context',return_value=dict(scope,**{field:value})):
                    self.assertFalse(any(e['id']=='input.record_source_rows'
                        for e in self.build(common+proofs,role='member')['entries']))
        with patch.object(catalog,'_local_approval_context',return_value=scopes[1]):
            self.assertFalse(any(e['id']=='input.record_source_rows'
                for e in self.build(common+by_scope[0],role='member')['entries']))

    def test_business_context_uses_main_and_effective_storage(self):
        settings=replace(self.settings,pg_dsn='postgresql://offline@127.0.0.1:5432/pharmacy_review',
                         storage_root=Path('/tmp/actual-business-storage'))
        with patch.object(catalog,'get_settings',return_value=settings), \
             patch('subprocess.check_output',return_value='main\n'):
            context=catalog._local_approval_context()
        self.assertEqual(context['environment'],'local_business')
        self.assertEqual(context['pg_database'],'pharmacy_review')
        self.assertEqual(context['storage_root'],str(settings.storage_root.resolve()))
        for dsn in ('postgresql://offline@192.0.2.1:5432/pharmacy_review',
                    'postgresql://offline@127.0.0.1:5432/pharmacy_review?hostaddr=192.0.2.1'):
            with self.subTest(dsn=dsn),patch.object(catalog,'get_settings',return_value=replace(settings,pg_dsn=dsn)), \
                 patch('subprocess.check_output',return_value='main\n'):
                self.assertIsNone(catalog._local_approval_context())
