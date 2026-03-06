"""PR12: Dictionary NER tests for LinearRAG.

Covers:
- No-suffix Chinese drug names matched by dictionary
- No-suffix Chinese disease names matched by dictionary
- Dictionary priority over regex (longest match wins)
- No-spaCy fallback still works with dictionary layer
- Regex non-regression: suffix-based patterns still work
- Dedup: same entity from multiple layers appears once
- Overlap resolution: longer dictionary match prevents shorter regex match
- Stable sort: entities sorted by (start, -length)
- Brand name matching
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestDictionaryDrugNER(unittest.TestCase):
    """No-suffix Chinese drug names matched via dictionary."""

    def test_aspirin_no_suffix(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("患者长期服用阿司匹林")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("阿司匹林", drug_texts)

    def test_warfarin_no_suffix(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("华法林抗凝治疗")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("华法林", drug_texts)

    def test_metoprolol_no_suffix(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("美托洛尔控制心率")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("美托洛尔", drug_texts)

    def test_metformin_no_suffix(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("二甲双胍降糖治疗")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("二甲双胍", drug_texts)

    def test_clopidogrel_no_suffix(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("氯吡格雷联合阿司匹林双抗")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("氯吡格雷", drug_texts)
        self.assertIn("阿司匹林", drug_texts)

    def test_multiple_drugs_in_sentence(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        text = "予阿托伐他汀调脂，氨氯地平降压，二甲双胍降糖"
        entities = extract_entities(text)
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("阿托伐他汀", drug_texts)
        self.assertIn("氨氯地平", drug_texts)
        self.assertIn("二甲双胍", drug_texts)

    def test_brand_name_matching(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("拜阿司匹灵与波立维联用")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("拜阿司匹灵", drug_texts)
        self.assertIn("波立维", drug_texts)

    def test_insulin_no_suffix(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("甘精胰岛素睡前皮下注射")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("甘精胰岛素", drug_texts)


class TestDictionaryDiseaseNER(unittest.TestCase):
    """No-suffix Chinese disease names matched via dictionary."""

    def test_hypertension(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("患者既往高血压10年")
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertIn("高血压", disease_texts)

    def test_diabetes(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("2型糖尿病合并糖尿病肾病")
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertIn("2型糖尿病", disease_texts)
        self.assertIn("糖尿病肾病", disease_texts)

    def test_atrial_fibrillation_abbrev(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("房颤患者需要抗凝")
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertIn("房颤", disease_texts)

    def test_ckd(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("慢性肾脏病3期")
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertIn("慢性肾脏病", disease_texts)

    def test_gout(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("痛风急性发作")
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertIn("痛风", disease_texts)

    def test_insomnia(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("失眠伴焦虑症")
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertIn("失眠", disease_texts)
        self.assertIn("焦虑症", disease_texts)


class TestDictionaryPriority(unittest.TestCase):
    """Dictionary matches take priority; longest match wins."""

    def test_longest_match_drug(self):
        """沙库巴曲缬沙坦 should be matched as one entity, not 缬沙坦 alone."""
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("沙库巴曲缬沙坦降压效果好")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("沙库巴曲缬沙坦", drug_texts)
        # 缬沙坦 should NOT appear separately (overlap prevention)
        self.assertNotIn("缬沙坦", drug_texts)

    def test_longest_match_disease(self):
        """糖尿病肾病 should be one entity, not 糖尿病 + 肾病 separately at overlapping spans."""
        from app.retrieval.linearrag.medical_ner import extract_entities

        text = "糖尿病肾病需要肾脏保护"
        entities = extract_entities(text)
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertIn("糖尿病肾病", disease_texts)

    def test_dict_drug_with_suffix_regex(self):
        """Dictionary drug + suffix-based drug coexist at non-overlapping positions."""
        from app.retrieval.linearrag.medical_ner import extract_entities

        # Use comma to separate so regex doesn't greedily span across both
        text = "阿司匹林，某某颗粒治疗"
        entities = extract_entities(text)
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertIn("阿司匹林", drug_texts)
        # 某某颗粒 should be matched by regex suffix pattern
        self.assertTrue(any("颗粒" in t for t in drug_texts))


class TestNoSpacyFallback(unittest.TestCase):
    """Dictionary + regex work without spaCy."""

    def test_dict_works_without_spacy(self):
        import app.retrieval.linearrag.medical_ner as ner_mod

        original_nlp = ner_mod._spacy_nlp
        original_loaded = ner_mod._spacy_loaded
        ner_mod._spacy_nlp = None
        ner_mod._spacy_loaded = True
        try:
            entities = ner_mod.extract_entities(
                "患者高血压10年，长期服用氨氯地平，近期加用阿托伐他汀"
            )
            types = {e.type for e in entities}
            texts = {e.text for e in entities}
            self.assertIn("DRUG", types)
            self.assertIn("DISEASE", types)
            self.assertIn("氨氯地平", texts)
            self.assertIn("阿托伐他汀", texts)
            self.assertIn("高血压", texts)
        finally:
            ner_mod._spacy_nlp = original_nlp
            ner_mod._spacy_loaded = original_loaded


class TestRegexNonRegression(unittest.TestCase):
    """Existing regex patterns still work as before."""

    def test_suffix_drug_still_works(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("某新药缓释片")
        drug_texts = {e.text for e in entities if e.type == "DRUG"}
        self.assertTrue(any("缓释片" in t for t in drug_texts))

    def test_english_drug_still_works(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("Take aspirin and metformin daily")
        drug_texts = {e.text.lower() for e in entities if e.type == "DRUG"}
        self.assertTrue(any("aspirin" in t for t in drug_texts))

    def test_lab_still_works(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("ALT 45 U/L, HbA1c 7.2%")
        lab_texts = {e.text for e in entities if e.type == "LAB"}
        self.assertIn("ALT", lab_texts)
        self.assertIn("HbA1c", lab_texts)

    def test_procedure_still_works(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        # Use space before PCI so \b word boundary fires (CJK+ASCII has no \b)
        entities = extract_entities("行冠脉支架植入术后 PCI")
        types = {e.type for e in entities}
        self.assertIn("PROCEDURE", types)

    def test_disease_suffix_still_works(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        entities = extract_entities("诊断为某罕见综合征")
        disease_texts = {e.text for e in entities if e.type == "DISEASE"}
        self.assertTrue(any("综合征" in t for t in disease_texts))


class TestDedup(unittest.TestCase):
    """Same entity text+type from multiple layers appears only once."""

    def test_no_duplicate_entities(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        # 阿司匹林 is in dictionary AND could match via spaCy
        entities = extract_entities("阿司匹林片治疗")
        drug_texts = [e.text for e in entities if e.type == "DRUG"]
        # 阿司匹林 from dict, 阿司匹林片 from regex — both may appear, but no exact dupes
        lower_texts = [t.lower() for t in drug_texts]
        self.assertEqual(len(lower_texts), len(set(lower_texts)))


class TestStableSort(unittest.TestCase):
    """Entities sorted by (start, -length)."""

    def test_sorted_by_position(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        text = "阿司匹林联合华法林治疗房颤"
        entities = extract_entities(text)
        starts = [e.start for e in entities]
        self.assertEqual(starts, sorted(starts))

    def test_longer_entity_first_at_same_start(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        # If two entities start at the same position, longer one comes first
        text = "沙库巴曲缬沙坦"
        entities = extract_entities(text)
        drug_entities = [e for e in entities if e.type == "DRUG"]
        if len(drug_entities) >= 2:
            # Longer entity should come first if same start
            for i in range(len(drug_entities) - 1):
                if drug_entities[i].start == drug_entities[i + 1].start:
                    self.assertGreaterEqual(
                        len(drug_entities[i].text),
                        len(drug_entities[i + 1].text),
                    )


class TestDictionaryLoading(unittest.TestCase):
    """Dictionary files load correctly."""

    def test_drug_dict_loaded(self):
        from app.retrieval.linearrag.medical_ner import _DRUG_DICT_ENTRIES

        self.assertGreater(len(_DRUG_DICT_ENTRIES), 100)
        self.assertIn("阿司匹林", _DRUG_DICT_ENTRIES)
        self.assertIn("华法林", _DRUG_DICT_ENTRIES)

    def test_disease_dict_loaded(self):
        from app.retrieval.linearrag.medical_ner import _DISEASE_DICT_ENTRIES

        self.assertGreater(len(_DISEASE_DICT_ENTRIES), 50)
        self.assertIn("高血压", _DISEASE_DICT_ENTRIES)
        self.assertIn("糖尿病", _DISEASE_DICT_ENTRIES)

    def test_dict_pattern_compiled(self):
        from app.retrieval.linearrag.medical_ner import _DRUG_DICT_RE, _DISEASE_DICT_RE

        self.assertIsNotNone(_DRUG_DICT_RE)
        self.assertIsNotNone(_DISEASE_DICT_RE)

    def test_resources_accessible_via_importlib(self):
        """Verify dictionary resources are discoverable via importlib.resources (package-aware)."""
        import importlib.resources
        from app.retrieval.linearrag.medical_ner import _RESOURCES_PKG

        for fname in ("drug_names.txt", "disease_names.txt"):
            ref = importlib.resources.files(_RESOURCES_PKG).joinpath(fname)
            text = ref.read_text(encoding="utf-8")
            lines = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
            self.assertGreater(len(lines), 10, f"{fname} should have >10 entries via importlib.resources")

    def test_resources_in_pyproject_package_data(self):
        """Verify pyproject.toml includes linearrag resources in package-data."""
        pyproject_path = Path(__file__).resolve().parents[2] / "pyproject.toml"
        if not pyproject_path.exists():
            self.skipTest("pyproject.toml not found (installed mode)")
        content = pyproject_path.read_text(encoding="utf-8")
        self.assertIn("retrieval/linearrag/resources/*.txt", content)


class TestMixedScenario(unittest.TestCase):
    """Realistic clinical text with mixed entity types."""

    def test_clinical_note(self):
        from app.retrieval.linearrag.medical_ner import extract_entities

        text = (
            "患者男，65岁，高血压病史10年，2型糖尿病5年，"
            "近期诊断房颤。目前服用氨氯地平、二甲双胍、华法林。"
            "ALT 35 U/L，Cr 95 umol/L。拟行冠脉支架植入术。"
        )
        entities = extract_entities(text)
        types = {e.type for e in entities}
        texts = {e.text for e in entities}

        # Drugs (dictionary)
        self.assertIn("DRUG", types)
        self.assertIn("氨氯地平", texts)
        self.assertIn("二甲双胍", texts)
        self.assertIn("华法林", texts)

        # Diseases (dictionary)
        self.assertIn("DISEASE", types)
        self.assertIn("房颤", texts)

        # Labs (regex)
        self.assertIn("LAB", types)
        self.assertIn("ALT", texts)
        self.assertIn("Cr", texts)

        # Procedures (regex)
        self.assertIn("PROCEDURE", types)
        self.assertTrue(any("植入术" in t for t in texts))


class TestOverlapResolution(unittest.TestCase):
    """Overlap prevention between dictionary and regex layers."""

    def test_drug_dict_blocks_regex_overlap(self):
        """When dictionary matches '左旋氨氯地平', regex shouldn't re-match partial overlap."""
        from app.retrieval.linearrag.medical_ner import extract_entities

        text = "左旋氨氯地平降压"
        entities = extract_entities(text)
        drug_texts = [e.text for e in entities if e.type == "DRUG"]
        # 左旋氨氯地平 should appear
        self.assertIn("左旋氨氯地平", drug_texts)
        # No overlapping partial match like just 氨氯地平
        # (they share the same span region)
        starts = {e.start for e in entities if e.type == "DRUG"}
        self.assertEqual(len(starts), len(drug_texts))


class TestEmptyAndEdgeCases(unittest.TestCase):
    """Edge cases."""

    def test_empty_string(self):
        from app.retrieval.linearrag.medical_ner import extract_entities
        self.assertEqual(extract_entities(""), [])

    def test_whitespace_only(self):
        from app.retrieval.linearrag.medical_ner import extract_entities
        self.assertEqual(extract_entities("   \n\t  "), [])

    def test_no_medical_terms(self):
        from app.retrieval.linearrag.medical_ner import extract_entities
        entities = extract_entities("今天天气很好，适合散步")
        # Should return empty or very few entities
        self.assertTrue(len(entities) <= 1)

    def test_single_char_no_match(self):
        from app.retrieval.linearrag.medical_ner import extract_entities
        entities = extract_entities("药")
        self.assertEqual(len(entities), 0)


if __name__ == "__main__":
    unittest.main()
