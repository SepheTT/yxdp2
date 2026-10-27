"""逐项限定旧证据复用范围；以Git对象/AST函数体核验未变边界。"""
import safety
import ast
import hashlib
import subprocess
import current as q
r=q.r
def raw(revision,path):return subprocess.check_output(['git','show',revision+':'+path],cwd=r.ROOT)
def functions(data):
    text=data.decode();tree=ast.parse(text)
    return {n.name:ast.dump(n,include_attributes=False) for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
paths=['backend/app/services/'+p for p in ('patient_record_skill_input.py','patient_record_run_context.py','patient_record_access.py','skill_runtime_policy.py','patient_record_slim_tools.py','patient_record_result_contract.py','material_blocks/compute.py','material_blocks/run_budget.py','tool_loop_budget.py','batch_check_service.py','general_task_service.py','skill_run_router_service.py')]+['backend/app/schemas/skill_runs.py']
owners=[]
for path in paths:
    a,b=raw(q.PREVIOUS,path),raw(q.TARGET,path);fa,fb=functions(a),functions(b)
    owners.append(dict(path=path,previous_sha256=hashlib.sha256(a).hexdigest(),current_sha256=hashlib.sha256(b).hexdigest(),unchanged=a==b,
        unchanged_definitions=sorted(k for k in fa.keys()&fb.keys() if fa[k]==fb[k]),changed_definitions=sorted(k for k in fa.keys()&fb.keys() if fa[k]!=fb[k]),added_definitions=sorted(fb.keys()-fa.keys())))
r.dump('reused-owner-hashes.json',owners)
lookup={x['path']:x for x in owners}
assert all(lookup['backend/app/services/'+p]['unchanged'] for p in ('patient_record_skill_input.py','patient_record_run_context.py','patient_record_access.py','skill_runtime_policy.py','patient_record_slim_tools.py','patient_record_result_contract.py','material_blocks/compute.py','material_blocks/run_budget.py','tool_loop_budget.py'))
assert 'BatchCheckCreateRequest' in lookup['backend/app/schemas/skill_runs.py']['unchanged_definitions']
assert lookup['backend/app/services/batch_check_service.py']['changed_definitions']==['project_item','summary']
items=q.read(q.BASE/'reused-evidence.json')
for x in items:
    case=x['case']
    if case in ('缺就诊','就诊版本错配','不存在就诊','ID带空白','非就诊字段夹带就诊'):
        x['reason']='patient_record_skill_input、patient_record_run_context、patient_record_access字节未变；只复用入参/归属校验，不复用当前成功或新列表筛选。'
    elif case in ('钉住未发布版本','成员未安装技能','成员读自己病历','成员读他人病历'):
        x['reason']='skill_runtime_policy和病历授权owner字节未变；只复用指定权限边界，不代表新入口/UI已验收。'
    elif case.startswith('批量') or case in ('被取代旧子版本readiness','原101项边界已放宽'):
        x['reason']='BatchCheckCreateRequest的AST未变；batch_check_service仅project_item/summary函数改动，创建/资格/冻结/容量函数未变；只复用历史边界，当前输入、子项、详情/耗时另真实复跑。'
    elif case=='运行中取消':
        x['reason']='general_task_service本次仅AUTHOR_RESULT_SECONDS常量变化；停止/取消函数及批量执行函数未变；只复用取消语义，不复用时长或当前成功。'
    elif case=='不存在页':
        x['reason']='patient_record_slim_tools、patient_record_access字节未变；页码字符串规范化与参数展示已变，旧证据仅证明不存在整数页明确拒绝，不证明字符串页码分支。'
    else:
        x['reason']='只保留旧限制：旧运行未证明精确空查询执行；不作为成功或当前负例通过依据。'
    x['scope']='历史局部边界；不计入当前revision成功数量。'
r.dump('reused-evidence.json',items)
bindings=[]
for b in r.BINDINGS:
    reason={
      r.BINDINGS[0]:'输入解析/病历授权未变，旧权限负例可局部复用；共享目录依赖变化，当前宿主绑定必须重取。',
      r.BINDINGS[1]:'工作流service仅新增跟随发布资格分支，执行器/runtime字节未变；新壳可见性/详情/耗时已变，重放原三项输入，旧容量/重复项边界局部复用。',
      r.BINDINGS[2]:'compute算术owner、结果合同未变，可复用旧合成算术边界；skill_input观测/说明书与词表已变，预取同输入一致性、动态选入/保留/宿主来源和独立复算均重新核对。',
      r.BINDINGS[3]:'registry/templates/assembly未变，旧材料缺口规则可佐证；本轮原版单跑重取基本信息首包完整交付。',
      r.BINDINGS[4]:'registry/templates/assembly未变，旧材料缺口规则可佐证；本轮原版单跑重取诊断首包完整交付。',
      r.BINDINGS[5]:'label_catalog/label_sections、词表、skill_input与参考资料缺口路径变化；旧29项completed不可复用为当前成功，重放29/8项并逐条核台账。',
      r.BINDINGS[6]:'模板和结果合同字节未变，但运行时/引用纠错提示/观测已变；旧合同合成测试仅佐证，精确模板至少三例当前完整成功重新取得。',
      r.BINDINGS[7]:'读取执行owner字节未变，safe_record_args/页码规范化/共享tool_call_id已变；旧不存在页和长页续读仅局部佐证，至少三例当前完整成功及其来源重新取得。',
    }[b]
    bindings.append(dict(binding_ref=b,current_success_reused=False,historical_scope=reason))
r.dump('binding-reuse-analysis.json',bindings)
r.dump('historical-contract-evidence.json',dict(current_tests_run=0,reason='用户指定不重复已完成的单元/全量测试。本轮只真实补证；历史157项合成测试是1a473bae3时执行记录，不冒称106732c3a测试。',
    sources=[dict(path=str((q.BASE/n).relative_to(r.ROOT)),sha256=hashlib.sha256((q.BASE/n).read_bytes()).hexdigest(),data=q.read(q.BASE/n)) for n in ('targeted-contract-tests.json','sourceless-contract-tests.json')]))
print('逐项复用边界核实通过；当前成功均须重新运行。')
