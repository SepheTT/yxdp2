"""仅全8项当前READY才更新现有8条登记；不改其他记录。"""
import safety
import hashlib,json,subprocess
from datetime import datetime,timezone
import current as q
r=q.r
formal=r.ROOT/'backend/app/services/runtime_capability_acceptance.json'
bindings=q.read(r.OUT/'binding-evidence.json');snapshot=q.read(r.OUT/'snapshot-before.json');s=q.read(r.OUT/'summary.json');tests=q.read(r.OUT/'unit-tests.json')
assert len(bindings)==8 and {x['binding_ref'] for x in bindings}==set(r.BINDINGS)
assert all(x['conclusion']=='READY' and x['code_revision']==q.TARGET and x['fresh_success_run_ids'] and not x['reused_success_run_ids'] for x in bindings)
assert tests['successful'] and not tests['failures'] and not tests['errors']
original=json.loads(subprocess.check_output(['git','show',q.TARGET+':'+str(formal.relative_to(r.ROOT))],cwd=r.ROOT))
current=q.read(formal);report=r.OUT.with_suffix('.md');ref=str(report.relative_to(r.ROOT));evidence=str(r.OUT.relative_to(r.ROOT))
assert report.read_text().splitlines()[-1]=='verdict: READY；READY 8/8，NOT READY 0/8'
assert subprocess.check_output(['git','diff','--cached','--name-only'],cwd=r.ROOT,text=True)==''
lookup={x['binding_ref']:x for x in bindings};now=datetime.now(timezone.utc).isoformat();count=0
for row,previous in zip(current['records'],original['records']):
 assert row['record_id']==previous['record_id']
 b=row.get('binding_ref')
 if b not in lookup:
  assert row==previous
  continue
 assert row['kind']=='real_data' and previous['approved_by']=='Ryan（Claude 代审，10-24 用户授权）'
 count+=1;proof=lookup[b]
 row.update(status='passed',code_revision=q.TARGET,implementation_hash=snapshot['bindings'][b]['implementation_hash'],dependencies=snapshot['dependencies'],dataset_ref=ref+'#版本进程和冻结输入',protocol_ref='tasks/platform-capability/acceptance/catalog-verify.protocol.md',result_ref=ref,result_hash=hashlib.sha256(report.read_bytes()).hexdigest(),approved_by=previous['approved_by'],approved_at=row.get('approved_at') if row.get('code_revision')==q.TARGET else now)
 row['metrics']=dict(acceptance_date='2026-10-29',acceptance_round='2026-10-29b',dataset_hash=q.read(r.OUT/'dataset.json')['dataset_hash'],catalog_revision=snapshot['catalog_revision'],dependencies_hash=snapshot['dependencies_hash'],evidence_revision=q.TARGET,evidence_summary_ref=evidence+'/summary.json',binding_evidence_ref=evidence+'/binding-evidence.json',snapshot_ref=evidence+'/snapshot-before.json',calculation_evidence_ref=evidence+'/calculation-proof.json',prefetch_consistency_ref=evidence+'/prefetch-consistency.json',context_consistency_ref=evidence+'/context-consistency.json',frozen_consistency_ref=evidence+'/frozen-consistency.json',document_delivery_evidence_ref=evidence+'/document-delivery-proof.json',section_basis_evidence_ref=evidence+'/section-basis-diagnosis.json',section_basis_contract_ref=evidence+'/section-basis-contract-proof.json',fresh_success_run_ids=proof['fresh_success_run_ids'],reused_success_run_ids=[],created_run_ids=[x['run_id'] for x in s['runs']],model_calls=s['model_totals']['calls'],model_name='qwen3.8-27b',minimax_calls=0,report_completions=s['report_completions'],citations_verified=s['citations']['passed'],basis_verified=s['basis']['passed'],current_tests_run=tests['tests_run'],current_tests_skipped=tests['skipped'],isolated_delivery_regression_cases=7,fingerprint_unchanged=True,reason=proof['reason'])
 if (r.OUT/'registration-unit-tests.json').exists():
  row['metrics']['post_registration_tests']=q.read(r.OUT/'registration-unit-tests.json')
 row['metrics']['unit_test_raw_log_ref']=str((r.OUT/'unit-tests.log').relative_to(r.ROOT))
 row['limitations']=['只验平台输入、材料、来源、算术及失败语义，不批准临床判断。',f"当前{s['run_count']}运行/{s['report_count']}报告，完成度{s['report_completions']}；partial不计完整成功，不推断稳定成功率。",'运行代码以监听PID/cwd、主检出/工作区/Git对象字节及用户已重启说明外部关联；ps启动时刻未独立核验，无逐调用目录hash。','本轮只更新工作区登记；主检出登记与实时API审批状态未同步，不部署。','冻结资产不走bound_document/check_items/decision，不改资产强行命中；合成交付/合同不计真实成功。','上下文回归使用真实只读快照和合成策略，仅剥离FOR SHARE，不证明锁/并发/真实全局配置或普通聊天回答。','未验前端、发布/激活、临床适用性、性能及未命中分支。',f"coverage_incomplete缺reasons共{s['coverage_incomplete_gaps_without_reasons']}条；29项台账complete不证明290个临床维度判断正确。",'审批标签沿用用户指定 Ryan（Claude 代审，10-24 用户授权），本轮证据由Codex重放核验。']
 if b=='template.check_one_record:v1:general_record_check':row['limitations'].append('无清单正式报告可coverage_unknown；精确模板completed不等于临床覆盖完整。')
assert count==8 and len(current['records'])==len(original['records'])
formal.write_text(json.dumps(current,ensure_ascii=False,indent=2)+'\n')
r.dump('registration-disposition.json',dict(written=True,ready_count=8,not_ready_count=0,code_revision=q.TARGET,approved_by='Ryan（Claude 代审，10-24 用户授权）',approval_authority='本次用户明确授权全READY后更新；沿用指定既有审批标签，不声明新增Claude复核。',modified_record_ids=[x['record_id'] for x in current['records'] if x.get('binding_ref') in r.BINDINGS],other_records_unchanged=True,formal_sha256=hashlib.sha256(formal.read_bytes()).hexdigest(),report_sha256=hashlib.sha256(report.read_bytes()).hexdigest(),main_checkout_unchanged=True))
print('仅8条登记更新：SHA',q.TARGET,'；其他记录原样。')
