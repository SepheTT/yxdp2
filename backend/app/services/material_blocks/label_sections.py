"""L7 bound canonical label sections. Original bytes and per-fragment receipts."""
from dataclasses import asdict
import json
import re
from pathlib import Path
from app.services.patient_record_result_contract import _compact

CHINESE = ('药品名称','成份','成分','性状','适应症','规格','用法用量','不良反应','禁忌','注意事项',
           '孕妇及哺乳期妇女用药','儿童用药','老年用药','药物相互作用','药物过量','药理毒理','药代动力学',
           '贮藏','包装','有效期','执行标准','批准文号','生产企业','上市许可持有人','修订日期')
ENGLISH = ('INDICATIONS AND USAGE','DOSAGE AND ADMINISTRATION','DOSAGE FORMS AND STRENGTHS',
           'CONTRAINDICATIONS','WARNINGS AND PRECAUTIONS','ADVERSE REACTIONS','DRUG INTERACTIONS',
           'USE IN SPECIFIC POPULATIONS','DRUG ABUSE AND DEPENDENCE','OVERDOSAGE','DESCRIPTION',
           'CLINICAL PHARMACOLOGY','NONCLINICAL TOXICOLOGY','CLINICAL STUDIES','REFERENCES',
           'HOW SUPPLIED/STORAGE AND HANDLING','PATIENT COUNSELING INFORMATION')
PRIORITY = ('用法用量','儿童用药','DOSAGE AND ADMINISTRATION','USE IN SPECIFIC POPULATIONS',
            '禁忌','CONTRAINDICATIONS','药物相互作用','DRUG INTERACTIONS')
DOSE = frozenset(('用法用量','DOSAGE AND ADMINISTRATION'))
PEDIATRIC = frozenset(('儿童用药','USE IN SPECIFIC POPULATIONS'))


def split_sections(text):
    """Offsets refer to original text. English subsections/TOC are not boundaries."""
    normal, positions = _compact(text, keep_space=True)
    headings = []
    # Brackets are required, whitespace (including PDF line wraps) is spelling.
    pattern = r'[【\[]\s*(' + '|'.join(r'\s*'.join(map(re.escape, h)) for h in CHINESE) + r')\s*[】\]]'
    for m in re.finditer(pattern, normal):
        # Cross-references in running prose ("详见【注意事项】") are not headings.
        # OCR often glues a real bracketed heading onto the previous field's text
        # ("…2.0g 【用法用量】"), so only an explicit reference verb disqualifies.
        prefix = normal[normal.rfind('\n', 0, m.start())+1:m.start()].strip()
        if re.search(r'(?:见|详见|参见|参阅|参照|请参考|同)$', prefix):
            continue
        name = re.sub(r'\s', '', m[1])
        headings.append((positions[m.start()], positions[m.end()-1]+1, name))
    english_pattern = '|'.join(re.escape(h.casefold()).replace(r'\ ', r'[ \t\r\n]+') for h in ENGLISH)
    for m in re.finditer(r'(?m)^[ \t]*(?:\d{1,2}[ \t]+)?(' + english_pattern + r')[ \t]*\r?$', normal):
        headings.append((positions[m.start()], positions[m.end()-1]+1, m[1].upper()))
    headings.sort()
    sections = []
    for n, (start, body, name) in enumerate(headings):
        end = headings[n+1][0] if n+1 < len(headings) else len(text)
        if text[body:end].strip():
            sections.append(dict(section_name=name, start=start, end=end, content=text[start:end]))
    return sections


def catalog():
    from app.services.patient_record_medication_projection import catalog_from_text
    root = Path(__file__).resolve().parents[2] / 'retrieval/linearrag/resources'
    return catalog_from_text((root/'drug_names.txt').read_text(), (root/'drug_aliases.txt').read_text())['entries']


_PROCUREMENT_OR_NOTE = re.compile(r'\([^)]*\)')
_FORM_PREFIX = re.compile(r'^(?:注射用|口服|外用)')
_FORM_SUFFIX = re.compile(r'(?:注射用浓溶液|注射液|注射剂|口服溶液|口服液|混悬液|干混悬剂|肠溶胶囊|肠溶片|缓释片|分散片|咀嚼片|片|胶囊|颗粒|散剂|散|滴剂|喷雾剂|气雾剂|乳膏|软膏|凝胶|滴眼液|栓)$')


def core_drug_name(name):
    """Order names carry dosage form and procurement tags ("注射用头孢噻肟钠（国采）");
    label titles use the bare drug name ("头孢噻肟钠"). Strip only those affixes."""
    core = _PROCUREMENT_OR_NOTE.sub('', _compact(name)[0])
    core = _FORM_PREFIX.sub('', core)
    stripped = _FORM_SUFFIX.sub('', core)
    return stripped if len(stripped) >= 2 else core


