"""Conservative ink/transcription coverage hint; no OCR, models or clinical rules.

All pixel thresholds use a 1400px longest edge. Table rectangles are layout,
not proof of complete transcription: empty tables and a large line-count deficit
are checked separately. This is a warning heuristic, never a completeness gate.
"""
from __future__ import annotations

import math
from html.parser import HTMLParser
import re

import cv2
import numpy as np

VERSION = 'uncovered_content/2'
REASON = '本页可能有内容未识别，请查看原页'
MAX_EDGE = 1400


def render_coverage_image(page):
    import fitz
    scale = MAX_EDGE / max(page.rect.width, page.rect.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)


def _ink(image):
    h, w = image.shape[:2]
    if max(h, w) != MAX_EDGE:
        image = cv2.resize(image, (round(w*MAX_EDGE/max(h,w)), round(h*MAX_EDGE/max(h,w))),
                           interpolation=cv2.INTER_AREA)
    # max(channel) rejects colored seals as well as pale grey watermarks.
    dark = (image.max(axis=2) < 150).astype(np.uint8) if image.ndim == 3 else (image < 150).astype(np.uint8)
    h, w = dark.shape
    dark[:round(h*.035)] = 0
    dark[round(h*.955):] = 0
    dark[:, :round(w*.035)] = 0
    dark[:, round(w*.965):] = 0
    for shape in ((35, 1), (1, 35)):
        lines = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
        dark[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0] = 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(dark, 8)
    keep = np.zeros(count, np.uint8)
    for i, (_, _, bw, bh, area) in enumerate(stats[1:], 1):
        if 3 <= bw <= 45 and 4 <= bh <= 40 and area >= 8 and max(bw/bh, bh/bw) < 6:
            keep[i] = 1
    return keep[labels]


