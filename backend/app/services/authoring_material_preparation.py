"""Explicit author-text suggestions and a pure finite declaration compiler.

The model only proposes source-bound choices. It cannot supply capabilities,
locators, check IDs, tools, filters, or business text absent from the author.
"""
from copy import deepcopy
import hashlib
import logging

from pydantic import ValidationError

from app.services.authoring_target_scope import QUOTE_SEGMENT_KEYS
from app.services.skill_brief import digest

ALGORITHM = 'author_material_preparation/v1'
INSTRUCTION = '''只整理作者明确写出的背景类别，不生成检查项或检查结论。
author_segments 是作者原文，method 与 note 都须完整阅读；aspects 是已有检查方面目录，不是类别列表。先从作者原句找类别名称和定义，每个独立类别生成一项 classification，多个类别可以使用同一 aspect_id，不得按方面逐项生成类别。
definition_quote 和 author_quote 都必须是对象 {"key":"author_segments 中原 key","quote":"对应 text 的完整连续原句"}，不能填字符串或猜 key。所有 quote 必须连续逐字复制，完整保留否定、条件和例外，不自行添加“...”或“…”或拼接、改写。class_name 必须非空并在自己的 definition_quote.quote 中出现。
aspect_ids 只选原句明确所属的方面；全局段只允许其文字点名的方面，不默认全方面。source_ids 只逐字选择 source_descriptions 的现有 id，即使键与字段同名也以现有 id 为准，不推导或拼造目录之外的 ID。guideline_ids 只逐字选择 guidelines 中适用于本项方面的原文条目 id。每项 class_name、source_ids、guideline_ids 都必须完整，不能省略或留空；没有可用绑定时不要输出不完整 item。
这份来源目录只表示本次可用于补充类别判定资料的范围，不表示平台全部读取能力。普通背景记录的读入已由原流程处理，不由本次类别整理判断。gaps 仅用于作者类别定义或适用含义尚未明确的部分，并用 author_quote 引用相应作者原句；不能据这份有限目录声称平台无法读取普通记录或没有资料。无类别要求的方面不生成类别或缺口。没有可编译类别时 items=[]，没有这类语义缺口时 gaps=[]。
只使用本次提供的原文、方面、来源和资料条目；技术绑定由宿主保留，不推断或补写业务口径。'''

TARGET_INSTRUCTION = ('按原背景类别要求整理；target_scope另给出了作者已经确认的共同检查对象类别。'
    '该类别必须恰好一项purpose=target，definition_quote引用其C2完整作者原句，class_name和source_ids逐字等于target_scope。'
    '目标类别用于共同检查范围，无须作者在C2重复方面名称。此处aspect_ids只选至少一条已确认原文实际绑定的方面，'
    'guideline_ids逐字选择覆盖这些方面的原文条目；不要为了共同范围加入资料未绑定的方面。'
    '普通背景类别不填写purpose，不得因为有背景类别就获得目标排除权。')


def text_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def capability_catalog(capabilities):
    # Tests may supply finite synthetic adapters; production has one inspected
    # source owner. No model or author can add an adapter through the DTO.
    if 'material_preparation' in capabilities:
        return deepcopy(capabilities['material_preparation'])
    from app.services.patient_record_snapshots import authoring_material_capabilities
    return authoring_material_capabilities(capabilities)


def author_segments(checkpoint):
    from app.services.authoring_runtime_bridge import core_answers
    answers = core_answers(checkpoint)
    aspects = answers['C1']['aspects']
    result = []
    def add(key, text, aspect_ids=None):
        if isinstance(text, str) and text.strip():
            bound = aspect_ids if aspect_ids is not None else [a['id'] for a in aspects if a['label'] in text]
            result.append(dict(key=key, text=text, text_hash=text_hash(text), aspect_ids=bound))
    for standard in answers['C3']['standards']:
        for field in ('method', 'note'):
            add('C3.'+standard['aspect_id']+'.'+field, standard.get(field), [standard['aspect_id']])
    for key in ('C2','C4','C5','C7','C8'):
        for field, value in answers[key].items():
            add(key+'.'+field, value)
    for index, row in enumerate(checkpoint.get('supplements', [])):
        add('supplement:'+str(index), row.get('adopted_text'))
    for index, row in enumerate(checkpoint.get('advanced_rules', [])):
        receipt=row.get('confirmation') if row.get('kind')=='direct' else row.get('decision')
        receipt=receipt or {}
        bindings=[b['id'] for b in receipt.get('binding_snapshot') or [] if b.get('kind')=='aspect']
        add('advanced:'+str(index), receipt.get('adopted_text') or (receipt.get('answer') or {}).get('text'), bindings or None)
    return result