def same_drug(name, title, sections, aliases):
    key = _compact(name)[0]
    core = core_drug_name(name)
    canonical = aliases.get(key) or aliases.get(core) or name
    names = {key, core, _compact(canonical)[0]} | {a for a, c in aliases.items() if c == canonical}
    identity = title + '\n' + '\n'.join(s['content'] for s in sections if s['section_name']=='药品名称')
    norm = _compact(identity)[0]
    for n in names:
        for m in re.finditer(re.escape(n), norm) if n else ():
            before, after = norm[:m.start()], norm[m.end():]
            # File separators / generic-name field / 注射用 are name boundaries.
            if before and re.search(r'[a-z\u4e00-\u9fff]$', before) and not before.endswith('注射用'):
                continue
            if after and re.match(r'[a-z\u4e00-\u9fff]', after) and not re.match(r'(?:口服溶液|注射用浓溶液|注射液|注射用|片|胶囊|颗粒|滴眼液|外用|肠溶|缓释|说明书)', after):
                continue
            return True
    return False


def formulation(text):
    norm = _compact(text)[0]
    forms = {f for f in ('口服溶液','注射用浓溶液','注射液','注射用','片','胶囊','颗粒','滴眼液','外用') if f in norm}
    route = 'oral' if any(x in norm for x in ('口服','oral','po')) else 'iv' if any(x in norm for x in ('静脉','注射','intravenous','iv')) else 'topical' if any(x in norm for x in ('外用','滴眼')) else None
    if route is None and forms & {'片','胶囊','颗粒'}:
        route = 'oral'
    return forms, route


def select_documents(row, documents):
    forms, route = formulation(' '.join(str(row.get(k) or '') for k in ('name','name_raw','route','route_raw','dosage_form')))
    # S3 has already matched the route; use its explicit text/code as well.
    if not route:
        _, route = formulation(json.dumps((row.get('terminology') or {}).get('route', {}), ensure_ascii=False))
    exact = []
    exact_forms = []
    for doc in documents:
        df, dr = formulation(doc['title'])
        if forms and forms & df:
            exact_forms.append(doc)
        if route and route == dr:
            exact.append(doc)
    # Unknown forms remain candidates; do not eliminate an unclassified label.
    exact = exact_forms or exact
    unknown = [d for d in documents if not formulation(d['title'])[0] and not formulation(d['title'])[1]]
    selected = exact + unknown if exact else documents
    return selected, len(selected) != 1 or not exact


def assemble(chunks):
    """Projection order already resolves columns. Require exact window continuity."""
    text, spans = '', []
    previous = None
    for hit in chunks:
        value = hit['text']
        ref = hit.get('source_ref') or {}
        if isinstance(ref, str):
            ref = json.loads(ref)
        start, end = ref.get('char_start'), ref.get('char_end')
        overlap = 0
        if previous and hit.get('source_unit_id') == previous[0]:
            if type(start) is not int or type(end) is not int or start > previous[1]:
                raise ValueError('label_order_unreliable')
            overlap = previous[1] - start
            if overlap < 0 or overlap > len(value) or overlap and text[-overlap:] != value[:overlap]:
                raise ValueError('label_window_discontinuity')
        elif text:
            text += '\n'
        offset = len(text)
        text += value[overlap:]
        spans.append((offset, len(text), hit, overlap))
        previous = (hit.get('source_unit_id'), end) if type(end) is int else None
    return text, spans


