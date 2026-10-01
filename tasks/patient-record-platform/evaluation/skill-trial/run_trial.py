#!/usr/bin/env python3
"""Two thinking-off medication-review v2 calls. All patient artifacts stay outside Git."""
from __future__ import annotations

import os as _os
SEMANTIC = _os.environ.get('TRIAL_SEMANTIC') == '1'
RETRIEVAL_MODE = 'hybrid_lexical_semantic' if SEMANTIC else 'lexical_only_no_model_calls'
import argparse
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
import unicodedata

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_OUT = Path.home() / '.yxdp2/prp-phase3-gold/skill-trial-v2'
V1_OUT = Path.home() / '.yxdp2/prp-phase3-gold/skill-trial'
GUIDELINE_ID = '3c5ba92b-8d35-4fab-a53c-bfec1e42d687'
RUNS = (('off-1', 'disabled'), ('off-2', 'disabled'))
COMPLETE_PARTITIONS = ('order', 'discharge_medication')
VERSION = '3ee31eea-2c07-4795-ab39-1b12b2ecb8c2'
TASK = 'patient_record_qa_compose_v1'
MODEL = 'qwen3.8-27b'
LAB = re.compile(r'肌酐|尿素|肾|肝|胆红素|转氨酶|谷丙|谷草|白蛋白|总蛋白|ALT|AST|ALB|CREA|BUN|血常规|白细胞|红细胞|血红蛋白|血小板|中性|淋巴|嗜酸|嗜碱|单核|CRP|反应蛋白|培养|细菌|药敏|降钙素', re.I)
NUMBER = re.compile(r'(?<![\dA-Za-z.])\d+(?:\.\d+)?\s*(?:mg/kg(?:/d)?|μg/kg|ug/kg|g/kg|mmol/L|μmol/L|umol/L|mg/L|g/L|U/L|×10\^?9/L|×10\^?12/L|10\^?9/L|10\^?12/L|mg|μg|ug|kg|ml|mL|min|h|g|L|%|小时|分钟|天|岁|次)(?![A-Za-z])', re.I)


