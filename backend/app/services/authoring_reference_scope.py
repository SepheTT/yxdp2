"""Author-confirmed original ranges; an adapter over the canonical KB owners.

Semantic suggestions run only on an explicit creation action and are saved.
Only whole canonical units are admitted in this first slice. Human confirmation
owns semantic dependencies; table/figure and split-unit closure is structural.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import logging
from dataclasses import replace
import hashlib
import json
import math
import re

from app.core.database import fetch_one
from app.services.per_check_packet_contract import ConfirmedReferenceScope, digest

SCHEMA = 'confirmed_reference_scope/v1'
ALGORITHM = 'author_semantic_scope/v2'
WINDOW = 64000
OUTPUT_RESERVE = 8000  # Existing general-authoring structured-call budget.
MAX_PAGES = 10


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def document_identity(conn, exact):
    from app.services.document_section_organize import identity
    row = fetch_one(conn, '''SELECT d.source_file_id,f.file_sha256 FROM kb_documents d
        JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=%s''', (exact.doc_id,)) or {}
    return dict(identity(conn, exact), file_id=row.get('source_file_id'), file_hash=row.get('file_sha256'))


class _StructuralMembership:
    """Index split windows and the reader's table-before-figure ownership."""

    def __init__(self, units):
        from app.services.tool_runtime.read_skill_kb_section_tool import _ref

        self.order = {u['kb_chunk_id']: i for i, u in enumerate(units)}
        self.refs = {u['kb_chunk_id']: _ref(u) for u in units}
        self.source_members = defaultdict(list)
        self.container_members = defaultdict(list)
        self.edges = {}
        for unit in units:
            chunk_id = unit['kb_chunk_id']
            source = unit.get('source_unit_id')
            if source:
                self.source_members[source].append(chunk_id)
            ref = self.refs[chunk_id]
            containers = [(key, ref[key]) for key in ('table_id', 'figure_id') if ref.get(key)]
            for container in containers:
                self.container_members[container].append(chunk_id)
            self.edges[chunk_id] = (source, next(iter(containers), None))

    def expand(self, selected):
        ids = set(selected) & self.order.keys()
        pending = list(ids)
        sources, containers = set(), set()
        while pending:
            source, container = self.edges[pending.pop()]
            related = set()
            if source and source not in sources:
                sources.add(source)
                related.update(self.source_members[source])
            if container and container not in containers:
                containers.add(container)
                related.update(self.container_members[container])
            pending.extend(related - ids)
            ids.update(related)
        return ids


def structural_members(units, selected):
    """Return every linked complete unit in canonical order."""
    membership = _StructuralMembership(units)
    return [units[membership.order[chunk_id]] for chunk_id in sorted(
        membership.expand(selected), key=membership.order.__getitem__)]


def validate_structure(units, scope):
    ranges = scope['ranges']
    ids = [r['chunk_id'] for r in ranges]
    selected = structural_members(units, ids)
    if [u['kb_chunk_id'] for u in selected] != ids:
        raise ValueError('reference_scope_reconfirmation_required')
    for unit, span in zip(selected, ranges):
        if (unit.get('ir_order') is None or unit['source_unit_id'] != span['unit_id']
                or unit['page_no'] != span['page_no'] or span['start'] != 0 or span['end'] != unit['chars']):
            raise ValueError('reference_scope_reconfirmation_required')
        if span['order'] >= len(units) or units[span['order']]['kb_chunk_id'] != span['chunk_id']:
            raise ValueError('reference_scope_reconfirmation_required')
    return selected


def validate_current(conn, exact, scope, units):
    ConfirmedReferenceScope.model_validate(scope)
    if scope['identity'] != document_identity(conn, exact):
        raise ValueError('reference_scope_reconfirmation_required')
    return validate_structure(units, scope)


def freeze(identity, ranges, title, *, clauses=None):
    scope = dict(schema_version=SCHEMA, identity=deepcopy(identity), ranges=deepcopy(ranges), title=title)
    scope['clauses'] = deepcopy(clauses) if clauses is not None else [dict(title=title,
        pages=sorted({r['page_no'] for r in ranges}),chunk_ids=[r['chunk_id'] for r in ranges])]
    scope['scope_hash'] = digest(scope)
    return ConfirmedReferenceScope.model_validate(scope).model_dump()


