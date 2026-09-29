"""Reproduce M2 -> M3 structural counts offline; no clinical text in output."""
from tests.support import test_env  # noqa: F401
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
import hashlib
import json
from tests.unit import test_patient_record_pages as fixtures
from tests.unit.test_patient_record_structure import semantic_double
from app.services import patient_record_structure as s
from app.services.patient_record_processing import content_units


def main():
    output=[]
    with patch('psycopg.connect',side_effect=AssertionError('DB forbidden')), patch('httpx.Client.post',side_effect=AssertionError('remote forbidden')):
        fixtures.PatientRecordPagesTests.setUpClass()
        for number,result in fixtures.PatientRecordPagesTests.results.items():
            pairs=[(asdict(p),content_units(p)) for p in result.pages]
            units,roles=s.reading_input(pairs)
            state=s.initial_state(units,roles)
            while not state.get('complete'): state=s.advance(state,units,'offline-replay',{},semantic_double)
            assert state['coverage']['raw_units_accounted']==sum(len(raw) for _,raw in pairs)
            nursing=[]
            if number==3:
                nu,nr=s.reading_input([pair for pair in pairs if 56<=pair[0]['page_no']<=114])
                ns=s.initial_state(nu,nr)
                while not ns.get('complete'): ns=s.advance(ns,nu,'offline-replay',{},semantic_double)
                nursing=[{k:n[k] for k in ('start_page','end_page','document_type')} for n in ns['nodes']]
                assert nursing==[{'start_page':56,'end_page':56,'document_type':'体温单'},
                                 {'start_page':57,'end_page':114,'document_type':'护理记录'}]
            fixture=fixtures.FIXTURES/f's{number}_mineru_table_first.json'
            output.append({'sample':number,'pages':len(result.pages),'content_units':sum(len(raw) for _,raw in pairs),
                'coverage':state['coverage'],'document_count':len(state['nodes']),
                'windows':len(state['jobs']),'seam_windows':sum(j['kind']=='seam' for j in state['jobs']),
                'unknown_documents':sum(n['document_type']=='未识别' for n in state['nodes']),
                'uncertain_boundaries':sum(n['boundary_status']=='待核对' for n in state['nodes']),
                'nursing_regression':nursing,'fixture_sha256':hashlib.sha256(fixture.read_bytes()).hexdigest(),
                'input_pdf_sha256':result.file_hash})
    report={'scope':'Deterministic model double, not boundary/type accuracy or real-model acceptance',
            'samples':output}
    (Path(__file__).parent/'replay-statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
