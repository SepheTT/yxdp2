"""Host arithmetic over delivered values (decision N "computation" block).

The model cites these numbers instead of computing them: L7 reports got durations
wrong (66 h written as 42 h) and mg/kg sums are the same kind of risk. Only plain
arithmetic over the record's own values; no clinical thresholds or judgements.
"""
import re
from app.services.terminology_vocabulary import project_per_day
from datetime import datetime
from decimal import Decimal

FREQ_PER_DAY = {'qd': 1, 'bid': 2, 'tid': 3, 'qid': 4, 'q12h': 2, 'q8h': 3, 'q6h': 4, 'q4h': 6, 'qn': 1}
MASS_TO_MG = {'g': 1000.0, 'mg': 1.0, 'ug': 0.001, 'μg': 0.001, 'µg': 0.001, 'mcg': 0.001}
NOTE = 'computed 是系统按本次原文数值算好的时长和每公斤剂量，直接引用，不要自己重算。'

# These are literal date families present in local record originals. The
# internal leap-year anchor is only a coordinate for yearless arithmetic; it
# must never become a record year or bypass time_difference's ambiguity checks.
_DATE_FAMILIES = [
    (r'(?P<year>[0-9]{4})' + re.escape(sep) + r'(?P<month>[0-9]{1,2})' +
     re.escape(sep) + r'(?P<day>[0-9]{1,2})', f'YYYY{sep}MM{sep}DD', True)
    for sep in ('-', '/', '.')
] + [
    (r'(?P<year>[0-9]{4})年(?P<month>[0-9]{1,2})月(?P<day>[0-9]{1,2})日', 'YYYY年M月D日', True),
    (r'(?P<month>[0-9]{1,2})-(?P<day>[0-9]{1,2})', 'MM-DD', False),
    (r'(?P<month>[0-9]{1,2})/(?P<day>[0-9]{1,2})', 'MM/DD', False),
    (r'(?P<month>[0-9]{1,2})月(?P<day>[0-9]{1,2})日', 'M月D日', False),
]
_DATE_PATTERNS = [
    (re.compile(date + r'(?:\s*(?P<hour>[0-9]{1,2}):(?P<minute>[0-9]{2})' +
                (r'(?::(?P<second>[0-9]{2}))?' if has_year else '') + r')?'), shape, has_year)
    for date, shape, has_year in _DATE_FAMILIES
]


def _date_literal(value):
    text = str(value or '').strip()
    for pattern, shape, has_year in _DATE_PATTERNS:
        match = pattern.fullmatch(text)
        if match:
            return match.groupdict(), shape, has_year
    return None


def datetime_written_in(value, excerpt):
    """Whether a date/time input appears as written in the cited original.

    Printed orders often glue the stop date to its clock ("08-1808:30") or
    space them differently, so the date and clock may be joined by any or no
    whitespace, and a date alone may run straight into its clock. Digits are
    never borrowed: "08-1" does not match inside "08-18".
    """
    text = str(value or '').strip()
    split = re.fullmatch(r'(.*?\S)\s*([0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)', text) if _date_literal(text) else None
    if split:
        body, right = re.escape(split.group(1)) + r'\s*' + re.escape(split.group(2)), r'(?![0-9:])'
    else:
        body, right = re.escape(text), r'(?:(?![0-9])|(?=[0-9]{1,2}:[0-9]{2}))'
    return bool(text) and re.search(r'(?<![a-zA-Z0-9.])' + body + right, excerpt) is not None


def time_value_format(value):
    """Trace only fixed format labels, never any part of the literal value."""
    literal = _date_literal(value)
    if literal:
        parts, shape, _ = literal
        return shape + (' HH:MM' + (':SS' if parts.get('second') is not None else '')
                        if parts.get('hour') is not None else '')
    if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}.*', str(value or '').strip()):
        # Existing ISO spellings (including offsets) remain supported. Do not
        # echo their suffix, even when the supplied value is malformed.
        return 'ISO datetime'
    return 'number' if isinstance(value, (int, float)) else 'other'


def _time(value, *, allow_yearless=False):
    text = str(value or '').strip()
    literal = _date_literal(value)
    if literal:
        parts, _, has_year = literal
        if not has_year and not allow_yearless:
            return None
        try:
            return datetime(int(parts['year']) if has_year else 2000,
                int(parts['month']), int(parts['day']), int(parts.get('hour') or 0),
                int(parts.get('minute') or 0), int(parts.get('second') or 0))
        except ValueError:
            return None
    if re.match(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}', text):
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            pass
    return None


def calculation_display(value, unit, *, crossed_date_days=None):
    """One citation spelling: decimal half-even, hours 1dp, days int/1dp.

    Other arithmetic uses 2dp. Raw values remain for audit, never an extra
    rounded alternative. A calendar span is a date difference, not dosing days.
    """
    number = Decimal(str(value))
    if unit in ('小时', 'h'):
        text = f'{number:.1f} 小时'
        if crossed_date_days is not None:
            text += f'（跨 {crossed_date_days} 个日期）'
        return text
    if unit in ('天', 'd'):
        return f'{int(number) if number == number.to_integral_value() else format(number, ".1f")} 天'
    return f'{number:.2f} {unit}'


