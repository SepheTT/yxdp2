#!/usr/bin/env python3
"""Offline replay of s1/s4/s5; patient material and outputs stay outside the repo."""
import argparse
import builtins
import importlib.util
import json
import os
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parent
REPO = BASE.parents[2]


def external(path):
    path = path.expanduser().resolve()
    if path == REPO or REPO in path.parents:
        raise ValueError('patient material must stay outside the repository')
    return path


def offline_guard():
    # Disable dotenv before app imports; replay never provisions services.
    builtins._yxdp2_test_mode = True
    os.environ['YXDP2_TEST_MODE'] = '1'
    def guard(event, args):
        if event == 'open' and isinstance(args[0], (str, bytes)) and Path(os.fsdecode(args[0])).name == '.env':
            raise RuntimeError('ENV_READ_BLOCKED')
        if event in {'socket.connect', 'socket.getaddrinfo', 'socket.bind'}:
            raise RuntimeError('NETWORK_BLOCKED')
    sys.addaudithook(guard)
    import psycopg
    def blocked(*args, **kwargs):
        raise RuntimeError('DATABASE_BLOCKED')
    psycopg.connect = blocked
    psycopg.Connection.connect = classmethod(blocked)
    psycopg.AsyncConnection.connect = classmethod(blocked)


def scorer_module():
    spec = importlib.util.spec_from_file_location('m4_score', BASE/'score_m4.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ELECTRONIC_V2 = True
    return module


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def compare(evaluation, current, baseline, stats):
    scorer = scorer_module()
    coverage = json.loads((evaluation/'transcript-coverage.json').read_text())
    report = {}
    for sample in stats:
        gold, covered, _ = scorer.load_gold(evaluation, sample)
        excluded = {(u['page_no'], dim) for u in stats[sample]['unreplayed_units'] for dim in u['dimensions']}
        values = {}
        for label, folder in [('baseline', baseline), ('current', current)]:
            scorer.SYSTEM_DIR = str(folder.resolve())
            system = scorer.load_system(evaluation, sample, covered)
            metrics = {}
            for group in ('electronic_complete', 'scan_complete', 'incomplete'):
                pages = {int(p) for p, v in coverage[sample].items() if
                         (not v['complete'] if group == 'incomplete' else
                          v['complete'] and v['page_type'] == ('electronic' if group == 'electronic_complete' else 'scan'))}
                for dim in ('all', *scorer.DIMENSIONS):
                    def selected(x):
                        return x['page'] in pages and (x['page'], x['dimension']) not in excluded and (dim == 'all' or x['dimension'] == dim)
                    metrics[group+':'+dim] = scorer.metric([x for x in gold if selected(x)], [x for x in system if selected(x)])
            values[label] = metrics
        delta = {}
        for key, m in values['current'].items():
            old = values['baseline'][key]
            delta[key] = {name+'_pp': 100*(m[n]/m[d]-old[n]/old[d]) if m[d] and old[d] else None
                          for name, n, d in [('recall', 'recall_n', 'recall_d'), ('field_accuracy', 'field_n', 'field_d')]}
        report[sample] = {**values, 'delta': delta, 'missing_request_count': stats[sample]['missing_request_count'],
                          'excluded_page_dimensions': [list(x) for x in sorted(excluded)]}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True, help='new external directory')
    parser.add_argument('--evaluation-dir', type=Path, required=True, help='external revised gold + coverage')
    parser.add_argument('--baseline-dir', type=Path, required=True)
    parser.add_argument('--recorded-responses', action='store_true',
                        help='diagnostic only: old answers on identical source input; cannot measure new prompts')
    args = parser.parse_args()
    manifest = json.loads(external(args.manifest).read_text())
    if set(manifest) != {'s1', 's4', 's5'}:
        raise ValueError('s1/s4/s5 required')
    evaluation, output, baseline = map(external, (args.evaluation_dir, args.output_dir, args.baseline_dir))
    output.mkdir(parents=True, exist_ok=False)
    offline_guard()
    sys.path.insert(0, str(REPO/'backend'))
    from app.services.patient_record_facts_replay import replay
    system = output/'system-facts'; system.mkdir(); stats = {}
    for sample, inputs in sorted(manifest.items()):
        def source(key):
            p = Path(inputs[key])
            return external(p if p.is_absolute() else args.manifest.resolve().parent/p)
        result = replay(json.loads(source('snapshot').read_text()), source('recording'),
                        recorded_responses=args.recorded_responses)
        stats[sample] = result['stats']
        write(system/f'{sample}.json', result['facts'])
        write(system/f'{sample}.replay.json', result['stats'])
        write(system/f'{sample}.results.json', result['results'])
    scorer = scorer_module()
    for label, folder in [('current', system), ('baseline', baseline)]:
        scorer.SYSTEM_DIR = str(folder)
        scorer.score(evaluation, list(manifest), output/label)
    write(output/'comparison.json', compare(evaluation, system, baseline, stats))
    print(output/'comparison.json')


if __name__ == '__main__':
    main()