def selection_context(confirmation):
    value = {k:deepcopy(confirmation.get(k)) for k in ('target','background_source_ids','reference_scope')}
    if value.get('target'):
        value['target'].pop('scope_receipt_refs',None)
    return value


def catalog(checkpoint, capabilities, confirmation, reference_proposal=None, *, target_proposal=None,
        saved=None, origin=None, previous_confirmation=None):
    from app.services.authoring_runtime_bridge import effective_checkpoint_hash, capabilities_hash, core_answers
    technical = capability_catalog(capabilities)
    selected = confirmation.get('background_source_ids') or []
    choice = confirmation.get('target') or {}
    adopted = (target_proposal and target_proposal.get('target_class') and choice.get('mode')=='author_scope'
        and choice.get('source_id')==target_proposal['source_id']
        and choice.get('scope_proposal_hash')==target_proposal['proposal_hash'])
    target = target_proposal if adopted else None
    available = [*selected, *([target['source_id']] if target else [])]
    technical['sources'] = {sid:v for sid,v in technical['sources'].items() if sid in available}
    entries = []
    choices = confirmation.get('reference_scope')
    if choices is not None and reference_proposal is not None:
        if choices['proposal_hash'] != reference_proposal['proposal_hash']:
            raise ValueError('material_reference_changed')
        chosen = set(choices['selected_ids'])
        known = {e['id'] for e in reference_proposal['entries']}
        if not chosen <= known:
            raise ValueError('material_reference_changed')
        aspect_files = {s['aspect_id']:s['file_ids'] for s in core_answers(checkpoint)['C3']['standards']}
        for entry in reference_proposal['entries']:
            if entry['id'] not in chosen:
                continue
            aids = [aid for aid,files in aspect_files.items() if entry['file_id'] in files
                and entry['id'] in (choices.get('by_aspect') or {}).get(aid, choices['selected_ids'])]
            entries.append(dict(entry, aspect_ids=aids))
    body = dict(algorithm=ALGORITHM, checkpoint_hash=effective_checkpoint_hash(checkpoint),
        capabilities_hash=capabilities_hash(capabilities), technical_capabilities=technical,
        selection_context=selection_context(confirmation), author_segments=author_segments(checkpoint),
        guidelines=entries, aspects=core_answers(checkpoint)['C1']['aspects'],
        source_descriptions=[dict(id=s['id'],label=s['label']) for s in capabilities['sources'] if s['id'] in available],
        instruction_hash=text_hash(INSTRUCTION))
    if target:
        body['selection_context']['target'].pop('sample_version_ids',None)
        body['target_scope'] = {k:deepcopy(target[k]) for k in ('source_id','proposal_hash','target_class')}
        body['instruction_hash']=text_hash(INSTRUCTION+TARGET_INSTRUCTION)
    # These projections are already pinned by the checkpoint, capabilities and
    # selection context. Keep the historical catalogue and request hashes.
    author_sources = {*selected}
    if choice.get('mode') and choice.get('source_id'):
        author_sources.add(choice['source_id'])
    current = dict(body, catalog_hash=digest(body),
        has_reference_bindings=bool(checkpoint.get('reference_bindings')),
        author_definition_sources={s['id']:s['label'] for s in capabilities['sources'] if s['id'] in author_sources})
    if saved and saved.get('hash') and saved.get('catalog_hash') != current['catalog_hash']:
        origin = origin or (catalog_origin(saved, previous_confirmation) if previous_confirmation else None)
        if origin and origin['proposal_hash'] == saved['hash']:
            # Replay only the old background and sample inputs. Every other
            # catalogue dependency must come from the current authorized view.
            original = dict(confirmation, background_source_ids=origin['background_source_ids'])
            if choice:
                original['target'] = {k:v for k,v in choice.items() if k!='sample_version_ids'}
                if 'sample_version_ids' in origin:
                    original['target']['sample_version_ids'] = origin['sample_version_ids']
            rebuilt = catalog(checkpoint, capabilities, original, reference_proposal, target_proposal=target_proposal)
            if rebuilt['catalog_hash'] == saved['catalog_hash']:
                current['compatible_proposal_hash'] = saved['hash']
    return current


