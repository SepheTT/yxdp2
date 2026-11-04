"""离线回放原始产物：不连接业务库，不调用模型，不改写原始证据。"""
import argparse
from dataclasses import fields
import json
from pathlib import Path
from unittest.mock import patch

from tests.support import test_env  # noqa: F401
from app.services import patient_record_pages as pages, patient_record_processing as processing
from app.services import patient_record_structure as structure, patient_record_tools as old
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from app.services import author_result_service as author
from app.services.skill_result_view_service import author_view
from tests.unit.test_patient_record_tool_catalog import CatalogFixture
from tests.unit.test_author_result_service import version, reply


def reconstruct(raw):
    data = {f.name: raw[f.name] for f in fields(pages.PageResult) if f.name in raw}
    for key, kind in [('geometry', pages.Geometry), ('blocks', pages.Block), ('tables', pages.Table),
                      ('image_regions', pages.Region), ('unrecognized_regions', pages.Region), ('quality_signals', pages.QualitySignal)]:
        def item(value):
            return kind(**{f.name: value[f.name] for f in fields(kind) if f.name in value})
        data[key] = [item(value) for value in data[key]] if isinstance(data[key], list) else item(data[key])
    return processing.content_units(pages.PageResult(**data))


def run(root):
    load = lambda name: json.loads((root/name).read_text())
    inputs = [(r['content'], reconstruct(r['content'])) for r in load('record-large-pdf-all-pages.json')]
    units, roles = structure.reading_input(inputs)
    state = structure.initial_state(units, roles)
    candidates = {i for job in state['jobs'] for i in job['targets']}
    titles = []
    for page in range(40, 46):
        selected = [u for u in units if u['page_no'] == page]
        titles.append(dict(page=page, header_title=selected[0].get('header_title'),
            rule_type=structure.rule_type(selected), first_body_is_boundary_candidate=units.index(selected[0]) in candidates))
    assert [n['rule_type'] for n in titles] == ['医嘱单（长期）']*2 + ['医嘱单（临时）']*4
    assert titles[0]['first_body_is_boundary_candidate'] and titles[2]['first_body_is_boundary_candidate']
    saved = load('record-large-pdf-structure.json')[0]['result_json']
    saved = json.loads(saved) if isinstance(saved, str) else saved
    node = next(d for d in saved['items'] if d['start_page'] <= 40 <= d['end_page'])
    fixture = CatalogFixture('runTest'); fixture.setUp()
    try:
        fixture.ctx['directory'] = dict(document_structure=dict(status='complete'), items=[node])
        by_page = {raw['page_no']: dict(page=raw, units=physical) for raw, physical in inputs}
        args = dict(record_document_id=node['document_id'], page_size=20)
        calls = 0; read_pages = set(); chars = 0
        with patch.object(old.access, 'page_content', side_effect=lambda conn, v, r, page, **kw: by_page[page]):
            while True:
                result = catalog.execute_general_tool(None, 'run', 'patient_record_read_original', args)
                calls += 1
                for item in result['items']:
                    read_pages.add(item['source']['page_no']); chars += len(item['text'])
                    receipt = fixture.receipts[item['source']['source_ref']]
                    assert receipt['returned'] and receipt['excerpt'] == item['text']
                    physical = [span['unit_id'] for span in receipt.get('physical_spans') or []] or [receipt['unit_id']]
                    assert set(physical) <= set(node['unit_ids'])
                if not result['has_more']:
                    break
                assert calls < 200
                args = dict(continuation=result['continuation'])
        assert read_pages == set(range(node['start_page'], node['end_page']+1))
        locator = dict(document_id=node['document_id'], pages=sorted(read_pages), calls=calls,
            delivered_chars=chars, receipts=len(fixture.receipts), receipts_match_original=True)
    finally:
        fixture.doCleanups()
    db = load('trial-large-pdf-db.json'); saved_author = load('trial-large-pdf-author-result.json')
    shape = saved_author['shape']; args = {}
    if shape.get('conclusion'):
        args[shape['conclusion']['label']] = shape['conclusion']['options'][0]
    for field in shape.get('fields', []):
        args[field['label']] = saved_author['values'].get(field['key'], '')
    for section in shape.get('sections', []):
        args[section['title']] = saved_author['sections'].get(section['key'], '')
    args['_sources'] = {section['title']: saved_author['sources'].get(section['key'], []) for section in shape.get('sections', [])}
    result = author.organize(version(shape), dict(status='success', output_object=db['output_object_json']),
        call_model=lambda messages, tools: reply(args))
    assert result['conclusion'] == author.PENDING and result['state'] == 'manual_required'
    assert '查出的问题都需人工确认，结论待人工判断' in result['reasons']
    historical = author_view(saved_author)
    assert historical['conclusion']['value'] == author.PENDING
    return dict(classification=dict(pages=titles, model_called=False, persisted_directory_unchanged=True),
        document_locator=locator, author_result=dict(conclusion=result['conclusion'], state=result['state'], reasons=result['reasons'],
            historical_null_display=historical['conclusion']['display'], clinical_conclusion_fabricated=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-dir', type=Path, required=True)
    args = parser.parse_args()
    result = run(args.evidence_dir)
    target = Path(__file__).with_name('original-evidence-replay.json')
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(result, ensure_ascii=False))
