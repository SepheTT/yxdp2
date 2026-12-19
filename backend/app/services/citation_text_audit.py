"""Bounded native PDF glyph and geometry audit."""
from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

from app.parsing.text_layer_audit import _font_text_unmappable
from app.services.document_page_text_repair_service import _open_pdf


def page_geometry(page):
    return {'width': page.rect.width, 'height': page.rect.height, 'rotation': page.rotation,
            'cropbox': list(page.cropbox), 'cropbox_size': [page.cropbox.width, page.cropbox.height],
            'pdf_view': [page.cropbox.x0, page.mediabox.y1 - page.cropbox.y1,
                         page.cropbox.x1, page.mediabox.y1 - page.cropbox.y0]}


def _normalized_box(page, bounds):
    import fitz

    rect = fitz.Rect(bounds) * page.rotation_matrix
    return [round(v * 1000 / dim, 3) for v, dim in zip(rect, (page.rect.width, page.rect.height) * 2)]


def page_image_bboxes(page):
    return [_normalized_box(page, item['bbox']) for item in page.get_image_info()]


def geometry_page(page):
    result = {'geometry': page_geometry(page)}
    try:
        result['image_bboxes'] = page_image_bboxes(page)
    except (RuntimeError, ValueError):
        # The verified page frame remains usable even when image inspection fails.
        pass
    return result


def audit_page(pdf, page_no):
    import fitz

    page = pdf[page_no - 1]
    visible = []
    previous = {}
    traces = {}
    hidden = bad = duplicates = unresolved = 0

    def box(bounds):
        return _normalized_box(page, bounds)

    def coverage(a, b, margin=0):
        w = max(0, min(a[2], b[2]+margin)-max(a[0], b[0]-margin))
        h = max(0, min(a[3], b[3]+margin)-max(a[1], b[1]-margin))
        return w*h/max(.001, (a[2]-a[0])*(a[3]-a[1]))

    for span in page.get_texttrace():
        traces[span['seqno']] = span
        for code, glyph, origin, bounds in span['chars']:
            char = chr(code) if 0 <= code <= 0x10ffff else '\ufffd'
            if char.isspace():
                continue
            if (span['type'] not in (0, 1) or span['opacity'] <= .01
                    or all(v == 1 for v in span['color'])):
                hidden += 1
                continue
            bounds = box(bounds)
            key = (char, glyph, tuple(bounds))
            sequence = span['seqno']
            prior = previous.get(key)
            if prior == (0, sequence-1) and span['type'] == 1:
                continue
            duplicates += int(prior is not None)
            previous[key] = (span['type'], sequence)
            bad += int(char == '\ufffd' or unicodedata.category(char) in ('Co', 'Cs', 'Cc', 'Cn') or glyph <= 0)
            visible.append((char, bounds, sequence, origin))
    bad_fonts = [font[3] for font in page.get_fonts(full=True)
                 if _font_text_unmappable(pdf, font[0], font[2], font[5])]
    images = page_image_bboxes(page)
    # An unexplained drawing is sufficient to require review. This also
    # conservatively handles overlaid vector text and filled redactions.
    paint = page.get_bboxlog()
    drawings = {d['seqno']: d for d in page.get_drawings()}
    def harmless_rule(sequence, kind, bounds):
        drawing = drawings.get(sequence)
        if kind != 'fill-path' or not drawing or len(drawing['items']) != 1 or drawing['items'][0][0] != 're':
            return False
        rect = fitz.Rect(bounds)
        if min(rect.width, rect.height) > 1:
            return False
        normalized = box(bounds)
        return not any(sequence > glyph_seq and coverage(glyph_box, normalized) > 0
                       for _, glyph_box, glyph_seq, _ in visible)

    unknown_drawing = any(kind not in ('fill-text', 'stroke-text', 'ignore-text')
                          and not harmless_rule(seq, kind, bounds)
                          for seq, (kind, bounds) in enumerate(paint))
    opaque_paint = [(seq, box(bounds)) for seq, (kind, bounds) in enumerate(paint)
                    if kind not in ('fill-text', 'stroke-text', 'ignore-text') and not harmless_rule(seq, kind, bounds)]
    occluded = sum(any(seq > glyph_seq and coverage(glyph_box, bounds) > .05
                       for seq, bounds in opaque_paint) for _, glyph_box, glyph_seq, _ in visible)

    def verified_layout(line, span, glyphs):
        # Only a uniform horizontal run of solid black text on the otherwise
        # unobstructed white page can prove that the extracted literal is visible.
        # The trace preserves each glyph's baseline and size even when MuPDF
        # combines separately positioned PDF text operators into one span.
        size = span['size']
        if (line['dir'] != (1.0, 0.0) or line['wmode'] != 0
                or span['flags'] & fitz.TEXT_FONT_SUPERSCRIPT or size <= 0):
            return False
        baseline = span['origin'][1]
        for char, _, seq, origin in glyphs:
            trace = traces[seq]
            if (trace['type'] != 0 or trace['opacity'] != 1
                    or not all(v == 0 for v in trace['color'])
                    or trace['font'] != span['font'] or trace['dir'] != (1.0, 0.0)
                    or abs(trace['size'] - size) > size * .05
                    or abs(origin[1] - baseline) > size * .05
                    or unicodedata.category(char) in ('Mn', 'Mc', 'Me', 'Cf')
                    or unicodedata.decomposition(char).startswith(('<super>', '<sub>', '<fraction>'))):
                return False
        for left, right in zip(glyphs, glyphs[1:]):
            gap = (right[1][0] - left[1][2]) * page.rect.width / 1000
            if right[3][0] <= left[3][0] or gap > size:
                return False
        return True

    lines = []
    for block in page.get_text('rawdict', flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
        for line in block.get('lines', []):
            for span in line['spans']:
                span_text = ''.join(char['c'] for char in span['chars'])
                literal = ''.join(span_text.split())
                if not literal:
                    continue
                bounds = box(span['bbox'])
                glyphs = [glyph for glyph in visible if coverage(glyph[1], bounds, 1) >= .6]
                joined = ''.join(glyph[0] for glyph in glyphs)
                if literal != joined:
                    unresolved += 1
                else:
                    lines.append({'text': span_text, 'bbox': bounds,
                                  'layout_verified': verified_layout(line, span, glyphs)})
    unresolved += int(sum(len(''.join(line['text'].split())) for line in lines) != len(visible))
    geometry = page_geometry(page)
    return {'geometry': geometry, 'status': 'success', 'visible_glyphs': len(visible), 'hidden_glyphs': hidden,
            'bad_glyphs': bad, 'duplicate_glyphs': duplicates, 'unmappable_fonts': bad_fonts,
            'image_bboxes': images, 'unresolved_spans': unresolved, 'possible_occluded_glyphs': occluded,
            'unknown_drawing': unknown_drawing,
            'same_file_page_geometry': page.rotation == 0 and abs(page.cropbox.x0) < .01 and abs(page.cropbox.y0) < .01,
            'lines': lines}


def main():
    request = json.load(sys.stdin)
    with _open_pdf(Path(request['path']), request['sha']) as pdf:
        result = {page: (geometry_page(pdf[page - 1]) if request.get('geometry_only')
                         else audit_page(pdf, page)) for page in request['pages']
                  if 1 <= page <= len(pdf)}
        json.dump(result, sys.stdout)


if __name__ == '__main__':
    main()