def catalog_origin(saved, confirmation):
    origin = dict(proposal_hash=saved['hash'], background_source_ids=deepcopy(confirmation.get('background_source_ids')))
    target = confirmation.get('target') or {}
    if 'sample_version_ids' in target:
        origin['sample_version_ids'] = deepcopy(target['sample_version_ids'])
    return origin


def quote(catalogue, value):
    span = next((s for s in catalogue['author_segments'] if s['key']==value['key']), None)
    text = value['quote']
    if span is None or not text.strip() or span['text'].count(text) != 1:
        raise ValueError('material_author_quote_invalid')
    return dict(key=span['key'], quote=text, text_hash=text_hash(text)), span


ISSUE_MESSAGES = {
    'class_name': '类别名称未与引用的作者原句正确对应，请重新整理。',
    'source_ids': '参考记录未从本次可选范围中完整选择，请重新整理。',
    'guideline_ids': '资料出处未从已确认的原文条目中完整选择，请重新整理。',
    'definition_basis': '有参考资料时，请选择已确认的资料原文。仅在没有参考资料时可单独使用药品说明书或作者定义。',
    'aspect_ids': '适用检查方面未与作者原句正确对应，请重新整理。',
    'key': '作者原文的位置未正确对应，请重新整理。',
    'quote': '引用的作者原句无法逐字唯一对应，请重新整理。',
    'purpose': '当前检查范围需要确认一个有原文出处的类别，请手动填写或重新整理。',
    'content': '类别建议内容不完整或包含不支持的内容，请按原要求重新整理。',
}
SAFE_FIELDS = {'items','gaps','kind','definition_quote','author_quote','key','quote','purpose',
    'aspect_ids','source_ids','guideline_ids','definition_basis','class_name','message','content'}


class MaterialSuggestionInvalid(ValueError):
    """Only content-free host issues may cross the bridge error boundary."""
    def __init__(self, issues, model_calls_used):
        super().__init__('material_suggestion_invalid')
        self.issues=deepcopy(issues)
        self.model_calls_used=model_calls_used


def _issue(section, index, field, code):
    message_field=next((part for part in reversed(field) if part in ISSUE_MESSAGES),'content')
    return dict(item=index+1 if section=='items' and index is not None else None,
        field=[section,index,*field] if index is not None else [*field],
        reason_code=code,message=ISSUE_MESSAGES[message_field])


def _schema_issues(error):
    return _wire_issues(error.errors(include_url=False,include_context=False,include_input=False))


def _wire_issues(errors):
    result=[]
    for value in errors:
        loc=value['loc']
        section=loc[0] if loc and loc[0] in ('items','gaps') else None
        index=loc[1] if section and len(loc)>1 and type(loc[1]) is int and 0<=loc[1]<200 else None
        fields=list(loc[2:] if index is not None else loc)
        if not fields or any(not (isinstance(x,str) and x in SAFE_FIELDS or type(x) is int and 0<=x<1000) for x in fields):
            fields=['content']
        result.append(_issue(section,index,fields,'schema_'+value['type']))
    return result


def _source_options(catalogue):
    sources=catalogue['technical_capabilities']['sources']
    selected=set(catalogue['selection_context']['background_source_ids'] or [])
    if catalogue.get('target_scope'):
        selected.add(catalogue['target_scope']['source_id'])
    return [dict(id=value['id'],label=value['label']) for value in catalogue['source_descriptions']
        if value['id'] in selected and value['id'] in sources and sources[value['id']].get('source_lookup')]