def _title(text):
    line = text.strip().split('\n')[0]
    # Display only: never use this string as a section_path or a text locator.
    line = re.split(r'[①②③。；;]', line, maxsplit=1)[0].strip()
    return line[:100] or '原文内容'


def candidates(identity, units, hits):
    """Group complete original units for review; no inferred section paths."""
    from app.services.tool_runtime.read_skill_kb_section_tool import _list
    by_id = {h['chunk_id']:h for h in hits}
    if len(by_id) != len(units) or any(u['kb_chunk_id'] not in by_id or u.get('ir_order') is None for u in units):
        raise ValueError('reference_scope_original_unavailable')
    membership = _StructuralMembership(units)
    groups, group, previous_path, prior_container = [], [], None, None
    for unit in units:
        ref = membership.refs[unit['kb_chunk_id']]
        text = by_id[unit['kb_chunk_id']]['text']
        path = _list(unit.get('section_path_json')) or previous_path
        boundary = (ref.get('block_kind') == 'section_heading'
            or re.match(r'^\s*\d+(?:\.\d+)+(?:\s|[、.])', text))
        container = next((ref[k] for k in ('table_id','figure_id') if ref.get(k)), None)
        if group and (boundary or path != previous_path or container != prior_container):
            groups.append(group); group = []
        group.append(unit)
        previous_path = path
        prior_container = container
    if group:
        groups.append(group)
    # The closure can join adjacent windows/groups belonging to one container.
    components = []
    for group in groups:
        ids = membership.expand(u['kb_chunk_id'] for u in group)
        overlapping = [g for g in components if g & ids]
        for g in overlapping:
            ids.update(g); components.remove(g)
        components.append(ids)
    result = []
    order = membership.order
    components.sort(key=lambda ids:min(order[c] for c in ids))
    for ids in components:
        members = [units[order[chunk_id]] for chunk_id in sorted(ids, key=order.__getitem__)]
        ranges = [dict(chunk_id=u['kb_chunk_id'], unit_id=u['source_unit_id'], start=0,
            end=len(by_id[u['kb_chunk_id']]['text']), text_hash=text_hash(by_id[u['kb_chunk_id']]['text']), page_no=u['page_no'], order=order[u['kb_chunk_id']]) for u in members]
        if any(not r['end'] for r in ranges):
            raise ValueError('reference_scope_original_unavailable')
        title = _title(by_id[members[0]['kb_chunk_id']]['text'])
        scope = freeze(identity, ranges, title)
        result.append(dict(id=scope['scope_hash'], title=title, pages=sorted({r['page_no'] for r in ranges}),
            text='\n\n'.join(by_id[u['kb_chunk_id']]['text'] for u in members), scope=scope))
    return result


def propose(conn, checkpoint, *, user_id):
    """Read-only catalog. GET/save/generate never invoke a suggestion model."""
    from app.services.authoring_runtime_bridge import core_answers
    from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope, open_canonical_children
    from app.services.tool_runtime.read_skill_kb_section_tool import ordered_children
    answers = core_answers(checkpoint)
    refs = checkpoint.get('reference_bindings') or []
    ids = [r.get('document_id') or r.get('doc_id') for r in refs]
    if not ids:
        return None
    scope = resolve_retrieval_scope(conn, AuthorizationContext(kind='user_chat', actor_user_id=user_id),
        RequestedScope(requested_doc_ids=tuple(ids)))
    by_id = {e.doc_id:e for e in scope.canonical_scopes}
    entries = []
    for ref, doc_id in zip(refs, ids):
        exact = by_id.get(doc_id)
        if exact is None or exact.active_parse_run_id != ref.get('parse_run_id'):
            raise ValueError('reference_scope_reconfirmation_required')
        units = ordered_children(conn, exact)
        hits = []
        for i in range(0, len(units), 8):
            hits.extend(open_canonical_children(conn, resolved_scope=scope, exact_scope=exact,
                chunk_ids=[u['kb_chunk_id'] for u in units[i:i+8]]))
        document = candidates(document_identity(conn, exact), units, hits)
        entries.extend(dict(e, file_id=ref['file_id'], document_id=doc_id, document_name=ref['name']) for e in document)
    from app.llm.prompt_loader import load_prompt
    proposal_hash = digest(dict(algorithm=ALGORITHM, entries=[e['id'] for e in entries],
        requirements=answers['C3'], aspects=answers['C1'], references=refs,
        prompt=text_hash(load_prompt('tasks','authoring_reference_scope_v1'))))
    return dict(proposal_hash=proposal_hash, catalog_hash=proposal_hash, algorithm=ALGORITHM,
        entries=entries, selected_ids=[], status='not_suggested',
        aspect_files={s['aspect_id']:deepcopy(s['file_ids']) for s in answers['C3']['standards']})


