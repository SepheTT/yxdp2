"""L7 confirmed product-card sections. Exact original bytes and receipts."""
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
        self._section_locations = {}
        self.checkpoint = checkpoint
        self.aliases = catalog()

    def load(self):
        from app.services.material_blocks.label_catalog import load_scope
        self.scope = load_scope(self.conn, self.run_id, self.actor)
        self.documents = self.scope['documents']

    def __call__(self, row, sections=None):
        from app.services.material_blocks import label_catalog as cards
        if self.documents is None:
            try:
                self.load()
            except ValueError as exc:
                return dict(results=[], matched_doc_ids=[], reason_codes=[str(exc)], selection={})
        choice = self.scope['selections'].get(cards.group_key(row))
        if not choice:
            return dict(results=[], matched_doc_ids=[], reason_codes=['label_medication_not_frozen'], selection={})
        return self.read_choice(choice, sections)

    def read_product(self, row, sections):
        """Generic tool selection over the run's frozen, actor-readable card catalogue."""
        from app.services.material_blocks import label_catalog as cards
        try:
            self.scope = cards.load_tool_scope(self.conn, self.run_id, self.actor)
        except ValueError as exc:
            return dict(results=[], matched_doc_ids=[], reason_codes=[str(exc)], selection={})
        self.documents = self.scope['documents']
        choice = cards.catalog_choice(row, self.documents, self.scope['preferences'],
            self.scope['hospital_id'], cards.identities_complete(self.scope['incomplete_identities'], row)
            if 'incomplete_identities' in self.scope else self.scope['catalog_complete'])
        choice.pop('selected')
        # Draft identities are not exposed by the generic tool.
        if 'label_unconfirmed' in choice['reason_codes']:
            choice['candidates'] = []
        return self.read_choice(choice, sections)

    def read_choice(self, choice, sections):
        """Shared ACL refresh, card locks, original-section reads and receipt minting."""
        from app.services.material_blocks import label_catalog as cards
        live_ids = {d['doc_id'] for d in cards.inventory(self.conn, self.actor)}
        if any(c['doc_id'] not in live_ids for c in choice['candidates']):
            return dict(results=[], matched_doc_ids=[], reason_codes=['label_access_denied'], selection={})
        selection = {**choice, 'transition': self.scope['transition'], 'preferences_revision': self.scope['preferences_revision']}
        if not choice['selection_reason']:
            return dict(results=[], matched_doc_ids=[], reason_codes=choice['reason_codes'], selection=selection)
        doc_id = choice['candidates'][0]['doc_id']
        doc = next(d for d in self.documents if d['doc_id'] == doc_id)
        try:
            from app.services.material_blocks.transaction import bounded_lock_wait
            with bounded_lock_wait(self.conn):
                results, reasons = self.card_fragments(doc, sections=sections)
        except ValueError as exc:
            return dict(results=[], matched_doc_ids=[], reason_codes=[str(exc)], selection=selection)
        present = {r['section_name'] for r in results}
        if sections is None and not present & DOSE:
            reasons.append('label_dosage_missing')
        if sections is None and not present & PEDIATRIC:
            reasons.append('label_pediatric_missing')
        return dict(results=results, matched_doc_ids=[doc_id], reason_codes=list(dict.fromkeys(reasons)), selection=selection)

    def general_references(self, hits):
        from app.core.database import fetch_all
        # Generic KB tools expose an opaque source_ref, not doc_id. Resolve
        # identity from this run's host receipt, never from a title or a model
        # supplied document id. Raw host hits without a ref retain their path.
        def document_id(hit):
            if hit.get('source_ref'):
                receipt = self.registry.get(hit['source_ref'])
                if receipt is None or receipt.origin_run_id != self.run_id:
                    return None
                return receipt.document_id
            return hit.get('doc_id')
        identities = [document_id(h) for h in hits]
        ids = list({doc for doc in identities if doc})
        if not ids:
            return []
        # A drug topic in a guideline card does not make it a product label.
        rows = fetch_all(self.conn, "SELECT doc_id FROM kb_documents WHERE doc_id=ANY(%s) AND doc_type <> 'drug_label' AND COALESCE(identity_card_draft_json->'proposed_changes'->>'doc_type','') <> 'drug_label'", (ids,))
        allowed = {r['doc_id'] for r in rows}
        return [h for h, doc in zip(hits, identities) if doc in allowed]

    def card_fragments(self, doc, sections=None):
        from app.services.label_library import section_aliases
        wanted = PRIORITY if sections is None else {alias for name in sections for alias in section_aliases(name)}
        wanted = set(wanted)
        for aliases in (DOSE, PEDIATRIC):
            if wanted & aliases:
                wanted.update(aliases)
        from app.services.material_blocks import label_catalog as cards
        from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope, fetch_evidence
        from app.services.document_retrieval_projection_service import chunk_text_hash
        from app.services.document_identity_extractor import load_document, snapshot, digest, live_sections
        from app.services.document_file_identity_service import projection_matches, confirmation_revision_matches
        # Share card/file locks across run readers and FK references. Preserve
        # the read/receipt consistency against edits, replacement or activation
        # without making concurrent child checks wait for another host run.
        live = load_document(self.conn, doc['doc_id'], lock='share')
        if (cards.qualifies(live, self.conn) or digest(live['identity_card_json']) != doc['card_hash']
                or not confirmation_revision_matches(self.conn, doc['doc_id'], doc['card_revision'], live['identity_card_revision'])
                or not cards.same_file_pin(self.conn, doc, live)):
            raise ValueError('label_source_changed')
        with cards._host_read(self.run_id, self.actor):
            scope = resolve_retrieval_scope(self.conn, AuthorizationContext(kind='skill_run', actor_user_id=self.actor,
                persisted_run_id=self.run_id), RequestedScope(requested_doc_ids=(doc['doc_id'],)))
        identity = next((i for i in scope.canonical_scopes if i.doc_id == doc['doc_id']), None)
        if identity is None:
            raise ValueError('label_access_denied')
        source = snapshot(live)
        if identity.active_parse_run_id != source['parse_run_id'] or identity.active_projection_id != source['projection_id']:
            raise ValueError('label_source_changed')
        results, reasons = [], []
        # Confirmation follows file bytes; quote anchors follow the live slice.
        # Cache only locators, keyed by the entire live projection and card hash.
        key = (doc['doc_id'], doc['card_hash'], digest(source))
        if key not in self._section_locations:
            self._section_locations[key] = (live['identity_card_json'].get('sections', [])
                if projection_matches(live['identity_card_json'].get('source_snapshot'), live)
                else live_sections(self.conn, live))
        sections = sorted(self._section_locations[key], key=lambda s: PRIORITY.index(s['section_name']) if s['section_name'] in PRIORITY else len(PRIORITY))
        for section in sections:
            name = section['section_name']
            if name not in wanted:
                continue
            if section['state'] != 'ready' or not section.get('fragments'):
                reasons.extend(section.get('reason_codes') or ['label_section_' + section['state']])
                continue
            anchors = section['fragments']
            opened = fetch_evidence(self.conn, exact_chunk_ids=[a['chunk_id'] for a in anchors], exact_evidence_scope=identity)
            by_id = {h['kb_chunk_id']: {**h, 'text': h.get('evidence_text', h.get('text'))} for h in opened}
            pending, previous = [], -1
            for anchor in anchors:
                hit = by_id.get(anchor['chunk_id'])
                if not hit:
                    reasons.append('label_projection_incomplete'); break
                ref = hit.get('source_ref') or {}
                ref = json.loads(ref) if isinstance(ref, str) else ref
                base = ref.get('char_start')
                order = hit.get('chunk_order')
                if type(order) is not int or order <= previous:
                    reasons.append('label_order_unreliable'); break
                previous = order
                if (anchor['doc_id'] != doc['doc_id'] or anchor['parse_run_id'] != source['parse_run_id']
                        or anchor['projection_id'] != source['projection_id'] or anchor['source_unit_id'] != hit.get('source_unit_id')
                        or anchor['page_no'] != hit.get('page_no') or anchor['evidence_text_hash'] != chunk_text_hash(hit['text'])
                        or type(base) is not int or not base <= anchor['char_start'] < anchor['char_end'] <= base + len(hit['text'])):
                    reasons.append('label_anchor_invalid'); break
                pending.append((hit, hit['text'][anchor['char_start']-base:anchor['char_end']-base], anchor['char_start']-base))
            else:
                # Refresh ACL after fetch as well; no receipt survives revoked access.
                with cards._host_read(self.run_id, self.actor):
                    refreshed = resolve_retrieval_scope(self.conn, AuthorizationContext(kind='skill_run', actor_user_id=self.actor,
                        persisted_run_id=self.run_id), RequestedScope(requested_doc_ids=(doc['doc_id'],)))
                if identity not in refreshed.canonical_scopes:
                    raise ValueError('label_access_denied')
                section_citable = True
                for hit, excerpt, start in pending:
                    receipt = self.registry.mint(document_id=doc['doc_id'], document_name=scope.authoritative_doc_title(doc['doc_id']),
                        chunk_id=hit['kb_chunk_id'], page_no=hit['page_no'], exact_evidence_scope=asdict(identity),
                        excerpt=excerpt if self.registry.windowed_delivery else hit['text'],
                        delivery_window=(start,start+len(excerpt)) if self.registry.windowed_delivery else None,
                        runtime_owner='tool_runtime', origin_run_id=self.run_id, usage='citation', channel='confirmed_label',
                        evidence_text_hash=hit.get('evidence_text_hash'))
                    if (' '.join(excerpt.split()) not in (receipt.excerpt or '')
                            and not (self.registry.windowed_delivery and excerpt == receipt.excerpt)):
                        reasons.append('label_fragment_uncitable')
                        section_citable = False
                        for previous_hit in results:
                            if previous_hit['section_name'] == name:
                                previous_hit['section_complete'] = False
                        continue
                    results.append(dict(source_ref=receipt.source_ref, doc_id=doc['doc_id'], doc_title=scope.authoritative_doc_title(doc['doc_id']),
                        page_no=hit['page_no'], section_name=name, section_complete=section_citable, content=excerpt,
                        card_revision=doc['card_revision'], source_version=doc['source_version']))
                    if self.registry.windowed_delivery:
                        results[-1].update(delivered_start=start,delivered_end=start+len(excerpt))
                continue
            # Invalid ordering/anchors invalidate the whole section, not just its tail.
        return results, reasons


def form_description(text):
    forms, route = formulation(text)
    # Most specific name first, rather than the 注射用 substring of 浓溶液.
    return '、'.join(sorted(forms, key=lambda f:(-len(f), f))[:1]) or {
        'oral':'口服剂型','iv':'注射剂型','topical':'外用剂型'}.get(route, '未明确剂型/途径')