def validate_output(catalogue, output, *, issues=None, manual=False):
    """Keep strict bindings; the local correction collects all candidate faults."""
    from app.schemas.authoring_assist import ManualMaterialOutput, MaterialSuggestionOutput
    schema=ManualMaterialOutput if manual else MaterialSuggestionOutput
    output=schema.model_validate(output).model_dump(mode='json')
    sources=catalogue['technical_capabilities']['sources']
    allowed_sources={value['id'] for value in _source_options(catalogue)}
    source_labels={s['id']:s['label'] for s in catalogue['source_descriptions']}
    author_sources=catalogue.get('author_definition_sources',{})
    labels={a['id']:a['label'] for a in catalogue['aspects']}
    references={e['id']:e for e in catalogue['guidelines']}
    items,gaps=[],[]
    def gap(message, spans):
        value=dict(message=message,author_spans=spans)
        gaps.append(dict(id=digest(value),**value))
    for index,raw in enumerate(output['items']):
        errors=[]
        def mark(field,code):errors.append(_issue('items',index,field,code))
        original=span=None
        try:original,span=quote(catalogue,raw['definition_quote'])
        except ValueError:
            known=any(s['key']==raw['definition_quote']['key'] for s in catalogue['author_segments'])
            mark(['definition_quote','quote' if known else 'key'],'author_quote_invalid' if known else 'author_key_invalid')
        aids=raw['aspect_ids'];ids=raw['source_ids'];gids=raw['guideline_ids'];name=raw['class_name']
        basis=raw.get('definition_basis')
        targeting=raw.get('purpose')=='target'
        target=catalogue.get('target_scope') if targeting else None
        target_valid = bool(target and ids==[target['source_id']] and name==target['target_class']['class_name']
            and raw['definition_quote']['quote']==target['target_class']['author_quote']
            and span is not None and span['key'] in QUOTE_SEGMENT_KEYS)
        allowed_aspects = set(labels) if target_valid else set(span['aspect_ids']) if span is not None else set()
        if (not set(aids)<=set(labels) or span is not None and not set(aids)<=allowed_aspects
                or basis=='drug_label' and targeting and set(aids)!=set(labels)):
            mark(['aspect_ids'],'aspect_binding_invalid')
        if targeting and (not target_valid or basis=='author_definition'):
            mark(['purpose'],'target_binding_invalid')
        if name not in raw['definition_quote']['quote']:mark(['class_name'],'class_not_in_quote')
        item_source_labels=author_sources if basis=='author_definition' else source_labels
        if basis=='author_definition':
            valid_sources=set(ids)<=author_sources.keys()
        else:
            valid_sources=set(ids)<=allowed_sources
            if not targeting and not set(ids)<=set(catalogue['selection_context']['background_source_ids'] or []):
                valid_sources=False
            if basis=='drug_label' and valid_sources:
                valid_sources=all(sources[sid]['source_lookup']['tool_name']=='read_drug_label' for sid in ids)
        if not valid_sources:mark(['source_ids'],'source_not_available')
        if basis is not None:
            if catalogue.get('has_reference_bindings',True):
                mark(['definition_basis'],'definition_basis_not_available')
            if gids:
                mark(['guideline_ids'],'guideline_basis_conflict')
        elif any(g not in references or not set(aids)&set(references[g]['aspect_ids']) for g in gids) or not set(aids)<=set(a for g in gids if g in references for a in references[g]['aspect_ids']):
            mark(['guideline_ids'],'guideline_not_confirmed')
        if basis!='author_definition' and valid_sources and (
                len({digest(sources[x]['source_lookup']) for x in ids})!=1 or len({digest(sources[x]['identity_fields']) for x in ids})!=1):
            mark(['source_ids'],'source_binding_mismatch')
        if errors:
            if issues is not None:
                issues.extend(errors)
                if original is not None:
                    gap(errors[0]['message'],[original])
            elif original is None:raise ValueError('material_author_quote_invalid')
            else:gap(errors[0]['message'],[original])
            continue
        item=dict(kind=raw['kind'],title=name,class_name=name,definition=original['quote'],author_spans=[original],
            aspect_ids=aids,aspect_labels=[labels[a] for a in aids],source_ids=ids,
            source_labels=[item_source_labels[sid] for sid in ids],
            guidelines=[dict(id=g,**{k:references[g][k] for k in ('document_name','title','pages')}) for g in gids])
        if basis is not None:
            item['definition_basis']=basis
        if basis!='author_definition':
            item['binding']=dict(identity_fields=sources[ids[0]]['identity_fields'],source_lookup=sources[ids[0]]['source_lookup'],
                guideline_locators=[dict(doc_id=references[g]['document_id'],confirmed_scope=references[g]['scope']) for g in gids])
        if targeting:
            item['purpose']='target'
        item['id']=digest(item)
        if item['id'] in {i['id'] for i in items}:
            if issues is None:raise ValueError('material_suggestion_duplicate')
            issues.append(_issue('items',index,['content'],'duplicate_item'));continue
        items.append(item)
    for index,raw in enumerate(output['gaps']):
        try:original,_=quote(catalogue,raw['author_quote'])
        except ValueError:
            if issues is None:raise
            known=any(s['key']==raw['author_quote']['key'] for s in catalogue['author_segments'])
            issues.append(_issue('gaps',index,['author_quote','quote' if known else 'key'],'author_quote_invalid' if known else 'author_key_invalid'));continue
        gap(raw['message'],[original])
    return dict(items=items,gaps=gaps)