def js(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def norm(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value))).casefold()


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def setup(allow_config, out):
    # No dotenv inspection. Existing loader is opt-in; default mode never opens it.
    sys.path.insert(0, str(ROOT / 'backend'))
    os.environ['PGOPTIONS'] = '-c default_transaction_read_only=on'
    os.environ.setdefault('JWT_SECRET', secrets.token_urlsafe(32))
    import app.core.config as config
    if not allow_config:
        config._load_env_file = lambda _path: None
    settings = config.get_settings()
    import psycopg
    from psycopg.rows import dict_row
    dsn = settings.pg_dsn if allow_config else os.getenv('PG_DSN', 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review')
    # Every service-owned connection uses this factory too. No pool/bootstrap/init_db.
    @contextmanager
    def read_conn(*_args, **_kwargs):
        with psycopg.connect(dsn, options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
            assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
            assert conn.execute('SELECT current_database() AS name').fetchone()['name'] == 'pharmacy_review'
            yield conn
            conn.rollback()
    import app.core.database as db
    db.get_conn = read_conn
    return settings, read_conn


def sections():
    text = (ROOT / 'tasks/patient-record-platform/skill-inpatient-medication-review-draft.md').read_text()
    parts = re.split(r'(?m)(?=^## \d+\.)', text)
    return '\n'.join(p for p in parts if re.match(r'## (3|4|6|7)\.', p)), digest(text)


CONTRACT = {
    'encounter_ref': {'version_id': VERSION, 'generation_id': '照抄输入'},
    'fact_refs': ['只列实际交付的输入ID，如M002、P037；不生成事实文本'],
    'ledger': [{'item_id': '输入药品item_id（不是M编号）', 'verdict': 'no_concern 或 issue:I1 或 not_checked', 'reason': '检查结论/未检查原因'}],
    'issues': [{'issue_id': 'I1', 'problem': '问题点（仅提示）', 'trigger': '触发条件', 'reasoning': '自由推理；算术写算式；无输入依据的知识标依据未核实', 'fact_refs': ['实际交付的M/P编号，必须同时列在顶层fact_refs'], 'basis_refs': [{'source_ref': '输入K编号', 'excerpt': '实际已提供依据的连续原文'}], 'recommendation': '建议动作', 'basis_status': 'source_verified或unverified或not_found', 'clinical_review_status': 'pending_pharmacist_review'}],
    'gaps': ['缺失事实、待判定项、仅供参考分区、依据缺失'],
    'overall_summary': '检查范围、药品种数与覆盖限制；不得声称未提及药品必然已检查',
}



# Source text is retained only on the host, never repeated in model messages.
def lab_key(name):
    n = norm(name).lstrip('★*')
    n = re.sub(r'\([^)]*\)', '', n)
    aliases = {
        'crp': 'c反应蛋白', '红细胞比积': '红细胞压积',
        '血红蛋白量': '血红蛋白', 'hbg': '血红蛋白',
        '中性粒细胞': '中性粒细胞比率',
        '丙氨酸氨基转移酶': '谷丙转氨酶', 'alt': '谷丙转氨酶',
        '天门冬氨酸氨基转移酶': '谷草转氨酶', 'ast': '谷草转氨酶',
    }
    return aliases.get(n, n)


KEY_LAB = re.compile(
    r'^(肌酐|尿素|eGFR|CREA|BUN|总胆红素|直接胆红素|间接胆红素|胆红素|'
    r'谷丙转氨酶|谷草转氨酶|丙氨酸氨基转移酶|天门冬氨酸氨基转移酶|白蛋白|前白蛋白|总蛋白|ALT|AST|ALB|'
    r'白细胞计数|红细胞计数|红细胞压积|红细胞比积|红细胞分布宽度CV|红细胞分布宽度SD|'
    r'血红蛋白|血红蛋白量|血小板计数|平均血小板体积|血小板分布宽度|大血小板比率|'
    r'平均红细胞体积|平均红细胞血红蛋白含量|平均红细胞血红蛋白浓度|'
    r'中性粒细胞比率|中性粒细胞计数|淋巴细胞比率|淋巴细胞计数|'
    r'嗜酸性粒细胞比率|嗜酸性粒细胞计数|嗜碱性粒细胞比率|嗜碱性粒细胞计数|'
    r'单核细胞比率|单核细胞计数|CRP|C反应蛋白)$|培养', re.I)



def fact_time(fields):
    # Sampling time first, report time second. Unknown chronology is not guessed.
    value = fields.get('sampling_time') or fields.get('report_time') or ''
    match = re.search(r'(20\d{2})\D(\d{1,2})\D(\d{1,2})(?:\D+(\d{1,2}):(\d{2}))?', value)
    return tuple(int(v or 0) for v in match.groups()) if match else None


def slim_facts(facts):
    selected = []; labs = {}; notes = []
    for f in facts:
        fields = f['raw_fields']; name = fields.get('name', '')
        if f['dimension'] == 'lab_result':
            if KEY_LAB.search(lab_key(name)) and not name.startswith(('便', '尿白', '尿红')):
                labs.setdefault(lab_key(name), []).append(f)
        elif f['dimension'] == 'procedure':
            if re.search(r'切除|活检|穿刺|手术', name) and name != '手术':
                selected.append({**f, 'raw_fields': {k:v for k,v in fields.items() if k in ('name','date','time','start_time','end_time','assertion')}})
        else:
            selected.append(f)
    for name, group in labs.items():
        dated = [(fact_time(f['raw_fields']), f) for f in group if fact_time(f['raw_fields'])]
        if dated:
            latest = max(t for t, _ in dated)
            selected.extend(f for t, f in dated if t == latest)
            # Undated duplicates cannot establish a later measurement.
            if any(not fact_time(f['raw_fields']) for f in group):
                notes.append(f'{name}：仅交付有日期的最新值；无日期叙述不用于判定最新值')
        else:
            notes.append(f'{name}：缺少采样/报告日期，无法确定最新值，未交付数值，不猜测时序')
    return selected, notes


def derive_queries(meds, facts):
    entries = [m for v in meds.values() for m in v['items']]
    names = list(dict.fromkeys(m['raw_fields'].get('canonical_name') or m['raw_fields']['name'] for m in entries))
    antibiotics = [n for n in names if re.search(r'头孢|青霉|培南|霉素|沙星|唑胺', n)]
    drug = ' '.join(antibiotics or names[:1])
    surgeries = [f for f in facts if f['dimension']=='procedure' and fact_time({'report_time':f['raw_fields'].get('date','')}) and not f['raw_fields'].get('assertion')]
    surgery = surgeries[0]['raw_fields']['name'] if surgeries else next((f['raw_fields']['name'] for f in facts if f['dimension']=='procedure'), '手术名称缺失')
    routes = list(dict.fromkeys(m['raw_fields']['route'] for m in entries if m['raw_fields'].get('route') and (not antibiotics or (m['raw_fields'].get('canonical_name') or m['raw_fields']['name']) in antibiotics)))
    ages = [f['raw_fields'].get('value','') for f in facts if f['category']=='年龄']
    years = [int(m.group(1)) for age in ages if (m:=re.search(r'(\d+)岁',age))]
    population = '儿童' if years and all(y<18 for y in years) else '患者'
    queries = [
        f'{surgery} {drug} 围手术期 抗菌药物 预防 给药时机 疗程 抗菌药物临床应用指导原则 2015',
        f'{population} {drug} 抗菌药物 剂量 体重 给药频次',
        f'{drug} {" ".join(routes)} 溶媒 配伍 静脉滴注',
    ]
    return queries, {'drug_names':names, 'selected_drugs':antibiotics or names[:1], 'surgery_input_ids':[f['input_id'] for f in surgeries[:1]], 'surgery_name':surgery, 'population_from_age':population, 'selection_rule':'按输入顺序优先抗菌药，三个问题分别检索手术预防、剂量频次和溶媒配伍；不含患者身份或日期'}


def count_input(messages, tokenizer_path):
    from tokenizers import Tokenizer
    path = Path(tokenizer_path).expanduser()
    tokenizer = Tokenizer.from_file(str(path))
    contents = sum(len(tokenizer.encode(m['content'], add_special_tokens=False).ids) for m in messages)
    # Qwen3 public ChatML envelope, thinking disabled. Local alias's template is unknown.
    chat = ''.join(f'<|im_start|>{m["role"]}\n{m["content"]}<|im_end|>\n' for m in messages) + '<|im_start|>assistant\n<think>\n\n</think>\n\n'
    return {'content_tokens':contents, 'chatml_tokens':len(tokenizer.encode(chat, add_special_tokens=False).ids),
            'tokenizer_path':str(path), 'tokenizer_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'method':'offline Qwen3 tokenizer + public thinking-off ChatML template; local qwen3.8-27b alias tokenizer/template unverified',
            'provider_prompt_tokens':None, 'characters':sum(len(m['content']) for m in messages),
            'utf8_bytes':sum(len(m['content'].encode()) for m in messages), 'target_tokens':30000}


def v1_baseline():
    result = {'path':str(V1_OUT), 'runs':[], 'review_sha256':None}
    if (V1_OUT/'REVIEW.md').exists(): result['review_sha256']=digest((V1_OUT/'REVIEW.md').read_text())
    for name in ('off-1','off-2','on-1','on-2'):
        path = V1_OUT/name
        if not (path/'metadata.json').exists(): continue
        meta = json.loads((path/'metadata.json').read_text())
        checks = json.loads((path/'checks.json').read_text()) if (path/'checks.json').exists() else {}
        facts = checks.get('fact_checks',[])
        result['runs'].append({'run':name, **{k:meta.get(k) for k in ('elapsed_seconds','json_valid','contract_valid','issue_count','unverified_mention_count','timed_out','usage')},
                               'fact_count':len(facts),'valid_fact_count':sum(bool(f.get('valid')) for f in facts)})
    return result


def verify_frozen(out):
    manifest=json.loads((out/'manifest.json').read_text())
    for filename, field in (('input.snapshot.json','input_sha256'),('messages.json','messages_sha256'),('fact.index.json','fact_index_sha256')):
        if digest(js(json.loads((out/filename).read_text()))) != manifest[field]:
            raise ValueError('frozen_input_hash_mismatch:' + filename)
    return manifest


def prepare(out, read_conn, projection_arg, tokenizer_path):
    from app.retrieval.pg_qdrant_stack import search_kb_hybrid
    pool = Path.home() / '.yxdp2/prp-phase3-gold/s4'
    paths = list(pool.rglob('*projection*.json'))
    # Service delivery outranks offline projection, then latest mtime.
    projection = Path(projection_arg).expanduser() if projection_arg else max(paths, key=lambda p: ('service' in p.name, p.stat().st_mtime))
    raw = json.loads(projection.read_text())
    save(out / 'projection.snapshot.json', raw)
    with read_conn() as conn:
        version = conn.execute('SELECT version_id,encounter_id,parse_run_id,current_fact_generation_id FROM encounter_versions WHERE version_id=%s', (VERSION,)).fetchone()
        if not version:
            raise ValueError('version_missing')
        generation = conn.execute('SELECT generation_id,version_id,parse_run_id,structure_id,status,input_hash FROM encounter_fact_generations WHERE generation_id=%s', (version['current_fact_generation_id'],)).fetchone()
        if not generation or generation['status'] != 'published':
            raise ValueError('current_generation_not_published')
        for key in ('version_id', 'parse_run_id', 'generation_id'):
            if raw.get(key) != generation[key]:
                raise ValueError('projection_identity_mismatch:' + key)
        structure = conn.execute('SELECT result_json FROM patient_record_structures WHERE structure_id=%s', (generation['structure_id'],)).fetchone()
        docs = {d['document_id']: d for d in decoded(structure['result_json'])['items']}
        rows = conn.execute('SELECT occurrence_id,dimension,quality,payload_json FROM encounter_facts WHERE generation_id=%s ORDER BY dimension,occurrence_id', (generation['generation_id'],)).fetchall()
        sr = conn.execute('SELECT occurrence_id,payload_json FROM encounter_fact_sources WHERE generation_id=%s ORDER BY occurrence_id,source_index', (generation['generation_id'],)).fetchall()
        sources = {}
        for r in sr:
            sources.setdefault(r['occurrence_id'], []).append(decoded(r['payload_json']))
        save(out / 'generation.snapshot.json', {'generation': generation, 'facts': rows, 'sources': sr, 'documents': docs})
        refs = {}
        ref_ids = {}
        full_refs = {}
        def add_ref(s):
            signature = digest(js({k: s.get(k) for k in ('document_id', 'page_no', 'unit_id', 'row_no', 'excerpt')}))
            key = ref_ids.setdefault(signature, f'S{len(ref_ids)+1:04}')
            d = docs.get(s.get('document_id'), {})
            full_refs[key] = {'source_ref':key, **s}
            refs[key] = {'source_ref': key, **{k: s.get(k) for k in ('document_id', 'page_no', 'excerpt') if s.get(k) is not None}, 'document_label': d.get('document_type', s.get('document_type', '未知文书'))}
            return key
        facts = []
        seen = set()
        categories = set()
        for r in rows:
            p = decoded(r['payload_json']); f = p['fields']; name = f.get('name') or ''; dim = r['dimension']
            category = None
            if dim == 'basic_info' and re.search(r'年龄|性别|体重|过敏', name):
                category = next((c for c in ('年龄', '性别', '体重', '过敏') if c in name), None)
            elif dim == 'vital_sign' and '体重' in name:
                category = '体重'
            elif dim == 'diagnosis':
                category = '诊断'
            elif dim == 'procedure':
                category = '手术与操作'
            elif dim == 'lab_result' and (LAB.search(name) or KEY_LAB.search(lab_key(name))):
                category = '关键检验'
            if not category:
                continue
            sig = js([dim, f])
            if sig in seen:
                continue
            seen.add(sig); categories.add(category)
            rr = [add_ref(s) for s in sources.get(r['occurrence_id'], [])]
            if not rr:
                continue
            facts.append({'input_id': f'P{len(facts)+1:03}', 'dimension': dim, 'category': category, 'raw_fields': f, 'quality': r['quality'], 'occurrence_id': r['occurrence_id'], 'record_refs': rr})
        meds = {}
        part_by_id = {i: p for p, ids in raw['partitions'].items() for i in ids}
        for i, m in enumerate(raw['items'], 1):
            part = part_by_id.get(m['item_id'], m.get('source_role', 'unknown'))
            fields = {k: m.get(k) for k in ('name', 'canonical_name', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time', 'order_type', 'group_id', 'group_member_index', 'group_raw', 'dose_kind', 'administration_time', 'recorded_execution_time', 'assertion', 'encounter_scope', 'quantity_raw', 'specification_raw', 'anaesthesia_region', 'administration_note') if m.get(k) is not None}
            entry = {'input_id': f'M{i:03}', 'item_id': m['item_id'], 'dimension': 'medication_order', 'raw_fields': fields, 'quality': m.get('quality'), 'issues': m.get('issues', []), 'field_quality': m.get('field_quality', {}), 'record_refs': [add_ref(s) for s in m['sources']]}
            meds.setdefault(part, {'label': '医嘱/出院带药清单' if part in COMPLETE_PARTITIONS else '仅供参考：不是完整实际给药清单', 'items': []})['items'].append(entry)
        host_facts = {f['input_id']: f for f in facts}
        for partition in meds.values():
            host_facts.update({m['input_id']: m for m in partition['items']})
        facts, selection_notes = slim_facts(facts)
        reference_partitions = {k: {'label':'仅供参考', 'count':len(v['items']),
            'summary':{'distinct_recorded_names':len({m['raw_fields']['name'] for m in v['items']}),
                       'note':'只提供来源条目计数，不提供药品字段；不能作为完整用药清单或已实际给药证据'}}
            for k,v in meds.items() if k not in COMPLETE_PARTITIONS}
        meds = {k:meds.get(k, {'label':'医嘱/出院带药清单', 'items':[]}) for k in COMPLETE_PARTITIONS}
        delivered_ids = {f['input_id'] for f in facts} | {m['input_id'] for v in meds.values() for m in v['items']}
        host_facts = {i:f for i,f in host_facts.items() if i in delivered_ids}
        host_sources = {sid: full_refs[sid] for f in host_facts.values() for sid in f['record_refs']}
        for sid, source in host_sources.items():
            source['document_label'] = refs[sid]['document_label']
        fact_index = {'facts':host_facts, 'sources':host_sources}
        save(out / 'fact.index.json', fact_index)
        # Occurrence IDs are retained for audit, not substituted by model-written facts.
        facts = [{k:v for k,v in f.items() if k != 'record_refs'} for f in facts]
        meds = {k:{**v, 'items':[{kk:vv for kk,vv in m.items() if kk != 'record_refs'} for m in v['items']]} for k,v in meds.items()}
        categories = {f['category'] for f in facts}
        gaps = [f'缺少{c}分类事实，不能猜测' for c in ('年龄', '性别', '体重', '过敏', '诊断', '手术与操作') if c not in categories]
        gaps += [note for note in selection_notes if '未交付' in note]
        gaps += ['待判定条目不得当成无用药', '麻醉/执行记录、叙述、知情同意、计费、院前分区仅供参考', '投影状态partial；无完整性保证', '本试跑未调用病历问答；清单中没有明确写出的用药目的不得补猜']
        for pattern, label in ((r'CRP|反应蛋白', 'CRP'), (r'培养', '培养'), (r'肌酐|尿素|CREA|BUN', '肾功能'), (r'转氨酶|谷丙|谷草|ALT|AST|胆红素', '肝功能'), (r'白细胞|血常规', '血常规')):
            if not any(p['dimension'] == 'lab_result' and re.search(pattern, p['raw_fields']['name'], re.I) for p in facts):
                gaps.append('缺少' + label + '分类事实')
        documents = conn.execute("SELECT doc_id,doc_title,active_parse_run_id,active_retrieval_projection_id FROM kb_documents WHERE is_searchable=true AND index_status='success' AND availability_state IN ('ready','ready_with_warnings') ORDER BY doc_title").fetchall()
        save(out / 'kb.inventory.json', documents)
        queries, query_derivation = derive_queries(meds, facts)
        if _os.environ.get('TRIAL_QUERIES'):
            import json as _json
            queries = _json.loads(_os.environ['TRIAL_QUERIES'])
            query_derivation = {'source':'TRIAL_QUERIES override (short topic queries)','queries':queries}
        save(out / 'query.derivation.json', query_derivation)
        guideline = next((d for d in documents if d['doc_id']==GUIDELINE_ID), None)
        if not guideline:
            raise ValueError('new_guideline_not_searchable')
        knowledge = []; searches = []
        for q in queries:
            trace = {}; started = time.monotonic()
            hits = search_kb_hybrid(query=q, doc_ids=[d['doc_id'] for d in documents], top_k=3, conn=conn, require_searchable=True, semantic_enabled=SEMANTIC, retrieval_trace=trace, deadline_monotonic=time.monotonic()+45)
            searches.append({'query': q, 'elapsed_seconds': round(time.monotonic()-started, 3), 'trace': trace, 'hits': hits, 'guideline_hit':any(h.get('doc_id')==GUIDELINE_ID for h in hits), 'retrieval_mode':RETRIEVAL_MODE})
            for h in hits:
                text = h.get('evidence_text') or h.get('text') or ''
                if not text or h.get('is_citable') is False:
                    continue
                source = {'source_ref': f'K{len(knowledge)+1:02}', 'doc_id': h.get('doc_id'), 'is_2015_guideline':h.get('doc_id')==GUIDELINE_ID, 'document_name': h.get('doc_title') or next((d['doc_title'] for d in documents if d['doc_id'] == h.get('doc_id')), None), 'page_no': h.get('page_no'), 'chunk_id': h.get('chunk_id'), 'parse_run_id': h.get('parse_run_id'), 'projection_id': h.get('projection_id'), 'excerpt': text[:500], 'query': q, 'truncated_to_500': len(text)>500}
                knowledge.append(source)
        save(out / 'kb.searches.json', searches)
    save(out / 'record.sources.full.json', full_refs)
    prompt, skill_hash = sections()
    expected = [m['item_id'] for v in meds.values() for m in v['items']]
    if len(expected) != len(set(expected)): raise ValueError('duplicate_input_item_id')
    snapshot = {'encounter_ref': {'version_id': VERSION, 'generation_id': generation['generation_id'], 'parse_run_id': generation['parse_run_id']}, 'medication_partitions': meds, 'patient_facts': facts, 'reference_partitions':reference_partitions, 'knowledge_sources': knowledge, 'gaps': gaps, 'unresolved_count': len(raw['unresolved_items']), 'projection_status': raw['status'], 'projection_limitations': {code:sum(l.get('code')==code for l in raw['limitations']) for code in dict.fromkeys(l.get('code','unknown') for l in raw['limitations'])}, 'lab_selection_notes':selection_notes, 'ledger_item_ids':expected}
    user = {'instructions': '输入由宿主精简交付，不调用工具。按skill严格输出一个JSON对象。用顶层fact_refs列出所有报告使用的实际输入M/P编号；每个issue也只用fact_refs列这些输入编号，必须是顶层的子集。不输出facts、fact_ids、原文、页码或自定义事实编号，宿主会按编号补齐。ledger对ledger_item_ids中每个item_id恰好一行（不是每个药名，也不是M编号），即使字段相同也分别填行，不多不少；verdict只能是no_concern、issue:I1这类已输出问题编号或not_checked，reason不能为空。no_concern仅表示已检查范围未见可疑，不是临床正确。未获依据的临床知识写依据未核实。每个问题临床状态固定pending_pharmacist_review。保留限定语与来源边界，编码值不可自行解释。', 'contract_shape': CONTRACT, 'input': snapshot}
    system = '你是住院用药点评助手，结论只是提示，待药师审核。只能使用提供的病历事实与依据，不推测缺失信息。只输出JSON，不输出代码围栏、说明或JSON以外文本。\n\n' + prompt
    save(out / 'input.snapshot.json', snapshot)
    messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': js(user)}]
    save(out / 'messages.json', messages)
    tokenizer_bytes = Path(tokenizer_path).expanduser().read_bytes()
    (out/'tokenizer.json').write_bytes(tokenizer_bytes)
    tokens = count_input(messages, out/'tokenizer.json')
    save(out / 'input.tokens.json', tokens)
    baseline = v1_baseline(); save(out / 'v1.baseline.json', baseline)
    manifest = {'trial_version':'v2', 'created_at': datetime.now(timezone.utc).isoformat(), 'projection_path': str(projection), 'projection_sha256': digest(projection.read_text()), 'skill_sha256': skill_hash, 'input_sha256': digest(js(snapshot)), 'messages_sha256': digest(js(messages)), 'fact_index_sha256':digest(js(fact_index)), 'patient_fact_count': len(facts), 'medication_count': len(expected), 'unresolved_count': len(raw['unresolved_items']), 'partition_counts': {k:len(v['items']) for k,v in meds.items()}, 'reference_partition_counts':{k:v['count'] for k,v in reference_partitions.items()}, 'kb_search_count': len(queries), 'kb_delivered_passages': len(knowledge), 'guideline_doc_id':GUIDELINE_ID, 'guideline_search_hits':sum(search['guideline_hit'] for search in searches), 'retrieval_mode':RETRIEVAL_MODE, 'input_tokens':tokens, 'db_read_only': True, 'production_evidence_receipts': False, 'planned_calls':2, 'thinking':'disabled', 'note': '文字出处试跑；离线tokenizer计数非网关usage；没有正式receipt或临床判分'}
    save(out / 'manifest.json', manifest)
    if tokens['chatml_tokens'] >= 30000: raise ValueError('input_not_under_30000_tokens')
    print(js({'prepared': True, **{k: manifest[k] for k in ('patient_fact_count','medication_count','unresolved_count','partition_counts','kb_delivered_passages','input_tokens','guideline_search_hits')}}), flush=True)


def run_calls(out, settings, read_conn, timeout):
    manifest = verify_frozen(out)
    import httpx
    from app.llm.client import LLMClient
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route, assert_exact_resolved_provider
    from app.services.patient_record_models import TASKS
    from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
    if TASK not in TASKS:
        raise ValueError('not_patient_record_task')
    with read_conn() as conn:
        # resolve_model also provisions missing routes. Use its exact resolver directly,
        # deliberately excluding ensure_patient_record_task_routes and any writes.
        target = resolve_provider_for_exact_task_route(conn, task_name=TASK, capability='chat')
        target = assert_exact_resolved_provider(TASK, target)
    assert target.model_name == MODEL
    assert_model_allowed(target.model_name, target.model_alias, where='skill-trial')
    assert_api_base_allowed(target.api_base, where='skill-trial')
    messages = json.loads((out / 'messages.json').read_text())
    snapshot = json.loads((out / 'input.snapshot.json').read_text())
    local_settings = replace(settings, llm_retry_attempts=0, llm_timeout_seconds=timeout, llm_max_tokens=8192, llm_reasoning_split=True)
    # Inherit payload construction, thinking transport, remote-call path and ban guards.
    # Audit redirection is an in-process subclass; production files are untouched.
    class TrialClient(LLMClient):
        def __init__(self, folder):
            self.settings = local_settings
            self.folder = folder
            self.audit = []
            self._http = httpx.Client(timeout=httpx.Timeout(timeout, connect=10), event_hooks={'request':[self.capture_request], 'response':[self.capture_response]})
        def capture_request(self, request):
            save(self.folder / 'request.json', json.loads(request.content))
            # Never persist URL headers, Authorization or the resolved-provider object.
        def capture_response(self, response):
            response.read()
            (self.folder / 'response.raw.json').write_bytes(response.content)
        def _record_attempt_audit(self, **kw):
            row = {k:kw.get(k) for k in ('task_name','logical_call_id','retry_index','request_hash','status_code','elapsed_ms','usage','generation_controls')}
            row['error_type'] = type(kw['error']).__name__ if kw.get('error') else None
            self.audit.append(row)
            save(self.folder / 'audit.json', self.audit)
    for name, mode in RUNS:
        folder = out / name
        if (folder / 'metadata.json').exists():
            print(js({'skipped_existing': name}), flush=True); continue
        folder.mkdir(exist_ok=True)
        client = TrialClient(folder)
        meta = {'run': name, 'requested_thinking': mode, 'model_name': target.model_name, 'model_id': target.model_id, 'provider_id': target.provider_id, 'config_version': target.config_version, 'task_name': TASK, 'timeout_seconds':timeout, 'retry_attempts':0, 'input_sha256':digest(js(snapshot)), 'messages_sha256':manifest['messages_sha256'], 'timed_out':False, 'error_type':None}
        print(js({'starting':name}), flush=True)
        started = time.monotonic()
        try:
            # No directed structured tool: that path forcibly disables thinking.
            parsed, _, _ = client._remote_response(task_name=TASK, context={}, system_prompt=messages[0]['content'], task_prompt='', template_prompt='', allowed_tools=[], model_override=MODEL, resolved=target, source_context={'source_kind':'patient_record','source_id':VERSION}, generation_controls={'temperature':0.2,'top_p':0.9}, thinking_mode_override=mode, user_content_override=[{'type':'text','text':messages[1]['content']}], force_audit=True, strict_json=True)
            save(folder / 'client.parsed.json', parsed)
        except Exception as exc:
            meta['error_type'] = type(exc).__name__
            meta['timed_out'] = isinstance(exc, httpx.TimeoutException)
            # No exception strings: provider errors may include private request context.
        finally:
            meta['elapsed_seconds'] = round(time.monotonic()-started,3)
            client._http.close()
        raw_path = folder / 'response.raw.json'
        content = ''
        if raw_path.exists():
            try:
                body = json.loads(raw_path.read_text()); choice = body.get('choices',[{}])[0]; message = choice.get('message',{})
                content = message.get('content') or ''
                meta.update({'usage':body.get('usage',{}), 'finish_reason':choice.get('finish_reason'), 'returned_model':body.get('model'), 'reasoning_present':bool(message.get('reasoning_content') or message.get('reasoning') or message.get('reasoning_details')), 'reasoning_characters':len(js(message.get('reasoning_content') or message.get('reasoning') or message.get('reasoning_details') or ''))})
            except (ValueError,IndexError,AttributeError):
                pass
        (folder / 'output.raw.txt').write_text(content)
        request = json.loads((folder / 'request.json').read_text()) if (folder / 'request.json').exists() else {}
        meta['sent_enable_thinking'] = request.get('enable_thinking')
        meta['max_tokens'] = request.get('max_tokens')
        meta['gateway_thinking_status'] = 'reasoning_returned' if mode=='enabled' and meta.get('reasoning_present') else 'accepted_but_not_proven' if mode=='enabled' and meta.get('error_type') is None else 'request_failed' if mode=='enabled' else 'disabled_requested'
        try:
            obj = json.loads(content)
            meta['json_valid'] = isinstance(obj,dict)
            if isinstance(obj,dict): save(folder / 'output.json',obj)
        except (ValueError,TypeError):
            meta['json_valid'] = False
        save(folder / 'metadata.json',meta)
        print(js({k:meta.get(k) for k in ('run','elapsed_seconds','json_valid','timed_out','finish_reason','error_type','usage','gateway_thinking_status')}),flush=True)
        review(out)


def validate(obj, snapshot, fact_index):
    refs = fact_index['sources']
    kb = {s['source_ref']:s for s in snapshot['knowledge_sources']}
    inputs = snapshot['patient_facts'] + [m for p in snapshot['medication_partitions'].values() for m in p['items']]
    allowed = {f['input_id'] for f in inputs}
    top_refs = obj.get('fact_refs', []) if isinstance(obj.get('fact_refs'), list) else []
    issues = obj.get('issues', []) if isinstance(obj.get('issues'), list) else []
    cited_refs = [r for i in issues if isinstance(i,dict) and isinstance(i.get('fact_refs'),list) for r in i['fact_refs']]
    all_refs = top_refs + cited_refs
    facts = {}; checks = []
    for fid in all_refs:
        valid = isinstance(fid,str) and fid in allowed
        checks.append({'fact_ref':fid, 'valid':valid, 'reasons':[] if valid else ['input_id_not_delivered']})
        if valid:
            f = fact_index['facts'][fid]
            facts[fid] = {'valid':True, 'fact':f, 'sources':[refs[r] for r in f['record_refs']], 'input_ids':[fid]}
    duplicate_ids = [fid for fid in set(r for r in top_refs if isinstance(r,str)) if top_refs.count(fid)>1]
    # Drug vocabulary from delivered medication name fields, longest first. No
    # model judge or clinical dictionary. Also flag unknown Chinese dosage-form names.
    names = set()
    for p in inputs:
        if p['dimension']=='medication_order':
            for k in ('name','canonical_name'):
                n=p['raw_fields'].get(k)
                if n:
                    names.add(n)
                    stem = re.sub(r'^注射用', '', n)
                    stem = re.sub(r'(注射液|注射用粉针|胶囊|滴眼液|口服液|颗粒|片)$', '', stem)
                    if len(stem) >= 3: names.add(stem)
    issue_checks=[]
    for issue in obj.get('issues',[]) if isinstance(obj.get('issues'),list) else []:
        if not isinstance(issue,dict):
            issue_checks.append({'issue_id':None,'invalid_refs':['issue_not_object'],'unverified_mentions':[]});continue
        ids=issue.get('fact_refs',[])
        ids=ids if isinstance(ids,list) else []
        invalid=[fid for fid in ids if not isinstance(fid,str) or fid not in allowed]
        undeclared=[fid for fid in ids if fid not in top_refs]
        cited=[facts[fid] for fid in ids if isinstance(fid,str) and fid in facts]
        record_text='\n'.join(s['excerpt'] for f in cited for s in f['sources'])
        basis_text=[]; basis_checks=[]
        for b in issue.get('basis_refs',[]) if isinstance(issue.get('basis_refs'),list) else []:
            s=kb.get(b.get('source_ref')) if isinstance(b,dict) and isinstance(b.get('source_ref'),str) else None
            quote=b.get('excerpt','') if isinstance(b,dict) else ''
            ok=bool(s and isinstance(quote,str) and quote and norm(quote) in norm(s['excerpt']))
            basis_checks.append({'source_ref':b.get('source_ref') if isinstance(b,dict) else None,'valid':ok})
            if ok: basis_text.append(s['excerpt'])
        analysis='\n'.join(str(issue.get(k,'')) for k in ('problem','trigger','reasoning','recommendation'))
        mentioned=[]; remaining=norm(analysis)
        for n in sorted(names,key=len,reverse=True):
            if norm(n) in remaining:
                mentioned.append(n);remaining=remaining.replace(norm(n),' ')
        unknown=re.findall(r'[\u4e00-\u9fff]{2,18}(?:注射液|注射用粉针|胶囊|滴眼液|口服液|颗粒|片)',remaining)
        mentions=[('drug',n) for n in mentioned]+[('drug_candidate',n) for n in unknown]+[('number_unit',m.group()) for m in NUMBER.finditer(analysis)]
        mentions=list(dict.fromkeys(mentions))
        all_input='\n'.join(s['excerpt'] for s in refs.values())
        all_basis='\n'.join(s['excerpt'] for s in kb.values())
        unmatched=[]; matched=[]
        for typ,value in mentions:
            status='cited_record' if norm(value) in norm(record_text) else 'cited_basis_only' if norm(value) in norm('\n'.join(basis_text)) else 'elsewhere_in_input' if norm(value) in norm(all_input) or norm(value) in norm(all_basis) else 'not_found_in_input'
            item={'type':typ,'text':value,'match':status}
            (matched if status=='cited_record' else unmatched).append(item)
        issue_checks.append({'issue_id':issue.get('issue_id'),'problem':issue.get('problem'),'invalid_refs':invalid,'undeclared_refs':undeclared,'empty_fact_refs':not ids,'basis_checks':basis_checks,'basis_missing':not basis_checks or not all(b['valid'] for b in basis_checks),'unverified_mentions':unmatched,'matched_mentions':matched})
    ledger = obj.get('ledger',[]) if isinstance(obj.get('ledger'),list) else []
    expected = set(snapshot['ledger_item_ids'])
    ledger_ids = [r.get('item_id') if isinstance(r,dict) else None for r in ledger]
    present = {r for r in ledger_ids if isinstance(r,str)}
    issue_ids = {i.get('issue_id') for i in issues if isinstance(i,dict) and isinstance(i.get('issue_id'),str)}
    errors = []
    for row_index, row in enumerate(ledger):
        if not isinstance(row,dict): errors.append({'row':row_index,'error':'ledger_row_not_object'});continue
        verdict = row.get('verdict')
        verdict_ok = verdict in ('no_concern','not_checked') or (isinstance(verdict,str) and verdict.startswith('issue:') and verdict[6:] in issue_ids)
        if not verdict_ok: errors.append({'row':row_index,'error':'invalid_verdict_or_unknown_issue'})
        if not isinstance(row.get('reason'),str) or not row['reason'].strip(): errors.append({'row':row_index,'error':'reason_missing'})
    duplicates = sorted(i for i in present if ledger_ids.count(i)>1)
    ledger_check = {'expected_count':len(expected), 'row_count':len(ledger), 'covered_count':len(expected & present),
                    'coverage_rate':len(expected & present)/len(expected) if expected else None,
                    'missing':sorted(expected-present), 'extra':[i for i in ledger_ids if not isinstance(i,str) or i not in expected],
                    'duplicates':duplicates, 'row_errors':errors,
                    'not_checked':[r['item_id'] for r in ledger if isinstance(r,dict) and r.get('verdict')=='not_checked' and isinstance(r.get('item_id'),str) and r.get('item_id') in expected],
                    'exactly_one_row_per_item':not (expected-present or present-expected or duplicates or errors) and len(ledger)==len(expected)}
    valid_count = sum(c['valid'] for c in checks)
    return {'fact_checks':checks,'invalid_fact_refs':[c['fact_ref'] for c in checks if not c['valid']],
            'duplicate_fact_refs':duplicate_ids,'fact_ref_count':len(checks), 'valid_fact_ref_count':valid_count,
            'fact_refs_validity_rate':valid_count/len(checks) if checks else None,
            'top_level_fact_ref_count':len(top_refs), 'ledger':ledger_check, 'issues':issue_checks,
            'unverified_mention_count':sum(len(i['unverified_mentions']) for i in issue_checks),
            'valid_fact_count':len(facts)}, facts


def contract_errors(obj, snapshot, checks):
    errors=[]
    for key in ('fact_refs','ledger','issues','gaps'):
        if not isinstance(obj.get(key),list):errors.append(key + '_not_list')
    encounter=obj.get('encounter_ref')
    if not isinstance(encounter,dict) or any(encounter.get(k)!=snapshot['encounter_ref'][k] for k in ('version_id','generation_id')):
        errors.append('encounter_identity_mismatch')
    if 'facts' in obj or 'fact_ids' in obj:errors.append('v1_fact_contract_not_allowed')
    if not isinstance(obj.get('overall_summary'),str):errors.append('overall_summary_not_string')
    if checks['invalid_fact_refs']:errors.append('invalid_fact_refs')
    if checks['duplicate_fact_refs']:errors.append('duplicate_top_level_fact_refs')
    if not checks['ledger']['exactly_one_row_per_item']:errors.append('ledger_not_exact_coverage')
    required={'issue_id','problem','trigger','reasoning','fact_refs','basis_refs','recommendation','basis_status','clinical_review_status'}
    issue_ids=[]
    for i in obj.get('issues',[]) if isinstance(obj.get('issues'),list) else []:
        if not isinstance(i,dict) or not required.issubset(i):errors.append('issue_missing_fields');continue
        if not isinstance(i['issue_id'],str) or not re.fullmatch(r'I[1-9]\d*',i['issue_id']):errors.append('issue_id_invalid')
        issue_ids.append(i['issue_id'])
        if 'fact_ids' in i or not isinstance(i['fact_refs'],list):errors.append('issue_fact_refs_contract_invalid')
        if not isinstance(i['basis_refs'],list):errors.append('basis_refs_not_list')
        for field in ('problem','trigger','reasoning','recommendation'):
            if not isinstance(i[field],str):errors.append(field+'_not_string')
        if i['clinical_review_status']!='pending_pharmacist_review':errors.append('clinical_status_mismatch')
        if i['basis_status'] not in ('source_verified','unverified','not_found'):errors.append('basis_status_invalid')
        if i['basis_status']=='source_verified' and not i['basis_refs']:errors.append('source_verified_without_basis')
    if len({js(i) for i in issue_ids})!=len(issue_ids):errors.append('duplicate_issue_id')
    if any(c.get('undeclared_refs') for c in checks['issues']):errors.append('issue_ref_not_in_top_level')
    if any(c.get('empty_fact_refs') for c in checks['issues']):errors.append('issue_without_fact_refs')
    if any(c.get('basis_checks') and not all(b['valid'] for b in c['basis_checks']) for c in checks['issues']):errors.append('basis_ref_invalid')
    return list(dict.fromkeys(errors))


def review(out):
    manifest=verify_frozen(out)
    snapshot=json.loads((out/'input.snapshot.json').read_text())
    fact_index=json.loads((out/'fact.index.json').read_text())
    tokens=manifest['input_tokens']
    baseline=json.loads((out/'v1.baseline.json').read_text())
    report=['# 27B 住院用药点评试跑 v2', '', '仅核对输入出处、格式、文字提及和覆盖；不做临床判分。模型分析均待药师审核。', '',
            '## 固定输入与边界', '', f'版本 `{VERSION}`；generation `{snapshot["encounter_ref"]["generation_id"]}`；输入SHA256 `{manifest["input_sha256"]}`。', '',
            f'医嘱/出院带药条目 {manifest["medication_count"]}（分区 {js(manifest["partition_counts"])}）；患者事实 {manifest["patient_fact_count"]}；待判定 {manifest["unresolved_count"]}，仅交付计数。',
            f'仅供参考分区计数：{js(manifest["reference_partition_counts"])}。仅交付计数和摘要，不包含条目字段或原文。',
            f'投影状态 `{snapshot["projection_status"]}`，不能保证原始病历清单完整；台账覆盖只针对已交付的医嘱/出院带药 item_id。', '',
            f'输入离线实测：内容 {tokens["content_tokens"]} tokens；含公开Qwen3关闭思考ChatML模板 {tokens["chatml_tokens"]} tokens；{tokens["characters"]} 字符、{tokens["utf8_bytes"]} UTF-8字节。',
            f'计数方法：{tokens["method"]}；tokenizer SHA256 `{tokens["tokenizer_sha256"]}`。目标 <30000；本机模型别名的精确模板/tokenizer未确认，网关 prompt_tokens 待 run 回填。', '',
            'facts 改为 fact_refs，仅允许实际交付M/P编号；原文、页码、字段从冻结 fact.index.json 按编号补齐，不用模型改写文本验证出处。有效率按顶层和每问题引用的全部出现次数计算；空引用显示 N/A。重复顶层编号、问题引用未在顶层声明另作契约错误。',
            'ledger 每个输入 item_id 恰好一行；核对 missing、extra、duplicates、verdict 和非空 reason。not_checked 计入台账覆盖但单独列出，不代表已检查。no_concern 也不代表临床正确。',
            '药名与数值沿用v1的NFKC/大小写/空白子串核对，不换算单位、不校验算术或否定时序。仅依据命中、输入别处命中、输入无命中分别记录；计算结果和指南阈值的未命中不等同编造。来源存在不证明适用性，试跑不证明正式receipt或保存门已接通。', '',
            '## 检索', '', f'检索 {manifest["kb_search_count"]} 次，每次最多3个结果，每片段≤500字；模式 `{manifest["retrieval_mode"]}`，不调用 embedding/rerank/点评模型。新增2015指南命中问题数 {manifest["guideline_search_hits"]}/3。']
    searches=json.loads((out/'kb.searches.json').read_text())
    for idx,search in enumerate(searches,1):
        report+=['',f'{idx}. {search["query"]}；2015指南命中={search["guideline_hit"]}']
        for k in snapshot['knowledge_sources']:
            if k['query']==search['query']:report.append(f'   - {k["source_ref"]}：《{k["document_name"]}》p{k["page_no"]}；doc_id={k["doc_id"]}；2015指南={k["is_2015_guideline"]}')
    report+=['','## 运行概况','', '|运行|秒|严格JSON|契约|问题数|未核实提及|超时|网关token 输入/输出|', '|---|---:|---|---|---:|---:|---|---|']
    runs=[]
    for name,_ in RUNS:
        folder=out/name
        if not (folder/'metadata.json').exists():
            report.append(f'|{name}|—|未运行|未运行|—|—|—|—|');continue
        meta=json.loads((folder/'metadata.json').read_text())
        # Always reparse unrepaired content; output.json/client.parsed is not a strict JSON proof.
        try:
            obj=json.loads((folder/'output.raw.txt').read_text());json_valid=isinstance(obj,dict)
        except (ValueError,OSError):obj={};json_valid=False
        if not json_valid:obj={}
        checks,facts=validate(obj,snapshot,fact_index)
        errors=contract_errors(obj,snapshot,checks)
        if meta.get('input_sha256')!=manifest['input_sha256'] or meta.get('messages_sha256')!=manifest['messages_sha256']:errors.append('run_input_hash_mismatch')
        if meta.get('requested_thinking')!='disabled' or meta.get('sent_enable_thinking') is not False:errors.append('thinking_not_disabled')
        if meta.get('reasoning_present'):errors.append('thinking_returned_despite_off_request')
        contract=bool(json_valid and not errors)
        meta.update({'json_valid':json_valid,'contract_valid':contract,'issue_count':len(checks['issues']),'unverified_mention_count':checks['unverified_mention_count'],'valid_fact_count':checks['valid_fact_count'],'fact_refs_validity_rate':checks['fact_refs_validity_rate'],'format_errors':errors,'ledger_coverage':checks['ledger']})
        save(folder/'checks.json',checks);save(folder/'metadata.json',meta)
        save(folder/'facts.resolved.json',facts)
        usage=meta.get('usage',{})
        report.append(f'|{name}|{meta["elapsed_seconds"]}|{json_valid}|{contract}|{meta["issue_count"]}|{checks["unverified_mention_count"]}|{meta["timed_out"]}|{usage.get("prompt_tokens","N/A")}/{usage.get("completion_tokens","N/A")}|')
        runs.append((name,meta,obj,checks,facts))
    report+=['','## 台账覆盖与事实引用','', '|运行|医嘱/出院条目N|台账行|覆盖ID|missing|extra|duplicates|not_checked|有效fact_refs/全部|有效率|','|---|---:|---:|---:|---|---|---|---|---|---|']
    for name,_ in RUNS:
        row=next((r for r in runs if r[0]==name),None)
        if row is None:
            report.append(f'|{name}|{manifest["medication_count"]}|未运行|—|—|—|—|—|—|—|');continue
        c=row[3];l=c['ledger'];rate=c['fact_refs_validity_rate']
        report.append(f'|{name}|{l["expected_count"]}|{l["row_count"]}|{l["covered_count"]}|{js(l["missing"])}|{js(l["extra"])}|{js(l["duplicates"])}|{js(l["not_checked"])}|{c["valid_fact_ref_count"]}/{c["fact_ref_count"]}|{f"{rate:.2%}" if rate is not None else "N/A"}|')
    report+=['','## 对照 v1','', 'v1基线在 prepare 时只读冻结。v2尚未运行的指标记为未运行，不能推断质量提升；v1全文照抄事实有效率与v2编号存在率不是同一指标。', '', '|v1运行|秒|严格JSON|契约|问题数|超时|网关输入token|照抄事实有效/全部|','|---|---:|---|---|---:|---|---:|---|']
    for r in baseline['runs']:
        report.append(f'|{r["run"]}|{r["elapsed_seconds"]}|{r["json_valid"]}|{r["contract_valid"]}|{r["issue_count"]}|{r["timed_out"]}|{(r.get("usage") or {}).get("prompt_tokens","N/A")}|{r["valid_fact_count"]}/{r["fact_count"]}|')
    report+=['', 'v1：全分区82条、199项患者事实及全部原文，关闭思考输入142024 tokens；无逐条台账，PPI检索问题不来自医嘱/出院药品。',
             f'v2：只交付{manifest["medication_count"]}条医嘱/出院药品、{manifest["patient_fact_count"]}项限定患者事实；事实原文在宿主侧；两次均关闭思考；新增逐条台账及ID核对。离线ChatML测量为{tokens["chatml_tokens"]} tokens，和v1网关usage口径不同，不给精确降幅。',
             'v2检索问题由交付的药名、手术和年龄派生，新增指南是否命中逐问题记录；本次无模型调用使用纯词法检索，与v1可能尝试的混合检索不同。', '',
             f'已完成v2点评模型调用 {len(runs)}/2；prepare不证明模型效果、耗时或临床正确性。', '', '## 两次清单异同','', '按原始问题标题分组；comparison.json保存标题Jaccard和逐药问题映射，不将同义问题自动合并。']
    mapping={}
    for name,_,obj,_,_ in runs:
        for i in obj.get('issues',[]) if isinstance(obj.get('issues'),list) else []:
            if isinstance(i,dict):mapping.setdefault(str(i.get('problem','')),[]).append(name)
    for problem,names in mapping.items():report.append(f'- {problem}：{", ".join(names)}')
    med_names=sorted({m['raw_fields']['name'] for v in snapshot['medication_partitions'].values() for m in v['items']})
    comparison={'v1_baseline':baseline,'problem_title_runs':mapping,'drug_issue_runs':{},'pairwise_title_jaccard':[]}
    for med in med_names:
        comparison['drug_issue_runs'][med]={name:[i.get('problem') for i in obj.get('issues',[]) if isinstance(i,dict) and norm(med) in norm(js(i))] for name,_,obj,_,_ in runs}
    for idx,(a,_,oa,_,_) in enumerate(runs):
        aa={norm(i.get('problem','')) for i in oa.get('issues',[]) if isinstance(i,dict)}
        for b,_,ob,_,_ in runs[idx+1:]:
            bb={norm(i.get('problem','')) for i in ob.get('issues',[]) if isinstance(i,dict)}
            comparison['pairwise_title_jaccard'].append({'a':a,'b':b,'intersection':len(aa&bb),'union':len(aa|bb),'jaccard':len(aa&bb)/len(aa|bb) if aa|bb else None})
    save(out/'comparison.json',comparison)
    for name,meta,obj,checks,facts in runs:
        report+=['',f'## {name}', '', f'请求thinking={meta["requested_thinking"]}；发送enable_thinking={meta.get("sent_enable_thinking")}；finish_reason={meta.get("finish_reason")}；错误={meta.get("error_type")}。',
                 f'契约错误：{js(meta["format_errors"])}。', '', '### 宿主按编号补齐的事实（出处存在，不代表临床正确）','']
        for fid,f in facts.items():
            report.append(f'- **{fid}**：`{js(f["fact"]["raw_fields"])}`')
            for source in f['sources']:report.append(f'  - {source["document_label"]} p{source.get("page_no")} / {source.get("document_id")} / {source["source_ref"]}：{source.get("excerpt", "")}')
        report+=['',f'无效ID（顶层及问题引用）：{js(checks["invalid_fact_refs"])}', '', '### 逐药检查台账（模型自报）', '', '```json',json.dumps(obj.get('ledger'),ensure_ascii=False,indent=2),'```', '', '### 模型分析（待药师审核）','']
        for idx,i in enumerate(obj.get('issues',[]) if isinstance(obj.get('issues'),list) else []):
            if not isinstance(i,dict):continue
            c=checks['issues'][idx]
            report+=[f'#### {i.get("issue_id")} {i.get("problem")}', '',f'- 引用事实：{js(i.get("fact_refs"))}',f'- 触发：{i.get("trigger")}',f'- 推理：{i.get("reasoning")}',f'- 建议：{i.get("recommendation")}',f'- 依据状态（模型自报）：{i.get("basis_status")}；临床：待药师审核',f'- 字面核对：无效引用={js(c["invalid_refs"])}；未在顶层声明={js(c.get("undeclared_refs",[]))}；缺少fact引用={c["empty_fact_refs"]}；依据缺失/不合法={c["basis_missing"]}']
            for basis in i.get('basis_refs',[]) if isinstance(i.get('basis_refs'),list) else []:
                source=next((source for source in snapshot['knowledge_sources'] if isinstance(basis,dict) and source['source_ref']==basis.get('source_ref')),None)
                report.append(f'- 依据摘录：{source.get("document_name") if source else "未知来源"} p{source.get("page_no") if source else "?"} / {js(basis)}')
            report+=['','未在有效引用病历事实中匹配的提及：','', '|类型|文字|匹配位置|','|---|---|---|']
            for m in c['unverified_mentions']:report.append(f'|{m["type"]}|{m["text"]}|{m["match"]}|')
        report+=['','缺口（模型输出）：','', '```json',json.dumps(obj.get('gaps'),ensure_ascii=False,indent=2),'```','',f'总体说明：{obj.get("overall_summary", "未提供")}']
        body=norm(js(obj.get('issues',[])))
        report+=['','输入药名未在问题清单提及（不能据此判断临床漏报或未检查）：', '', '、'.join(n for n in med_names if norm(n) not in body)]
    (out/'REVIEW-v2.md').write_text('\n'.join(report)+'\n')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=('prepare','run','review'),required=True)
    p.add_argument('--output',type=Path,default=DEFAULT_OUT)
    p.add_argument('--projection')
    p.add_argument('--tokenizer',type=Path,help='Local public Qwen3 tokenizer.json for offline prepare counting; no model call')
    p.add_argument('--timeout',type=int,default=240)
    # v2 never enables dotenv loading; credentials must already be injected.
    a=p.parse_args();out=a.output.expanduser().resolve()
    if out.is_relative_to(ROOT) or out==ROOT:raise SystemExit('output_must_be_outside_repository')
    if out==V1_OUT.resolve() or out.is_relative_to(V1_OUT.resolve()):raise SystemExit('v1_output_is_read_only')
    os.umask(0o077);out.mkdir(parents=True,exist_ok=True)
    if a.mode=='review':review(out);return
    allow_cfg=os.getenv('TRIAL_ALLOW_PLATFORM_CONFIG')=='1'
    settings,read_conn=setup(allow_cfg,out)
    if a.mode == 'prepare':
        if (out/'messages.json').exists():raise SystemExit('frozen_input_exists_choose_new_output_or_run')
        if a.tokenizer is None:raise SystemExit('prepare_requires_local_tokenizer')
        prepare(out,read_conn,a.projection,a.tokenizer)
    if a.mode == 'run':
        if not allow_cfg and not os.getenv('SETTINGS_ENCRYPTION_KEY'):
            raise SystemExit('registry_credential_not_injected_no_dotenv_read')
        run_calls(out,settings,read_conn,a.timeout)
    review(out)


if __name__=='__main__':
    main()
