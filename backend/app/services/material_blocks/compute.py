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


def _time(value):
    text = str(value or '').strip()
    for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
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
    first, last = _time(start), _time(stop)
    if first is None or last is None:
        raise ValueError('日期或时刻格式无法核对')
    date_only = [bool(re.fullmatch(r'\d{4}-\d{1,2}-\d{1,2}', str(v))) for v in (start, stop)]
    if date_only[0] != date_only[1]:
        raise ValueError('起止精度不一致，不能把日期当零点时刻')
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