def _previous_items(catalogue, output):
    """Only independently verified author semantics; never source/locator IDs."""
    result=[]
    labels={a['id'] for a in catalogue['aspects']}
    for item in output['items']:
        try:original,span=quote(catalogue,item['definition_quote'])
        except ValueError:continue
        if item['class_name'] not in original['quote'] or not set(item['aspect_ids'])<=set(span['aspect_ids'])&labels:continue
        value=dict(class_name=item['class_name'],definition_quote={k:original[k] for k in ('key','quote')},aspect_ids=deepcopy(item['aspect_ids']))
        if value not in result:result.append(value)
    return result


def _bindings_current(saved, current):
    """Rebuild every sealed candidate, including ones the author has yet to select."""
    try:
        for item in saved['items']:
            span, = item['author_spans']
            raw = {k:item[k] for k in ('kind','class_name','aspect_ids','source_ids','purpose','definition_basis') if k in item}
            raw.update(definition_quote={k:span[k] for k in ('key','quote')},
                guideline_ids=[g['id'] for g in item['guidelines']])
            validated = validate_output(current, dict(items=[raw],gaps=[]), manual=True)
            if validated['items'] != [item]:
                return False
        for gap in saved['gaps']:
            if not gap['author_spans'] or gap['id'] != digest({k:v for k,v in gap.items() if k!='id'}):
                return False
            if any(quote(current, span)[0] != span for span in gap['author_spans']):
                return False
    except (KeyError, TypeError, ValueError):
        return False
    return True


def public(saved, current):
    if not saved:
        return dict(status='not_suggested', proposal_hash=current['catalog_hash'], items=[], gaps=[])
    if saved.get('hash') != digest({k:v for k,v in saved.items() if k!='hash'}):
        raise ValueError('material_suggestion_invalid')
    valid = saved['catalog_hash']==current['catalog_hash'] or (
        saved['hash']==current.get('compatible_proposal_hash') and _bindings_current(saved,current))
    return dict(status='suggested' if valid else 'outdated',
        proposal_hash=saved['hash'], items=[{k:deepcopy(v) for k,v in i.items() if k!='binding'} for i in saved['items']], gaps=deepcopy(saved['gaps']))


def resolve(saved, current, selection):
    projected = public(saved,current)
    if projected['status']!='suggested' or selection['proposal_hash']!=saved['hash']:
        raise ValueError('material_suggestion_changed')
    ids=selection['selected_ids']
    if len(set(ids))!=len(ids) or not set(ids)<={i['id'] for i in saved['items']}:
        raise ValueError('material_selection_invalid')
    return [deepcopy(i) for i in saved['items'] if i['id'] in ids]


def needs_drug_label_target(catalogue, items):
    target=catalogue.get('target_scope')
    if catalogue['has_reference_bindings'] or not target or any(i.get('purpose')=='target' for i in items):
        return False
    source=catalogue['technical_capabilities']['sources'].get(target['source_id'], {})
    return (source.get('source_lookup') or {}).get('tool_name')=='read_drug_label'


