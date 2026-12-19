"""Isolated native PDF operations for citation images (one page per invocation)."""
from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

from app.parsing.text_layer_audit import _font_text_unmappable
from app.services.document_page_text_repair_service import _open_pdf, _render_page


def audit_page(pdf, page_no):
    import fitz

    page = pdf[page_no - 1]
    visible = []
    previous = {}
    hidden = bad = duplicates = unresolved = 0

    def box(bounds):
        rect = fitz.Rect(bounds) * page.rotation_matrix
        return [round(v * 1000 / dim, 3) for v, dim in zip(rect, (page.rect.width, page.rect.height) * 2)]

    def coverage(a, b, margin=0):
        w = max(0, min(a[2], b[2]+margin)-max(a[0], b[0]-margin))
        h = max(0, min(a[3], b[3]+margin)-max(a[1], b[1]-margin))
        return w*h/max(.001, (a[2]-a[0])*(a[3]-a[1]))

    for span in page.get_texttrace():
        for code, glyph, _, bounds in span['chars']:
            char = chr(code) if 0 <= code <= 0x10ffff else '\ufffd'
            if char.isspace():
                continue
            if span['type'] not in (0, 1) or span['opacity'] <= .01:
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
            bad += int(char == '\ufffd' or unicodedata.category(char) in ('Co', 'Cs', 'Cc', 'Cn') or glyph == 0)
            visible.append((char, bounds, sequence))
    bad_fonts = [font[3] for font in page.get_fonts(full=True)
                 if _font_text_unmappable(pdf, font[0], font[2], font[5])]
    images = [box(item['bbox']) for item in page.get_image_info()]
    # An unexplained drawing is sufficient to require a picture. This also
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
                       for _, glyph_box, glyph_seq in visible)

    unknown_drawing = any(kind not in ('fill-text', 'stroke-text', 'ignore-text')
                          and not harmless_rule(seq, kind, bounds)
                          for seq, (kind, bounds) in enumerate(paint))
    opaque_paint = [(seq, box(bounds)) for seq, (kind, bounds) in enumerate(paint)
                    if kind not in ('fill-text', 'stroke-text', 'ignore-text') and not harmless_rule(seq, kind, bounds)]
    occluded = sum(any(seq > glyph_seq and coverage(glyph_box, bounds) > .05
                       for seq, bounds in opaque_paint) for _, glyph_box, glyph_seq in visible)
    lines = []
    for block in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
        for line in block.get('lines', []):
            for span in line['spans']:
                literal = ''.join(span['text'].split())
                if not literal:
                    continue
                bounds = box(span['bbox'])
                joined = ''.join(char for char, b, _ in visible if coverage(b, bounds, 1) >= .6)
                if literal != joined:
                    unresolved += 1
                else:
                    lines.append({'text': span['text'], 'bbox': bounds})
    unresolved += int(sum(len(''.join(line['text'].split())) for line in lines) != len(visible))
    return {'status': 'success', 'visible_glyphs': len(visible), 'hidden_glyphs': hidden,
            'bad_glyphs': bad, 'duplicate_glyphs': duplicates, 'unmappable_fonts': bad_fonts,
            'image_bboxes': images, 'unresolved_spans': unresolved, 'possible_occluded_glyphs': occluded,
            'unknown_drawing': unknown_drawing,
            'same_file_page_geometry': page.rotation == 0 and abs(page.cropbox.x0) < .01 and abs(page.cropbox.y0) < .01,
            'lines': lines}


def main():
    request = json.load(sys.stdin)
    page_no = request['page_no']
    with _open_pdf(Path(request['path']), request['sha']) as pdf:
        if not 1 <= page_no <= len(pdf):
            raise ValueError('page unavailable')
        if request['operation'] == 'audit':
            json.dump(audit_page(pdf, page_no), sys.stdout)
        else:
            metadata, png = _render_page(pdf, page_no, request['sha'], dpi=300)
            cropbox = pdf[page_no-1].cropbox
            metadata['unrotated_page_size'] = [cropbox.width, cropbox.height]
            sys.stdout.buffer.write(json.dumps(metadata).encode() + b'\n' + png)


if __name__ == '__main__':
    main()
