"""本轮白名单现场核验与编排；不读取真实进程环境。"""
import sys
sys.dont_write_bytecode=True
import safety
import collections,hashlib,json,re,subprocess
import reproof as r
import run_reproof as run
OLD=r.OUT.parent/'record-real-acceptance-2026-10-25d.evidence'
def assets(name):
 inv=json.loads((OLD/'inventory.json').read_text());vids=sorted({x['skill_version_id'] for x in inv})
 with r.db() as c:
  rows=c.execute('SELECT v.skill_version_id,s.status,v.is_published,v.snapshot_digest FROM skill_versions v JOIN skills s USING(skill_id) WHERE v.skill_version_id=any(%s) ORDER BY v.skill_version_id',(vids,)).fetchall()
 r.dump(name,rows)
def listener(name):
 raw=subprocess.check_output(['/usr/sbin/lsof','-nP','-iTCP:8000','-sTCP:LISTEN','-Fpc'],text=True)
 pids=[int(x[1:]) for x in raw.splitlines() if x.startswith('p')];cwd={}
 for pid in pids:
  info=subprocess.check_output(['/usr/sbin/lsof','-a','-p',str(pid),'-d','cwd','-Fn'],text=True)
  cwd[str(pid)]=[x[1:] for x in info.splitlines() if x.startswith('n')]
 r.dump(name,dict(port=8000,pids=pids,cwd=cwd))
def scan():
 counts=[];candidates=[]
 with r.db() as c:
  rows=c.execute('SELECT v.version_id,v.source_kind,u.page_no,u.full_text FROM encounter_versions v JOIN document_content_units u ON u.parse_run_id=v.parse_run_id ORDER BY v.version_id,u.page_no,u.order_index').fetchall()
 for row in rows:
  n=len(re.findall(r'\d{2}-\d{4}:\d{2}',row['full_text']))
  if n:candidates.append(dict(version_prefix=row['version_id'][:8],source_kind=row['source_kind'],page_no=row['page_no'],glued_matches=n))
 r.dump('glued-source-scan.json',dict(pattern=r'\d{2}-\d{4}:\d{2}',units_scanned=len(rows),matching_units=len(candidates),matches=sum(x['glued_matches'] for x in candidates),candidates=candidates))
 print('粘连扫描',len(rows),'单元；命中',len(candidates),'单元',sum(x['glued_matches'] for x in candidates),'处；候选',candidates[:16],flush=True)
def owners():
 old=json.loads((OLD/'reused-owner-hashes.json').read_text());result=[]
 for x in old:
  now=hashlib.sha256((r.ROOT/x['path']).read_bytes()).hexdigest()
  result.append(dict(path=x['path'],previous_sha256=x['current_sha256'],current_sha256=now,unchanged=now==x['current_sha256']))
 assert all(x['unchanged'] for x in result);r.dump('reused-owner-hashes.json',result)
 before=json.loads((r.OUT/'snapshot-before.json').read_text());prev=json.loads((OLD/'snapshot-before.json').read_text())
 changes=subprocess.check_output(['git','diff','--name-only',prev['code_revision'],before['code_revision'],'--','backend'],text=True).splitlines()
 r.dump('change-impact.json',dict(previous_revision=prev['code_revision'],current_revision=before['code_revision'],relative_user_base='c1fe1ceea',changed_dependencies=[k for k,v in before['dependencies'].items() if v!=prev['dependencies'][k]],backend_changes=changes))
if __name__=='__main__':
 mode=sys.argv[1]
 if mode=='prepare':assets('assets-before.json');listener('listener-before.json');owners();scan()
 elif mode=='stage1':
  parent=next(x['run_id'] for x in run.inventory() if x['name'].startswith('正式批量'))
  run.preview('材料计算-7e68b798');run.preview('材料计算-ddacf3e9')
  run.wait_runs([parent]);run.finish_batch(parent)
 elif mode=='retry_batch':
  run.batch(wait=True)
  rid=next(x['run_id'] for x in reversed(run.inventory()) if x['name'].startswith('正式批量'))
  items=run.inventory()
  for x in items:
   if x.get('run_id')==rid:x['attempt']=2
  r.dump('inventory.json',items)
 elif mode=='original':run.preview('原版单跑-4459ee6d')
 elif mode=='target':
  with r.db() as c:
   inv=json.loads((OLD/'inventory.json').read_text());old=next(x for x in inv if x['name']=='无年份日期差-范围修正-ddacf3e9')
   row=c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(old['run_id'],)).fetchone()
  req=dict(skill_id=old['skill_id'],skill_version_id=old['skill_version_id'],general_input=r.obj(row['inputs_json'])['general_input'])
  focus='本次仅核对原文第25页两个日期时刻间的时间差，不判断临床适当性。先调用 patient_record_read_original(page_no=25)，有 continuation 则续读。找到同一条原文医嘱的开始与停止日期时刻，停止时间可能是 MM-DD 与 HH:MM 直接粘连；优先选择这种粘连原文。value 照原文数字和格式，不补年份、不补时刻，不借相邻数字；允许日期与时刻间仅空白差异。subrange 使用工具返回 source_ref 的已交付 excerpt 的绝对 start/end，可直接用含两个时间的整段范围，勿手数或改为相对偏移。调用 calculate_record_values(operation=hours_between, inputs unit=datetime, output_unit=h)，并对同一对输入再调用 days_between/output_unit=天。若 computed，把两条返回的 fact_id、完整 calculation 原样放进最终 facts，assertion=工具 text，record_refs 可省略由宿主补。missing 最多核对范围修正一次，仍失败如实列 gaps。仅此两项。'
  req['general_input']['focus_scope']=focus
  r.dump('targeted-request.json',dict(name='粘连日期时刻-ddacf3e9',input_field='focus_scope',focus_scope=focus,focus_sha256=hashlib.sha256(focus.encode()).hexdigest(),asset_source_run_id=old['run_id']))
  rid=r.launch('粘连日期时刻-ddacf3e9',req)['run_id'];run.wait_runs([rid])
 elif mode=='after':assets('assets-after.json');listener('listener-after.json')
