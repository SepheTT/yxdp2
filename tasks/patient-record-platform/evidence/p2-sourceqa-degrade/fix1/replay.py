"""Replay saved published bodies; write statistics and short excerpts only."""
import json
from pathlib import Path
import re

from app.services import document_source_limited_explanation_service as review
from app.services.patient_record_sourceqa_enhanced import _candidate_from_answer_body


out = Path(__file__).resolve().parent
results = out.parent / 'results'
before = json.loads((out / 'before.json').read_text())
names = ('Q05-r1', 'Q05-r2', 'Q07-r1', 'Q07-r2', 'Q10-r1', 'Q10-r2',
         'Q24-r1', 'Q24-r2', 'Q20-r2')
rows = {}
for name in names:
    body = json.loads((results / f'{name}.json').read_text())['result']['result']['answer_body']
    segments = _candidate_from_answer_body(body)['segments']
    assert ''.join(segment['text'] for segment in segments) == body
    assert len(segments) <= review.MAX_SEGMENTS
    assert all(1 <= len(s['evidence_unit_refs']) <= review.MAX_EVIDENCE_REFS_PER_SEGMENT
               and len(s['text']) <= review.MAX_SEGMENT_CHARS for s in segments)
    for segment in segments:
        actual = list(dict.fromkeys(re.findall(r'\[(S[1-9][0-9]*)\]', segment['text'])))
        if actual:
            assert segment['evidence_unit_refs'] == actual
    rows[name] = {'body_chars': len(body), 'segment_count': len(segments),
                  'segments': [{'refs': len(s['evidence_unit_refs']), 'chars': len(s['text']),
                                'excerpt': s['text'][:60]} for s in segments]}
(out / 'after.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n')
lines = ['# 切段离线复现', '', '| 题目 | 正文字数 | 修改前：引用数/字数 | 修改后：引用数/字数 |',
         '|---|---:|---|---|']
for name in names:
    old, new = before[name], rows[name]
    compact = lambda record: ', '.join(f"{s['refs']}/{s['chars']}" for s in record['segments'])
    lines.append(f'| {name} | {new["body_chars"]} | {old["segment_count"]} 段：{compact(old)} | '
                 f'{new["segment_count"]} 段：{compact(new)} |')
lines.extend(['', '## 修改后各段摘录', ''])
for name in names:
    for index, segment in enumerate(rows[name]['segments'], 1):
        excerpt = segment['excerpt'].replace('\n', ' ')
        lines.append(f'- {name} 第 {index} 段（{segment["refs"]} 引用，{segment["chars"]} 字）：{excerpt}')
(out / 'replay.md').write_text('\n'.join(lines) + '\n')
print({name: (before[name]['segment_count'], rows[name]['segment_count']) for name in names})
