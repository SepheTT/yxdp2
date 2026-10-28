"""查说明书结果里的 source 是展示用文字，不能挡住实际交付登记。"""
from tests.support import test_env  # noqa: F401
import json
import unittest

from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.table_submission_codec import source_refs
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_runtime.reference_data_tools import DRUG_LABEL_TOOL, _mint


class LabelDeliverySourceFieldTests(unittest.TestCase):
    def test_label_hit_with_text_source_is_recorded_as_sent(self):
        registry = HostReceiptRegistry(request_id='run', run_id='run', scope=SCOPE_SKILL_KB)
        registry.windowed_delivery = True
        text = '口服。成人，一次1粒，一日1次。'
        ref = _mint(registry, document_id='label:v1:L1', document_name='合成说明书', chunk_id='L1#用法用量',
                    text=text, channel=DRUG_LABEL_TOOL)
        payload = dict(ok=True, results=[dict(section_name='用法用量', content=text, source_ref=ref, source='数据包')])
        delivery = DocumentDelivery(registry, None, [])
        delivery.returned(DRUG_LABEL_TOOL, payload)
        self.assertTrue(registry.delivery_windows[ref]['returned'])
        sent = source_refs(payload, registry, compact=True)
        delivery.input_sent([dict(role='tool', content=json.dumps(sent, ensure_ascii=False))])
        window = registry.delivery_windows[ref]
        self.assertTrue(window['actually_sent'])
        self.assertEqual(window['sent_ranges'], [[0, len(text)]])


if __name__ == '__main__':
    unittest.main()
