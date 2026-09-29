"""Bounded native-text lab windows with reversible physical-line provenance."""
import re
from app.services.patient_record_fact_layout import box

LAB = re.compile(r'血常规|血生化|淋巴细胞亚群|肝功|肾功|凝血|血沉|检验|血红蛋白|白细胞计数')
VALUE = re.compile(r'\d+(?:\.\d+)?\s*(?:[×x]10|%|[munpfμµ]?mol/[Ll]|[munpμµ]?g/[Ll]|个/|[IUiu]+/[Ll])')
STOP = re.compile(r'^\s*(?:\d+[.、]\s*)?(?:入院诊断|出院诊断|初步诊断|鉴别诊断|诊疗计划|治疗计划|医师|签名|体格检查)')


def lab_windows(units, owners):
    """Join only consecutive, aligned electronic paragraphs in an explicit lab list.

    Windows end at a source line boundary (prefer punctuation); no rewritten
    names, guessed values, duplicated ownership or cross-page context.
    """
    output=[];group=[]
    def flush():
        nonlocal group
        if group:
            first=group[0]
            output.append({**first,'full_text':'\n'.join(u['full_text'] for u in group),
                           'joined_sources':group,'narrative_window':True})
            group=[]
    for u in units:
        t=u['full_text'];b=box(u)
        eligible=(u['unit_type']=='paragraph' and u.get('source',{}).get('method')=='text_layer'
                  and b and not u.get('joined_sources') and len(t)<700)
        if group:
            p=group[-1];pb=box(p)
            adjacent=(eligible and u['page_no']==p['page_no'] and
                      owners.get(u['unit_id'],{}).get('document_id')==owners.get(p['unit_id'],{}).get('document_id') and
                      -2<=b[1]-pb[3]<=2.5*max(1,pb[3]-pb[1]) and abs(b[0]-pb[0])<=40 and not STOP.search(t))
            length=sum(len(x['full_text'])+1 for x in group)
            # Strong narrative/report boundaries end lab-only context. A comma
            # boundary is preferred when the small window budget has been used.
            if not adjacent or length+len(t)>780 or (length>=300 and re.search(r'[，,；;。]\s*$',p['full_text'])):
                flush()
        if group:
            group.append(u)
            if re.search(r'[。]\s*$',t):flush()
        elif eligible and LAB.search(t) and VALUE.search(t):
            group=[u]
            if re.search(r'[。]\s*$',t):flush()
        else:output.append(u)
    flush()
    return output
