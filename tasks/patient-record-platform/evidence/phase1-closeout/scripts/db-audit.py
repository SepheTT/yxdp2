#!/usr/bin/env python3
# 用法：共享 backend/.venv/bin/python db-audit.py [--snapshot VERSION OUTPUT] [--compare BEFORE]
# 只读 prp_dev；不导入应用、不读 .env。默认输出违规 ID 和 inventory.json；零违规才退出 0。
# snapshot 用于中断前/停止后/完成后；compare 要求原成功页不变且最终 119/119。
import argparse, collections, hashlib, json, pathlib, sys
import psycopg
from psycopg.rows import dict_row
P=pathlib.Path(__file__).resolve().parent.parent/'results'; P.mkdir(exist_ok=True)
def digest(p):
 h=hashlib.sha256()
 with pathlib.Path(p).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest()
def j(s): return json.loads(s) if isinstance(s,str) else s
a=argparse.ArgumentParser();a.add_argument('--snapshot',nargs=2);a.add_argument('--compare');args=a.parse_args()
errors=[];notes=[]
def fail(kind,**ids): errors.append({'check':kind,**ids})
with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_dev',row_factory=dict_row,options='-c default_transaction_read_only=on -c statement_timeout=60000') as c:
 c.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
 assert c.execute('SELECT current_database() AS db').fetchone()['db']=='pharmacy_review_prp_dev'
 def rows(sql,params=()):return c.execute(sql,params).fetchall()
 if args.snapshot:
  vid,dest=args.snapshot
  ps=rows('SELECT p.* FROM document_parse_pages p JOIN encounter_versions v USING(parse_run_id) WHERE v.version_id=%s ORDER BY p.page_no',(vid,))
  snap={'version':vid,'pages':ps,'batches':rows('SELECT b.* FROM patient_record_parse_batches b JOIN encounter_versions v USING(parse_run_id) WHERE v.version_id=%s',(vid,))}
  pathlib.Path(dest).write_text(json.dumps(snap,indent=2))
  good={'success','low_confidence','suspected_blank'}
  if args.compare:
   old=json.loads(pathlib.Path(args.compare).read_text()); assert old['version']==vid
   before=[p for p in old['pages'] if p['status'] in good]; assert 0<len(before)<119,'中断基线必须在处理中'
   current={p['page_no']:p for p in ps}
   for p in before:
    for k in ('attempts','artifact_sha256','raw_response_sha256','updated_at'):
     if current.get(p['page_no'],{}).get(k)!=p[k]:fail('成功页被重做',page=p['page_no'],field=k)
   if len(ps)!=119 or set(current)!=set(range(1,120)) or any(p['status'] not in good for p in ps):fail('未达到119/119')
  print(json.dumps({'counts':dict(collections.Counter(p['status'] for p in ps)),'violations':errors},ensure_ascii=False));sys.exit(bool(errors))
 vs=rows('SELECT v.*,f.stored_path FROM encounter_versions v LEFT JOIN files f USING(file_id)')
 es=rows('SELECT * FROM encounters');em={e['encounter_id']:e for e in es}
 merges=rows('SELECT * FROM encounter_merges'); mm={m['source_encounter_id']:m['target_encounter_id'] for m in merges}
 def root(e):
  seen=set()
  while e in mm:
   if e in seen:fail('合并循环',id=e);break
   seen.add(e);e=mm[e]
  return e
 pages=rows('SELECT p.* FROM document_parse_pages p JOIN encounter_versions v USING(parse_run_id)')
 units=rows('SELECT u.* FROM document_content_units u JOIN encounter_versions v USING(parse_run_id)')
 bypage=collections.defaultdict(list)
 for u in units:bypage[(u['parse_run_id'],u['page_no'])].append(u)
 counts={}; samples=[]
 real=pathlib.Path(__file__).resolve().parents[2]/'m2a-real'
 hashes={json.loads((real/f's{i}.json').read_text())['file_hash']:(f's{i}',n) for i,n in [(1,49),(2,17),(3,119)]}
 import fitz
 for v in vs:
  vid=v['version_id'];eid=v['encounter_id'];run=v['parse_run_id']
  if eid is None:notes.append({'pending_identity':vid}) # 待确认上传按设计还没有就诊
  elif eid not in em or em[eid]['uploaded_by']!=v['uploaded_by']:fail('版本归属',id=vid)
  try:
   if digest(v['stored_path'])!=v['file_sha256']:fail('原件哈希',id=vid)
   with fitz.open(v['stored_path']) as pdf:n=len(pdf)
  except Exception:fail('原件不可读',id=vid);continue
  pp=[p for p in pages if p['parse_run_id']==run];counts[vid]=n
  if sorted(p['page_no'] for p in pp)!=list(range(1,n+1)):fail('缺页或重复页',id=vid)
  binding=rows('SELECT source_document_id,source_file_id FROM document_parse_runs WHERE parse_run_id=%s',(run,))
  if not binding or binding[0]['source_document_id']!=v['document_id'] or binding[0]['source_file_id']!=v['file_id']:fail('解析归属',id=vid)
  if v['file_sha256'] in hashes and eid and pp and all(p['status'] in {'success','low_confidence','suspected_blank'} for p in pp):
   label,expected=hashes[v['file_sha256']]
   samples.append({**{k:v[k] for k in ('version_id','encounter_id','uploaded_by','status','revision','file_sha256','parse_run_id','document_id')},'sample':label,'pages':expected})
  for p in pp:
   key={'version':vid,'page':p['page_no']}
   if not p['artifact_path']:
    if p['status'] in {'success','low_confidence','suspected_blank'}:fail('成功页缺制品',**key)
    else:notes.append({'unfinished':key})
    continue
   try:
    if digest(p['artifact_path'])!=p['artifact_sha256']:fail('转录哈希',**key)
    payload=json.loads(pathlib.Path(p['artifact_path']).read_text())
    if not p['raw_response_path']:fail('缺原始响应',**key)
    elif digest(p['raw_response_path'])!=p['raw_response_sha256']:fail('原响应哈希',**key)
    actual=bypage[(run,p['page_no'])];expected_ids=set()
    for coll in ('blocks','tables','image_regions','unrecognized_regions'):
     for i,item in enumerate(payload.get(coll,[])):
      uid=f"{p['page_no']}:{coll}:{i}";expected_ids.add(uid)
      matches=[u for u in actual if u['unit_id']==uid]
      if len(matches)!=1 or j(matches[0]['content_json'])!=item:fail('目录内容丢失或变更',unit=uid,**key)
    extra=[u['unit_id'] for u in actual if u['unit_id'] not in expected_ids and ':page_text:' not in u['unit_id']]
    if extra:fail('目录额外单元',units=extra,**key)
   except Exception as exc:fail('制品核对异常',error=type(exc).__name__,**key)
 # 当前和历史已发布事实均检查；来源的单位、页、摘录、版本绑定，不仅检查非空。
 fs=rows("SELECT f.*,g.version_id,g.parse_run_id FROM encounter_facts f JOIN encounter_fact_generations g USING(generation_id) WHERE g.status IN ('published','superseded')")
 um={(u['parse_run_id'],u['unit_id']):u for u in units}
 for f in fs:
  ss=rows('SELECT * FROM encounter_fact_sources WHERE generation_id=%s AND occurrence_id=%s',(f['generation_id'],f['occurrence_id']))
  if not ss:fail('事实无出处',id=f['fact_id'])
  version=next((v for v in vs if v['version_id']==f['version_id']),None)
  binding=rows('SELECT source_document_id,source_file_id FROM document_parse_runs WHERE parse_run_id=%s',(f['parse_run_id'],))
  if not version or not binding or binding[0]['source_document_id']!=version['document_id'] or binding[0]['source_file_id']!=version['file_id']:fail('已发布事实版本绑定失效',id=f['fact_id'])
  for s in ss:
   u=um.get((f['parse_run_id'],s['unit_id']));p=j(s['payload_json'])
   if u is None:
    historical=rows('SELECT * FROM document_content_units WHERE parse_run_id=%s AND unit_id=%s',(f['parse_run_id'],s['unit_id']))
    u=historical[0] if historical else None
   if not u or u['page_no']!=s['page_no'] or not p.get('excerpt'):fail('事实出处失效',id=s['source_id']);continue
   # 表格摘录可能包含拼接的格子文字，精确内容门禁由既有来源测试补证；这里检查保存的原始内容。
   norm=lambda x:''.join(str(x).split())
   if norm(p['excerpt']) not in norm(u['full_text']) and norm(p['excerpt']) not in norm(json.dumps(j(u['content_json']),ensure_ascii=False)):fail('出处摘录需复核',id=s['source_id'])
   if p.get('version_id',f['version_id'])!=f['version_id']:fail('出处串版',id=s['source_id'])
 for m in merges:
  s=em.get(m['source_encounter_id']);t=em.get(m['target_encounter_id'])
  if not s or not t or s['uploaded_by']!=t['uploaded_by'] or s['revision']<=m['source_revision'] or t['revision']<=m['target_revision'] or not m['reason']:fail('合并前后不一致',id=m['merge_id'])
  root(m['source_encounter_id'])
 vm={v['version_id']:v for v in vs};latest={}
 for e in sorted(rows('SELECT * FROM encounter_lifecycle_events'),key=lambda x:(x['created_at'],x['event_id'])):
  before=j(e['before_state_json']);after=j(e['after_state_json']);ids=j(e['affected_version_ids_json'])
  if set(ids)!=set(before) or set(ids)!=set(after):fail('事件范围不一致',id=e['event_id'])
  for vid in ids:
   if vid not in vm:fail('作废数据被删除',id=vid);continue
   b=before.get(vid,{});a=after.get(vid,{})
   if a.get('status')!=('voided' if e['action']=='void' else 'active') or a.get('revision')!=b.get('revision',0)+1:fail('事件前后状态',id=e['event_id'])
   if vid in latest and b.get('status')!=latest[vid].get('status'):fail('事件链断裂',id=vid)
   latest[vid]=a
 for vid,a in latest.items():
  if vm[vid]['status']!=a['status'] or vm[vid]['revision']<a['revision']:fail('事件与现状不一致',id=vid)
 for v in vs:
  if v['status']=='voided' and v['version_id'] not in latest:fail('作废无事件',id=v['version_id'])
 users=rows('SELECT user_id,username FROM users WHERE username=ANY(%s)',(['prp_member_a','prp_member_b','prp_admin','prp_viewer','prp_chatfirst'],))
 inventory={'users':{u['username']:u['user_id'] for u in users},'versions':[{k:v[k] for k in ('version_id','encounter_id','uploaded_by','status','revision','file_sha256','document_id')} for v in vs], 'encounters':[{**{k:e[k] for k in ('encounter_id','uploaded_by','revision')},'root':root(e['encounter_id'])} for e in es],'merges':merges,'samples':samples}
 (P/'inventory.json').write_text(json.dumps(inventory,indent=2))
 (P/'db-audit.json').write_text(json.dumps({'violations':errors,'notes':notes,'versions':len(vs),'facts':len(fs),'pages':len(pages)},ensure_ascii=False,indent=2))
 print(json.dumps({'violations':len(errors),'versions':len(vs),'facts':len(fs),'pages':len(pages)}))
 sys.exit(bool(errors) or not vs)
