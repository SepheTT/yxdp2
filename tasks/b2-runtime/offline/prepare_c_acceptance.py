#!/usr/bin/env python3
"""Zero-model C evidence/approval registration. No DB/network; default is pending.

Approval is a reviewer receipt, never inferred from a successful admin run.
Only the five packet-v2 records in an authorized local scope may be registered.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch

WORK = Path(__file__).resolve().parents[3]
PROTOCOL = 'tasks/b2-runtime/offline/C-ACCEPTANCE-PROTOCOL.md'
INDEX = 'backend/app/services/runtime_capability_acceptance.json'
BRANCH = 'b2/integration-20261110'
BUSINESS_WORKTREE = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
AUTHORIZATIONS = {'local_isolated': 'user:2026-11-10:plan-C',
                  'local_business': 'user:2026-11-10:local-business'}
REVIEWER = 'Claude 代审'
CATEGORIES = ('actor_acl', 'compiler_save_readback', 'source', 'references', 'route_capacity',
              'requests', 'preparation', 'adoption_report_readback')
RUN_FIELDS = ('run_id', 'skill_version_id', 'compiled_candidate_hash', 'saved_version_hash',
              'source_snapshot_hash', 'route_identity_hash', 'request_manifest_hash',
              'preparation_seal_hash', 'report_hash')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def safe_path(root, value):
    path = Path(value)
    target = (root / path).resolve()
    if path.is_absolute() or '..' in path.parts or not path.parts or not target.is_relative_to(root.resolve()):
        raise ValueError('unsafe_repository_pointer')
    return target


def read(root, value):
    return json.loads(safe_path(root, value).read_text())


def file_hash(root, value):
    return hashlib.sha256(safe_path(root, value).read_bytes()).hexdigest()


def validate_evidence(value, snapshot, *, phase='admin', root=WORK, scope=None):
    """Completeness/hashes only. The reviewer must verify real-run provenance."""
    errors = []
    if not isinstance(value, dict):
        return ['evidence_manifest_invalid']
    for field in ('code_revision', 'dependencies', 'bindings', 'snapshot_hash'):
        expected = snapshot[field]
        if value.get(field) != expected:
            errors.append(field + '_mismatch')
    if value.get('phase') != phase:
        errors.append('evidence_phase_mismatch')
    # Old isolated manifests remain readable; business approval always requires
    # its own explicit provenance, never an isolated manifest plus a new receipt.
    if scope and (scope['environment'] == 'local_business' or 'approval_scope' in value):
        if value.get('approval_scope') != scope:
            errors.append('evidence_scope_mismatch')
        if value.get('authorization_ref') != AUTHORIZATIONS[scope['environment']]:
            errors.append('evidence_authorization_mismatch')
    if value.get('completeness_errors'):
        errors.append('collector_reported_incomplete_evidence')
    if not value.get('dataset_ref'):
        errors.append('dataset_ref_required')
    else:
        try:
            file_hash(root, value['dataset_ref'])
        except (OSError, ValueError, TypeError):
            errors.append('dataset_ref_unsafe_or_missing')
    runs = value.get('runs')
    if not isinstance(runs, list) or any(not isinstance(r, dict) for r in runs):
        return sorted(set(errors + ['run_manifest_shape_invalid']))
    if {r.get('domain') for r in runs} != {'medication', 'laboratory'}:
        errors.append('both_author_domains_required')
    for i, run in enumerate(runs):
        prefix = f'run:{i}:'
        for field in RUN_FIELDS:
            if not isinstance(run.get(field), str) or not run[field].strip():
                errors.append(prefix + 'missing:' + field)
        roles = ('admin', 'dev') if phase == 'admin' else ('member',)
        if run.get('actor_role') not in roles or type(run.get('model_calls')) is not int or run['model_calls'] < 1:
            errors.append(prefix + 'real_' + phase + '_model_path_required')
        if any(run.get(flag) is not False for flag in ('mock', 'test_only', 'transport_stub')):
            errors.append(prefix + 'synthetic_or_unspecified_transport')
        if (type(run.get('expected_pairs')) is not int or run['expected_pairs'] < 1
                or type(run.get('completed_pairs')) is not int or run['expected_pairs'] != run['completed_pairs']
                or run.get('status') != 'success'):
            errors.append(prefix + 'complete_success_required')
        refs = run.get('evidence_refs')
        if not isinstance(refs, dict):
            refs = {}
        for category in CATEGORIES:
            entries = refs.get(category)
            if not isinstance(entries, list) or not entries:
                errors.append(prefix + 'missing_refs:' + category)
                continue
            for ref in entries:
                try:
                    if not isinstance(ref, dict) or file_hash(root, ref['path']) != ref['sha256']:
                        raise ValueError('mismatch')
                except (KeyError, OSError, ValueError, TypeError):
                    errors.append(prefix + 'unsafe_missing_or_mismatched_evidence:' + category)
    return sorted(set(errors))


def validate_scope(value, *, root=WORK, branch=BRANCH):
    from app.schemas.runtime_capability_catalog import LocalAcceptanceScope
    scope = LocalAcceptanceScope.model_validate(value)
    storage = Path(scope.storage_root)
    if scope.environment == 'local_business':
        if (scope.git_branch != 'main' or branch != 'main' or root.resolve() != BUSINESS_WORKTREE.resolve()
                or Path(scope.worktree).resolve() != root.resolve()):
            raise ValueError('business_main_worktree_scope_required')
        database = 'pharmacy_review'
    else:
        if scope.git_branch != BRANCH or branch != BRANCH or Path(scope.worktree).resolve() != root.resolve():
            raise ValueError('integration_branch_scope_required')
        database = 'yxdp2_b2_accept'
        if storage.resolve() == Path.home() / '.yxdp2/storage' or storage.resolve().is_relative_to(root.resolve()):
            raise ValueError('isolated_storage_scope_required')
    if not ipaddress.ip_address(scope.pg_host).is_loopback or scope.pg_database != database:
        raise ValueError('local_database_scope_required')
    if not storage.is_absolute():
        raise ValueError('absolute_storage_scope_required')
    return {**scope.model_dump(), 'worktree': str(root.resolve()), 'storage_root': str(storage.resolve())}


def approved_records(snapshot, evidence, review, scope, *, evidence_ref, review_ref, root=WORK, branch=BRANCH):
    scope = validate_scope(scope, root=root, branch=branch)
    errors = validate_evidence(evidence, snapshot, phase='admin', root=root, scope=scope)
    if errors:
        raise ValueError('admin_evidence_incomplete:' + ','.join(errors))
    if not isinstance(review, dict) or any(review.get(k) != v for k, v in dict(
            decision='approve_member_validation', approved_by=REVIEWER, scope=scope,
            snapshot_hash=snapshot['snapshot_hash'], evidence_ref=evidence_ref,
            evidence_hash=file_hash(root, evidence_ref), authorization_ref=AUTHORIZATIONS[scope['environment']]).items()):
        raise ValueError('authorized_independent_review_receipt_required')
    try:
        at = datetime.fromisoformat(review['approved_at'].replace('Z', '+00:00'))
        if at.tzinfo is None or at > datetime.now(timezone.utc):
            raise ValueError('invalid time')
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError('review_time_with_timezone_required') from None
    if not isinstance(review.get('review_basis'), str) or not review['review_basis'].strip():
        raise ValueError('review_basis_required')
    records = pending_records(snapshot)
    for record in records:
        record.update(status='passed', dataset_ref=evidence['dataset_ref'], result_ref=review_ref,
            result_hash=file_hash(root, review_ref), approved_by=review['approved_by'], approved_at=review['approved_at'],
            approval_scope=scope, metrics=dict(acceptance_stage='member_validation_authorized',
                admin_evidence_ref=evidence_ref, admin_evidence_hash=file_hash(root, evidence_ref),
                member_final_acceptance='pending', snapshot_hash=snapshot['snapshot_hash']),
            limitations=['仅批准此本地范围的普通成员终验资格；不是成员终验、临床正确性或发布批准。'])
    return records


def pending_records(snapshot, scope=None):
    return [dict(record_id='real-data:b2:' + b['binding_ref'], kind='real_data',
        entry_ref=b['entry_ref'], binding_ref=b['binding_ref'], status='pending',
        code_revision=snapshot['code_revision'], implementation_hash=b['implementation_hash'],
        dependencies=snapshot['dependencies'], protocol_ref=PROTOCOL, result_ref=PROTOCOL,
        result_hash=file_hash(WORK, PROTOCOL), metrics=dict(acceptance_stage='admin_evidence_pending',
            member_final_acceptance='pending', snapshot_hash=snapshot['snapshot_hash']),
        limitations=['先由管理员真实取证，再由本轮授权审核者批准成员终验资格；零模型测试不构成通过。'],
        approved_by=None, approved_at=None, **({'approval_scope': scope} if scope else {}))
        for b in snapshot['bindings'] if b['entry_ref'].get('variant') == 'per_check_packet_v2']


def merge_records(index, records):
    from app.schemas.runtime_capability_catalog import AcceptanceIndex, AcceptanceRef
    updated = deepcopy(index)
    AcceptanceIndex.model_validate(index)
    AcceptanceIndex.model_validate(dict(schema_version=index['schema_version'], records=records))
    def key(record):
        parsed = AcceptanceRef.model_validate(record)
        return (parsed.record_id, parsed.approval_scope.key() if parsed.approval_scope else None)
    for fresh in records:
        position = next((i for i, old in enumerate(updated['records']) if key(old) == key(fresh)), None)
        if position is None and fresh.get('approval_scope'):
            # Consume only a never-reviewed unscoped placeholder. An isolated
            # approval cannot be consumed or relabelled as a business approval.
            position = next((i for i, old in enumerate(updated['records'])
                if old['record_id'] == fresh['record_id'] and not old.get('approval_scope')
                and old['status'] == 'pending' and not old.get('approved_by') and not old.get('approved_at')), None)
        if position is None:
            if not fresh.get('approval_scope') and any(old['record_id'] == fresh['record_id']
                    and (old['status'] != 'pending' or old.get('approved_by') or old.get('approved_at'))
                    for old in updated['records']):
                raise ValueError('cannot_overwrite_reviewed_acceptance')
            updated['records'].append(deepcopy(fresh))
            continue
        previous = updated['records'][position]
        if fresh == previous:
            continue
        if previous['status'] != 'pending' or previous.get('approved_by') or previous.get('approved_at'):
            raise ValueError('cannot_overwrite_reviewed_acceptance')
        if any(previous[k] != fresh[k] for k in ('entry_ref', 'binding_ref', 'kind')):
            raise ValueError('pending_identity_changed')
        updated['records'][position] = deepcopy(fresh)
    AcceptanceIndex.model_validate(updated)
    return updated


def collect_snapshot():
    from app.services import runtime_capability_catalog_service as catalog
    from app.services.runtime_capability_catalog_sources import PACKET_V2_CAPABILITIES
    with patch.object(catalog, '_catalog_hash', wraps=catalog._catalog_hash) as hashes:
        admin = catalog.build_runtime_capability_catalog(role='admin', include_resources=False)
    dependencies = next(c.args[0]['dependencies'] for c in hashes.call_args_list if 'entry' in c.args[0])
    selected = {i[1] for i in PACKET_V2_CAPABILITIES} | {'material.record.original_pages', 'input.encounter'}
    bindings = [dict(entry_ref=catalog.binding_entry_ref(e, b).model_dump(exclude_none=True),
        binding_ref=b['id'], implementation_hash=b['implementation_hash'])
        for e in admin['entries'] if e['id'] in selected for b in e['bindings']
        if b['id'] != 'input.encounter:workflow_v2']
    snapshot = dict(code_revision=git('rev-parse', 'HEAD'), dependencies=dependencies, bindings=bindings)
    snapshot['snapshot_hash'] = digest(snapshot)
    snapshot.update(schema_version='b2_c_binding_snapshot/v2', catalog_revision=admin['catalog_revision'],
        dirty=bool(git('status', '--porcelain', '--untracked-files=no')), branch=git('branch', '--show-current'))
    return snapshot


def git(*args):
    return subprocess.check_output(['git', *args], cwd=WORK, text=True, stderr=subprocess.DEVNULL).strip()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', default='tasks/b2-int/c-acceptance')
    parser.add_argument('--evidence', help='sanitized repository-relative manifest JSON')
    parser.add_argument('--phase', choices=['admin', 'member'], default='admin')
    parser.add_argument('--review-receipt', help='reviewer-authored, repository-relative receipt JSON')
    parser.add_argument('--scope', help='repository-relative local scope JSON, no credentials')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--register-pending', action='store_true')
    group.add_argument('--register-approved', action='store_true')
    args = parser.parse_args()
    # Empty for detached snapshots; read-only collection is still valid and
    # registration remains rejected by the authorized-branch check below.
    branch = git('branch', '--show-current')
    if (args.register_pending or args.register_approved) and branch not in (BRANCH, 'main'):
        parser.error('registration only allowed on an authorized local branch')
    if branch == 'main' and (args.register_pending or args.register_approved) and not args.scope:
        parser.error('main registration requires an explicit local_business scope')
    if args.register_approved and (not args.evidence or not args.review_receipt or not args.scope or args.phase != 'admin'):
        parser.error('approval registration requires admin evidence, reviewer receipt and local scope')
    # This tool does not open DB connections or model sockets, even accidentally.
    def blocked(*a, **kw):
        raise RuntimeError('acceptance_tool_network_or_database_forbidden')
    import psycopg
    sys.path.insert(0, str(WORK / 'backend'))
    with tempfile.TemporaryDirectory(prefix='b2-c-offline-') as tmp, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, dict(PATH=os.environ.get('PATH', ''), HOME=str(Path.home()),
            YXDP2_TEST_MODE='1', LLM_ENABLED='false', LLM_MOCK_MODE='true', MODEL_REGISTRY_ENABLED='false',
            PG_DSN='postgresql://offline@127.0.0.1:1/never_connect_test', REDIS_URL='redis://127.0.0.1:1/15',
            QDRANT_URL='', RERANKER_ENABLED='false', STORAGE_ROOT=tmp, JWT_SECRET='offline-synthetic-only',
            FEATURE_SKILL_STUDIO='true', FEATURE_GENERAL_ENGINE='true', DEEP_AGENT_TOOL_RUNTIME_ENABLED='true'), clear=True))
        for owner, attr in [(socket.socket, 'connect'), (socket.socket, 'connect_ex'), (socket, 'create_connection'),
                (socket, 'getaddrinfo'), (psycopg, 'connect'), (psycopg.Connection, 'connect'), (psycopg.AsyncConnection, 'connect')]:
            stack.enter_context(patch.object(owner, attr, side_effect=blocked))
        from app.core.config import get_settings
        get_settings.cache_clear()
        snapshot = collect_snapshot()
        scope = validate_scope(read(WORK, args.scope), branch=branch) if args.scope else None
        evidence = read(WORK, args.evidence) if args.evidence else None
        errors = validate_evidence(evidence, snapshot, phase=args.phase, scope=scope) if evidence else ['real_evidence_not_supplied']
        records = pending_records(snapshot, scope)
        if args.register_approved:
            records = approved_records(snapshot, evidence, read(WORK, args.review_receipt), read(WORK, args.scope),
                evidence_ref=args.evidence, review_ref=args.review_receipt, branch=branch)
        output = safe_path(WORK, args.output_dir)
        if not any(output.is_relative_to(WORK / directory) for directory in ('tasks/b2-int', 'tasks/b2-bizacc')):
            raise ValueError('output_must_stay_in_acceptance_tasks')
        write(output / 'binding-snapshot.json', snapshot)
        write(output / 'evidence-check.json', dict(phase=args.phase, errors=errors,
            complete_manifest=not errors, model_calls=0, approval='registered' if args.register_approved else 'pending',
            member_final_acceptance='manifest_complete_requires_review' if args.phase == 'member' and not errors else 'pending'))
        draft = dict(schema_version='runtime_capability_acceptance_v1', records=records)
        write(output / 'registration-draft.json', draft)
        if args.register_pending or args.register_approved:
            write(WORK / INDEX, merge_records(read(WORK, INDEX), records))
        print(json.dumps(dict(bindings=len(snapshot['bindings']), records=len(records), errors=errors,
            model_calls=0, approved=args.register_approved), ensure_ascii=False))
        return 1 if args.evidence and errors else 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError) as exc:
        print('acceptance tool failed: ' + type(exc).__name__, file=sys.stderr)
        raise SystemExit(2)
