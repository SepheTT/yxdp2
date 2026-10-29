"""Thin encounter-owned adapter for the ordinary document reader.

No KB projection is invented. Domain receipts retain lifecycle validation;
the shared host registry owns actual-send qualification. Cursors are run-local.
"""
from copy import deepcopy
import uuid

from fastapi import HTTPException
from app.services import patient_record_run_context as contexts
from app.services import patient_record_access as access, patient_record_search as search
from app.services import patient_record_processing as processing, patient_record_qa_evidence as evidence
from app.services import patient_record_tools as originals

CONTRACT = 'bound_document_v1'


def native_line(unit, representation):
    return (representation == 'full_text' and unit.get('unit_type') in ('paragraph', 'text')
            and unit.get('source', {}).get('method') == 'text_layer'
            and unit.get('source', {}).get('collection') == 'blocks')


def enabled(version):
    from app.services.material_blocks.skill_input import config
    return config(version).get('record_reading_contract') in (CONTRACT, 'bound_document_items_v1', 'bound_document_items_per_object_v1')


class BoundRecordReader:
    def __init__(self, conn, run_ctx, registry=None):
        self.conn, self.run_id, self.user_id = conn, run_ctx.run_id, run_ctx.user_id
        self.snapshot = deepcopy(run_ctx.encounter_context)
        self.cursors = {}
        self.registry = registry

    def authorize(self):
        context, version, run = contexts.revalidate(self.conn, self.snapshot)
        if context['general_run_id'] != self.run_id or context['user_id'] != self.user_id:
            raise HTTPException(404, 'PATIENT_RECORD_SCOPE_INVALID')
        return context, version, run

    @staticmethod
    def identity(context):
        return {k: context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id', 'document_id')}

    @staticmethod
    def sections(context):
        directory = context.get('directory') or {}
        # A partial/failed structure is not a reliable document boundary.
        if directory.get('document_structure', {}).get('status') != 'complete':
            return []
        return directory.get('items', [])

    def page(self, context, version, run, number):
        if number not in {p['page_no'] for p in processing.page_rows(self.conn, run['parse_run_id'])}:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        page = access.page_content(self.conn, version, run, number, view='all')
        if page['page']['status'] not in processing.SUCCESS:
            raise HTTPException(409, 'PATIENT_RECORD_PAGE_UNAVAILABLE')
        return page

    def section(self, context, args):
        key = args.get('record_document_id')
        if not key:
            return None
        matches = [s for s in self.sections(context) if s['document_id'] == key]
        if len(matches) != 1:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        return matches[0]

    def directory(self, args):
        context, version, run = self.authorize()
        self.check_identity(context, args)
        section = self.section(context, args)
        level = args.get('level', 'documents')
        sections = self.sections(context)
        if level == 'documents':
            items = [dict(document_id=context['document_id'], source_kind='record', source_role='object',
                          encounter_id=context['encounter_id'], version_id=context['version_id'])]
        elif level == 'sections':
            items = [dict(record_document_id=s['document_id'], title=s.get('title'),
                document_type=s.get('document_type'), start_page=s['start_page'], end_page=s['end_page'],
                unit_count=len(s['unit_ids'])) for s in sections]
        elif context.get('source_kind')=='mda_medcase' and level in ('pages','units'):
            from app.services.patient_record_runtime_source import snapshot_material, replay_url
            snap,_=snapshot_material(self.conn,version)
            items=[] if level=='pages' else [dict(unit_id=u['unit_id'],page_no=None,order_index=u['order_index'],
                locator=u['source']['locator'],original_source_url=replay_url(u['source']['locator']))
                for u in snap['units'] if not section or u['unit_id'] in section['unit_ids']]
        elif level == 'pages':
            items = [dict(page_no=p['page_no'], status=p['status'],
                page_url=self.page_url(context, p['page_no'])) for p in processing.page_rows(self.conn, run['parse_run_id'])
                if not section or section['start_page'] <= p['page_no'] <= section['end_page']]
        elif level == 'units':
            if not args.get('page_no'):
                raise ValueError('record_page_required')
            page = self.page(context, version, run, args['page_no'])
            items = [dict(unit_id=u['unit_id'], page_no=args['page_no'], unit_type=u.get('unit_type'),
                order_index=u.get('order_index'), page_url=self.page_url(context, args['page_no']))
                for u in page['units'] if not section or u['unit_id'] in section['unit_ids']]
        else:
            raise ValueError('record_directory_level_invalid')
        # Persisted order is authoritative; cursor is an offset into this frozen
        # hierarchy, not a retrieval top-k. No text/source_ref/evidence is minted.
        cursor, limit = int(args.get('cursor', 0)), int(args.get('page_size', 50))
        if cursor < 0 or not 1 <= limit <= 200 or cursor > len(items):
            raise ValueError('record_directory_cursor_invalid')
        selected = items[cursor:cursor+limit]
        self.authorize()
        next_cursor = cursor + len(selected) if cursor + len(selected) < len(items) else None
        return dict(ok=True, source_kind='record', source_role='object', **self.identity(context),
            level=level, items=selected, total=len(items), next_cursor=next_cursor,
            complete=next_cursor is None, citation_eligible=False,
            structure_status=(context.get('directory') or {}).get('document_structure', {}).get('status'),
            reading_mode='structured' if sections else 'physical_pages', notice='目录仅供导航，不能引用。')

    @staticmethod
    def page_url(context, page):
        return f"/api/v1/patient-records/versions/{context['version_id']}/pages/{page}.png"

    @staticmethod
    def check_identity(context, args):
        if any(k in args for k in ('source_chunk_id', 'document_name', 'section_path')):
            raise ValueError('record_reference_locator_invalid')
        if args.get('operation', 'read') not in ('read', 'directory'):
            raise ValueError('record_operation_invalid')
        for key in ('document_id', 'encounter_id', 'version_id', 'general_run_id'):
            if key in args and args[key] != context[key]:
                raise HTTPException(404, 'PATIENT_RECORD_SCOPE_INVALID')

    def selection(self, context, version, run, args):
        section = self.section(context, args)
        if context.get('source_kind')=='mda_medcase':
            if args.get('page_no') is not None: raise ValueError('record_snapshot_page_invalid')
            if not section and not args.get('unit_id'): raise ValueError('record_unit_or_section_required')
            from app.services.patient_record_runtime_source import snapshot_material
            snap,_=snapshot_material(self.conn,version)
            selected=[(None,u['unit_id']) for u in snap['units'] if
                (not section or u['unit_id'] in section['unit_ids']) and
                (not args.get('unit_id') or u['unit_id']==args['unit_id'])]
            if not selected: raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
            return selected
        if not section and not args.get('page_no'):
            raise ValueError('record_page_or_section_required')
        pages = [p['page_no'] for p in processing.page_rows(self.conn, run['parse_run_id']) if
                 (section and section['start_page'] <= p['page_no'] <= section['end_page'])
                 or (not section and p['page_no'] == args.get('page_no'))]
        selected = []
        for number in pages:
            content = self.page(context, version, run, number)
            selected.extend((number, u['unit_id']) for u in content['units']
                if (not section or u['unit_id'] in section['unit_ids'])
                and (not args.get('unit_id') or u['unit_id'] == args['unit_id'])
                and (not args.get('page_no') or number == args['page_no']))
        if not selected:
            raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
        if section and not args.get('unit_id') and not args.get('page_no'):
            if {uid for _, uid in selected} != set(section['unit_ids']):
                raise ValueError('record_structure_units_unavailable')
        return selected

    def read(self, args):
        context, version, run = self.authorize()
        self.check_identity(context, args)
        token = args.get('continuation')
        if token:
            state = self.cursors.get(token)
            if state is None or set(args) - {'source_kind', 'operation', 'continuation', 'max_chars'}:
                raise ValueError('record_cursor_unknown_or_conflicting')
            selected, index, offset = state['selected'], state['index'], state['offset']
            representation = state['representation']
        else:
            selected = self.selection(context, version, run, args)
            index, offset = 0, 0
            representation = args.get('representation', 'full_text')
        budget = int(args.get('max_chars', 12000))
        if not 1 <= budget <= 12000 or representation not in ('full_text', 'table_text'):
            raise ValueError('record_read_limit_or_representation_invalid')
        pending, pages = [], {}
        owners = {uid: s['document_id'] for s in self.sections(context) for uid in s['unit_ids']}
        while index < len(selected) and budget:
            number, uid = selected[index]
            if context.get('source_kind')=='mda_medcase':
                content=access.unit_content(self.conn,version,run,uid)
                page=dict(units=content['units'],page={'quality_grade':'snapshot_original'})
            else:
                if number not in pages:
                    pages[number] = self.page(context, version, run, number)
                page = pages[number]
            position, unit = next(((i, u) for i, u in enumerate(page['units']) if u['unit_id'] == uid), (None, None))
            if unit is None:
                raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
            rep = representation
            if rep == 'table_text' and unit.get('unit_type') != 'table':
                raise ValueError('PATIENT_RECORD_REPRESENTATION_INVALID')
            text = search.physical_text(unit, rep)
            if unit.get('unit_type') == 'table' and not text:
                rep = 'table_text'
                text = search.physical_text(unit, rep)
            document = owners.get(uid)
            previous = pending[-1][-1] if pending else None
            join = (context.get('source_kind') != 'mda_medcase' and previous is not None
                    and previous[0] == number and document is not None and previous[7] == document
                    and previous[8] + 1 == position
                    and native_line(previous[1], previous[4]) and native_line(unit, rep))
            separator = 1 if join and len(text) > offset else 0
            if separator and budget <= separator:
                break
            end = min(len(text), offset + budget - separator)
            if end > offset:
                window = (number, unit, page, text, rep, offset, end, document, position)
                if join:
                    pending[-1].append(window)
                else:
                    pending.append([window])
                budget -= end-offset+separator
            index, offset = (index+1, 0) if end == len(text) else (index, end)
        # All selected reads and live authorization succeed before any receipt
        # is registered. Use the existing domain receipt owner until step 2.
        self.authorize()
        qa, _, _ = contexts.new_qa_context(self.conn, self.run_id)
        call_id = str(uuid.uuid4())
        items, results = [], []
        for group in pending:
            number, unit, page, text, rep, lo, hi, record_document_id, _ = group[0]
            provenance = {}
            if len(group) > 1:
                # Same fragment coordinates as Source QA: start/end belong to
                # each physical unit; chunk_start/end belong to the joined text.
                text, spans, restrictions = '', [], []
                for _, member, _, original, member_rep, start, end, _, _ in group:
                    if text:
                        text += '\n'
                    pos = len(text)
                    text += original[start:end]
                    spans.append(dict(unit_id=member['unit_id'], representation=member_rep,
                        start=start, end=end, chunk_start=pos, chunk_end=len(text)))
                    restrictions.extend(member.get('usage_restrictions') or [])
                unit = {**unit, 'unit_id': 'record-fragment:' + uuid.uuid4().hex, 'coordinates': None,
                        'usage_restrictions': list(dict.fromkeys(restrictions))}
                rep, lo, hi = 'sourceqa_fragment', 0, len(text)
                provenance['physical_spans'] = spans
            source = evidence.register(self.conn, qa, call_id, unit_id=unit['unit_id'], page_no=number,
                representation=rep, start=lo, end=hi, text=text, citation_eligible=True,
                **provenance,
                record_document_id=record_document_id,
                quality=unit.get('quality') or page['page']['quality_grade'],
                **({'recognition':'ocr'} if originals.unit_recognition(unit, page['page'], rep, physical=True)=='ocr' else {}),
                **({'scan_origin':True} if originals.unit_scan_origin(unit, page['page'], rep, physical=True) else {}),
                **({'page_handwriting_signal':True} if originals.page_handwriting_signal(page['page']) else {}))
            header = originals.table_header(unit, text, rep)
            item = dict(text=text[lo:hi], source=source, coordinates=unit.get('coordinates'),
                table_header=header if header and lo == 0 and hi >= len(header) else '',
                table_rows=originals.physical_table_rows(unit, text, rep, lo, hi,
                    header if lo == 0 and hi >= len(header) else ''),
                structure_defect=unit.get('structure_defect'), usage_restrictions=unit.get('usage_restrictions', []),
                # raw_structure contains the whole table, including unread
                # cells. Only locator metadata and served complete rows leave
                # this call; continuation retains the lossless physical text.
                table_ref={k:v for k,v in (unit.get('table_ref') or {}).items()
                           if k in ('table_id', 'row_no', 'column_no', 'cell_index')},
                page_url=None if number is None else self.page_url(context, number))
            items.append(item)
            results.append(dict(content=item['text'], source_ref=source['source_ref'], unit_id=unit['unit_id'],
                page_no=number, record_document_id=record_document_id,
                delivered_start=lo, delivered_end=hi, source_role='object',
                source_kind='record', page_url=item['page_url'], table_rows=item['table_rows'],
                **{k:source[k] for k in ('locator','locators','original_source_url','original_source_urls','physical_spans') if k in source}))
        continuation = uuid.uuid4().hex if index < len(selected) else None
        response = dict(ok=True, source_kind='record', source_role='object', **self.identity(context),
            qa_run_id=qa['qa_run_id'], tool_call_id=call_id, items=items, results=results,
            total=len(selected), continuation=continuation, complete=continuation is None,
            delivered_chars=sum(len(r['content']) for r in results))
        contexts.revalidate(self.conn, qa, lock=True)
        evidence.mark_returned(self.conn, qa, call_id, response)
        if self.registry is not None:
            for item in items:
                source = item['source']
                self.registry.prepare_window(source['source_ref'], start=source['start'], end=source['end'],
                    text=item['text'], source=dict(source, source_kind='record', source_role='object',
                        coordinates=item['coordinates'], table_rows=item['table_rows']))
                # Complete originals stay in host state, not beside a narrowed
                # model-facing body or a compacted receipt.
                source.pop('excerpt', None)
        if continuation:
            self.cursors[continuation] = dict(selected=selected, index=index, offset=offset, representation=representation)
        if token:
            self.cursors.pop(token, None)
        return response