def _row_count(mask):
    if not mask.size:
        return 0
    bands = (mask.sum(axis=1) >= 15).astype(np.uint8)[:, None]
    bands = cv2.morphologyEx(bands, cv2.MORPH_CLOSE, np.ones((3, 1), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(bands, 8)
    rows = 0
    for _, top, _, height, _ in stats[1:]:
        if height < 4:
            continue
        ink = mask[top:top+height]
        if ink.sum() < 100:
            continue
        # A remnant of a ruled line can make a projection band, but it does
        # not contain several separate, glyph-sized strokes.
        _, _, strokes, _ = cv2.connectedComponentsWithStats(ink, 8)
        if np.count_nonzero(strokes[1:, cv2.CC_STAT_AREA] >= 8) >= 3:
            rows += 1
    return rows


def _table_rows(mask):
    # The page may be portrait while the form and its writing are sideways.
    # A real line of writing must survive in its own direction; the other
    # projection splits its glyphs into many spurious bands.
    horizontal = _row_count(mask)
    sideways = _row_count(mask.T)
    return min(horizontal, sideways), sideways < horizontal


def _has_dense_grid(image, box):
    x, y, right, bottom = box
    patch = image[y:bottom, x:right]
    dark = (patch.max(axis=2) < 150).astype(np.uint8) if patch.ndim == 3 else (patch < 150).astype(np.uint8)
    counts = []
    for shape, axis in (((1, 35), cv2.CC_STAT_WIDTH), ((35, 1), cv2.CC_STAT_HEIGHT)):
        lines = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
        _, _, stats, _ = cv2.connectedComponentsWithStats(lines, 8)
        counts.append(np.count_nonzero(stats[1:, axis] >= 100))
    return all(count >= 5 for count in counts)


def _box(block, geometry, w, h):
    box = block.get('visual_bbox')
    if box is None and block.get('bbox') is not None:
        import fitz
        try:
            box = list(fitz.Rect(block['bbox']) * fitz.Matrix(geometry['rotation_matrix']))
        except (KeyError, TypeError, ValueError):
            return None
    if not isinstance(box, (tuple, list)) or len(box) != 4:
        return None
    dw, dh = geometry.get('display_width', 0), geometry.get('display_height', 0)
    if not dw or not dh or not all(type(v) in (int, float) and math.isfinite(v) for v in box):
        return None
    if not (0 <= box[0] < box[2] <= dw and 0 <= box[1] < box[3] <= dh):
        return None
    return [round(v*(w if i % 2 == 0 else h)/(dw if i % 2 == 0 else dh)) for i,v in enumerate(box)]


class _TableCells(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        elif tag in ('td', 'th'):
            self.cell = ''

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(self.cell)
            self.cell = None
        elif tag == 'tr':
            self.rows.append(self.row)


def _transcript_rows(block):
    # Account for wrapping, including long lists inside narrow table cells.
    count = lambda text: len(re.findall(r'\w', text))
    rows = sum(math.ceil(count(line)/40) for line in (block.get('text') or '').splitlines())
    content = (block.get('raw') or {}).get('content')
    html = content.get('html', '') if isinstance(content, dict) else ''
    if html:
        parser = _TableCells()
        parser.feed(html)
        cell_rows = sum(max((math.ceil(count(cell)/max(8, 40/max(1,len(row))))
                             for cell in row), default=0) for row in parser.rows)
        rows = max(rows, cell_rows)
    return rows


def coverage_signal(image, transcript):
    mask = _ink(image)
    h, w = mask.shape
    if image.shape[:2] != (h, w):
        image = cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA)
    uncovered = mask.copy()
    geometry = transcript['geometry']
    regions, table_checks = [], []
    def region(box, basis):
        x, y, r, d = box
        return {'visual_bbox': [round(x/w*geometry['display_width'], 3),
                round(y/h*geometry['display_height'], 3),
                round(r/w*geometry['display_width'], 3),
                round(d/h*geometry['display_height'], 3)],
                'coordinate_space': 'pymupdf_display_points', 'basis': basis}
    selected = transcript.get('selected_source')
    blocks = [b for b in transcript.get('blocks', []) if b.get('source') == selected]
    # Native tables can cover handwritten signatures omitted by the text layer.
    # OCR tables are already represented by their layout blocks (including empty ones).
    if selected == 'text_layer':
        blocks += [dict(t, text='native table') for t in transcript.get('tables', []) if t.get('source') == selected]
    for block in blocks:
        box = _box(block, geometry, w, h)
        if box is None:
            continue
        x, y, r, d = box
        text = block.get('text') or ''
        if block.get('type') == 'table' and selected == 'ocr':
            ink = int(mask[y:d, x:r].sum())
            rows, sideways = _table_rows(mask[y:d, x:r])
            text_rows = _transcript_rows(block)
            empty = not text.strip() and ink >= 2000 and rows >= 3
            # Sideways nursing forms place writing in many short cells. Their
            # serialized OCR text is a weak line-count proxy, so require a
            # much larger deficit than on an upright chart.
            ratio, margin = (2, 8) if sideways else (1.25, 2)
            deficit = (ink >= 5000 and rows >= 12 and _has_dense_grid(image, box)
                       and rows > max(ratio*text_rows, text_rows+margin))
            table_checks.append({'visual_rows': rows, 'transcript_rows': text_rows, 'ink_pixels': ink,
                                 'empty': empty, 'line_deficit': deficit})
            if empty or deficit:
                regions.append(region(box, 'empty_table' if empty else 'table_line_deficit'))
        if text.strip():
            uncovered[max(0,y-3):min(h,d+3), max(0,x-3):min(w,r+3)] = 0
    # Require several broad text-like lines, not scattered signatures, seals or
    # one clipped header. Test both orientations for sideways scanned records.
    line_candidates = []
    for sideways in (False, True):
        m = uncovered.T.copy() if sideways else uncovered
        _, _, stats, _ = cv2.connectedComponentsWithStats(
            cv2.dilate(m, np.ones((3, 35), np.uint8)), 8)
        lines = []
        for x,y,bw,bh,_ in stats[1:]:
            ink = int(m[y:y+bh, x:x+bw].sum())
            if bw >= m.shape[1]*.18 and 5 <= bh <= m.shape[0]*.045 and ink >= 100:
                box = [int(y),int(x),int(y+bh),int(x+bw)] if sideways else [int(x),int(y),int(x+bw),int(y+bh)]
                lines.append((box, ink))
        if len(lines) >= 5 and sum(ink for _, ink in lines) >= 2000:
            line_candidates = lines
            break
    regions.extend(region(box, 'outside_transcript') for box, _ in line_candidates)
    return {'code': 'uncovered_content', 'triggered': bool(regions), 'severity': 'review',
            'affects_grade': True, 'reason': REASON, 'rule_version': VERSION,
            'value': {'regions': regions, 'table_checks': table_checks,
                      'uncovered_ink_pixels': int(uncovered.sum()), 'outside_lines': len(line_candidates)}}


def apply_coverage_grade(grade, reasons, signals, signal):
    """Idempotent append; never upgrade an existing warning/failure."""
    signals = [s for s in signals if s['code'] != 'uncovered_content'] + [signal]
    reasons = [r for r in reasons if r != REASON]
    if signal['triggered']:
        reasons.append(REASON)
        if grade in ('较可靠', '疑似空白', None):
            grade = '需核对'
    return grade, reasons, signals
