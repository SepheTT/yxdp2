#!/usr/bin/env python3
"""Isolated admin API evidence. Default: zero-model rehearsal before preview.

Only --execute can POST preview-stream; the live harness must already enable
models. No product patch, SQL mutation, publish, approval, or model SDK exists
here. Authentication stays in memory. All SQL connections are READ ONLY.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import logging
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from common import API, DB, HERE, PRIVATE, REPO, ROOT, api, config, digest, install_env, login, save
from verify import check_registry

LIMIT = 3_000_000
OUT = HERE / 'e3-evidence'
STATE_ROOT = PRIVATE / 'admin-evidence'
SAMPLES = {'medication': 'MC01674', 'laboratory': 'MC03463'}
TERMINAL = {'success', 'failed', 'cancelled', 'error', 'timeout'}


class Stop(RuntimeError):
    pass


def require(condition, code):
    if not condition:
        raise Stop(code)


def now():
    return datetime.now(timezone.utc).isoformat()


def load(path):
    return json.loads(Path(path).read_text())


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


@contextmanager
def readonly():
    with psycopg.connect(config()['PG_DSN'], row_factory=dict_row,
            options='-c default_transaction_read_only=on -c statement_timeout=30000 -c application_name=b2_e2_readonly') as conn:
        require(conn.execute('SELECT current_database() AS db').fetchone()['db'] == DB, 'isolated_database_required')
        yield conn
        conn.rollback()


def json_value(value, default=None):
    return json.loads(value) if isinstance(value, str) else value if value is not None else default


def usage_snapshot(conn, run_ids=None):
    """All attempts in the isolated DB, deduplicating ancestor pool mirrors.

    Packet settlement is the billing owner; llm_call_audit is independently
    checked and covers non-packet calls too. Never sum both for the same run.
    Missing usage outside a settled packet pool blocks new admissions.
    """
    audit_sql = '''SELECT audit_call_id,logical_call_id,retry_index,run_id,source_kind,source_id,task_name,
        provider_id,model_id,model_name,config_version,request_hash,generation_params_json,
        status_code,prompt_tokens,completion_tokens,error_kind,created_at FROM llm_call_audit'''
    run_sql = 'SELECT run_id,parent_run_id,status,options_json FROM general_runs'
    if run_ids is None:
        audits = conn.execute(audit_sql + ' ORDER BY created_at,audit_call_id').fetchall()
        runs = conn.execute(run_sql).fetchall()
    else:
        require(bool(run_ids), 'explicit_run_ids_required')
        audits = conn.execute(audit_sql + ' WHERE run_id=ANY(%s) ORDER BY created_at,audit_call_id', (run_ids,)).fetchall()
        runs = conn.execute(run_sql + ' WHERE run_id=ANY(%s)', (run_ids,)).fetchall()
    attempts, covered, errors = {}, set(), []
    for run in runs:
        pool = json_value(run['options_json'], {}).get('_runtime_input_pool', {})
        for aid, attempt in pool.get('packet_attempts', {}).items():
            if aid in attempts and attempts[aid] != attempt:
                errors.append('ancestor_attempt_mirror_mismatch')
            attempts[aid] = attempt
            covered.add(attempt.get('run_id'))
    known = unknown = inflight = 0
    for attempt in attempts.values():
        if attempt['state'] == 'settled' and type(attempt.get('actual')) is int:
            known += attempt['actual']
        elif attempt['state'] in ('unknown', 'inflight') and type(attempt.get('reserved')) is int:
            if attempt['state'] == 'unknown':
                unknown += attempt['reserved']
            else:
                inflight += attempt['reserved']
        else:
            errors.append('invalid_attempt_settlement')
    grouped, missing_audits, cumulative_known = {}, {}, 0
    for audit in audits:
        rid = audit['run_id']
        if all(type(audit[k]) is int and audit[k] >= 0 for k in ('prompt_tokens','completion_tokens')):
            n = audit['prompt_tokens'] + audit['completion_tokens']
            cumulative_known += n
            audit['accounted_tokens'] = n
            grouped[rid] = grouped.get(rid, 0) + n
            if rid not in covered:
                known += n
        else:
            audit['accounted_tokens'] = None
            missing_audits[rid] = missing_audits.get(rid,0)+1
        audit['cumulative_known_audit_tokens'] = cumulative_known
    for rid in covered:
        settled = sum(a['actual'] for a in attempts.values()
            if a.get('run_id') == rid and a['state'] == 'settled')
        if grouped.get(rid, 0) > settled:
            errors.append('audit_exceeds_packet_settlement')
    for rid, count in missing_audits.items():
        # A NULL counter needs an explicit settled-zero rejection witness.
        rejected = sum(a.get('run_id') == rid and a['state'] == 'settled' and a['actual'] == 0
            for a in attempts.values())
        if rid not in covered or count > rejected:
            errors.append('unsettled_audit_usage')
    active = [r['run_id'] for r in runs if r['status'] not in TERMINAL]
    if active:
        errors.append('another_run_not_terminal')
    return dict(checked_at=now(), known_actual=known, unknown_reserved=unknown,
        inflight_reserved=inflight, occupied=known+unknown+inflight,
        remaining=LIMIT-known-unknown-inflight, limit=LIMIT, audit_count=len(audits),
        run_count=len(runs), active_run_ids=active, errors=sorted(set(errors)),
        attempts=attempts, audits=audits)


def budget_decision(usage, run_limit):
    """Reserve the frozen product run cap, never a full-completion estimate.

    Known, unknown and inflight occupancy all count. Invalid/missing receipts
    and active runs still fail closed; serial execution is a separate gate.
    """
    reasons = list(usage['errors'])
    valid_limit = type(run_limit) is int and run_limit > 0
    if not valid_limit:
        reasons.append('positive_frozen_run_limit_required')
    projected = usage['occupied'] + run_limit if valid_limit else None
    if valid_limit and projected > LIMIT:
        reasons.append('session_budget_insufficient')
    return dict(allowed=not reasons, reasons=sorted(set(reasons)),
        admission_basis='all_isolated_usage_plus_frozen_total_token_limit',
        known_actual=usage['known_actual'], unknown_reserved=usage['unknown_reserved'],
        inflight_reserved=usage['inflight_reserved'],
        used_and_reserved=usage['occupied'], next_run_limit=run_limit,
        projected_occupied=projected, limit=LIMIT,
        remaining_before=LIMIT-usage['occupied'])


def safe_usage(value):
    return {k: v for k, v in value.items() if k not in ('attempts','audits')}


class Collector:
    def __init__(self, domain, token, actor, laboratory_names=None, reconfirm=False):
        self.domain, self.token, self.actor = domain, token, actor
        self.private = STATE_ROOT / domain
        self.private.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.private / 'state.json'
        self.state = load(self.path) if self.path.exists() else dict(domain=domain,
            sample=SAMPLES[domain], create_request_id=str(uuid4()), created_at=now())
        self.laboratory_names = (laboratory_names if laboratory_names is not None else self.state.get('laboratory_names',[]))
        self.reconfirm = reconfirm
        self.persist()
        self.seed = next(s for s in load(PRIVATE/'seed-receipts.json') if s['sample'] == SAMPLES[domain])

    def persist(self, **updates):
        self.state.update(updates)
        save(self.path, self.state)

    def call(self, method, path, body=None):
        try:
            response = api(method, path, token=self.token, body=body)
        except urllib.error.HTTPError as exc:
            # Keep a hash and safe machine code, never FastAPI input echoes.
            raw = exc.read()
            try:
                detail = json.loads(raw).get('detail', {})
                code = detail.get('code') if isinstance(detail, dict) else detail
            except (ValueError, AttributeError):
                code = None
            code = code if isinstance(code, str) and re.fullmatch(r'[A-Za-z0-9_:. -]{1,120}', code) else 'api_rejected'
            self.persist(last_http_failure=dict(method=method, path=path.split('?')[0],
                status=exc.code, code=code, response_sha256=digest(raw)))
            raise Stop('http_' + str(exc.code) + ':' + code) from None
        event = dict(at=now(), method=method, path=path.split('?')[0], request_sha256=digest(body),
            response_sha256=digest(response))
        with (self.private/'api-transcript.jsonl').open('a') as stream:
            stream.write(json.dumps(event) + '\n')
        (self.private/'api-transcript.jsonl').chmod(0o600)
        return response

    def author(self):
        """Only normal author actions: ten answers + ten current hash confirmations."""
        require(not self.state.get('launch_intent_at'),'already_attempted_use_collect_no_authoring_changes')
        scope_changed = self.domain == 'laboratory' and self.laboratory_names != self.state.get('laboratory_names',[])
        original = ('逐条核对选定的 PPI 用药记录的使用依据与使用时长，其他用药只作背景。'
            if self.domain == 'medication' else
            '检验记录只检查显式勾选名称的全部原始测次；核对本条参考标准、结果及单位，重复名称不合并。'
            if self.laboratory_names else
            '检验记录该类全部检查；按原始测次核对本条参考标准、结果及单位，重复名称不合并。')
        if 'form_draft_id' not in self.state:
            form = dict(name='B2 管理员取证 ' + self.domain, processing='encounter',
                authoring_questions=dict(schema_version='authoring_questions/v3',original_requirement=original))
            if self.domain == 'medication':
                with readonly() as conn:
                    ref = load(PRIVATE/'reference-receipt.json')
                    fid = conn.execute('SELECT source_file_id FROM kb_documents WHERE doc_id=%s',(ref['doc_id'],)).fetchone()['source_file_id']
                form['basis_file_ids'] = [fid]
            created = self.call('POST','/general-authoring/forms',dict(create_request_id=self.state['create_request_id'],authoring_flow='questions_v1',form=form))
            self.persist(form_draft_id=created['form_draft_id'])
        base = '/general-authoring/forms/' + self.state['form_draft_id']
        current = self.call('GET',base)
        # This fixture exports authored answers only, no mock/test environment.
        fixture = module(REPO/'backend/tests/support/authoring_bridge.py','e2_bridge_answers')
        answers = fixture.answers(self.domain)
        if self.domain == 'medication':
            fid = current['form']['basis_file_ids'][0]
            for standard in answers['C3']['standards']:
                standard.update(mode='reference',file_ids=[fid])
            answers['C2']['range'] = '勾选的 PPI 名称对应的每条原始用药记录。'
            answers['C4']['facts'] += '同病历全部用药记录作为背景，不增加检查分母。'
        elif self.laboratory_names:
            answers['C2']['range'] = '勾选检验名称对应的全部原始测次，不合并同名多次记录。'
        edits = [dict(action='light_material',text='record')]
        if scope_changed:
            edits.append(dict(action='requirement',text=original))
        edits += [dict(action='core_answer',core_answer=a) for a in answers.values()]
        if self.reconfirm or scope_changed or not (current.get('authoring_checkpoint') or {}).get('valid'):
            current = self.call('PUT',base,dict(expected_revision=current['revision'],form=current['form'],
                request_id=str(uuid4()),questionnaire_edits=edits))
            from app.services.authoring_light import ORDER
            for key in ORDER:
                question = next(q for q in current['questionnaire']['core_questions'] if q['key'] == key)
                if not self.reconfirm and question.get('confirmation') and question['status'] in ('confirmed_author','confirmed_source','confirmed_not_applicable','confirmed_reference'):
                    continue
                payload = {k: question[k] for k in ('answer_hash','readback_hash','source_hash','target_before_hash')}
                payload.update(expected_revision=current['revision'],request_id=str(uuid4()),disposition=question['answer']['requested_disposition'])
                current = self.call('POST',base+'/questions/'+question['question_id']+'/confirm',payload)
            require(current['questionnaire']['requirements_complete'],'ten_answers_not_complete')
            current = self.call('POST',base+'/complete',dict(expected_revision=current['revision'],
                request_id=str(uuid4()),readback_hash=current['questionnaire']['readback_hash']))
        cp = current['authoring_checkpoint']
        require(cp and cp['valid'] and len(cp['core_rules']) == 10,'valid_ten_question_checkpoint_required')
        self.persist(revision=current['revision'],checkpoint_id=cp['checkpoint_id'],checkpoint_hash=digest(cp),
            expected_reference_file_ids=[r['file_id'] for r in cp.get('reference_bindings',[])],
            **({'laboratory_names':self.laboratory_names} if self.domain == 'laboratory' else {}),
            answer_fixture_sha256=digest((REPO/'backend/tests/support/authoring_bridge.py').read_bytes()))
        bridge = self.call('GET',base+'/bridge')
        label = '用药记录' if self.domain == 'medication' else '检验项目'
        # Source IDs come from the live server descriptor, never fixture IDs.
        sources = [s for s in bridge['sources'] if s['label'] == label]
        require(len(sources) == 1,'live_source_category_missing:' + label)
        sid = sources[0]['id']
        bridge = self.call('GET',base+'/bridge?'+urllib.parse.urlencode(dict(source_id=sid)))
        candidates, page = [], 1
        while True:
            batch = self.call('GET',base+'/bridge/candidates?'+urllib.parse.urlencode(dict(source_id=sid,
                version_id=self.seed['version_id'],page=page,page_size=100)))
            candidates.extend(batch['items'])
            if len(candidates) >= batch['total']:
                break
            require(batch['items'],'candidate_pagination_stalled')
            page += 1
        confirmation = deepcopy(bridge['suggestions'])
        names = []
        if self.domain == 'medication':
            ppi = ('奥美拉唑','泮托拉唑','兰索拉唑','雷贝拉唑','埃索美拉唑','艾司奥美拉唑','艾普拉唑','右兰索拉唑')
            names = [c['name'] for c in candidates if any(name in c['name'] for name in ppi)]
            require(names,'sample_has_no_literal_ppi_candidates')
        else:
            names = list(self.laboratory_names)
            require(set(names) <= {c['name'] for c in candidates},'laboratory_names_not_literal_sample_candidates')
        confirmation.update(target=dict(source_id=sid,mode='exact_names' if names else 'all',
            exact_names=names,sample_version_ids=[self.seed['version_id']]), object_unit='source_row',
            background_source_ids=[sid] if self.domain == 'medication' else [],
            label_categories={'ok':'no_concern','issue':'issue','manual':'manual_required'})
        # Five cards: target, background, narrative columns, label categories,
        # reference roles (empty is explicit when C3 already says standard).
        require(not bridge['reference_questions'],'unexpected_ambiguous_reference_role')
        confirmation['reference_roles'] = []
        if not bridge.get('confirmation_current') or bridge.get('confirmation') != confirmation:
            bridge = self.call('PUT',base+'/bridge',dict(expected_revision=current['revision'],
                expected_bridge_revision=bridge['bridge_revision'],request_id=str(uuid4()),confirmation=confirmation))
        preview = self.call('POST',base+'/bridge/preview',dict(expected_revision=current['revision'],
            confirmation=confirmation,sample_version_id=self.seed['version_id']))
        require(preview['object_count'] > 0 and preview['item_count'] == preview['object_count']*preview['check_count'],'invalid_preview_denominator')
        self.persist(confirmation_hash=digest(confirmation),selected_names_hash=digest(names),selected_name_count=len(names),
            sample_version_id=self.seed['version_id'],encounter_id=self.seed['encounter_id'],
            source_preview={k:preview[k] for k in ('identity','object_count','check_count','item_count','background_count','unknown_count')},
            confirmed_author_choices=dict(source_id=sid,target_mode=confirmation['target']['mode'],
                background_source_ids=confirmation['background_source_ids'],object_unit=confirmation['object_unit'],
                columns=[dict(id=c['id'],aspect_ids=c['aspect_ids'],purpose_hash=digest(c['purpose'])) for c in confirmation['columns']],
                label_categories=confirmation['label_categories'],reference_roles=confirmation['reference_roles']),
            selected_name_provenance_hash=digest(bridge.get('selected_name_samples')),
            five_cards_confirmed=True)
        prepared = self.call('POST',base+'/prepare',dict(expected_revision=current['revision']))
        generated = self.call('POST',base+'/generate',dict(expected_revision=current['revision'],
            prepared_hash=prepared['prepared_hash'],checks_review_hash=prepared['checks_review_hash']))
        versions = self.call('GET','/skills/'+generated['skill_id']+'/versions')
        entries = versions if isinstance(versions,list) else versions['items']
        saved = next(v for v in entries if (v.get('skill_version_id') or v.get('version_id')) == generated['version_id'])
        trial = generated['runtime_bridge']['trial']
        require(generated['runtime_bridge']['state'] == 'generated_unpublished','unpublished_generation_required')
        require(not saved.get('is_published'),'saved_version_is_published')
        require(trial['endpoint'] == '/api/v1/skill-editor/'+generated['skill_id']+'/versions/'+generated['version_id']+'/preview-stream','unexpected_trial_endpoint')
        reopened = self.call('GET',base+'/bridge')
        require(any((g.get('apply_result') or {}).get('version_id') == generated['version_id'] or g.get('version_id') == generated['version_id']
            for g in reopened['generations']),'generation_history_readback_missing')
        history = list(self.state.get('saved_versions',[]))
        for vid in (self.state.get('skill_version_id'),generated['version_id']):
            if vid and vid not in history:
                history.append(vid)
        self.persist(skill_id=generated['skill_id'],skill_version_id=generated['version_id'],saved_versions=history,
            generation_key=prepared['generation_key'],version_number=generated['version_number'],
            endpoint=trial['endpoint'],confirmation_hash=digest(confirmation),
            selected_names_hash=digest(names),selected_name_count=len(names),
            sample_version_id=self.seed['version_id'],encounter_id=self.seed['encounter_id'],
            source_preview={k:preview[k] for k in ('identity','object_count','check_count','item_count','background_count','unknown_count')},
            compiled_candidate_hash=prepared.get('candidate_hash') or prepared['prepared_hash'],
            saved_api_version_hash=digest(saved),five_cards_confirmed=True,authoring_complete=True)
        self.persist(preflight=self.preflight())
        require(self.state['preflight']['decision']['allowed'],
            'preflight_refused:' + ','.join(self.state['preflight']['decision']['reasons']))
        require(self.state['preflight']['narrative_blocked_ranges'] == 0,'narrative_capacity_blocked')
        return self.state

    def preflight(self):
        """Freeze production capacity and reserve its atomic per-run pool cap.

        Narrative planning checks physical material capacity only. Admission
        is not a claim that all objects will finish before that cap is hit.
        """
        from app.services.general_task_service import freeze_packet_run_options
        from app.services.per_check_packet_contract import INTERNAL_KEY
        from app.services.packet_narrative_preparation import plan
        from app.services.patient_record_runtime_source import snapshot_material
        from app.services.patient_record_publish_service import version_fingerprint
        with readonly() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.state['skill_version_id'],)).fetchone()
            form = conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(self.state['form_draft_id'],)).fetchone()
            generation = next(g for g in json_value(form['generation_json'])['generations'] if g['generation_key'] == self.state['generation_key'])
            source = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(self.seed['version_id'],)).fetchone()
            # Existing compilation/resource owner supplies exact document scope.
            checkpoint = next(c for c in json_value(form['generation_json'])['authoring_checkpoints']
                if c['checkpoint_id'] == generation['checkpoint_id'])
            refs = [r['document_id'] for r in checkpoint.get('reference_bindings',[]) if r.get('document_id')]
            options = dict(kb_scope=dict(doc_ids=refs))
            freeze_packet_run_options(version,'preflight-only-not-a-run',options,conn=conn)
            frozen = options[INTERNAL_KEY]
            snap, directory = snapshot_material(conn,source)
            # This is a conservative physical-source planning projection, NOT
            # a sent manifest or runtime preparation seal. It includes every
            # unit of every declared document; actual prepare runs on launch.
            columns = frozen['fact_preparation']['columns']
            sources = []
            for unit in snap['units']:
                docs = [d for d in directory['items'] if unit['unit_id'] in d['unit_ids']]
                selected = [c for c in columns if any(d['document_type'] in c['selector']['record_source'].get('document_types',[]) for d in docs)]
                if not selected:
                    continue
                text = unit['full_text']
                sources.append(dict(text=text,source=dict(encounter_id=self.seed['encounter_id'],version_id=self.seed['version_id'],
                    parse_run_id=snap['parse_run_id'],record_document_id=docs[0]['document_id'],unit_id=unit['unit_id'],
                    representation='full_text',start=0,end=len(text),source_date=docs[0].get('date_raw')),
                    column_ids=[c['id'] for c in selected],check_ids=list(dict.fromkeys(cid for c in selected for cid in c['check_ids']))))
            planned = plan(frozen,sources,columns)
            narrative = sum(s['request']['capacity_receipt']['reserved_tokens'] for s in planned['segments'])
            cap = frozen['capacity_contract']
            run_limit = frozen['runtime_config'].get('total_token_limit')
            usage = usage_snapshot(conn)
            from app.services.authoring_form_assembler import form_candidate_hash
            candidate_hash = form_candidate_hash(generation['candidate'])
            return dict(checked_at=now(),frozen_skill_hash=version_fingerprint(version),compiled_candidate_hash=candidate_hash,
                route_identity=frozen['route_identity'],runtime_config=frozen['runtime_config'],
                capacity_contract=cap,extract_profile=frozen['extract_profile'],references=frozen['references'],
                source_snapshot_hash=digest(snap['manifest']),source_manifest_hash=digest(snap['manifest']),
                source_file_sha256=source['file_sha256'],source_parse_run_id=snap['parse_run_id'],
                planning_basis='physical declared-scope units; conservative prelaunch projection; not a preparation seal',
                preparation_owner='packet_v2_input.prepare (runtime only); packet_narrative_preparation.plan (this read-only preflight)',
                narrative_segments=len(planned['segments']),narrative_blocked_ranges=len(planned['blocked_ranges']),
                narrative_reserve=narrative,run_pool_limit=run_limit,
                run_limit_owner='general_task_service.freeze_packet_run_options -> runtime_config.total_token_limit',
                atomic_admission_owner='runtime_limits.reserve_packet_attempt / packet_budget_block',
                full_completion_guaranteed=False,cap_hit_outcome='partial; not full_success',
                usage=safe_usage(usage),decision=budget_decision(usage,run_limit))

    def execute(self, timeout):
        effective = load(ROOT/'pids/effective-backend.json')
        require(effective['models_enabled'] is True and effective['mock'] is False,'models_disabled_no_preview_posted')
        require(not self.state.get('launch_intent_at'),'launch_already_attempted_use_collect_no_resend')
        if self.domain == 'laboratory':
            prior = STATE_ROOT/'medication/state.json'
            require(prior.exists() and load(prior).get('full_success') is True,
                'medication_must_finish_and_settle_before_laboratory')
        assert_runtime_identity()
        require_model_transmission_authorized()
        self.persist(preflight=self.preflight())
        pre = self.state['preflight']
        require(pre['decision']['allowed'],'preflight_refused:' + ','.join(pre['decision']['reasons']))
        require(pre['narrative_blocked_ranges'] == 0,'narrative_capacity_blocked')
        require(check_registry(api('GET','/admin/llm/registry',token=self.token),'j2')['config_version'] == pre['route_identity']['config_version'],'configuration_drift')
        body = dict(inputs=dict(encounter={k:self.seed[k] for k in ('encounter_id','version_id')}))
        request = urllib.request.Request(API.removesuffix('/api/v1')+self.state['endpoint'],method='POST',
            data=json.dumps(body).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+self.token,'X-Forwarded-Proto':'https'})
        self.persist(binding_snapshot=binding_snapshot(),launch_intent_at=now(),launch_request_hash=digest(body))
        # Intent is persisted before POST. Never retry an ambiguous start.
        with urllib.request.urlopen(request,timeout=90) as response:
            run_id = response.headers.get('X-Run-Id')
            require(run_id,'preview_run_header_missing_recover_history')
            self.persist(run_id=run_id)
            def consume():
                import hashlib
                h, size = hashlib.sha256(), 0
                while True:
                    data = response.read(8192)
                    if not data:
                        break
                    h.update(data); size += len(data)
                return dict(bytes=size,sha256=h.hexdigest())
            with ThreadPoolExecutor(max_workers=1) as pool:
                stream = pool.submit(consume)
                try:
                    self.poll(timeout)
                    self.persist(stream_receipt=stream.result(timeout=90))
                except BaseException:
                    response.close()
                    # A transport/polling interruption never authorizes a new
                    # start. Request cancellation, then recover/settle only.
                    try:
                        self.call('POST','/skill-editor/previews/'+run_id+'/cancel')
                        self.persist(cancel_requested_at=now())
                    except Exception:
                        self.persist(cancel_request_unconfirmed=True)
                    raise
        self.collect()

    def recover_run(self):
        if self.state.get('run_id'):
            return
        base = '/general-authoring/forms/'+self.state['form_draft_id']
        history = self.call('GET',base+'/bridge')['generations']
        entry = next(g for g in history if g['generation_key'] == self.state['generation_key'])
        ids = entry.get('preview_run_ids') or ([entry['preview_run_id']] if entry.get('preview_run_id') else [])
        require(len(ids) == 1,'ambiguous_or_missing_run_do_not_restart')
        self.persist(run_id=ids[0])

    def poll(self, timeout):
        deadline = time.monotonic()+timeout
        while True:
            detail = self.call('GET','/skill-editor/previews/'+self.state['run_id'])
            progress = detail.get('packet_progress')
            # Stage projections may contain future patient strings: persist
            # only a content-free digest and numeric/status fields.
            safe = dict(at=now(),status=detail['status'],packet_progress_sha256=digest(progress),
                packet_progress=progress_counts(progress))
            with (self.private/'progress.jsonl').open('a') as f:
                f.write(json.dumps(safe)+'\n')
            (self.private/'progress.jsonl').chmod(0o600)
            if detail['status'] in TERMINAL:
                break
            with readonly() as conn:
                usage = usage_snapshot(conn)
            other_active = set(usage['active_run_ids']) - {self.state['run_id']}
            fatal_usage = set(usage['errors']) - {'another_run_not_terminal'}
            if usage['occupied'] > LIMIT or usage['unknown_reserved'] or other_active or fatal_usage or time.monotonic() >= deadline:
                self.call('POST','/skill-editor/previews/'+self.state['run_id']+'/cancel')
                self.persist(cancel_requested_at=now())
                raise Stop('cancel_requested_wait_terminal_and_collect_before_next_domain')
            time.sleep(2)

    def collect(self, *, connection=None, run_ids=None):
        self.recover_run()
        detail = self.call('GET','/skill-editor/previews/'+self.state['run_id'])
        again = self.call('GET','/skill-editor/previews/'+self.state['run_id'])
        report = detail.get('output_object') or {}
        require(digest(report) == digest(again.get('output_object') or {}),'report_readback_changed')
        with (connection or readonly)() as conn:
            run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(self.state['run_id'],)).fetchone()
            usage = usage_snapshot(conn, run_ids=run_ids)
            stages = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY created_at,item_key',(self.state['run_id'],)).fetchall()
            run_options = json_value(run['options_json'],{})
            frozen = run_options.get('_packet_execution',{})
            persisted = json_value(run.get('output_object_json'),{})
            require(digest(report) == digest(persisted),'api_database_report_mismatch')
            preparation = run_options.get('_packet_v2_preparation') or {}
            calls = [safe_call(a) for a in usage['audits'] if a['run_id'] == self.state['run_id']]
            manifest_hashes, adoption, requests = [], [], []
            from app.services.common_result_exit_service import verify_submission
            from app.services.per_check_packet_service import packet_seal_input
            from app.services.packet_v2_input import validate_manifest
            preparation_ref = ((preparation.get('preparation') or {}).get('preparation_ref') or {})
            preparation_key = preparation_ref.get('preparation_key')
            aggregate, aggregate_valid = None, None
            if preparation_key:
                aggregate_row = conn.execute('SELECT * FROM record_narrative_preparations WHERE preparation_key=%s',(preparation_key,)).fetchone()
                if aggregate_row and aggregate_row.get('result_json'):
                    aggregate = json_value(aggregate_row['result_json'],{})
                    plan = json_value(aggregate_row['plan_json'],{})
                    aggregate_valid = verify_submission(aggregate.get('submission',{}),run_id=aggregate['run_id'],
                        version_id=self.state['skill_version_id'],original_input=dict(preparation_key=preparation_key,
                            plan_hash=plan['plan_hash']),check_input=True)
            for item in stages:
                resource = json_value(item.get('frozen_input_json'),{})
                request = resource.get('request') or {}
                result = json_value(item.get('result_json'),{})
                body = (result.get('submission') or {}).get('output_object') or {}
                actual_requests = list((body.get('requests') or {}).values())
                if not actual_requests and request:
                    actual_requests = [request]  # planned, not necessarily sent
                history = json_value(item.get('attempts_json'),[])
                response_rounds = []
                for attempt in history:
                    for response in attempt.get('packet_responses',[]):
                        response_rounds.append(response.get('round'))
                for req in actual_requests:
                    manifest = req.get('manifest')
                    if manifest:
                        validate_manifest(manifest)
                        manifest_hashes.append(manifest['manifest_hash'])
                    requests.append(dict(item_key=item['item_key'],request_id=req.get('request_id'),
                        identity=req.get('request_identity'),capacity_receipt=req.get('capacity_receipt'),
                        manifest_hash=(manifest or {}).get('manifest_hash'),message_hash=digest(req.get('messages')),
                        target_pairs=(manifest or {}).get('target_pairs'),round_index=(manifest or {}).get('round_index'),
                        recorded_in_sealed_result=req.get('request_id') in (body.get('requests') or {})))
                seal_valid = None
                if result and item['profile'] == 'per_check_packet/v2':
                    seal_valid = verify_submission(result.get('submission',{}),run_id=item['parent_run_id'],
                        version_id=self.state['skill_version_id'],original_input=packet_seal_input(item,resource),check_input=True)
                elif result and item['profile'] == 'narrative_prepare/v1':
                    original = dict(preparation_key=resource['preparation_key'],plan_hash=resource['plan_hash'],
                        segment_id=item['item_key'],attempt=item['attempt'])
                    seal_valid = verify_submission(result.get('submission',{}),run_id=item['parent_run_id'],
                        version_id=self.state['skill_version_id'],original_input=original,check_input=True)
                adoption.append(dict(item_key=item['item_key'],status=item['status'],attempt=item.get('attempt'),
                    profile=item['profile'],response_rounds=response_rounds,seal_verified=seal_valid,
                    frozen_input_hash=digest(resource),result_hash=digest(result),attempts_hash=digest(history)))
            if report:
                from app.services.packet_layered_evidence import validate_saved
                validate_saved(report)
        completion = report.get('completion') or {}
        pre = self.state.get('preflight') or {}
        identity_checks = dict(
            denominator_matches_preview=completion.get('expected_pairs') == self.state['source_preview']['item_count'],
            record_matches=report.get('encounter_ref') == {k:self.seed[k] for k in ('encounter_id','version_id')},
            route_matches=frozen.get('route_identity') == pre.get('route_identity'),
            runtime_matches=frozen.get('runtime_config') == pre.get('runtime_config'),
            skill_hash_matches=frozen.get('content_hash') == pre.get('frozen_skill_hash'))
        success = (detail['status'] == 'success' and bool(report) and completion.get('expected_pairs',0) > 0
            and completion.get('expected_pairs') == completion.get('resolved_pairs') and not completion.get('stop_reason')
            and all(a['seal_verified'] is not False for a in adoption)
            and aggregate_valid is not False and len(calls) > 0 and all(identity_checks.values())
            and not usage['errors'] and not usage['unknown_reserved'] and not usage['inflight_reserved'])
        self.persist(run_status=detail['status'],completion=completion,report_hash=digest(report),
            report_readback_verified=True,model_calls=len(calls),usage_after=safe_usage(usage),
            calls=calls,request_manifest_hash=digest(manifest_hashes) if manifest_hashes else None,
            preparation_seal_hash=digest(aggregate) if aggregate else None,
            preparation_aggregate_seal_verified=aggregate_valid,preparation_key=preparation_key,
            runtime_preparation_hash=digest(preparation) if preparation else None,adoption=adoption,
            requests=requests,
            runtime_frozen_hash=digest(frozen),actual_route_identity_hash=digest(frozen.get('route_identity')),
            actual_saved_version_hash=frozen.get('content_hash'),full_success=success,
            identity_checks=identity_checks,
            citation_summary=citation_summary(report))
        self.publish()

    def publish(self):
        directory = getattr(self, 'output_root', OUT)/self.domain
        directory.mkdir(parents=True,exist_ok=True)
        st = self.state
        pre = st.get('preflight',{})
        base = dict(domain=self.domain,sample=st['sample'],actor_role=self.actor['role'],actor_id=self.actor['user_id'],
            form_draft_id=st.get('form_draft_id'),skill_version_id=st.get('skill_version_id'),run_id=st.get('run_id'))
        categories = {
            'actor_acl': dict(actor_verified=True,sample_api_readable=bool(st.get('source_preview')),
                reference_binding_verified=bool(st.get('authoring_complete')),
                acl_basis='real API reads and prepare/generate gates; no impersonation; false/pending means not proved',
                api_transcript_sha256=digest((self.private/'api-transcript.jsonl').read_bytes()) if (self.private/'api-transcript.jsonl').exists() else None),
            'compiler_save_readback': dict(**{k:st.get(k) for k in ('revision','checkpoint_id','checkpoint_hash','answer_fixture_sha256',
                'generation_key','version_number','confirmation_hash','saved_api_version_hash','five_cards_confirmed',
                'confirmed_author_choices','selected_name_provenance_hash','last_http_failure','safe_error')},
                collector_sha256=digest(Path(__file__).read_bytes())),
            'source': dict(preview=st.get('source_preview'),selected_names_hash=st.get('selected_names_hash'),
                selected_name_count=st.get('selected_name_count'),source_snapshot_hash=pre.get('source_snapshot_hash'),
                source_parse_run_id=pre.get('source_parse_run_id'),source_file_sha256=pre.get('source_file_sha256')),
            'references': dict(frozen_reference_hash=digest(pre.get('references')) if 'references' in pre else None,
                reference_count=len(pre['references']) if 'references' in pre else None,
                expected_reference_file_ids=st.get('expected_reference_file_ids'),
                source_owner='saved B1 C3 method references and exact runtime document scope'),
            'route_capacity': {k:pre.get(k) for k in ('route_identity','runtime_config','capacity_contract','extract_profile','frozen_skill_hash')},
            'requests': dict(request_manifest_hash=st.get('request_manifest_hash'),calls=st.get('calls',[]),requests=st.get('requests',[]),
                preflight={k:v for k,v in pre.items() if k not in ('references','capacity_contract','extract_profile')},usage_after=st.get('usage_after')),
            'preparation': dict(preparation_seal_hash=st.get('preparation_seal_hash'),runtime_frozen_hash=st.get('runtime_frozen_hash'),
                aggregate_seal_verified=st.get('preparation_aggregate_seal_verified'),preparation_key=st.get('preparation_key'),
                runtime_preparation_hash=st.get('runtime_preparation_hash'),
                adoption=st.get('adoption',[]),planning_only=not bool(st.get('run_id'))),
            'adoption_report_readback': dict(report_hash=st.get('report_hash'),completion=st.get('completion'),
                report_readback_verified=st.get('report_readback_verified',False),citations=st.get('citation_summary'),
                identity_checks=st.get('identity_checks'),full_success=st.get('full_success',False)),
        }
        refs = {}
        for category, value in categories.items():
            target = directory/(category+'.json')
            save(target,dict(**base,**value))
            refs[category] = [dict(path=str(target.relative_to(getattr(self, 'repository_root', REPO))),sha256=digest(target.read_bytes()))]
        status = 'success' if st.get('full_success') else st.get('run_status','not_executed')
        if not st.get('full_success') and status == 'success':
            status = 'evidence_incomplete'
        return dict(**base,status=status,
            model_calls=st.get('model_calls',0),mock=False,test_only=False,transport_stub=False,
            compiled_candidate_hash=pre.get('compiled_candidate_hash'),saved_version_hash=st.get('actual_saved_version_hash') or pre.get('frozen_skill_hash'),
            source_snapshot_hash=pre.get('source_snapshot_hash'),route_identity_hash=st.get('actual_route_identity_hash'),
            request_manifest_hash=st.get('request_manifest_hash'),preparation_seal_hash=st.get('preparation_seal_hash'),report_hash=st.get('report_hash'),
            expected_pairs=(st.get('completion') or {}).get('expected_pairs'),completed_pairs=(st.get('completion') or {}).get('resolved_pairs'),
            completion_field_mapping='completed_pairs <- packet report completion.resolved_pairs',evidence_refs=refs)


def progress_counts(value):
    if isinstance(value,dict):
        return {k:progress_counts(v) for k,v in value.items() if k in ('schema_version','basis','stage','stages','code','state',
            'segments','pages','total','completed','pending','failed','running','reused','repaired','counts','current','supplemental_groups') or isinstance(v,(int,float,bool))}
    if isinstance(value,list):
        return [progress_counts(v) for v in value]
    return value if isinstance(value,(int,float,bool)) or value in ('packet-progress/v1','persisted_execution_ledger',
        'source_read','narrative','judgement','followup','summarizing','waiting','finished','stopped',
        'pending','running','complete','completed','failed','not_started','not_required','done') else None


def citation_summary(report):
    refs = []
    def walk(value):
        if isinstance(value,dict):
            if 'source_ref' in value or 'unit_id' in value:
                refs.append({k:value[k] for k in ('source_ref','unit_id','parse_run_id','version_id','doc_id','start','end','char_start','char_end','role','source_kind') if k in value})
            for child in value.values():
                walk(child)
        elif isinstance(value,list):
            for child in value:
                walk(child)
    walk(report)
    return dict(count=len(refs),sources=refs,source_identity_hash=digest(refs))


def safe_call(audit):
    value = deepcopy(audit)
    params = json_value(value.pop('generation_params_json',None),{})
    value['generation_params_sha256'] = digest(params)
    keys = ('model','temperature','top_p','max_tokens','thinking','enable_thinking','thinking_budget',
        'finish_reason','requested_max_tokens','response_schema_valid','raw_content_present','raw_content_length',
        'reasoning_present','reasoning_length','reasoning_field','reasoning_tokens','tool_calls_present')
    value['generation_params'] = {k:params[k] for k in keys if k in params and isinstance(params[k],(str,int,float,bool,type(None)))}
    value['audit_metadata'] = {k:v for k,v in (params.get('audit_metadata') or {}).items()
        if k in ('stage','batch_id','segment_index','packet_request_id','preparation_key')}
    return value


def binding_snapshot():
    prepare = module(REPO/'tasks/b2-runtime/offline/prepare_c_acceptance.py','e2_c_acceptance')
    return prepare.collect_snapshot()


def require_model_transmission_authorized():
    """The product refuses each send when the patient-record processing policy
    does not authorize the frozen route endpoint; check before any start."""
    with readonly() as conn:
        row = conn.execute("SELECT setting_value_json FROM system_settings WHERE setting_key='patient_record_processing_policy'").fetchone()
        base = conn.execute("""SELECT p.api_base FROM llm_task_routing r JOIN llm_model_registry m ON m.model_id=r.model_id
            JOIN llm_provider p ON p.provider_id=m.provider_id
            WHERE r.task_name='patient_record_skill_run' AND r.capability='chat'""").fetchone()
    model = (json_value(row['setting_value_json'], {}) if row else {}).get('model') or {}
    require(base and model.get('configured') and model.get('mode') == 'external_authorized'
        and str(model.get('endpoint','')).rstrip('/') == str(base['api_base']).rstrip('/'),
        'patient_record_model_transmission_not_authorized')


def assert_runtime_identity():
    manifest = load(ROOT/'runtime-source-manifest.json')
    identity = load(ROOT/'runtime-identity.json')
    current = subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
    require(identity['head'] == current,'running_head_drift_restart_required')
    for relative, sha in {**manifest['source_hashes'],**manifest['dependencies']}.items():
        require((REPO/relative).is_file() and digest((REPO/relative).read_bytes()) == sha,
            'running_source_or_dependency_drift_restart_required')
    files = {str(p.relative_to(REPO)) for directory in (REPO/'backend/app',REPO/'frontend/src')
        for p in directory.rglob('*') if p.is_file() and '__pycache__' not in p.parts}
    require(files == set(manifest['source_hashes']),'running_source_file_set_drift_restart_required')
    effective = load(ROOT/'pids/effective-backend.json')
    sockets = subprocess.check_output(['lsof','-nP','-a','-p',str(effective['pid']),'-iTCP:8111','-sTCP:LISTEN'],text=True)
    require('127.0.0.1:8111' in sockets and '*:' not in sockets,'isolated_backend_listener_required')
    cwd = subprocess.check_output(['lsof','-a','-p',str(effective['pid']),'-d','cwd','-Fn'],text=True)
    require('n'+str(REPO/'backend') in cwd.splitlines(),'backend_worktree_mismatch')


def write_manifest(collectors):
    # A failed domain must not erase an already prepared/collected other domain.
    by_domain = {c.domain:c for c in collectors}
    if collectors:
        owner = collectors[0]
        for domain in SAMPLES:
            if domain not in by_domain and (STATE_ROOT/domain/'state.json').exists():
                by_domain[domain] = Collector(domain,owner.token,owner.actor)
    collectors = [by_domain[d] for d in SAMPLES if d in by_domain]
    prepare = module(REPO/'tasks/b2-runtime/offline/prepare_c_acceptance.py','e2_c_acceptance')
    current = binding_snapshot()
    snapshots = [c.state['binding_snapshot'] for c in collectors if c.state.get('launch_intent_at') and c.state.get('binding_snapshot')]
    snapshot = snapshots[0] if snapshots else current
    save(OUT/'binding-snapshot.json',snapshot)
    dataset = dict(samples=list(SAMPLES.values()),phase='admin',authorization_ref='user:2026-11-10:plan-C',
        source='isolated seeded HIS snapshots; record bodies remain in private storage')
    save(OUT/'dataset.json',dataset)
    runs = [c.publish() for c in collectors]
    manifest = dict(phase='admin',**{k:snapshot[k] for k in ('code_revision','dependencies','bindings','snapshot_hash')},
        dataset_ref=str((OUT/'dataset.json').relative_to(REPO)),runs=runs,
        approval='pending; reviewer receipt must be independently authored by Claude 代审')
    manifest['completeness_errors'] = prepare.validate_evidence(manifest,snapshot,phase='admin')
    if any(s['snapshot_hash'] != snapshot['snapshot_hash'] for s in snapshots) or current['snapshot_hash'] != snapshot['snapshot_hash']:
        manifest['completeness_errors'].append('current_or_cross_run_binding_snapshot_drift')
    save(OUT/'admin-evidence.json',manifest)
    return manifest


def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--domain',choices=('medication','laboratory','all'),default='all')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--execute',action='store_true',help='Claude only; preflight then one real preview, never retry')
    mode.add_argument('--collect',action='store_true',help='Recover/read an already attempted preview; no new start')
    parser.add_argument('--timeout',type=int,default=1800)
    parser.add_argument('--reconfirm',action='store_true',help='Explicitly reconfirm all ten answers through product API before generating')
    parser.add_argument('--evidence-dir',type=Path,default=OUT,
        help='Evidence directory under tasks/b2-accept; preserve earlier phase receipts')
    parser.add_argument('--laboratory-names-file',type=Path,
        help='Optional author-confirmed JSON array of literal candidate names (each <=40 chars); default all; never auto-shrink')
    args = parser.parse_args()
    OUT = args.evidence_dir.resolve()
    require(OUT.is_relative_to(HERE) and OUT != HERE,'evidence_directory_must_be_under_acceptance_workspace')
    require(not (args.reconfirm and args.collect),'collect_cannot_reconfirm')
    names = None
    if args.laboratory_names_file:
        require(args.domain in ('laboratory','all') and not args.collect,'laboratory_choice_requires_laboratory_authoring')
        names = load(args.laboratory_names_file)
        require(isinstance(names,list) and bool(names) and all(isinstance(n,str) and 0<len(n)<=40 for n in names)
            and len(set(names)) == len(names),'literal_name_array_required_no_truncation')
    logging.disable(logging.CRITICAL)
    install_env()  # This script itself always has LLM_ENABLED=false.
    # Even --execute can only talk to the isolated API/DB/Redis. The harness
    # backend, separately enabled by Claude, owns provider transport.
    def local_only(event, values):
        if event == 'socket.connect':
            address = values[1]
            if not (isinstance(address,tuple) and address[0] == '127.0.0.1' and address[1] in (8111,5432,6391)):
                raise PermissionError('e2_collector_loopback_only')
    sys.addaudithook(local_only)
    require(subprocess.check_output(['git','symbolic-ref','--short','HEAD'],cwd=REPO,text=True).strip() == 'b2/integration-20261110','integration_branch_required')
    STATE_ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (STATE_ROOT/'serial.lock').open('w') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop('another_admin_collector_holds_serial_admission') from None
        token = login('admin')
        actor = api('GET','/auth/me',token=token)
        require(actor['role'] == 'admin','real_admin_required')
        check_registry(api('GET','/admin/llm/registry',token=token),'j2')
        effective = load(ROOT/'pids/effective-backend.json')
        if args.execute:
            require(effective['models_enabled'] is True and effective['mock'] is False,'models_disabled_no_preview_posted')
        if not args.execute and not args.collect:
            require(effective['models_enabled'] is False,'rehearsal_requires_zero_model_stack')
        domains = list(SAMPLES) if args.domain == 'all' else [args.domain]
        collectors = []
        for domain in domains:
            c = Collector(domain,token,actor,laboratory_names=names if domain == 'laboratory' else None,reconfirm=args.reconfirm)
            collectors.append(c)
            try:
                if args.collect:
                    c.collect()
                else:
                    c.author()
                    if args.execute:
                        c.execute(args.timeout)
                c.persist(last_result='collected' if args.collect or args.execute else 'rehearsed_before_preview',
                    last_checked_at=now(),safe_error=None,last_http_failure=None)
            except Exception as exc:
                c.persist(last_result='blocked',safe_error=str(exc) if isinstance(exc,Stop) else type(exc).__name__)
                write_manifest(collectors)
                raise
            print(json.dumps(dict(domain=domain,sample=c.state['sample'],result=c.state['last_result'],
                version_id=c.state.get('skill_version_id'),run_id=c.state.get('run_id'),
                preflight=c.state.get('preflight',{}).get('decision')),ensure_ascii=False))
            if args.execute:
                require(c.state.get('full_success'),'partial_or_failure_stop_before_next_domain')
        # Always include both prepared domains in the shared review manifest.
        for domain in SAMPLES:
            if domain not in domains and (STATE_ROOT/domain/'state.json').exists():
                collectors.append(Collector(domain,token,actor))
        manifest = write_manifest(collectors)
        with readonly() as conn:
            usage = usage_snapshot(conn)
        print(json.dumps(dict(manifest=str((OUT/'admin-evidence.json').relative_to(REPO)),
            completeness_errors=manifest['completeness_errors'],usage=safe_usage(usage)),ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        import traceback
        save(STATE_ROOT/'error.json',dict(exception_type=type(exc).__name__,
            code=str(exc) if isinstance(exc,Stop) else 'inspect_private_frames',
            frames=[dict(file=f.filename,line=f.lineno,name=f.name) for f in traceback.extract_tb(exc.__traceback__)]))
        print('E2_STOP: '+(str(exc) if isinstance(exc,Stop) else type(exc).__name__)+'; see private admin-evidence/error.json')
        raise SystemExit(2)
