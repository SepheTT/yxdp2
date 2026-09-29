"""Literal item x time tables. No image interpretation or model-produced values."""
import re

NAMES = {'体温', '脉搏', '心率', '呼吸', '血压', '血氧饱和度', '入量', '出量',
         '大便次数', '尿量', '引流量', '总量', '体重', '身高'}
DAY_COUNTS = {'住院天数', '手术后天数'}
NUMBER = r'[<>≤≥]?[+-]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?'
NUMBERS = re.compile(NUMBER + r'(?:\s+' + NUMBER + r')*')
DATE = re.compile(r'(?:\d{4}[-./年])?\d{1,2}(?:[-./月]\d{1,2}日?)?')


def positioned(rows):
    """Keep one entry per actual cell; rowspans reserve space, never copy data."""
    occupied = {}
    output = []
    for r, row in enumerate(rows):
        col = 0
        placed = []
        for i, cell in enumerate(row):
            while occupied.get(col, -1) >= r:
                col += 1
            span = cell.get('col_span', 1)
            depth = cell.get('row_span', 1)
            valid = (type(span) is int and type(depth) is int and span > 0 and depth > 0)
            if not valid:
                return None
            if any(occupied.get(c, -1) >= r for c in range(col, col + span)):
                return None
            placed.append({**cell, 'row': r, 'index': i, 'left': col, 'right': col + span})
            for c in range(col, col + span):
                occupied[c] = r + depth - 1
            col += span
        output.append(placed)
    return output


def cells(rows):
    grid = positioned(rows)
    if not grid or len(grid) < 2:
        return None
    dates = grid[0]
    if not dates or dates[0]['text'].strip() != '日期':
        return None
    dates = [c for c in dates[1:] if c['text'].strip()]
    if not dates or not all(DATE.fullmatch(c['text'].strip()) for c in dates):
        return None
    hours = [c for c in grid[1] if re.fullmatch(r'\d{1,2}', c['text'].strip())]
    if not hours or any(c.get('col_span', 1) != 1 or not 0 <= int(c['text']) <= 23 for c in hours):
        return None
    cycle = [c['text'].strip() for c in hours[:dates[0]['col_span']]]
    if len(cycle) < 2 or len(set(cycle)) != len(cycle):
        return None
    if len(hours) != sum(c['col_span'] for c in dates):
        return None
    if any(c['col_span'] != len(cycle) for c in dates):
        return None
    if [c['text'].strip() for c in hours] != cycle * len(dates):
        return None
    if any(a['right'] != b['left'] for a, b in zip(hours, hours[1:])):
        return None
    aligned = (dates[0]['left'] == hours[0]['left'] and
               all(a['right'] == b['left'] for a, b in zip(dates, dates[1:])))
    output = []
    for row_index, row in enumerate(grid):
        # Explicit row names only. Axes and chart symbols are not measurements.
        # Day counters have a separate basic-info contract. Never infer a vital
        # name from a graph's numeric scale.
        labels = []
        prefixes = [c for previous in grid[:row_index + 1] for c in previous
                    if c['row'] + c.get('row_span', 1) > row_index]
        for cell in prefixes:
            if cell['left'] >= hours[0]['left']:
                continue
            match = re.fullmatch(r'\s*([^()（）]+?)(?:[（(]([^()（）]+)[)）])?\s*', cell['text'])
            if match and match[1].strip() in NAMES | DAY_COUNTS:
                labels.append((cell, match[1].strip(), match[2]))
        label = labels[-1] if labels else None
        for cell in row:
            entry = {**cell, 'fields': None, 'review': False, 'time_parts': []}
            raw = cell['text']
            if (cell['row'] <= 1 or not label or cell['left'] < hours[0]['left'] or
                    not raw.strip() or not NUMBERS.fullmatch(raw.strip())):
                output.append(entry)
                continue
            counter = label[1] in DAY_COUNTS
            fields = {'name': label[1], 'value': raw}
            if label[2]:
                fields['unit'] = label[2]
            entry['label'] = label[0]['text']
            entry['review'] = bool(cell.get('unrecognized') or cell.get('row_span', 1) != 1 or
                                   len(re.findall(NUMBER, raw)) > 1)
            day = [d for d in dates if d['left'] <= cell['left'] and cell['right'] <= d['right']]
            if aligned and len(day) == 1 and cell.get('row_span', 1) == 1:
                d = day[0]
                if cell['left'] == d['left'] and cell['right'] == d['right']:
                    entry['time_parts'] = [d['text']]
                elif cell['right'] == cell['left'] + 1 and not entry['review']:
                    hour = next((h for h in hours if h['left'] == cell['left']), None)
                    if hour:
                        entry['time_parts'] = [d['text'], hour['text']]
            if counter:
                counter_aligned = aligned
                shifted = False
                # Some native tables give the date label one fewer column than
                # the hour label. Accept only a complete daily row with exactly
                # the same ordered widths as all dates and the full hour axis.
                daily = [c for c in row if c['left'] >= label[0]['right']]
                if (not aligned and len(daily) == len(dates) and daily and
                        daily[0]['left'] == hours[0]['left'] and
                        daily[-1]['right'] == hours[-1]['right'] and
                        all(c['right']-c['left'] == d['right']-d['left'] and
                            c.get('row_span',1)==1 and not c.get('unrecognized')
                            for c,d in zip(daily,dates)) and
                        all(a['right']==b['left'] for a,b in zip(daily,daily[1:]))):
                    day = [d for c,d in zip(daily,dates) if c['index']==cell['index']]
                    counter_aligned = shifted = True
                # Day counts cover one whole date cell, never a chart tick or
                # an hourly measurement. Keep blanks and ambiguous spans empty.
                if (not counter_aligned or len(day) != 1 or
                        (not shifted and (cell['left'] != max(day[0]['left'], label[0]['right']) or
                                         cell['right'] != day[0]['right'])) or entry['review'] or
                        not re.fullmatch(r'\d+', raw.strip()) or label[2]):
                    output.append(entry)
                    continue
                fields['date'] = day[0]['text']
                entry['time_parts'] = [day[0]['text']]
                entry['review'] = shifted
                entry['fields'] = fields
                output.append(entry)
                continue
            if entry['time_parts']:
                fields['time'] = ' '.join(entry['time_parts'])
            else:
                entry['review'] = True
            entry['fields'] = fields
            output.append(entry)
    return output


