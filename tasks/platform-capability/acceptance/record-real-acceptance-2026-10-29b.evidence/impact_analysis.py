"""本次仅 PR #1227 的现场 Git/owner 差异。"""
import safety
import hashlib,subprocess
import current as q
r=q.r
impact=q.read(r.OUT/'change-impact.json')
paths=subprocess.check_output(['git','diff','--name-only',q.PREVIOUS,q.TARGET],cwd=r.ROOT,text=True).splitlines()
assert set(paths)=={'backend/app/services/patient_record_result_contract.py','backend/tests/unit/test_patient_record_result_contract.py'}
impact.update(all_changed_files=paths,causal_chain='旧病历轨 HostReceiptRegistry.windowed_delivery=False；整节原文已交付，但 _REFERENCE_CHANNELS 缺 read_skill_kb_section 导致误拒。#1227 统一白名单，原输入真实重放及独立引用检查验证修复；跨run/未交付/未知通道由合同检查和相关单测另证。',scope='不改变资产/输入/模型策略/生产逻辑，仅当前真实取证和通过后登记。')
r.dump('change-impact.json',impact)
proof=[]
for path in sorted(q.read(r.OUT/'snapshot-before.json')['runtime_code_hashes']):
 old=subprocess.check_output(['git','show',q.PREVIOUS+':'+path],cwd=r.ROOT)
 cur=(r.ROOT/path).read_bytes()
 proof.append(dict(path=path,previous_sha256=hashlib.sha256(old).hexdigest(),current_sha256=hashlib.sha256(cur).hexdigest(),unchanged=old==cur))
r.dump('owner-hashes.json',proof)
r.dump('binding-reuse-analysis.json',[dict(binding_ref=b,current_success_reused=False,historical_scope='旧报告仅作回归对照，当前全部重新取证。',changed_dependencies=impact['changed_dependencies']) for b in r.BINDINGS])
print('旧新差异：',len(paths),'文件；指纹依赖变化',impact['changed_dependencies'])
