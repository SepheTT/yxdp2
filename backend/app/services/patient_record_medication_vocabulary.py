"""Reviewable Chinese order-writing tokens, not drug aliases or route codes.

Sources and boundaries are documented in evaluation/medication/PROTOCOL.md.
Keep the written value: e.g. 管路冲洗 does not imply intravenous administration.
"""
import re

ROUTE_WORDS = (
    '静脉滴注', '静脉注射', '肌内注射', '皮下注射', '瘤体内注射', '穴位注射',
    '管路冲洗', '局部应用', '喷口腔', '涂患处', '静滴', '静注', '静点',
    '口服', '外用', '吸入', '泵入',
)
ROUTE = r'(?:iv\s*drip|' + '|'.join(map(re.escape, ROUTE_WORDS)) + r'|iv|im|po|ih|sc)'
FREQ = r'(?:术前\s*\d+\s*(?:min|分钟|h|小时)|术前|术中|qd|bid|tid|qid|qod|qn|prn|st|q\d+h)'
DOSAGE_FORM_SUFFIXES = (
    '注射液', '注射剂', '片', '胶囊', '颗粒', '口服液', '口服溶液', '混悬液',
    '乳膏', '软膏', '气雾剂', '栓', '滴眼液', '溶液', '滴剂', '散剂', '散',
)


def normalize_width(text):
    """One-character width mappings only; no Unicode compatibility folding.

    In particular, do not fold circled numbers, Roman numerals, units, drug
    variants or kana. Length is preserved so original source offsets remain valid.
    """
    punctuation = {'\u3000': ' ', '\u00a0': ' ', '｡': '。', '｢': '「', '｣': '」', '､': '、'}
    return ''.join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else punctuation.get(c, c)
                   for c in str(text or ''))


def is_product_name_qualifier(value):
    """Recognize formulation/number qualifiers, never brand/manufacturer aliases.

    The existing drug_names/drug_aliases resources contain 白蛋白结合型,
    冻干型, (II), (9AA), (18AA-V-SF). Preserve these structural classes,
    rather than enumerating individual drugs. Unknown annotations stay opaque.
    Width mapping deliberately does not merge distinct Unicode Roman symbols.
    A bare strength such as (0.25g) stays a note: strengths compare separately.
    """
    value = re.sub(r'\s+', '', normalize_width(value))
    return bool(re.fullmatch(
        r'(?:[\u4e00-\u9fff]+型|脂质体|微球|微乳|肠溶|缓释|控释|'
        r'[IVXLCDM]+|[Ⅰ-Ⅻⅰ-ⅻ]+|'
        r'(?=[A-Za-z0-9Ⅰ-Ⅻⅰ-ⅻ-]*\d)(?=[A-Za-z0-9Ⅰ-Ⅻⅰ-ⅻ-]*[A-Za-zⅠ-Ⅻⅰ-ⅻ])'
        r'[A-Za-z0-9Ⅰ-Ⅻⅰ-ⅻ]+(?:-[A-Za-z0-9Ⅰ-Ⅻⅰ-ⅻ]+)*)', value))


def strip_name_notes(name):
    """Strip balanced terminal annotations, preserving product-name qualifiers.

    Procurement, manufacturer, brand and purpose notes are opaque annotations.
    Width is normalized before matching, including mixed-width pairs. Original
    notes are retained. No note becomes an alias; internal/unclosed brackets stay.
    The caller still needs exact catalog or complete row grammar evidence.
    """
    base, notes = name.strip(), []
    while True:
        match = re.search(r'\(([^()]+)\)\s*$', normalize_width(base))
        if not match or not base[:match.start()].strip():
            break
        if is_product_name_qualifier(match.group(1)):
            break
        notes.insert(0, base[match.start():match.end()].strip())
        base = base[:match.start()].rstrip()
    return normalize_width(base), notes