def candidates(work):
    facts, outcomes = [], []
    for atom in work['atoms']:
        fields = atom['horizontal_fields']
        outcomes.append({'atom_id': atom['atom_id'], 'status': 'extracted' if fields else 'no_fact'})
        if fields:
            spans = dict(fields)
            if 'time' in spans:
                spans['time'] = atom['time_parts'][0]
            from app.services.patient_record_facts import shortest_excerpt
            excerpt = shortest_excerpt(atom['source_text'], list(spans.values()) + atom['time_parts'])
            if any(part not in excerpt for part in atom['time_parts']):
                excerpt = atom['source_text']
            facts.append({**{k: atom[k] for k in ('atom_id', 'unit_id', 'page_no', 'row_no')},
                          'dimension': 'basic_info' if fields['name'] in DAY_COUNTS else 'vital_sign', 'fields': fields, 'field_spans': spans,
                          'excerpt': excerpt, 'uncertain': atom['horizontal_review']})
    return {'facts': facts, 'outcomes': outcomes}


def validate(candidate, atom):
    """Also called on publication, with atoms rebuilt from the frozen snapshot."""
    expected_dimension = 'basic_info' if (atom['horizontal_fields'] or {}).get('name') in DAY_COUNTS else 'vital_sign'
    if (candidate['dimension'] != expected_dimension or not atom['horizontal_fields'] or
            candidate['fields'] != atom['horizontal_fields'] or candidate['additional_sources']):
        raise ValueError('FIELD_NOT_IN_EXCERPT')
    expected = dict(atom['horizontal_fields'])
    if 'time' in expected:
        expected['time'] = atom['time_parts'][0]
    if candidate['field_spans'] != expected:
        raise ValueError('FIELD_NOT_IN_EXCERPT')
    # Full value equality above prevents swapping/subsetting another cell's
    # number. Time/date must include the exact literal header, not digits made
    # adjacent by whitespace normalization in an unrelated part of the table.
    for part in atom['time_parts']:
        if part not in candidate['excerpt']:
            raise ValueError('FIELD_NOT_IN_EXCERPT')
