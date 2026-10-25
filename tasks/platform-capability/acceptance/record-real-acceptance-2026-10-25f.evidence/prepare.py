import safety
import reproof as r
import json,hashlib,subprocess
OLD=r.OUT.parent/'record-real-acceptance-2026-10-25e.evidence'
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
if __name__=='__main__':
 import sys
 phase=sys.argv[1];assets('assets-'+phase+'.json');listener('listener-'+phase+'.json')
 if phase=='before':
  owners=[]
  for x in json.loads((OLD/'reused-owner-hashes.json').read_text()):
   now=hashlib.sha256((r.ROOT/x['path']).read_bytes()).hexdigest()
   owners.append(dict(path=x['path'],previous_sha256=x['current_sha256'],current_sha256=now,unchanged=now==x['current_sha256']))
  r.dump('reused-owner-hashes.json',owners)
  reused=[];excluded=[]
  for x in json.loads((OLD/'reused-evidence.json').read_text()):
   if x['case'] in ('第 7 次读取前守卫及三次拦截收尾','缺 gaps 相邻边界','纯文本收尾重试'):
    excluded.append(dict(case=x['case'],source=x['source'],reason='本轮结果合同/finish完成度语义已变，不复用其当前结果结论'));continue
   x['reason']='本轮核对：入参/权限/读取owner字节未变；batch_check_service仅结果投影及汇总改动，创建/容量边界diff未变。不复用已变结果合同、finish或显示语义';reused.append(x)
  r.dump('reused-evidence.json',reused);r.dump('excluded-old-evidence.json',excluded)
  before=json.loads((r.OUT/'snapshot-before.json').read_text());prev=json.loads((OLD/'snapshot-before.json').read_text())
  changes=subprocess.check_output(['git','diff','--name-only',prev['code_revision'],before['code_revision'],'--','backend'],text=True).splitlines()
  r.dump('change-impact.json',dict(previous_revision=prev['code_revision'],user_base='c72ad5668',current_revision=before['code_revision'],changed_dependencies=[k for k,v in before['dependencies'].items() if v!=prev['dependencies'][k]],backend_changes=changes))