def suggest_drug_label_target(catalogue, existing):
    target=catalogue['target_scope']
    target_class=target['target_class']
    author_text=target_class['author_quote']
    anchors=[span for span in catalogue['author_segments'] if span['key'] in QUOTE_SEGMENT_KEYS
        and span['text'].count(author_text)==1]
    # Prefer the full matching field to one which merely repeats it in prose.
    anchor=next((span for span in anchors if span['text']==author_text),anchors[0] if anchors else None)
    if anchor is None:
        raise MaterialSuggestionInvalid([_issue('items',None,['definition_quote','quote'],'author_quote_invalid')],0)
    raw=dict(kind='classification',purpose='target',class_name=target_class['class_name'],
        definition_basis='drug_label',definition_quote=dict(key=anchor['key'],quote=author_text),
        aspect_ids=[a['id'] for a in catalogue['aspects']],source_ids=[target['source_id']],guideline_ids=[])
    issues=[]
    validated=validate_output(catalogue,dict(items=[raw],gaps=[]),issues=issues,manual=True)
    if issues or len(validated['items'])!=1:
        raise MaterialSuggestionInvalid(issues,0)
    result=dict(schema_version=ALGORITHM,catalog_hash=catalogue['catalog_hash'],
        items=[*deepcopy(existing['items'] if existing else []),*validated['items']],
        gaps=deepcopy(existing['gaps'] if existing else []),model_calls=0)
    result['hash']=digest(result)
    return result


def make_suggestions(conn, catalogue, runtime, *, user_id, llm_client=None):
    """One ordinary action, at most one local schema/binding correction."""
    from app.llm.client import LLMClient
    from app.schemas.authoring_assist import MaterialSuggestionOutput
    from app.services import general_authoring_session_service as sessions
    from app.services.authoring_reference_scope import token_upper_counter, WINDOW, OUTPUT_RESERVE
    resolved=sessions._assert_route_stable(conn,{})
    upper=token_upper_counter(None)
    cap=min(WINDOW-OUTPUT_RESERVE,int((resolved.model_capacity or {}).get('effective_input_tokens') or WINDOW))
    base=dict(action='author_material_preparation',instruction=INSTRUCTION,
        author_segments=[{k:deepcopy(v[k]) for k in ('key','text','aspect_ids')} for v in catalogue['author_segments']],
        aspects=[{k:deepcopy(v[k]) for k in ('id','label')} for v in catalogue['aspects']],
        source_descriptions=_source_options(catalogue),
        guidelines=[{k:deepcopy(v[k]) for k in ('id','text','aspect_ids','title','pages')} for v in catalogue['guidelines']])
    if catalogue.get('target_scope'):
        base.update(target_scope=deepcopy(catalogue['target_scope']),instruction=INSTRUCTION+TARGET_INSTRUCTION)
    context=deepcopy(base);requests=[];client=llm_client or LLMClient()
    retained = dict(items=[], gaps=[])
    retained_request = None
    previous_issues = []
    source_id = 'general_authoring:materials_'+catalogue['catalog_hash'][:20]

    def combine(first, second):
        return {key:list({item['id']:item for item in (*first[key], *second[key])}.values())
                for key in ('items','gaps')}

    def seal(validated, request):
        admitted = [receipt for receipt in requests if receipt.get('payload_hash')]
        result = dict(schema_version=ALGORITHM,catalog_hash=catalogue['catalog_hash'],**validated,
            request=deepcopy(request),requests=deepcopy(admitted),prompt_hash=request.get('prompt_hash'),
            model_calls=len(admitted),
            route=dict(model_name=resolved.model_name,model_id=resolved.model_id,
                provider_id=resolved.provider_id,config_version=resolved.config_version))
        result['hash']=digest(result)
        return result

    def partial_target_result():
        if not retained['items'] or not catalogue.get('target_scope'):
            return None
        author_text = catalogue['target_scope']['target_class']['author_quote']
        author_spans = [dict(key=span['key'],quote=author_text,text_hash=text_hash(author_text))
            for span in catalogue['author_segments']
            if span['key'] in QUOTE_SEGMENT_KEYS and span['text'].count(author_text)==1]
        gap = dict(message=ISSUE_MESSAGES['purpose'],author_spans=author_spans)
        gap = dict(id=digest(gap),**gap)
        return seal(combine(retained,dict(items=[],gaps=[gap])), retained_request)

    for attempt in range(2):
        if upper(dict(context=context,schema=MaterialSuggestionOutput.model_json_schema()))>cap-1024:
            partial = partial_target_result()
            if partial is not None:
                return partial
            raise ValueError('material_suggestion_capacity_blocked')
        receipt={}
        def admit(payload):
            used=upper(payload);reserve=int(payload['max_tokens'])
            if reserve>OUTPUT_RESERVE or used>cap or used+reserve>WINDOW:
                raise ValueError('material_suggestion_capacity_blocked')
            receipt.update(input_upper_tokens=used,output_reserve_tokens=reserve,payload_hash=digest(payload))
        requests.append(receipt)
        try:
            output,meta=client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK,resolved=resolved,
                context=deepcopy(context),output_model=MaterialSuggestionOutput,temperature=runtime['temperature'],top_p=runtime['top_p'],
                source_context=dict(source_kind='sandbox',source_id=source_id,user_id=user_id),
                request_admission=admit,max_attempts=1)
        except ValidationError as exc:
            if attempt==1:
                partial = partial_target_result()
                if partial is not None:
                    return partial
            if getattr(exc,'evaluation_capture_status',None)=='failed':raise
            issues=_schema_issues(exc);previous=[]
            if attempt==1:raise MaterialSuggestionInvalid(issues,attempt+1) from exc
        except Exception as exc:
            partial = partial_target_result()
            if partial is not None:
                logging.getLogger(__name__).warning(
                    'material_suggestion_correction_failed source_id=%s exception_type=%s',
                    source_id,type(exc).__name__)
                return partial
            raise
        else:
            receipt['prompt_hash']=meta.get('prompt_hash')
            issues=_wire_issues(meta.get('bridge_suggestion_material_errors', []))
            validated=validate_output(catalogue,output,issues=issues)
            target_count=sum(item.get('purpose')=='target' for item in validated['items'])
            target_missing=bool(catalogue.get('target_scope') and target_count!=1)
            if target_missing:
                issues.append(_issue('items',None,['purpose'],'target_binding_required'))
            if issues:
                logging.getLogger(__name__).warning(
                    'material_suggestion_items_rejected source_id=%s issue_count=%d issues=%s',
                    source_id,len(issues),[{k:issue[k] for k in ('field','reason_code')} for issue in issues[:20]])
            empty_or_gaps_only = not issues and (
                attempt == 0 or validated['gaps'] or retained['items'])
            if not target_missing and (validated['items'] or empty_or_gaps_only):
                return seal(combine(retained,validated),receipt)
            background_items = [item for item in validated['items'] if item.get('purpose')!='target']
            retained = combine(retained,dict(items=background_items,gaps=validated['gaps']))
            if background_items:
                retained_request = receipt
            if attempt==1:
                partial = partial_target_result()
                if partial is not None:
                    return partial
                raise MaterialSuggestionInvalid(issues or previous_issues,attempt+1)
            previous=_previous_items(catalogue,output)
        context=deepcopy(base)
        previous_issues=issues
        context.update(output_issues=issues,previous_items=previous,
            instruction=base['instruction']+'\n上次结果未通过完整性或原文绑定核对。output_issues 是宿主列出的问题；请修正并返回完整结果。previous_items 仅保留已核对的作者语义，不代替本轮来源和资料选择。不要删除作者已要求的类别来避开问题。')


