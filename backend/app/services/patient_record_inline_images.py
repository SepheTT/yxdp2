"""Geometry-only electronic-page image annotations; never transcribe image pixels.

Offsets refer to unchanged native block text. Presentation may collapse whitespace
at an insertion, while evidence and third-layer inputs retain every character.
"""
import re

MARKERS = {'signature':'［签名］', 'handwriting_inline':'［手写内容未识别——可能改变本句的肯定或否定（例如“拒绝”），以原页为准］', 'other':'［图片，见原页］'}
VERSION = 'inline-images/v1'


def signature_label(text):
    value=text.strip().rstrip('：:、/ ')
    if re.search(r'签名$|签字$', value):return True
    # A role mentioned in a sentence (e.g. 我同意医师) is not a label.
    value=re.split(r'[:：,，;；]',value)[-1].strip()
    return bool(re.fullmatch(r'(?:主管|经治|主治|住院|值班|上级|进修|实习|责任|巡回|洗手|手术|麻醉|执行|科室|科|副)?(?:医师|医生|护士|主任|负责人|记录者|评估者|审核者|检验者|操作者|执行者|复核者|评估人|总结人|申请会诊者|接受会诊者)',value))


def classify(left, right, *, left_gap, right_gap, table_label=''):
    left, right = left.strip(), right.strip()
    if (left_gap <= 36 and signature_label(left)) or signature_label(table_label):
        return 'signature'
    # A role word inside prose is not a signature label, but also not enough
    # evidence to assert an inline choice. Field/date boundaries stay ambiguous.
    if (left and right and left_gap <= 24 and right_gap <= 24
            and not re.search(r'签名|签字|医师|医生|护士|主任|负责人|记录者|评估者|[:：]',left)
            and not re.match(r'[\d年月日时分]',right)
            and not re.search(r'[。；;]$',left)):
        return 'handwriting_inline'
    return 'other'


def _row_overlap(a,b):
    return min(a[3],b[3])-max(a[1],b[1]) >= .5*min(a[3]-a[1],b[3]-b[1])


def detect(page, blocks, *, scan=False, tables=()):
    """Map every <=200 x <=80 pt placed image to a native text block.

    A shared horizontal line requires >=50% vertical overlap, then glyphs on
    both sides. Off-line images remain other, anchored to the nearest block.
    Signature table headers apply only within the same detected cell column.
    """
    if scan or not blocks or not page.get_text('text').strip():
        return {}
    chars=[c for b in page.get_text('rawdict')['blocks'] for line in b.get('lines',[])
           for span in line['spans'] for c in span['chars'] if c['c'].strip()]
    out={}
    for info in page.get_image_info():
        box=list(info['bbox']);x0,y0,x1,y1=box
        if not (0 < x1-x0 <= 200 and 0 < y1-y0 <= 80): continue
        same=[c for c in chars if _row_overlap(box,c['bbox'])]
        # Tall signatures can overlap adjacent lines: choose a single baseline.
        if same:
            anchor=min(same,key=lambda c: (max(c['bbox'][0]-x1,x0-c['bbox'][2],0),abs(c['bbox'][3]-y1)))
            same=[c for c in same if _row_overlap(anchor['bbox'],c['bbox'])]
        left=sorted((c for c in same if c['bbox'][2]<=x0+2),key=lambda c:c['bbox'][0])
        right=sorted((c for c in same if c['bbox'][0]>=x1-2),key=lambda c:c['bbox'][0])
        # Only contiguous local context; do not cross another blank field.
        def nearby(values,reverse=False):
            values=list(reversed(values)) if reverse else values
            kept=[]
            for c in values:
                if kept and abs((kept[-1]['bbox'][0]-c['bbox'][2]) if reverse else (c['bbox'][0]-kept[-1]['bbox'][2]))>24: break
                kept.append(c)
            return list(reversed(kept)) if reverse else kept
        left=nearby(left,True);right=nearby(right)
        lt=''.join(c['c'] for c in left);rt=''.join(c['c'] for c in right)
        lg=x0-left[-1]['bbox'][2] if left else float('inf')
        rg=right[0]['bbox'][0]-x1 if right else float('inf')
        label=''
        for table in tables:
            raw=table.get('raw_structure') or {}
            cells=raw.get('cells') or []
            owner=next((c for c in cells if c and c[0] <= (x0+x1)/2 <= c[2] and c[1] <= (y0+y1)/2 <= c[3]),None)
            if owner:
                # Only actual cells above this image, in the same column.
                above=[c for c in cells if c and abs(c[0]-owner[0])<2 and abs(c[2]-owner[2])<2 and c[3]<=owner[1]+2]
                for cell in sorted(above,key=lambda c:-c[3]):
                    value=''.join(c['c'] for c in chars if cell[0]<=c['bbox'][0] and c['bbox'][2]<=cell[2]+1 and cell[1]<=c['bbox'][1] and c['bbox'][3]<=cell[3]+1)
                    if signature_label(value):label=value;break
                    if value:break
        kind=classify(lt,rt,left_gap=lg,right_gap=rg,table_label=label)
        target=left[-1] if left else right[0] if right else None
        candidates=[(i,b) for i,b in enumerate(blocks) if b.get('source')=='text_layer' and b.get('text') and b.get('bbox')]
        if not candidates:continue
        def distance(item):
            b=item[1]['bbox'];t=target['bbox'] if target else box
            return max(b[0]-t[2],t[0]-b[2],0)+3*max(b[1]-t[3],t[1]-b[3],0)
        i,block=min(candidates,key=distance)
        b=block['bbox'];text=block['text']
        in_block=sorted((c for c in same if b[0]-1<=c['bbox'][0] and c['bbox'][2]<=b[2]+1 and _row_overlap(b,c['bbox'])),key=lambda c:c['bbox'][0])
        count=sum(len(c['c']) for c in in_block if c['bbox'][2]<=x0+2)
        offset=0;seen=0
        for j,c in enumerate(text):
            if not c.isspace():
                if seen>=count:break
                seen+=1
            offset=j+1
        if not same:offset=len(text)
        out.setdefault(i,[]).append(dict(bbox=box,char_offset=offset,kind=kind,
            left_context=lt[-12:],right_context=rt[:12],coordinate_space='pymupdf_unrotated_points'))
    for values in out.values():values.sort(key=lambda m:(m['char_offset'],m['bbox'][0]))
    return out


