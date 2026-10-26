"""使用原四例中的单单元粘连区间，不新增病历或技能。定位符仅在内存与正常运行输入。"""
import sys
sys.dont_write_bytecode=True
import safety
import re,hashlib,json
import reproof as r
import run_reproof as run
with r.db() as c:
 old=json.loads((r.OUT.parent/'record-real-acceptance-2026-10-25d.evidence/inventory.json').read_text());asset=next(x for x in old if x['name']=='无年份日期差-范围修正-ddacf3e9')
 row=c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(asset['run_id'],)).fetchone()
 inp=r.obj(row['inputs_json'])['general_input'];record=r.dataset()['R1']
 v=c.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',(record['version_id'],)).fetchone()
 unit=c.execute('SELECT unit_id,full_text,order_index FROM document_content_units WHERE parse_run_id=%s AND order_index=162',(v['parse_run_id'],)).fetchone()
assert unit and len(re.findall(r'(?<!\d)\d{4}-\d{2}-\d{4}:\d{2}(?!\d)',unit['full_text']))==2
focus='本次仅核对此单元中的两项完整原文日期时刻的时间差，不判断临床适当性。直接调用 patient_record_read_original(unit_id="'+unit['unit_id']+'"); 不用overview/search，不读别的页或单元。该单元两个日期时刻都是完整年份，日期与时刻粘连(YYYY-MM-DDHH:MM)，有两个实际时刻。按原文数字直接写value，可仅在日期和时刻间加一个空格，不补秒不改数字。先后顺序按原文时间。两输入unit均datetime；subrange使用工具实际返回的该source_ref整段已交付start/end绝对范围，不手数日期偏移。分别调用一次calculate_record_values(operation=hours_between,output_unit="h")和一次calculate_record_values(operation=days_between,output_unit="天")，两个调用复用完全相同输入。computed时把两条返回fact_id与完整calculation原样放最终facts，assertion用宿主text，可省略record_refs由宿主补。missing最多核对范围修正一次，之后如实说明。只输出两项算术事实，不扩大临床审查。'
inp['encounter']=record;inp['focus_scope']=focus
r.dump('targeted-request-2.json',dict(name='粘连日期时刻-单元定位-7e68b798',version_prefix=record['version_id'][:8],order_index=unit['order_index'],unit_sha256=hashlib.sha256(unit['unit_id'].encode()).hexdigest(),source_text_sha256=hashlib.sha256(unit['full_text'].encode()).hexdigest(),source_characters=len(unit['full_text']),complete_year_glued_datetimes=2,focus_scope=focus.replace(unit['unit_id'],'<本地单元定位符仅在内存>'),actual_focus_sha256=hashlib.sha256(focus.encode()).hexdigest(),asset_source_run_id=asset['run_id'],reason='首个PDF聚焦计算未成功；改用原四例中同单元两项完整年份粘连原文，不修改资产'))
rid=r.launch('粘连日期时刻-单元定位-7e68b798',dict(skill_id=asset['skill_id'],skill_version_id=asset['skill_version_id'],general_input=inp))['run_id']
run.wait_runs([rid])