def compile_items(items, *, source_sets, check_ids, segment, target_binding=None):
    """Only already host-validated, author-selected items reach this compiler."""
    classifications, tools = [], []
    for item in items:
        if item.get('definition_basis')=='author_definition':
            continue
        loc=segment('已确认的材料准备原要求', item['definition'])
        bound=[check_ids[a] for a in item['aspect_ids']]
        binding=item['binding']
        targeting = item.get('purpose')=='target'
        if targeting:
            bound=list(check_ids.values())
        if targeting and (not target_binding or item['source_ids']!=target_binding['source_ids']
                or item['definition']!=target_binding['author_quote']):
            raise ValueError('material_target_binding_invalid')
        classifications.append(dict(id='classification_'+item['id'][:24],class_name=item['class_name'],definition=item['definition'],
            source_set_refs=['target:'+s for s in item['source_ids']] if targeting else [source_sets[s] for s in item['source_ids']],identity_fields=deepcopy(binding['identity_fields']),
            check_ids=bound,confirmed=True,source_locator=loc,guideline_locators=deepcopy(binding['guideline_locators']),
            source_lookup=deepcopy(binding['source_lookup'])))
        if item.get('definition_basis')=='drug_label':
            classifications[-1]['definition_basis']='drug_label'
        if targeting:
            classifications[-1].update(purpose='target',target_binding=deepcopy(target_binding))
        tools.append(binding['source_lookup']['tool_name'])
    return dict(classifications=classifications, tools=list(dict.fromkeys(tools)))
