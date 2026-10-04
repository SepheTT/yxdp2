#!/usr/bin/env python3
"""Score independent real runs, list remaining disagreements, and build local review pages."""
import argparse
from collections import Counter, defaultdict
import html
import json
import os
from pathlib import Path
import random
from regress_m4 import external, scorer_module, write

GROUP = '电子版完整页（验收线适用）'


def comparison_pages(output, sample, items, images, verdicts=None):
    pages = defaultdict(list)
    for x in items:
        pages[x['page']].append(x)
    output.mkdir(parents=True, exist_ok=True)
    links = []
    for page, rows in sorted(pages.items()):
        original = images/sample/f'p{page:03d}.png'
        if not original.exists():
            raise FileNotFoundError(original)
        content = ['<!doctype html><meta charset="utf-8"><title>M4 原页核对</title>',
                   '<style>body{font:16px sans-serif;margin:20px}img{width:55%;position:sticky;top:10px;float:left}article{margin-left:57%}pre{white-space:pre-wrap;overflow-wrap:anywhere}section{border-bottom:1px solid #bbb;padding:12px}</style>',
                   f'<h1>{sample} 第{page}页：原页 + 候选/系统 + 判定</h1>',
                   '<p>初判尚待 Claude 复核和用户抽查；待判定不等于正确。</p>',
                   f'<img src="{html.escape(os.path.relpath(original, output), quote=True)}"><article>']
        for x in rows:
            verdict = (verdicts or {}).get(x['id'], {'verdict': '待判定'})
            content.append('<section><h2>'+html.escape(x['dimension']+' / '+x['type'])+'</h2><pre>'+html.escape(json.dumps({**x, 'verdict': verdict}, ensure_ascii=False, indent=2))+'</pre></section>')
        content.append('</article>')
        filename = f'{sample}-p{page:03d}.html'
        (output/filename).write_text('\n'.join(content), encoding='utf-8')
        links.append(f'<li><a href="{filename}">{sample} p{page} ({len(rows)}项)</a></li>')
    (output/f'{sample}-index.html').write_text('<!doctype html><meta charset="utf-8"><ul>'+''.join(links)+'</ul>', encoding='utf-8')


