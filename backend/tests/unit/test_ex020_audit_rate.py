from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
from app.services.audit_service import list_audits


class AuditRateTests(unittest.TestCase):
    def test_rate_counts_findings_with_links_not_number_of_links(self):
        for total, linked, expected in ((2, 1, .5), (0, 0, None), (2, 2, 1.0)):
            with self.subTest(total=total, linked=linked), \
                 patch('app.services.audit_service.fetch_one', return_value={'cnt': 1}), \
                 patch('app.services.audit_service.fetch_all', return_value=[dict(
                     skill_version_bundle_json='[]', retrieval_trace_json='[]',
                     finding_count=total, linked_finding_count=linked, evidence_link_rate=9.0)]) as query:
                row = list_audits(object())['items'][0]
                self.assertEqual(row['evidence_link_rate'], expected)
                self.assertIn('EXISTS', query.call_args.args[1])
                self.assertIn('ev.finding_id = f.finding_id', query.call_args.args[1])
