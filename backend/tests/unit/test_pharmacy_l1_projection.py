from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.nlp.medical_ner import enrich_patient_facts_with_ner  # noqa: E402


class PharmacyL1ProjectionTests(unittest.TestCase):



    def test_ner_enrichment_rejects_post_projection_mutation(self) -> None:
        with self.assertRaisesRegex(ValueError, "before pharmacy_core projection"):
            enrich_patient_facts_with_ner(
                {"medications": [], "pharmacy_core": {"medication_orders": []}},
                "患者使用阿司匹林。",
            )




if __name__ == "__main__":
    unittest.main()
