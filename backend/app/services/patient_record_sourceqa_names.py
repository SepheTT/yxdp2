"""Query-local exact medication navigation; no clinical equivalence inference."""
import hashlib
import re
from pathlib import Path


def key(text):
    # Width/space only. Do not strip salts, ingredients or formulation tokens.
    text = ''.join(chr(ord(c)-0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in str(text or ''))
    return re.sub(r'\s+', '', text)


def named_selection(rows, question, *, candidates=None):
    from app.services.material_blocks.scope import LABELS, _has
    if any(_has(question, label) for labels in LABELS.values() for label in labels):
        return None
    if re.search(r'类药|药类|全部|所有|其他|其它|各类|例如|比如|包括|等药', question):
        return None
    resources = Path(__file__).resolve().parents[1] / 'retrieval/linearrag/resources'
    alias_bytes = (resources / 'drug_aliases.txt').read_bytes()
    names_bytes = (resources / 'drug_names.txt').read_bytes()
    pairs = []
    for line in alias_bytes.decode().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        parts = line.split('|')
        if len(parts) == 2 and all(key(p) for p in parts):
            pairs.append(tuple(key(p) for p in parts))
    names = {key(n) for n in names_bytes.decode().splitlines() if n.strip() and not n.lstrip().startswith('#')}
    by_entry = candidates or {r['entry_id']: [r.get('name') or r.get('name_raw')] for r in rows}
    by_entry = {eid:{key(n) for n in ns if key(n)} for eid,ns in by_entry.items()}
    names.update(n for ns in by_entry.values() for n in ns)
    names.update(n for pair in pairs for n in pair)
    text = key(question)
    # Longest literal wins. The complete remainder must be a narrow question
    # grammar: a prefix/compound/unknown second drug cannot become a partial hit.
    pattern = '|'.join(re.escape(n) for n in sorted(names, key=lambda n:(-len(n), n)) if len(n) >= 2)
    hits = list(re.finditer(pattern, text)) if pattern else []
    if len(hits) != 1:
        return None
    hit = hits[0]
    surrounding = text[:hit.start()] + '§' + text[hit.end():]
    grammar = (r'(?:请问|请|查一下|查询|这次|本次|患者|病人|住院期间|住院|期间|有没有|是否|曾经|曾|'
               r'使用过|使用|用过|用了|用|给予过|给予|应用过|应用|的|药|医嘱|记录|情况|开始|停止|停用|'
               r'时间|日期|时长|疗程|多久|几天|多少天|几次|多少次|剂量|频次|途径|吗|呢|了|是|什么|何时|'
               r'？|\?|，|,|。|；|;|：|:|“|”|「|」|§)*')
    if not re.fullmatch(grammar, surrounding):
        return None
    requested = hit[0]
    # One alias mapped to conflicting canonical targets is not a safe selector.
    if len({canonical for alias,canonical in pairs if alias == requested}) > 1:
        return None
    direct = {requested}
    used_pairs = [pair for pair in pairs if requested in pair]
    for pair in used_pairs:
        direct.update(pair)  # Exactly one edge; never transitive equivalence.
    matched = {eid: sorted(ns & direct) for eid, ns in by_entry.items() if ns & direct}
    return dict(kind='named', requested_names=[requested], selected_ids=sorted(matched),
        match_basis={eid:dict(names=ns, method='exact_name' if requested in ns else 'explicit_alias_pair')
                     for eid,ns in matched.items()},
        alias_pairs=[list(pair) for pair in used_pairs],
        asset_hash=dict(drug_aliases=hashlib.sha256(alias_bytes).hexdigest(), drug_names=hashlib.sha256(names_bytes).hexdigest()))