def time_difference(start, stop, *, allow_negative=False):
    """Shared arithmetic, preserving written precision; never infer midnight."""
    literals = [_date_literal(v) for v in (start, stop)]
    yearless = [literal is not None and not literal[2] for literal in literals]
    first, last = _time(start, allow_yearless=True), _time(stop, allow_yearless=True)
    if first is None or last is None:
        raise ValueError('日期或时刻格式无法核对')
    if yearless[0] != yearless[1]:
        raise ValueError('起止一个有年份一个没有，需人工核对')
    date_only = [literal is not None and literal[0].get('hour') is None for literal in literals]
    if date_only[0] != date_only[1]:
        raise ValueError('起止精度不一致，不能把日期当零点时刻')
    if all(yearless):
        first_md, last_md = (first.month, first.day), (last.month, last.day)
        if last_md < first_md:
            raise ValueError('原文无年份，可能跨年，需人工核对年份')
        if first_md == (2, 29) or last_md == (2, 29) or first_md <= (2, 28) and last_md >= (3, 1):
            raise ValueError('原文无年份，区间跨 2 月底，需人工核对年份')
    if (first.tzinfo is None) != (last.tzinfo is None):
        raise ValueError('起止时区不一致')
    if last < first and not allow_negative:
        raise ValueError('停止早于开始')
    days = (last.date() - first.date()).days
    if all(date_only):
        display = calculation_display(days, '天')
        return dict(value=days, unit='天', granularity='date', crossed_date_days=days,
                    display=display,
                    formula=f'{stop} - {start}',
                    text=f'日期差 {display}（不含首日，不按含首尾日计数）')
    hours = (last - first).total_seconds() / 3600
    display = calculation_display(hours, '小时', crossed_date_days=days)
    return dict(value=hours, unit='小时', granularity='datetime', crossed_date_days=days,
                display=display,
                formula=f'({stop} - {start}) / 3600秒',
                text=f'时刻差 {display}（跨日期数仅日期差，不含首日）')


def _weight(materials):
    for material in materials:
        if material['block_id'] != 'record.basics':
            continue
        for item in material['items']:
            fields = item.get('fields') or {}
            if '体重' in str(fields.get('name') or ''):
                match = re.search(r'([0-9]+(?:\.[0-9]+)?)\s*(?:kg|公斤|千克)', str(fields.get('value') or ''), re.I)
                if match and float(match.group(1)) > 0:
                    return float(match.group(1))
    return None


def _core(name):
    return re.sub(r'[（(][^）)]*[）)]', '', str(name or '')).strip()


def _hours(hours):
    return f'{hours:.1f} 小时（约 {hours / 24:.1f} 天）'


def add_computations(materials):
    """Annotate delivered medication items in place; return the computed texts."""
    meds = next((m for m in materials if m['block_id'] == 'record.medications'), None)
    if not meds:
        return []
    weight = _weight(materials)
    spans = {}
    for item in meds['items']:
        start, stop = _time(item.get('start_time')), _time(item.get('stop_time'))
        if start:
            spans.setdefault(_core(item.get('name')), []).append((start, stop))
    texts = []
    for item in meds['items']:
        computed = {}
        start, stop = _time(item.get('start_time')), _time(item.get('stop_time'))
        if start and stop and stop >= start:
            computed['duration'] = '本条医嘱 ' + _hours((stop - start).total_seconds() / 3600)
        same = spans.get(_core(item.get('name')), [])
        stops = [s for _, s in same if s]
        if len(same) > 1 and stops:
            first, last = min(s for s, _ in same), max(stops)
            if last >= first:
                computed['same_drug_span'] = '同名药首次开始至最后停止 ' + _hours((last - first).total_seconds() / 3600)
        unit = str(item.get('unit') or '').strip().lower()
        try:
            dose = float(str(item.get('dose') or '').strip())
        except ValueError:
            dose = None
        if weight and dose and unit in MASS_TO_MG:
            per_kg = dose * MASS_TO_MG[unit] / weight
            computed['dose_per_kg'] = f'单次 {per_kg:.2f} mg/kg（体重 {weight:g} kg）'
            if (item.get('terminology_ref') or {}).get('mode', 'legacy') == 'legacy':
                per_day = FREQ_PER_DAY.get(str(item.get('frequency') or '').strip().lower())
            else:
                match = (item.get('terminology') or {}).get('frequency')
                timing = (match or {}).get('timing') or {}
                # Retain this consumer's nightly support; morning/bedtime are
                # recognized vocabulary events, not newly supported arithmetic.
                supported_event = timing.get('kind') != 'daily_event' or timing.get('event') == 'night'
                projection = project_per_day(match) if match and supported_event else {}
                per_day = float(projection['doses_per_day']) if projection.get('status') == 'computed' else None
            if per_day:
                computed['daily_per_kg'] = f'每日 {per_kg * per_day:.2f} mg/kg'
        if computed:
            item['computed'] = computed
            texts.extend(computed.values())
    if texts:
        meds['computed_note'] = NOTE
    return texts