def score_run(scorer, evaluation, facts_dir, output, samples, images):
    scorer.SYSTEM_DIR = str(facts_dir.resolve())
    scorer.score(evaluation, samples, output)
    metrics = json.loads((output/'metrics.json').read_text())
    counts = {}; grouped = {}; review_queue = {}
    for sample in samples:
        gold, covered, _ = scorer.load_gold(evaluation, sample)
        systems = scorer.load_system(evaluation, sample, covered)
        items, agreements = scorer.initial_comparison(sample, gold, systems)
        coverage = json.loads((evaluation/'transcript-coverage.json').read_text())[sample]
        for item in items:
            v = coverage[str(item['page'])]
            item['page_group'] = GROUP if v['complete'] and v['page_type'] == 'electronic' else '扫描页' if v['complete'] else '转录不全页'
        write(output/'disagreements'/f'{sample}.json', items)
        counter = Counter((x['page_group'], x['dimension'], x['type']) for x in items)
        counts[sample] = [{'page_group': k[0], 'dimension': k[1], 'category': k[2], 'count': n} for k, n in sorted(counter.items())]
        grouped[sample] = {}
        key_items = []; other = []
        for x in items:
            group = grouped[sample].setdefault(x['page_group'], {}).setdefault(x['dimension'], {})
            group.setdefault(x['type'], []).append(x)
            fields = set((x.get('gold') or {}).get('fields', {})) | set((x.get('system') or {}).get('fields', {}))
            if any(scorer.critical_field(x['dimension'], k, x.get('gold') or x.get('system')) for k in fields):
                key_items.append(x)
            else:
                other.append(x)
        rng = random.Random(scorer.SEED)
        review_queue[sample] = {'key_items': key_items,
                               'other_20_percent': rng.sample(other, (len(other)+4)//5),
                               'agreement_10_percent': scorer.agreement_sample(agreements)}
        comparison_pages(output/'review', sample, items+scorer.agreement_sample(agreements), images)
    write(output/'disagreement-counts.json', counts)
    write(output/'remaining-by-category.json', grouped)
    write(output/'claude-review-queue.json', review_queue)
    return metrics, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True, help='run-1/{s1,s4,s5}.json, run-2/...')
    parser.add_argument('--evaluation-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True, help='new external output')
    parser.add_argument('--images-dir', type=Path, default=Path.home()/'.yxdp2/prp-gold/pages')
    parser.add_argument('--diagnostic-single', action='store_true', help='flat facts directory; cannot qualify real acceptance')
    args = parser.parse_args()
    root, evaluation, output, images = map(external, (args.run_dir, args.evaluation_dir, args.output_dir, args.images_dir))
    runs = [root] if args.diagnostic_single else sorted(p for p in root.glob('run-*') if p.is_dir())
    if len(runs) < (1 if args.diagnostic_single else 2):
        parser.error('at least two independent real runs per sample are required')
    samples = ['s1', 's4', 's5']; output.mkdir(parents=True, exist_ok=False)
    if not args.diagnostic_single:
        for sample in samples:
            metadata = [json.loads((run/f'{sample}.meta.json').read_text()) for run in runs]
            if (any(m.get('mode') != 'real-model-frozen-snapshot-serial' or not m.get('recorded_calls') for m in metadata)
                    or len({m['round'] for m in metadata}) != len(runs)
                    or len({(m['snapshot_hash'], m['ruleset'], m['model'], m['policy_hash']) for m in metadata}) != 1):
                raise ValueError(f'{sample}: independent rounds with identical input/rules/model/policy required')
    scorer = scorer_module(); all_metrics = {}; counts = {}
    for run in runs:
        if not all((run/f'{s}.json').exists() for s in samples):
            raise ValueError(f'missing sample in {run}')
        all_metrics[run.name], counts[run.name] = score_run(scorer, evaluation, run, output/run.name, samples, images)
    lines = ['# M4 电子版完整页复算', '', '**NOT READY：真实双轮、Claude 复核、用户抽查和关键事实核验缺一不可。**', '',
             '候选答案已写入初判修订，仍待复核。协议 95%/98% 验收线不变。字段召回提案未纳入正式计分。', '',
             '| 样例 | 轮次 | 维度 | 页数 | 召回率 | 字段准确率 |', '|---|---|---|---:|---:|---:|']
    conservative = {}; sample_notes = []
    for sample in samples:
        for run, metrics in all_metrics.items():
            for dim, m in metrics[sample][GROUP]['dimensions'].items():
                pages = len(metrics[sample][GROUP]['pages']) if dim == '合计' else '—'
                lines.append(f"| {sample} | {run} | {dim} | {pages} | {scorer.ratio(m['recall_n'],m['recall_d'])} | {scorer.ratio(m['field_n'],m['field_d'])} |")
        conservative[sample] = {}
        for dim in ('合计', *scorer.DIMENSIONS):
            worst = {}
            for name, n, d in [('recall', 'recall_n', 'recall_d'), ('field_accuracy', 'field_n', 'field_d')]:
                values = [(run, metrics[sample][GROUP]['dimensions'][dim]) for run, metrics in all_metrics.items()]
                values = [(run, m) for run, m in values if m[d]]
                if values:
                    run, m = min(values, key=lambda x: x[1][n]/x[1][d])
                    worst[name] = {'run': run, 'numerator': m[n], 'denominator': m[d]}
                else:
                    worst[name] = {'run': None, 'numerator': 0, 'denominator': 0}
            conservative[sample][dim] = worst
        # Display actual run with worst recall, retaining its own field denominator.
        selected = conservative[sample]['合计']['recall']['run']
        m = all_metrics[selected][sample][GROUP]['dimensions']['合计']
        sample_notes += ['', f"{sample} 召回较差轮次 {selected}：{scorer.ratio(m['recall_n'],m['recall_d'])}；同轮字段准确率 {scorer.ratio(m['field_n'],m['field_d'])}。"]
    lines += sample_notes
    lines += ['', '保守下界另存 worst-metrics.json：每个样例、维度、指标分别取最小值并记录轮次，可能来自不同轮次；不把两轮事实合并。所有轮次必须满足验收线。', '',
              '剩余漏抽、多抽和字段不一致见各轮 disagreements/*.json；按页面组、维度和类别的数量见 disagreement-counts.json。原页与判定对照见各轮 review/*-index.html。']
    write(output/'worst-metrics.json', conservative)
    write(output/'disagreement-counts.json', counts)
    (output/'report-m4.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(output/'report-m4.md')


if __name__ == '__main__':
    main()
