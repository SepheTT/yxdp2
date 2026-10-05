#!/usr/bin/env python3
"""Run the existing strict replay/closeout in RAM; persist counts only.

Patient inputs are read from ~/.yxdp2. No patient facts, gold, spans or review
pages are written, even temporarily. This adapter changes output I/O only.
"""
import argparse
from collections import Counter
from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

import regress_m4
import closeout_m4


class MemoryOutput:
    def __init__(self, root):
        self.root = root
        self.files = {}
        self.directories = set()

    def virtual(self, path):
        return path == self.root or self.root in path.parents

    def install(self):
        read, write, mkdir, exists = Path.read_text, Path.write_text, Path.mkdir, Path.exists

        def read_text(path, *args, **kwargs):
            return self.files[path] if self.virtual(path) else read(path, *args, **kwargs)

        def write_text(path, value, *args, **kwargs):
            if not self.virtual(path):
                raise RuntimeError('NON_MEMORY_WRITE_BLOCKED')
            self.files[path] = value
            return len(value)

        def make_dir(path, *args, **kwargs):
            if not self.virtual(path):
                raise RuntimeError('NON_MEMORY_WRITE_BLOCKED')
            self.directories.add(path)

        def present(path):
            return path in self.files or path in self.directories if self.virtual(path) else exists(path)

        return (patch.object(Path, 'read_text', read_text), patch.object(Path, 'write_text', write_text),
                patch.object(Path, 'mkdir', make_dir), patch.object(Path, 'exists', present))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-root', type=Path, default=Path.home()/'.yxdp2/m4-closeout-20261004')
    parser.add_argument('--output-counts', type=Path, required=True)
    parser.add_argument('--baseline', action='store_true',
                        help='disable the sole round-3 hook and use its original ruleset 26')
    args = parser.parse_args()
    evidence = args.evidence_root.resolve()
    memory = MemoryOutput(evidence/'round3-memory-output')
    coverage = json.loads((evidence/'evaluation/transcript-coverage.json').read_text())
    summary = {'mode': 'strict', 'patient_outputs': 'RAM only', 'runs': {}}
    patches = memory.install()
    with ExitStack() as stack:
        if args.baseline:
            regress_m4.offline_guard()
            sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
            from app.services import patient_record_facts as facts
            from app.services import patient_record_fact_literal_recovery as recovery
            stack.enter_context(patch.object(facts,'RULESET','patient_record_facts/26'))
            stack.enter_context(patch.object(recovery,'recover',lambda data,*args:data))
        for item in patches:
            stack.enter_context(item)
        stack.enter_context(redirect_stdout(io.StringIO()))
        for run in ('run-1', 'run-2'):
            original = evidence/'real-round2'/run
            manifest = memory.root/run/'manifest.json'
            memory.files[manifest] = json.dumps({s: {'snapshot':str(original/f'{s}.snapshot.json'),
                'recording':str(original/f'{s}.calls.jsonl')} for s in ('s1','s4','s5')})
            output = memory.root/run/'replay'
            with patch.object(sys, 'argv', ['regress_m4.py','--manifest',str(manifest),
                    '--evaluation-dir',str(evidence/'evaluation'),'--baseline-dir',str(original),
                    '--output-dir',str(output)]):
                regress_m4.main()
            with patch.object(sys, 'argv', ['closeout_m4.py','--run-dir',str(output/'system-facts'),
                    '--evaluation-dir',str(evidence/'evaluation'),'--output-dir',str(memory.root/run/'closeout'),
                    '--diagnostic-single']):
                closeout_m4.main()
            scorer = regress_m4.scorer_module()
            values = {}
            for s in ('s1','s4','s5'):
                stats = json.loads(memory.files[output/'system-facts'/f'{s}.replay.json'])
                gold, covered, _ = scorer.load_gold(evidence/'evaluation',s)
                scorer.SYSTEM_DIR = str(original)
                before = scorer.load_system(evidence/'evaluation',s,covered)
                scorer.SYSTEM_DIR = str(output/'system-facts')
                after = scorer.load_system(evidence/'evaluation',s,covered)
                metrics = {}
                for group in ('electronic_complete','scan_complete','incomplete'):
                    pages = {int(p) for p,v in coverage[s].items() if (not v['complete'] if group=='incomplete' else
                        v['complete'] and v['page_type']==('electronic' if group=='electronic_complete' else 'scan'))}
                    metrics[group] = {}
                    for dim in ('all', *scorer.DIMENSIONS):
                        gs = [g for g in gold if g['page'] in pages and (dim=='all' or g['dimension']==dim)]
                        bs = [x for x in before if x['page'] in pages and (dim=='all' or x['dimension']==dim)]
                        cs = [x for x in after if x['page'] in pages and (dim=='all' or x['dimension']==dim)]
                        oldpairs,_,_ = scorer.align(gs,bs); newpairs,_,_ = scorer.align(gs,cs)
                        oldmap={gi:bs[si] for gi,si,_ in oldpairs}; newmap={gi:cs[si] for gi,si,_ in newpairs}
                        new_errors=Counter(key for gi in newmap.keys()-oldmap.keys()
                            for key in scorer.comparable_fields(gs[gi],newmap[gi])
                            if not scorer.pair_equal(gs[gi]['dimension'],key,gs[gi],newmap[gi]))
                        regressed=0; critical=0; regressed_keys=Counter()
                        for gi in oldmap.keys() & newmap.keys():
                            for key in scorer.comparable_fields(gs[gi],oldmap[gi]):
                                if scorer.pair_equal(gs[gi]['dimension'],key,gs[gi],oldmap[gi]) and (
                                    not scorer.has_value(scorer.compare_view(newmap[gi]),key) or
                                    not scorer.pair_equal(gs[gi]['dimension'],key,gs[gi],newmap[gi])):
                                    regressed+=1; critical+=scorer.critical_field(gs[gi]['dimension'],key,gs[gi])
                                    regressed_keys[key]+=1
                        metrics[group][dim] = {'before':scorer.metric(gs,bs),'after':scorer.metric(gs,cs),
                            'new_pairs':len(newmap.keys()-oldmap.keys()),'lost_pairs':len(oldmap.keys()-newmap.keys()),
                            'previously_correct_fields_lost_or_wrong':regressed,'critical_regressions':critical,
                            'regressed_field_counts':dict(regressed_keys),'new_pair_field_error_counts':dict(new_errors)}
                values[s] = {'stats':{k:stats[k] for k in ('ruleset','mode','matched_calls','contract_drift_count',
                    'missing_request_count','unreplayed_unit_count')}, 'fact_count_before':len(before),
                    'fact_count_after':len(after),'metrics':metrics}
            summary['runs'][run] = values
    args.output_counts.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({r:{s:{'stats':v['stats'],'metrics':v['metrics']['electronic_complete']['all']} for s,v in ss.items()}
                      for r,ss in summary['runs'].items()},ensure_ascii=False))


if __name__ == '__main__':
    main()
