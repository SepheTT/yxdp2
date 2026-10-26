"""Comparison-only label strengths; never rewrite source identity or evidence.

Each alternative is a set of exact (dimension, Decimal amount) pairs. A volume
and total amount describe a concentration without discarding either operand:
equal ratios alone do not identify the same product strength.
"""
from decimal import Decimal
import re

from app.services.patient_record_medication_vocabulary import normalize_width


def _norm(value):
    # Same fallback as label_catalog.norm; no partial extraction on failure.
    return re.sub(r'\s+', '', normalize_width(value)).casefold()


_UNITS = {
    **dict.fromkeys(('克', 'g'), ('mass', 6)),
    **dict.fromkeys(('毫克', 'mg'), ('mass', 3)),
    **dict.fromkeys(('微克', 'μg', 'ug', 'mcg'), ('mass', 0)),
    **dict.fromkeys(('升', 'l'), ('volume', 3)),
    **dict.fromkeys(('毫升', 'ml'), ('volume', 0)),
    # Written activity units only: no potency or mass conversion is inferred.
    **dict.fromkeys(('国际单位', '单位', 'iu', 'u'), ('activity', 0)),
}
_AMOUNT = re.compile(r'([0-9]+(?:\.[0-9]+)?|\.[0-9]+)('
                     + '|'.join(map(re.escape, _UNITS)) + r')')
_CONTAINER = r'(?:粒|片|支|瓶|袋|丸|揿|包)'
_NOTE = re.compile(r'\((?:按[^()]+计|以[^()]+计|相当于饮片[^()]+)\)')
_NUMBERING = re.compile(r'\([0-9]+\)')


def normalize_specification(value):
    """Return alternatives of dose amounts, or None for an unsupported string.

    Only the recognized grammar is consumed. Unknown qualifiers, percentages,
    ranges, ingredients and unbalanced parentheses must use literal fallback.
    """
    text = _norm(value)
    text = _NOTE.sub('', text)
    if _NUMBERING.match(text):
        parts = _NUMBERING.split(text)[1:]
    else:
        parts = [text]
    alternatives = []
    for part in parts:
        part = part.rstrip('。.;；,，')
        part = re.sub(r'^每' + _CONTAINER + r'(?:装|重|含有|含)?', '', part)
        part = re.sub(r'/' + _CONTAINER + r'$', '', part)
        # Preserve the existing package-count convention, but only for a fully
        # recognized count suffix (never truncate arbitrary trailing content).
        part = re.sub(r'[*×][0-9]+(?:' + _CONTAINER + r')?$', '', part)
        amounts = []
        for component in re.split(r'[:/]', part):
            match = _AMOUNT.fullmatch(component)
            if not match:
                return None
            dimension, power = _UNITS[match[2]]
            number = Decimal(match[1]).as_tuple()
            # A power-of-ten unit shift without Decimal context rounding.
            amount = Decimal((number.sign, number.digits, number.exponent + power))
            amounts.append((dimension, amount))
        if len(amounts) > 2 or (len(amounts) == 2 and
                {dimension for dimension, _ in amounts} not in (
                    {'volume', 'mass'}, {'volume', 'activity'})):
            return None
        alternatives.append(frozenset(amounts))
    return tuple(alternatives)


def specifications_match(requested, available):
    """Every requested alternative must match within one available alternative.

    A lone total (25mg) can select 5ml:25mg. A compound request must match both
    operands of one specification, never pieces of two different alternatives.
    Unsupported strings compare with the unchanged catalog string norm.
    """
    requested = requested if isinstance(requested, (list, tuple)) else [requested] if requested else []
    available = available if isinstance(available, (list, tuple)) else [available] if available else []
    candidates = [(value, normalize_specification(value)) for value in available]
    for value in requested:
        parsed = normalize_specification(value)
        if parsed is None:
            if not any(_norm(value) == _norm(raw) for raw, _ in candidates):
                return False
        elif not all(any(
                any(amounts <= candidate for candidate in normalized) if normalized is not None
                else _norm(value) == _norm(raw)
                for raw, normalized in candidates) for amounts in parsed):
            return False
    return True