class LabelReader:
    def __init__(self, conn, run_id, actor, registry, checkpoint=lambda: None):
        self.conn, self.run_id, self.actor, self.registry = conn, run_id, actor, registry
        self.documents = None
        self.checkpoint = checkpoint
        self.aliases = catalog()

    def load(self):
        from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope, browse_canonical_children, DocumentRetrievalGatewayError
        scope = resolve_retrieval_scope(self.conn, AuthorizationContext(kind='skill_run', actor_user_id=self.actor,
            persisted_run_id=self.run_id), RequestedScope(all_readable=True))
        docs = []
        for identity in scope.canonical_scopes:
            title = scope.authoritative_doc_title(identity.doc_id)
            if not re.search(r'说明书|label|prescribing', title, re.I):
                continue
            chunks, cursor, reason = [], -1, None
            while True:
                self.checkpoint()
                try:
                    batch = browse_canonical_children(self.conn,resolved_scope=scope,exact_scope=identity,
                        after_chunk_order=cursor,limit=9)
                except DocumentRetrievalGatewayError as exc:
                    if str(exc) != 'canonical_browse_unit_missing':
                        raise  # Identity/authorization failures must not be disguised.
                    reason = 'label_projection_incomplete'; break
                if not batch:
                    break
                last = batch[-1].get('chunk_order')
                if type(last) is not int or last <= cursor:
                    reason = 'label_order_unreliable'; break
                chunks.extend(batch)
                cursor = last
            if reason or not chunks:
                docs.append(dict(doc_id=identity.doc_id,title=title,sections=[],reason=reason or 'label_projection_incomplete')); continue
            # An unclassified unit type (not heading/paragraph/table) says nothing
            # about reading order, which the strictly increasing chunk_order above
            # already guarantees. Keep the label; record how many such units exist.
            unclassified = sum(1 for h in chunks if h.get('source_unit_type') == 'unknown')
            try:
                text, spans = assemble(chunks)
                sections = split_sections(text)
                docs.append(dict(doc_id=identity.doc_id,title=title,sections=sections,spans=spans,identity=asdict(identity),
                    unclassified_units=unclassified, reason=None if sections else 'label_sections_missing'))
            except ValueError as exc:
                docs.append(dict(doc_id=identity.doc_id,title=title,sections=[],reason=str(exc) if str(exc) in ('label_order_unreliable','label_window_discontinuity') else 'label_order_unreliable'))
        self.documents = docs

    def __call__(self, row):
        if self.documents is None:
            self.load()
        matches = [d for d in self.documents if same_drug(row.get('name') or row.get('name_raw'), d['title'], d['sections'], self.aliases)]
        selected, ambiguous = select_documents(row, matches)
        results, reasons = [], ([] if matches else ['label_not_found'])
        attempted = list(selected)
        results, initial_reasons = self.fragments(selected, ambiguous)
        reasons.extend(initial_reasons)
        present = {r['section_name'] for r in results}
        missing = (set(DOSE) if not present & DOSE else set()) | (set(PEDIATRIC) if not present & PEDIATRIC else set())
        if missing:
            # Fallback only after preferred evidence is actually unavailable,
            # including uncitable sections. Same core identity was checked above.
            alternatives = [d for d in matches if d not in selected and not d['reason']
                            and any(s['section_name'] in missing for s in d['sections'])]
            fallback, fallback_reasons = self.fragments(alternatives, True, allowed=missing)
            reasons.extend(fallback_reasons)
            attempted.extend(alternatives)
            order_form = form_description(' '.join(str(row.get(k) or '') for k in
                ('name','name_raw','route','route_raw','dosage_form')))
            for hit in fallback:
                label_form = form_description(hit['formulation'])
                hit.update(formulation_mismatch=True,
                    applicability_note=f'剂型/途径不同或未能确认一致：说明书为{label_form}，医嘱为{order_form}；'
                        '按 mg/kg 的儿童剂量可参考，剂型相关内容不适用；须核对适应证、年龄及剂量单位，并在理由中说明适用性。')
            results.extend(fallback)
        from app.services.material_blocks.medication_lookup import unique_fragments
        results = unique_fragments(results)
        present = {r['section_name'] for r in results}
        if not present & DOSE:
            reasons.append('label_dosage_missing')
        if not present & PEDIATRIC:
            reasons.append('label_pediatric_missing')
        results.sort(key=lambda r: PRIORITY.index(r['section_name']))
        return dict(results=results, matched_doc_ids=[d['doc_id'] for d in attempted],
            reason_codes=list(dict.fromkeys(reasons)))

    def fragments(self, documents, ambiguous, allowed=PRIORITY):
        results, reasons = [], []
        for doc in documents:
            if doc['reason']:
                reasons.append(doc['reason']); continue
            incomplete_sections = set()
            for section in sorted(doc['sections'], key=lambda s: PRIORITY.index(s['section_name']) if s['section_name'] in PRIORITY else len(PRIORITY)):
                if section['section_name'] not in allowed:
                    continue
                for a, b, hit, overlap in doc['spans']:
                    left, right = max(a,section['start']), min(b,section['end'])
                    if right <= left:
                        continue
                    excerpt = hit['text'][overlap+left-a:overlap+right-a]
                    # Exact chunk locator + original slice; no synthetic chunk identity.
                    receipt = self.registry.mint(document_id=doc['doc_id'],document_name=doc['title'],chunk_id=hit['chunk_id'],
                        page_no=hit['page_no'],exact_evidence_scope=doc['identity'],excerpt=hit['text'], runtime_owner='tool_runtime',
                        origin_run_id=self.run_id,usage='citation',channel='search_skill_kb',evidence_text_hash=hit.get('evidence_text_hash'))
                    if ' '.join(excerpt.split()) not in (receipt.excerpt or ''):
                        reasons.append('label_fragment_uncitable')
                        incomplete_sections.add(section['section_name'])
                        for r in results:
                            if r['doc_id'] == doc['doc_id'] and r['section_name'] == section['section_name']:
                                r['section_complete'] = False
                        continue
                    results.append(dict(source_ref=receipt.source_ref,doc_id=doc['doc_id'],doc_title=doc['title'],page_no=hit['page_no'],
                        section_name=section['section_name'],formulation=doc['title'],selection_ambiguous=ambiguous,
                        content=excerpt,section_complete=section['section_name'] not in incomplete_sections))
        return results, reasons


def form_description(text):
    forms, route = formulation(text)
    # Most specific name first, rather than the 注射用 substring of 浓溶液.
    return '、'.join(sorted(forms, key=lambda f:(-len(f), f))[:1]) or {
        'oral':'口服剂型','iv':'注射剂型','topical':'外用剂型'}.get(route, '未明确剂型/途径')