def render_text(text, markers):
    """Insert markers at offsets of the ORIGINAL text in one pass.

    The old in-place loop re-sliced a string that earlier insertions had already
    stripped, so several markers in one whitespace run (or at one offset at the
    end) produced offsets past the shortened text or split a marker. Same output
    as before whenever that loop succeeded cleanly, including the reversed order
    of markers that share one offset.
    """
    for marker in markers:
        offset=marker['char_offset']
        if type(offset) is not int or not 0<=offset<=len(text):raise ValueError('INLINE_IMAGE_OFFSET_INVALID')
    indexed=list(enumerate(markers))
    # Ascending offset; equal offsets keep the legacy reversed insertion order.
    ordered=[m for _,m in sorted(indexed,key=lambda item:(item[1]['char_offset'],-item[0]))]
    segments,previous=[],0
    for marker in ordered:
        segments.append(text[previous:marker['char_offset']]);previous=marker['char_offset']
    segments.append(text[previous:])
    out=[]
    for i,marker in enumerate(ordered):
        out.append(segments[i].lstrip() if i else segments[i])
        out[-1]=out[-1].rstrip()
        out.append(MARKERS[marker['kind']])
    out.append(segments[-1].lstrip() if ordered else segments[-1])
    return ''.join(out)


def annotate_page(page, pdf_page):
    """Called after native hash/grade calculation; adds no OCR requirement."""
    from dataclasses import asdict
    from app.services.patient_record_pages import QualitySignal
    mapping=detect(pdf_page,[asdict(b) for b in page.blocks],scan=page.page_kind=='scan' or any(s.code=='native_layout' and s.value.get('image_coverage',0)>=.95 for s in page.quality_signals),
                   tables=[asdict(t) for t in page.tables])
    # Page metadata is separate from the immutable native response and text.
    page.inline_images=mapping
    if any(m['kind']=='handwriting_inline' for values in mapping.values() for m in values):
        page.quality_signals.append(QualitySignal('inline_handwriting',True,True,
            '本页含手写内容，关键内容请看原页',rule_version=VERSION,affects_grade=False))


def table_annotations(unit, units):
    """Project block markers into native physical rows, without editing cells.

    Only geometric native rows are supported. Ambiguous merged-cell positions
    use the row end, preserving the warning rather than inventing a cell value.
    """
    raw=(unit.get('table_ref') or {}).get('raw_structure') or {}
    rows=raw.get('rows') or []
    if not rows or raw.get('html'):return []
    cells=[c for c in raw.get('cells',[]) if c]
    box=(unit.get('content') or {}).get('bbox')
    if not box or not cells:return []
    ys=sorted({c[1] for c in cells});xs=sorted({c[0] for c in cells})
    texts=[' '.join(str(v) if v is not None else '' for v in row) for row in rows]
    out=[]
    for block in units:
        if block.get('unit_type')=='table':continue
        for m in (block.get('content') or {}).get('inline_images',[]):
            x0,y0,x1,y1=m['bbox'];x=(x0+x1)/2;y=(y0+y1)/2
            if not (box[0]<=x<=box[2] and box[1]<=y<=box[3]):continue
            owner=next((c for c in cells if c[0]<=x<=c[2] and c[1]<=y<=c[3]),None)
            r=ys.index(owner[1]) if owner else min(range(len(ys)),key=lambda i:abs(ys[i]-y))
            r=min(r,len(rows)-1)
            # An exact rectangular grid allows an empty signature cell to be
            # located. Merged layouts retain a row-level annotation only.
            if owner and len(ys)==len(rows) and len(xs)==len(rows[r]):
                col=xs.index(owner[0]);values=[str(v) if v is not None else '' for v in rows[r]]
                local=sum(len(v)+1 for v in values[:col])+len(values[col])
            else:local=len(texts[r])
            offset=sum(len(t)+1 for t in texts[:r])+local
            out.append({**m,'char_offset':offset})
    return sorted(out,key=lambda m:(m['char_offset'],m['bbox'][0]))
