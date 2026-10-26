"""将用户复跑的额外记录纳入脱敏数据集，并区分启动与观察窗口。"""
import safety
import hashlib,json
import reproof as r
base=r.dataset();data=json.loads((r.OUT/'dataset.json').read_text())
records=data['records'];known={x['record_hash'] for x in records}
items=json.loads((r.OUT/'inventory.json').read_text());ids=[x['run_id'] for x in items]
with r.db() as c:
 rows=c.execute('SELECT DISTINCT v.version_id,v.file_sha256,v.source_kind FROM encounter_run_bindings b JOIN encounter_versions v USING(version_id) WHERE b.run_id=any(%s)',(ids,)).fetchall()
 for row in rows:
  h=hashlib.sha256(('yxdp2-record-acceptance-20261021|'+row['version_id']+'|'+(row['file_sha256'] or '')).encode()).hexdigest()
  if h not in known:records.append(dict(version_prefix=row['version_id'][:8],record_hash=h,source_kind=row['source_kind'],origin='用户预先启动复跑的附加记录'));known.add(h)
 window=json.loads((r.OUT/'window.json').read_text())
 if 'observation_start' not in window:window['observation_start']=window['start']
 first=c.execute('SELECT min(created_at::timestamptz) t FROM general_runs WHERE run_id=any(%s)',(ids,)).fetchone()['t']
 window['start']=str(first);window['adopted_runs_started_before_first_snapshot']=True;r.dump('window.json',window)
data['base_dataset_hash']=data['dataset_hash'];data['dataset_hash']=hashlib.sha256(json.dumps([x['record_hash'] for x in records],separators=(',',':')).encode()).hexdigest();data['method']='原四例 hash 顺序不变，末尾加入用户既有复跑附加记录；仅版本前八位、来源类型和脱敏 hash。'
r.dump('observed-dataset.json',data)
print('脱敏数据集记录数',len(records))
