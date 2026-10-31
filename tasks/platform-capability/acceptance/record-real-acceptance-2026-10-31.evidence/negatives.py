"""只用本机正常入口重放入参/权限负例；不保存病历请求正文。"""
import copy
import json
import reproof as r

CHILD='e6464651-3081-4614-b897-7a834fab11c6'
VERSION='ae9587b5-6b83-4637-a610-aadbd3a3220a'
records=r.dataset()
results=[]

def check(name,path,payload=None,user=None):
    with r.db() as c: before=c.execute('SELECT count(*) n FROM general_runs').fetchone()['n']
    code,response=r.api(path,payload,user)
    with r.db() as c: after=c.execute('SELECT count(*) n FROM general_runs').fetchone()['n']
    detail=response.get('detail')
    # 错误字符串限机器码，验证错误只取 type，不落盘完整 input/loc/message。
    error=(detail.get('error') if isinstance(detail,dict) else
           detail if isinstance(detail,str) and all(ord(ch)<128 for ch in detail) else None)
    item=dict(case=name,http=code,run_count_delta=after-before,error_code=error)
    if isinstance(detail,list):item['validation_types']=[x.get('type') for x in detail]
    if code==200 and isinstance(response.get('data'),dict):
        data=response['data']
        if 'ready' in data:item['ready']=data['ready']
        if 'run_id' in data:item['run_id']=data['run_id']
    results.append(item);r.dump('negatives.json',results);print(json.dumps(item,ensure_ascii=False))
    return item

base=dict(skill_id=CHILD,skill_version_id=VERSION,general_input={'encounter':records['R3']})
req=copy.deepcopy(base);req['general_input']={'focus_scope':'核对测试'};check('缺就诊','/api/v1/skill-runs',req)
req=copy.deepcopy(base);req['general_input']['encounter']['version_id']=records['R4']['version_id'];check('就诊版本错配','/api/v1/skill-runs',req)
req=copy.deepcopy(base);req['general_input']['encounter']={'encounter_id':'reproof_missing_encounter','version_id':'reproof_missing_version'};check('不存在就诊','/api/v1/skill-runs',req)
req=copy.deepcopy(base);req['general_input']['encounter']['encounter_id']+=' ';check('ID带空白','/api/v1/skill-runs',req)
req=copy.deepcopy(base);req['general_input']['focus_scope']=records['R4'];check('非就诊字段夹带就诊','/api/v1/skill-runs',req)
req=copy.deepcopy(base);req['skill_version_id']='c7c24216-bb23-4bc6-a434-7ce5b2f21ba7';check('钉住未发布版本','/api/v1/skill-runs',req)
with r.db() as c:
    member=c.execute("""SELECT u.user_id FROM users u WHERE u.role='member' AND u.is_active
      AND EXISTS(SELECT 1 FROM encounter_versions v WHERE v.uploaded_by=u.user_id)
      AND NOT EXISTS(SELECT 1 FROM skill_installs i WHERE i.user_id=u.user_id AND i.installed_skill_id=%s AND i.status='active')
      ORDER BY u.user_id LIMIT 1""",(CHILD,)).fetchone()['user_id']
    own=c.execute('SELECT version_id FROM encounter_versions WHERE uploaded_by=%s ORDER BY created_at LIMIT 1',(member,)).fetchone()['version_id']
    other=c.execute('SELECT version_id FROM encounter_versions WHERE uploaded_by<>%s ORDER BY created_at LIMIT 1',(member,)).fetchone()['version_id']
check('成员未安装技能','/api/v1/skill-runs',base,member)
check('成员读自己病历','/api/v1/patient-records/versions/'+own,user=member)
check('成员读他人病历','/api/v1/patient-records/versions/'+other,user=member)
batch=dict(skill_id=CHILD,skill_version_id=VERSION,encounters=[records['R3'],records['R3']])
check('批量重复就诊','/api/v1/skill-runs/batch-check',batch)
batch['encounters']=[records['R3']];batch['skill_version_id']='c250ed95-7a32-4dfd-9729-f0cfdf55f114'
check('批量子技能未发布','/api/v1/skill-runs/batch-check',batch)
check('被取代旧子版本readiness','/api/v1/skill-runs/batch-check/readiness?skill_id='+CHILD+'&skill_version_id=75bc91c5-601f-4617-86fd-3d385445a6b7')
batch=dict(skill_id=CHILD,skill_version_id=VERSION,encounters=[dict(encounter_id=f'reproof_missing_e_{i}',version_id=f'reproof_missing_v_{i}') for i in range(301)])
check('批量301项超限','/api/v1/skill-runs/batch-check',batch)
batch['encounters']=batch['encounters'][:101]
item=check('原101项边界已放宽','/api/v1/skill-runs/batch-check',batch)
if item.get('run_id'):
    inventory=json.loads((r.OUT/'inventory.json').read_text());inventory.append(dict(name='101项边界-全不存在记录',run_id=item['run_id'],skill_id=CHILD,skill_version_id=VERSION));r.dump('inventory.json',inventory)
