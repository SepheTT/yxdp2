"""Exact strength comparisons shared by confirmed cards and label packages."""
import unittest
from decimal import Decimal, localcontext

from app.services.label_specification import normalize_specification, specifications_match


# (request, printed label). Also exercised through both selectors.
EQUIVALENT = [
    ('10mg', '10毫克'), ('250mg', '0.25g'), ('1000mg', '1克'),
    ('500μg', '0.5mg'), ('500mcg', '500微克'), ('500ug', '500μg'),
    ('500µg', '0.5毫克'), ('0.3g', '每粒装0.3g(相当于饮片1.90g)'),
    ('40mg', '每粒重0.04g'), ('250mg', '0.25g（按C16H17N3O4S计）'),
    ('10mg', '每片含10毫克。'), ('10mg', '每支10毫克；'),
    ('10mL', '每瓶10毫升'), ('1000ml', '1L'), ('1升', '1000mL'),
    ('25mg', '5ml：25mg'), ('5ml:25mg', '5毫升：0.025克'),
    ('25mg/5ml', '5ml:25mg'), ('2ml', '2ml/支'),
    ('100IU', '100单位'), ('100U', '100国际单位'), ('100单位', '100u'),
    ('100IU', '1ml:100U'),
    ('50mg', '(1)5ml：25mg(2)10ml：50mg'),
    (['25mg', '50mg'], '（1）5ml：25mg（2）10ml：50mg'),
    ('(1)5ml:25mg(2)10ml:50mg', ['5ml:25mg', '10ml:50mg']),
    ('10 mg（以名称计）', '10mg*7片'), ('1克', '1g×2'),
    (' 未知 ＡＢＣ ', '未知abc'),  # Unsupported: original norm equality only.
    ('5%', '5%'), ('10mg(特殊规格)', '10mg（特殊规格）'),
]
DIFFERENT = [
    ('5mg', '25mg'), ('0.3g', '0.03g'), ('10mg', '11毫克'),
    ('25mg', '5ml:50mg'), ('50mg', '5ml:25mg'),
    ('5ml:25mg', '10ml:50mg'),  # Same concentration, different total/volume.
    ('5ml:25mg', ['5ml:50mg', '10ml:25mg']),  # No cross-alternative mixing.
    (['25mg', '50mg'], '5ml:25mg'),
    ('(1)5ml:25mg(2)10ml:50mg', '5ml:25mg'),
    ('500mcg', '500mg'), ('10ml', '10mg'), ('100IU', '100mg'),
    ('100U', '101单位'), ('1IU', '1000U'),
    ('1.90g', '每粒装0.3g(相当于饮片1.90g)'),
    ('0.25g', '0.5g（按C16H17N3O4S计）'),
    ('10mg', '10mg(另一成分5mg)'), ('10mg', '10mg(未知)'),
    ('10mg', '约10mg'), ('10mg', '10mg-20mg'), ('10mg', '10mg+5mg'),
    ('10mg', '10mg/20mg'), ('5mg', '0.5%'), ('5%', '25%'),
    ('10mg', '10mg*未知'), ('10mg', '(1)10mg(2)未知'),
    ('未知A', '未知B'), ('10mg', '10mg(按名称计'),
    ('0.12345678901234567890123456789g', '123.45678901234567890123456788mg'),
]


class SpecificationTests(unittest.TestCase):
    def test_equivalent_and_different(self):
        for expected, cases in ((True, EQUIVALENT), (False, DIFFERENT)):
            for request, stored in cases:
                with self.subTest(request=request, stored=stored):
                    self.assertEqual(specifications_match(request, stored), expected)

    def test_parser_retains_dimensions_and_separate_alternatives(self):
        self.assertEqual(normalize_specification('(1)5ml:25mg(2)10ml:50mg'), (
            frozenset({('volume', Decimal('5')), ('mass', Decimal('25000'))}),
            frozenset({('volume', Decimal('10')), ('mass', Decimal('50000'))})))
        for value in ('未知', '10mg(未知)', '10mg*未知', '10mg/20mg', '5%'):
            with self.subTest(value=value):
                self.assertIsNone(normalize_specification(value))

    def test_decimal_conversion_does_not_round_with_context(self):
        with localcontext() as context:
            context.prec = 4
            self.assertTrue(specifications_match('0.12345678901234567890123456789g',
                                                 '123.45678901234567890123456789mg'))
            self.assertFalse(specifications_match('0.12345678901234567890123456789g',
                                                  '123.45678901234567890123456788mg'))

    def test_no_requested_strength_is_unconstrained(self):
        self.assertTrue(specifications_match(None, ['10mg']))
        self.assertTrue(specifications_match([], []))
        self.assertFalse(specifications_match('10mg', []))