def with_suggestion(proposal, saved):
    if proposal is None or not saved:
        return proposal
    if saved.get('hash') != digest({k:v for k,v in saved.items() if k!='hash'}):
        raise ValueError('reference_scope_suggestion_invalid')
    if saved.get('catalog_hash') != proposal['catalog_hash']:
        return dict(proposal,status='outdated')
    unreviewed=set(saved.get('unreviewed_ids') or [])
    aspects=[]
    for aspect in saved['aspects']:
        files=proposal.get('aspect_files',{}).get(aspect['aspect_id'],[])
        current=dict(deepcopy(aspect),file_ids=files,
            unreviewed_ids=[e['id'] for e in proposal['entries']
                if e['id'] in unreviewed and e['file_id'] in files])
        for key in ('suggested','possible'):
            current[key]=[r for r in current[key] if r['id'] not in unreviewed]
        aspects.append(current)
    ids={r['id'] for a in aspects for r in a['suggested']}
    selected=[e['id'] for e in proposal['entries'] if e['id'] in ids]
    return dict(proposal,proposal_hash=saved['hash'],selected_ids=selected,aspects=aspects,
        unreviewed_ids=[e['id'] for e in proposal['entries'] if e['id'] in unreviewed],
        status='suggested',suggestion_hash=saved['hash'])


def default_choices(proposal):
    unreviewed=set(proposal.get('unreviewed_ids') or [])
    unreviewed.update(rid for a in proposal.get('aspects',[]) for rid in a.get('unreviewed_ids',[]))
    return dict(proposal_hash=proposal['proposal_hash'],
        selected_ids=[rid for rid in proposal['selected_ids'] if rid not in unreviewed],
        by_aspect={a['aspect_id']:[e['id'] for e in proposal['entries']
            if e['id'] not in unreviewed and e['id'] in {r['id'] for r in a['suggested']}]
            for a in proposal.get('aspects',[])})


def token_upper_counter(tokenizer):
    if tokenizer:
        from pathlib import Path
        from app.services.packet_v2_input import _tokenizer
        data=Path(tokenizer['path']).read_bytes()
        if hashlib.sha256(data).hexdigest()!=tokenizer['sha256']:
            raise ValueError('reference_scope_tokenizer_changed')
        encoder=_tokenizer(tokenizer['sha256'],data.decode())
        count=lambda text:len(encoder.encode(text).ids)
    else:
        count=lambda text:len(text.encode('utf-8'))
    return lambda value:math.ceil(1.02*(count(json.dumps(value,ensure_ascii=False,separators=(',',':')))+64))+2048


def plan_suggestions(proposal, requirements, *, request_upper, input_cap):
    """Same greedy whole-candidate pagination as packet_material_selection.

    Separate policy: uncertain suggestions are NOT selected. No runtime
    background selector, retaining-unresolved rule or model loop is reused.
    """
    rows=[dict(id=f'R{i+1:05d}',**{k:e[k] for k in ('file_id','document_name','title','pages','text')})
        for i,e in enumerate(proposal['entries'])]
    directory=[{k:r[k] for k in ('id','file_id','title','pages')} for r in rows]
    context=dict(requirements=requirements,directory=directory)
    def fits(values):
        return request_upper(dict(context,candidates=values))<=input_cap
    pages,current=[],[]
    for row in rows:
        if not fits([*current,row]):
            if not current:raise ValueError('reference_scope_unit_capacity_blocked')
            pages.append(dict(context,candidates=current));current=[]
            if not fits([row]):raise ValueError('reference_scope_unit_capacity_blocked')
        current.append(row)
    if current:pages.append(dict(context,candidates=current))
    if len(pages)>MAX_PAGES:raise ValueError('reference_scope_page_limit')
    if [r['id'] for p in pages for r in p['candidates']] != [r['id'] for r in rows]:
        raise ValueError('reference_scope_page_coverage_invalid')
    return pages,{r['id']:e['id'] for r,e in zip(rows,proposal['entries'])}


