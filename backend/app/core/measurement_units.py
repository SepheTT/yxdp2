"""Spelling of units used by literal text checks."""
import unicodedata


UNIT_SYNONYMS = {
    'mg': ('mg', '毫克'), 'g': ('g', '克'), 'kg': ('kg', '千克', '公斤'),
    'ug': ('ug', 'μg', 'µg', 'mcg', '微克'), 'ng': ('ng', '纳克'),
    'l': ('l', '升'), 'ml': ('ml', '毫升'), 'dl': ('dl', '分升'),
    'ul': ('ul', 'μl', 'µl', '微升'),
    'mmol': ('mmol', '毫摩尔'), 'umol': ('umol', 'μmol', 'µmol', '微摩尔'),
    'mol': ('mol', '摩尔'), 'meq': ('meq', '毫当量'), 'iu': ('iu', '国际单位'), 'u': ('u', '单位'),
    'h': ('h', 'hr', 'hrs', '小时'), 'min': ('min', '分钟'),
    's': ('s', 'sec', '秒'), 'd': ('d', 'day', 'days', '天', '日'),
    'week': ('week', 'weeks', '周'), 'month': ('month', 'months', '个月'),
    '%': ('%', '％'), 'mmhg': ('mmhg', '毫米汞柱'), 'kpa': ('kpa', '千帕'),
    '℃': ('℃', '°c', '摄氏度'), 'bpm': ('bpm', '次/分', '次/分钟'),
    'cm': ('cm', '厘米'), 'mm': ('mm', '毫米'), 'm': ('m', '米'),
    '片': ('片',), '粒': ('粒',), '支': ('支',), '滴': ('滴',), '次': ('次',),
}

_SAFE_UNIT_CASES = frozenset(('L', 'mL', 'dL', 'uL', 'μL', 'mmHg', 'kPa', 'IU', 'U', '°C'))
LITERAL_UNIT_SPELLINGS = _SAFE_UNIT_CASES | frozenset(unicodedata.normalize('NFKC', x)
    for aliases in UNIT_SYNONYMS.values() for x in aliases)
