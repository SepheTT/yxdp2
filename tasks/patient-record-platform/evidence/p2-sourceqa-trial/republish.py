"""Offline Source QA re-publication. Keep PHI-bearing output outside the repository.

Usage: PYTHONPATH=backend python republish.py --output-dir /outside/republication
       [--input-dir /outside/replays] [--summary-json /safe/summary.json]
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from app.services.patient_record_sourceqa_service import publication
from app.services.source_qa_contract import parse_answer, ANSWER_FIDELITY_POLICY
from app.services.source_qa_service import name_citation_outcome


DEFAULT_INPUT = Path.home() / '.yxdp2/prp-sourceqa-replays'
NAME = re.compile(r'^Q\d\d-r\d+\.json$')


def gap_counts(gaps):
    return dict(sorted(Counter(gap.get('kind') or 'other' for gap in gaps).items()))


def nonblank_lines(body):
    return [line for line in body.splitlines() if line.strip()]


def republish_one(path):
    record = json.loads(path.read_text())
    question_id, run = path.stem.split('-', 1)
    try:
        answer = parse_answer(record['final_raw'], record['sources'], transport_complete=True)
        if answer['kind'] != 'answer':
            raise ValueError('replay_has_no_final_answer')
        answer, _ = name_citation_outcome(answer,
            {'question': record.get('question', ''), 'answer_fidelity_policy': ANSWER_FIDELITY_POLICY},
            record['sources'], can_correct=False)
        result = publication(answer, record['sources'])
    except ValueError:
        result = {'answer_body': '', 'source_ids': [], 'gaps': [
            {'kind': 'invalid_model_output', 'reason': '模型原始输出未通过原资料问答格式或引用检查，无法重新发布'}],
            'status': 'insufficient'}
    citations = []
    for sid in result.pop('source_ids'):
        source = record['sources'][sid]
        citations.append({'citation': sid, 'page_no': source.get('page_no'),
                          'doc_title': source.get('doc_title'),
                          'scan_origin': bool(source.get('scan_origin')),
                          'notice': '扫描识别' if source.get('scan_origin') else ''})
    result.update(engine='source_qa', citations=citations, facts=[], semantic_review='not_performed',
                  notice='离线重发布仅检查格式、引用编号和名称；未执行独立语义核验。')
    wrapper = {'id': question_id, 'total_ms': 0,
               'result': {'type': 'patient_record_result', 'result': result}}
    summary = {'id': question_id, 'run': run,
               'before_lines': len(nonblank_lines(record['published_before'])),
               'after_lines': len(nonblank_lines(result['answer_body'])),
               'before_gaps': gap_counts(record['gaps_before']),
               'after_gaps': gap_counts(result['gaps']),
               'status': result['status']}
    return wrapper, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-dir', type=Path, default=DEFAULT_INPUT)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--summary-json', type=Path)
    args = parser.parse_args()
    if args.input_dir.resolve() == args.output_dir.resolve():
        parser.error('output directory must differ from input directory')
    files = sorted(path for path in args.input_dir.iterdir() if NAME.fullmatch(path.name))
    if not files:
        parser.error('no QNN-rK.json replay files found')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summaries = []
    for path in files:
        wrapper, summary = republish_one(path)
        (args.output_dir / path.name).write_text(json.dumps(wrapper, ensure_ascii=False, indent=2))
        summaries.append(summary)
        print(f"{path.stem}: {summary['before_lines']} -> {summary['after_lines']} lines; "
              f"gaps {summary['before_gaps']} -> {summary['after_gaps']}")
    if args.summary_json:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        args.summary_json.write_text(json.dumps(summaries, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