def make_suggestions(conn, checkpoint, proposal, runtime, *, user_id, llm_client=None):
    import httpx
    from pydantic import ValidationError
    from app.llm.client import LLMClient
    from app.schemas.authoring_assist import ReferenceSuggestionOutput
    from app.services.authoring_runtime_bridge import core_answers
    from app.services.llm_registry_service import resolve_provider_for_model_name
    from app.services.general_authoring_session_service import GENERAL_AUTHORING_TASK
    from app.services.packet_tokenizer_assets import resolve_tokenizer_asset
    model=runtime['model']
    resolved=resolve_provider_for_model_name(conn,model_name=model,task_name=GENERAL_AUTHORING_TASK)
    tokenizer=resolve_tokenizer_asset(runtime['tokenizer']) if runtime.get('tokenizer') else None
    upper=token_upper_counter(tokenizer)
    cap=min(WINDOW-OUTPUT_RESERVE,int((resolved.model_capacity or {}).get('effective_input_tokens') or WINDOW))
    answers=core_answers(checkpoint);labels={a['id']:a['label'] for a in answers['C1']['aspects']}
    requirements=[dict(s,label=labels[s['aspect_id']]) for s in answers['C3']['standards']]
    client=llm_client or LLMClient()
    # One actual attempt per page, then at most one attempt for its missing IDs.
    if llm_client is None:client.settings=replace(client.settings,llm_retry_attempts=0)
    class RequestMeasured(Exception):
        """Stop at final admission, before transport or audit creation."""
    class RequestCapacityBlocked(ValueError):
        def __init__(self, stage):
            super().__init__('reference_scope_request_capacity_blocked')
            self.stage=stage
    def request_upper(page):
        measured={}
        def capture(payload):
            if int(payload['max_tokens'])>OUTPUT_RESERVE:
                raise RequestCapacityBlocked('preflight')
            measured['upper']=upper(payload)
            raise RequestMeasured()
        try:
            client.call_structured_exact(task_name=GENERAL_AUTHORING_TASK,resolved=resolved,
                context=page,output_model=ReferenceSuggestionOutput,
                temperature=runtime['temperature'],top_p=runtime['top_p'],max_attempts=1,
                source_context=dict(source_kind='sandbox',source_id='reference_scope_capacity_probe',user_id=user_id),
                request_admission=capture)
        except RequestMeasured:
            return measured['upper']
        raise ValueError('reference_scope_request_measurement_missing')
    pages,ids=plan_suggestions(proposal,requirements,request_upper=request_upper,input_cap=cap)
    combined={a:dict(aspect_id=a,suggested=[],possible=[]) for a in labels}
    receipts=[]
    def review_page(page, index, phase):
        nonlocal combined
        expected=[r['id'] for r in page['candidates']]
        receipt=dict(page_index=index,phase=phase,status='pending',request_admitted=False,
            candidate_count=len(expected),expected_ids=expected,expected_count=len(expected),
            reviewed_ids=[],reviewed_count=0,missing_ids=list(expected),missing_count=len(expected))
        stage='model_call'
        def admit(payload):
            used=upper(payload)
            reserve=int(payload['max_tokens'])
            if reserve>OUTPUT_RESERVE or used>cap or used+reserve>WINDOW:
                raise RequestCapacityBlocked('final_admission')
            receipt.update(input_upper_tokens=used,output_reserve_tokens=reserve,payload_hash=digest(payload))
            if not receipt['request_admitted']:
                receipt['request_admitted']=True
                receipts.append(receipt)
        try:
            output,meta=client.call_structured_exact(task_name=GENERAL_AUTHORING_TASK,resolved=resolved,
                context=page,output_model=ReferenceSuggestionOutput,temperature=runtime['temperature'],top_p=runtime['top_p'],
                max_attempts=1,
                source_context=dict(source_kind='sandbox',source_id=f'general_authoring:reference_scope_{proposal["catalog_hash"][:20]}_{index}_{phase}',user_id=user_id),
                request_admission=admit)
            stage='schema_validation'
            output=ReferenceSuggestionOutput.model_validate(output).model_dump()
            candidates_by_id={r['id']:r for r in page['candidates']}
            counts=Counter(output['reviewed_ids'])
            diagnostics=dict(duplicate_ids=[rid for rid in expected if counts[rid]>1],
                duplicate_count=sum(count-1 for count in counts.values()),
                foreign_count=sum(count for rid,count in counts.items() if rid not in candidates_by_id),
                foreign_ids=[rid for rid in counts if rid not in candidates_by_id and re.fullmatch(r'R[0-9]{5}',rid)],
                suggestion_foreign_count=0,suggestion_duplicate_count=0,
                suggestion_conflict_count=0,suggestion_unreviewed_count=0)
            stage='aspect_validation'
            if len(output['aspects'])!=len(labels) or {a['aspect_id'] for a in output['aspects']}!=set(labels):
                raise ValueError('reference_scope_aspect_coverage_invalid')
            staged={a:dict(suggested=[],possible=[]) for a in labels}
            wrong_files=set()
            stage='membership_validation'
            for aspect in output['aspects']:
                allowed_files=next(r['file_ids'] for r in requirements if r['aspect_id']==aspect['aspect_id'])
                rows_by_key={}
                for key in ('suggested','possible'):
                    unique={}
                    for row in aspect[key]:
                        rid=row['id'];candidate=candidates_by_id.get(rid)
                        if candidate is None:
                            diagnostics['suggestion_foreign_count']+=1
                            continue
                        if candidate['file_id'] not in allowed_files:
                            wrong_files.add(rid)
                            continue
                        if rid in unique:
                            diagnostics['suggestion_duplicate_count']+=1
                            continue
                        unique[rid]=row
                    rows_by_key[key]=unique
                conflicts=rows_by_key['suggested'].keys() & rows_by_key['possible'].keys()
                diagnostics['suggestion_conflict_count']+=len(conflicts)
                for key in ('suggested','possible'):
                    for rid,row in rows_by_key[key].items():
                        # A conflicting possible keeps its own first reason/dependency.
                        if key=='suggested' and rid in conflicts:
                            continue
                        staged[aspect['aspect_id']][key].append(row)
            surviving={row['id'] for aspect in staged.values() for rows in aspect.values() for row in rows}
            if wrong_files and not surviving:
                raise ValueError('reference_scope_suggestion_member_invalid')
            if wrong_files:
                logging.getLogger(__name__).warning(
                    'reference_suggestion_items_rejected page=%d phase=%s reason=wrong_file candidate_count=%d',
                    index,phase,len(wrong_files))
            dropped=(set(meta.get('bridge_suggestion_dropped_reference_ids', ())) & set(expected)) | wrong_files
            unknown_drop=bool(meta.get('bridge_suggestion_unattributed_reference_drop'))
            # An unusable row cannot establish review. Keep independently
            # validated advice for the same candidate where available.
            reviewed={rid for rid in expected if counts[rid]} - (dropped - surviving)
            if unknown_drop:
                reviewed &= surviving
            if dropped or unknown_drop:
                receipt.update(invalid_suggestion_id_count=len(dropped),
                    unattributed_invalid_suggestion=unknown_drop)
            missing=[rid for rid in expected if rid not in reviewed]
            diagnostics.update(reviewed_ids=[rid for rid in expected if rid in reviewed],
                missing_ids=missing,reviewed_count=len(reviewed),missing_count=len(missing))
            for aspect in staged.values():
                for key, rows in aspect.items():
                    kept=[dict(row,id=ids[row['id']]) for row in rows if row['id'] in reviewed]
                    diagnostics['suggestion_unreviewed_count']+=len(rows)-len(kept)
                    aspect[key]=kept
            # No aspect is published until the whole attempt is valid.
            merged={aid:dict(aspect,**{key:[*aspect[key],*staged[aid][key]]
                for key in ('suggested','possible')}) for aid,aspect in combined.items()}
            receipt.update(diagnostics,status='completed',prompt_hash=meta.get('prompt_hash'))
            combined=merged
            return missing,receipt
        except Exception as exc:
            if isinstance(exc,RequestCapacityBlocked):kind='capacity'
            elif isinstance(exc,(ValidationError,json.JSONDecodeError)):kind='validation'
            elif isinstance(exc,httpx.HTTPError):kind='transport'
            elif stage=='aspect_validation':kind='aspect'
            elif stage=='membership_validation':kind='membership'
            else:kind='other'
            receipt.update(status='failed',failure_kind=kind,
                failure_stage=exc.stage if isinstance(exc,RequestCapacityBlocked) else stage)
            if kind in ('aspect','membership'):
                logging.getLogger(__name__).warning(
                    'reference_suggestion_binding_rejected page=%d phase=%s kind=%s',
                    index,phase,kind)
            raise
    unreviewed=set()
    for index,page in enumerate(pages):
        missing,receipt=review_page(page,index,'initial')
        if missing:
            missing_ids=set(missing)
            retry_page=dict(page,candidates=[r for r in page['candidates'] if r['id'] in missing_ids])
            retry_stage='preflight'
            try:
                if request_upper(retry_page)>cap:
                    raise RequestCapacityBlocked('preflight')
                retry_stage='model_call'
                missing,_=review_page(retry_page,index,'missing_retry')
                receipt['missing_retry_status']='completed'
            except Exception as exc:
                # The optional retry never discards valid original-page work.
                # A failed attempt contributes none of its reported review IDs.
                if isinstance(exc,RequestCapacityBlocked):
                    receipt['missing_retry_status']='capacity_blocked'
                    retry_stage=exc.stage
                else:
                    receipt['missing_retry_status']='failed'
                    if receipts[-1].get('phase')=='missing_retry' and receipts[-1]['page_index']==index:
                        retry_stage=receipts[-1]['failure_stage']
                receipt['missing_retry_stage']=retry_stage
        unreviewed.update(ids[rid] for rid in missing)
    # This counts admitted attempts, including failed ones. Provider audit owns
    # actual transport and token accounting.
    result=dict(schema_version=ALGORITHM,catalog_hash=proposal['catalog_hash'],aspects=list(combined.values()),
        unreviewed_ids=[e['id'] for e in proposal['entries'] if e['id'] in unreviewed],
        pages=receipts,route=dict(model_name=resolved.model_name,model_id=resolved.model_id,
            provider_id=resolved.provider_id,config_version=resolved.config_version),model_calls=len(receipts))
    result['hash']=digest(result)
    return result


