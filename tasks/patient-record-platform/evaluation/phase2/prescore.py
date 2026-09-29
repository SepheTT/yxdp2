"""阶段 2 验收预评分：把系统答案与仓库外的标准答案逐条比对（只读）。
用法：python3 prescore.py <结果目录> <输出JSON>
判定：标准事实的核心字段值（归一化后、长度<=60）必须全部出现在同一条答案（文本+字段+摘录）中才算命中；
标准事实带限定语时，答案中也须出现该限定语。未命中与多出的条目留给 Claude 对照原页判定，本脚本不是最终分数。"""
import json, sys, re, unicodedata, pathlib, collections
GOLD = pathlib.Path.home() / '.yxdp2/prp-phase2-gold'
Q = {q['id']: q for q in json.loads((pathlib.Path(__file__).parent / 'questions-v2.json').read_text())['questions']}
SKIP_KEYS = {'文书名称', '阶段', '层级', '上级条目', '顺序', '来源阶段', '检验组合', '记录日期或阶段', 'order_type', 'category', 'certainty'}
def norm(s):
    s = unicodedata.normalize('NFKC', str(s or ''))
    return re.sub(r'[\s，,。；;：:（）()\[\]“”"\'、]', '', s).lower()
def answer_blob(f, *, answer_text_only=False):
    if f.get('_sourceqa') or answer_text_only: return norm(f.get('text') or '')
    parts = [f.get('text') or '', json.dumps(f.get('fields') or {}, ensure_ascii=False)] + list(f.get('excerpts') or [])
    for c in f.get('citations') or []: parts.append(c.get('excerpt') or '')
    return norm(' '.join(parts))
def answer_facts(result):
    if result.get('engine') != 'source_qa':
        return result.get('facts') or []
    body = result.get('answer_body') or ''
    if not body.strip(): return []
    citations = list(result.get('citations') or [])
    # Score the entire published body. References only retain source provenance;
    # neither uncited text nor table/list layout changes scoring membership.
    return [{'_sourceqa': True, 'text': re.sub(r'\[S[1-9][0-9]*\]', '', body),
             'citations': citations, 'scan_origin': any(c.get('scan_origin') for c in citations),
             'occurrences': [{'sources': citations}]}]

def core(g):
    vals = [v for k, v in (g.get('fields') or {}).items() if k not in SKIP_KEYS and isinstance(v, (str, int, float)) and str(v).strip() and len(str(v)) <= 60]
    return [norm(v) for v in vals if norm(v)]
def main():
    res_dir = pathlib.Path(sys.argv[1]); out = {}
    text_only = '--answer-text-only' in sys.argv[3:]
    for f in sorted(res_dir.glob('Q*-r*.json')):
        qid, tag = f.stem.split('-')
        d = json.load(open(f)); r = ((d.get('result') or {}).get('result')) or {}
        gold = json.load(open(GOLD / f'{qid}.json'))
        facts = answer_facts(r); blobs = [answer_blob(x,answer_text_only=text_only) for x in facts]
        hits, misses, qual_miss, used = [], [], [], set()
        for i, g in enumerate(gold.get('facts') or []):
            keys = core(g)
            if not keys: continue
            cands = [j for j, b in enumerate(blobs) if all(k in b for k in keys)]
            if cands:
                hits.append(i); used.update(cands)
                q = norm(g.get('qualifier'))
                if q and not any(q in blobs[j] for j in cands): qual_miss.append({'gold': g['fields'], 'qualifier': g.get('qualifier')})
            else:
                misses.append({'gold': g['fields'], 'page': g.get('page'), 'qualifier': g.get('qualifier')})
        extra = [{'text': (x.get('text') or '')[:160], 'pages': sorted({s.get('page_no') for o in x.get('occurrences', []) for s in o.get('sources', [])})} for j, x in enumerate(facts) if j not in used]
        scan = [bool(x.get('scan_origin') or 'scan' in json.dumps(x.get('notice') or '', ensure_ascii=False) or '扫描' in json.dumps(x, ensure_ascii=False)) for x in facts]
        out[f.stem] = {'id': qid, 'run': tag, 'sample': Q[qid]['sample'], 'split': Q[qid]['split'], 'page_kind': Q[qid]['page_kind'],
            'dimension': Q[qid]['dimension'], 'engine': r.get('engine','six_step'), 'scoring_mode': 'answer_text_only' if text_only or r.get('engine')=='source_qa' else 'legacy_text_fields_excerpts', 'status': r.get('status'), 'seconds': round((d.get('total_ms') or 0) / 1000), 'ended': d.get('ended'),
            'gold_n': sum(1 for g in gold.get('facts') or [] if core(g)), 'hit_n': len(hits), 'answer_n': len(facts), 'extra_n': len(extra),
            'qualifier_miss': qual_miss, 'misses': misses, 'extra': extra, 'scan_hint_rows': sum(scan),
            'gaps': [(g.get('item') or g.get('reason') or '')[:120] for g in r.get('gaps') or []][:8]}
    json.dump(out, open(sys.argv[2], 'w'), ensure_ascii=False, indent=1)
    for k, v in out.items():
        print(f"{k:8s} {v['sample']} {v['split']:7s} {v['page_kind'][:4]} {v['dimension'][:6]:6s} {v['status'] or '-':13s} {v['seconds']:4d}s 命中 {v['hit_n']}/{v['gold_n']} 答案 {v['answer_n']} 多出 {v['extra_n']} 限定语缺 {len(v['qualifier_miss'])} 扫描提示行 {v['scan_hint_rows']}")

if __name__ == '__main__': main()
