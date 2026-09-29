"""Reproduce all 185 page decisions with original PDFs and captured MinerU data.
No application DB or network; outputs contain counts/IDs, not patient text.
Run with PYTHONPATH=backend and the project Python interpreter.
"""
from collections import Counter
from pathlib import Path
import hashlib
import json
from unittest.mock import patch
import fitz
from app.services import patient_record_pages as service

ROOT = Path(__file__).resolve().parents[4]
OUT = Path(__file__).parent
FIXTURES = OUT.parent / 'emr-probe-2026-09-26'


def main():
    summaries = {}
    for n in (1, 2, 3):
        if n == 1:
            source = ROOT / 'docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf'
        else:
            suffix = '*_590905_1_*.pdf' if n == 2 else '*_124010052_1_*.pdf'
            candidates = list((Path.home() / 'Downloads/病历').glob(suffix))
            if len(candidates) != 1:
                raise RuntimeError(f'Original sample {n} missing/ambiguous')
            source = candidates[0]
        fixture = FIXTURES / f's{n}_mineru_table_first.json'
        replay = service.ReplayOCR(fixture)
        policy = {'ocr': {'configured': True, 'mode': 'external_authorized',
                          'endpoint': service.get_settings().vlm_ocr_api_base}}
        calls = []
        render_checks = []
        def offline(path, *, physical_pages):
            calls.append({'physical_pages': physical_pages, 'bytes': path.stat().st_size})
            with fitz.open(source) as original, fitz.open(path) as batch:
                for local, physical in enumerate(physical_pages):
                    expected = original[physical-1].get_pixmap(matrix=fitz.Matrix(.5, .5))
                    actual = batch[local].get_pixmap(matrix=fitz.Matrix(.5, .5))
                    render_checks.append({'page_no': physical, 'dpi': 36,
                        'original_sha256': hashlib.sha256(expected.samples).hexdigest(),
                        'batch_sha256': hashlib.sha256(actual.samples).hexdigest(),
                        'equal': expected.samples == actual.samples})
            return replay(path, physical_pages=physical_pages)
        with patch.object(service, 'parse_ocr_batch', side_effect=offline), patch(
                'socket.socket.connect', side_effect=AssertionError('network forbidden')), patch(
                'psycopg.connect', side_effect=AssertionError('DB forbidden')):
            result = service.parse_patient_record(source, policy=policy)
        summary = {
            'sample': n, 'file_sha256': result.file_hash,
            'fixture_sha256': hashlib.sha256(fixture.read_bytes()).hexdigest(),
            'version': result.schema_version,
            'location_metadata': result.location_metadata,
            'total_pages': result.total_pages,
            'page_kinds': dict(Counter(p.page_kind for p in result.pages)),
            'statuses': dict(Counter(p.status for p in result.pages)),
            'quality_grades': dict(Counter(p.quality_grade for p in result.pages)),
            'ocr_pages': sum(p.needs_ocr for p in result.pages),
            'table_pages': sum(p.table_detected for p in result.pages),
            'batch_calls': calls,
            'batch_render_checks': render_checks,
            'pages': [{'page_no': p.page_no, 'kind': p.page_kind, 'status': p.status,
                       'quality_grade': p.quality_grade, 'quality_reasons': p.quality_reasons, 'needs_ocr': p.needs_ocr,
                       'table_detected': p.table_detected, 'selected_source': p.selected_source,
                       'text_layer_chars': len(p.text_layer_raw), 'ocr_chars': len(p.ocr_raw),
                       'native_blocks': sum(b.source == 'text_layer' for b in p.blocks),
                       'ocr_blocks': sum(b.source == 'ocr' for b in p.blocks),
                       'tables': len(p.tables), 'image_regions': len(p.image_regions),
                       'unrecognized_regions': len(p.unrecognized_regions),
                       'signals': [{'code': s.code, 'triggered': s.triggered, 'affects_grade': s.affects_grade, 'reason': s.reason} for s in p.quality_signals],
                       'table_structure_issues': [t.structure_issues for t in p.tables],
                       'raw_response_hash': p.raw_response_hash,
                       'failure_reason': p.failure_reason} for p in result.pages],
        }
        summaries[f's{n}'] = summary
        print(json.dumps({k: v for k, v in summary.items() if k not in {
            'pages', 'batch_calls', 'batch_render_checks'}}, ensure_ascii=False))
        if not all(check['equal'] for check in render_checks):
            raise RuntimeError(f's{n}: sub-PDF rendering differs from original')
    (OUT / 'sample-page-statistics.json').write_text(json.dumps(summaries, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