def public(proposal):
    if proposal is None:
        return None
    return {**{k:v for k,v in proposal.items() if k != 'entries'},
        'entries':[{k:v for k,v in e.items() if k != 'scope'} for e in proposal['entries']]}


def resolve_choices(proposal, choices, *, required_files, aspect_id=None):
    if proposal is None or choices['proposal_hash'] != proposal['proposal_hash']:
        raise ValueError('reference_scope_reconfirmation_required')
    ids = set(choices['by_aspect'][aspect_id] if aspect_id is not None else choices['selected_ids'])
    if not ids <= {e['id'] for e in proposal['entries']}:
        raise ValueError('reference_scope_reconfirmation_required')
    selected = [e for e in proposal['entries'] if e['id'] in ids]
    if not set(required_files) <= {e['file_id'] for e in selected}:
        raise ValueError('reference_scope_selection_required')
    result = {}
    for fid in dict.fromkeys(e['file_id'] for e in selected):
        groups = [e for e in selected if e['file_id'] == fid]
        # Entries are disjoint and in canonical order, including the closure.
        result[fid] = freeze(groups[0]['scope']['identity'],
            sorted([r for e in groups for r in e['scope']['ranges']], key=lambda r:r['order']), groups[0]['document_name'],
            clauses=[dict(title=e['title'],pages=e['pages'],chunk_ids=[r['chunk_id'] for r in e['scope']['ranges']]) for e in groups])
    return result
