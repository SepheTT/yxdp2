"""Replay captured M4 requests without database, gold directory or new model calls.

Invoke through p2-sourceqa-trial/offline_tests.py so its effect guard applies.
Only existing captured runtime snapshots and calls.jsonl are consumed.
"""
import hashlib
import json
from pathlib import Path
import unittest
from app.services import patient_record_facts as facts
from app.services.patient_record_facts_replay import replay

OUT=Path(__file__).parent
GIDS={'s1':'8e96434c0b3846adb019efb96c502363','s4':'2f6115c655364da291a3a38c7ab6758d','s5':'876624141b264293af3af6139050816e'}

class RecordedReplay(unittest.TestCase):
    def test_recorded_requests_and_results_unchanged(self):
        summary={}
        for sample,gid in GIDS.items():
            snapshot_path=Path('/private/tmp')/f'prp-fix13-after-{sample}.json'
            recording=Path.home()/'.yxdp2/storage-prp-dev/patient_record_facts'/gid/'calls.jsonl'
            with self.subTest(sample=sample):
                if not snapshot_path.exists() or not recording.exists():
                    self.skipTest(f'{sample}: historical runtime snapshot/recording unavailable; no gold fallback')
                captured=json.loads(snapshot_path.read_text())
                snapshot=captured['snapshot']
                result=replay(snapshot,recording)
                self.assertEqual(result['stats']['missing_request_count'],0)
                self.assertEqual(result['stats']['unreplayed_unit_count'],0)
                self.assertEqual(result['facts'],captured['facts'])
                self.assertEqual(result['results'],captured['results'])
                summary[sample]={'matched_calls':result['stats']['matched_calls'],
                    'missing_requests':0,'unreplayed_units':0,'facts':len(result['facts']),
                    'facts_and_results_exactly_equal':True,
                    'input_sha256':hashlib.sha256(facts.encode(snapshot).encode()).hexdigest()}
        (OUT/'replay-results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
