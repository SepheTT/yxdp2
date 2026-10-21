"""Block budgets are charged for the facts-first form the model is sent.

Synthetic data only. Mirrors the observed R3 shape: eight short diagnosis
facts on five units, where receipt host state (run/tool/user ids) used to
fill the 6000-char diagnoses block at six objects although the sent block
was ~4000 chars, leaving two objects undelivered.
"""
import unittest
import uuid

from app.services.material_blocks.assembly import DeliverySet, Preparation, SENT_SOURCE_FIELDS
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.run_budget import RunBudget
from app.services.patient_record_output_budget import paginate

CTX = {k: 'synthetic-' + k for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')}
UNITS = {'1:blocks:4': 'A诊断；B诊断', '1:blocks:5': 'A诊断；B诊断', '2:blocks:3': 'C诊断',
         '2:blocks:5': 'D诊断', '2:blocks:6': 'A诊断；B诊断'}
ROWS = [('0-0', 'A', '1:blocks:4'), ('0-1', 'B', '1:blocks:4'), ('0-2', 'A', '1:blocks:5'),
        ('0-3', 'B', '1:blocks:5'), ('1-0', 'C', '2:blocks:3'), ('2-1', 'D', '2:blocks:5'),
        ('1-1', 'A', '2:blocks:6'), ('1-2', 'B', '2:blocks:6')]


def dispatch(name, args):
    if name == 'patient_record_list_records':
        items = [dict(fact_id=fid, quality='较可靠', fields=dict(name=n + '诊断', category='入院诊断', code='X00.0'),
                      sources=[dict(version_id=CTX['version_id'], parse_run_id=CTX['parse_run_id'], page_no=int(uid[0]),
                                    unit_id=uid, start=0, end=len(UNITS[uid]))]) for fid, n, uid in ROWS]
        return paginate(name, items, {'status': 'complete'}, args.get('cursor', 0), 50)
    assert name == 'patient_record_read_original'
    uid = args['unit_id']; text = UNITS[uid]
    # Receipt shape returned by the slim reader: host state the model never sees.
    source = dict(source_ref=str(uuid.uuid4()), qa_run_id=str(uuid.uuid4()), general_run_id=str(uuid.uuid4()),
                  tool_call_id=str(uuid.uuid4()), returned_to=str(uuid.uuid4()), encounter_id=str(uuid.uuid4()),
                  version_id=CTX['version_id'], parse_run_id=CTX['parse_run_id'], page_no=args['page_no'], unit_id=uid,
                  representation='full_text', start=0, end=len(text), citation_eligible=True, returned=True,
                  unit_length=len(text))
    return dict(ok=True, has_more=False, items=[dict(text=text, quality='较可靠', usage_restrictions=[],
                                                    structure_defect=None, source=source)])


def assemble(sent_form):
    delivery = DeliverySet(CTX)
    delivery.facts_first = True
    prep = Preparation(dispatch, RunBudget(), delivery)
    prep.sent_originals = sent_form  # what the skill loop sets
    block = BLOCKS['record.diagnoses']
    return block.executor(prep, block, {}, block.max_chars)


class SentSizeBudget(unittest.TestCase):
    def test_receipt_host_state_no_longer_crowds_out_objects(self):
        legacy = assemble(False)
        self.assertGreater(legacy['coverage']['pending_count'], 0)  # the observed shortfall
        material = assemble(True)
        self.assertEqual(material['coverage'], dict(expected_count=8, delivered_count=8, pending_count=0))
        self.assertEqual({i['fact_id'] for i in material['items']}, {'diagnoses_' + fid for fid, _, _ in ROWS})
        self.assertTrue(all(i['record_refs'] for i in material['items']))

    def test_sent_originals_keep_only_sent_fields(self):
        material = assemble(True)
        self.assertTrue(material['originals'])
        for original in material['originals']:
            self.assertLessEqual(set(original['source']), set(SENT_SOURCE_FIELDS))
            self.assertNotIn('usage_restrictions', original)
            self.assertNotIn('structure_defect', original)
            self.assertEqual(original['quality'], '较可靠')

    def test_other_preparation_users_keep_receipts(self):
        material = assemble(False)
        self.assertTrue(all('tool_call_id' in o['source'] for o in material['originals']))


if __name__ == '__main__':
    unittest.main()
