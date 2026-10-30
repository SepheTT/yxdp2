"""补齐上轮104文件的相同字节核验集合；末检补证，不改写前检。"""
import safety
import hashlib,subprocess
import current as q
r=q.r
prior=q.read(q.BASE/'snapshot-before.json')['runtime_code_hashes']
paths=set(prior)|set(q.read(r.OUT/'snapshot-before.json')['runtime_code_hashes'])
hashes={};metadata=[]
for path in sorted(paths):
 local=(r.ROOT/path).read_bytes();active=(q.ACTIVE/path).read_bytes()
 git=subprocess.check_output(['git','show',q.TARGET+':'+path],cwd=r.ROOT)
 if path=='backend/app/services/runtime_capability_acceptance.json':
  assert active==git
  metadata.append(dict(path=path,main_matches_git=True,workspace_intentionally_updated=True,verification_ref='registration-disposition.json'))
  continue
 assert local==active==git
 hashes[path]=hashlib.sha256(local).hexdigest()
r.dump('runtime-identity-supplement.json',dict(code_revision=q.TARGET,previous_file_count=len(prior),current_file_count=len(paths),runtime_files_equal=len(hashes),all_runtime_workspace_main_git_bytes_equal=True,intentionally_changed_metadata=metadata,hashes=hashes,method='复用上轮104文件集合做末检补证；103个运行文件三方一致，唯一登记文件是本次授权变更，主检出仍等于Git对象。原51文件前/后snapshot保持原样。',process_start_time='ps被环境拒绝；不声明独立证明已载入模块版本。'))
print('上轮完整集合补核',len(paths),'文件：运行文件',len(hashes),'项三方一致；登记元数据',len(metadata),'项为授权修改')
