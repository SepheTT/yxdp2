"""S6 old-engine semantics, rule gaps, source retention and pinned PG replay."""
from tests.support import test_env  # noqa: F401

import copy
import json
import unittest
import uuid
from unittest.mock import patch

from app.services import terminology_store as store
from app.services.terminology_vocabulary import VocabularySnapshot, _freeze, _plain, load_seed
from app.skills_runtime.prescription_review_engine import engine, facts
from tests.unit import test_patient_record_api as fixture






def condition_hits(patients, op, **args):
    return engine._condition_match(dict(op=op, args=dict(drug_class='PPI', **args)),
                                   patient=patients[0], prescriptions=patients[0]['prescriptions'],
                                   clinical_dictionaries=facts.load_builtin_clinical_dictionaries())


class TerminologyS6Tests(unittest.TestCase):

    def test_frequency_timing_is_not_collapsed(self):
        self.assertEqual(facts.normalize_frequency('q24h'), 'q24h')
        self.assertEqual(facts.normalize_frequency('q12h'), 'q12h')
        self.assertEqual(facts.normalize_frequency('每日两次'), 'bid')
