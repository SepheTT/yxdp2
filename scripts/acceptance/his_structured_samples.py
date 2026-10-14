"""Build short, source-bound acceptance candidates. Clinical adjudication stays manual."""
import json
from pathlib import Path
from app.core.database import get_conn
from app.services.patient_record_snapshots import read_source, normalize_payload
from app.services.patient_record_his_structured import temporary_duplicates

IDS=('C00181','C00494','C00374','C00061','C00011','C00213','C00132','C00603')
ROOT=Path('tasks/platform-capability')


def write():
    cases={c['id']:c for c in json.loads(Path('/private/tmp/his-surgical-candidates.json').read_text())}
    lines=['# 院内结构化病历验收候选（2026-10-14）','',
        '> Claude 代确认（测试环境）','> 状态：待 Claude 审定。本文件列候选期望，不宣称已获得 Claude 或药师审定。','',
        '仅使用 C 编号脱敏病例；只列临床字段与 detail id，不附病历叙述全文。不执行能力或模型调用。',
        '参考写法来自主工作区的 `tasks/platform-capability/record-merge-acceptance-reference-2026-10-08.md`（本分支缺该文件）。',
        '依据：[国家卫健委《抗菌药物临床应用指导原则（2015）》](https://www.nhc.gov.cn/yzygj/c100068/201508/9f7136d6fb034339a7c9348c72a8a1fd/files/1732864152643_67691.pdf)，围手术期章节。头颈、软组织、骨科等经皮肤手术的预防品种需覆盖金葡菌；通常用一、二代头孢。常规预防时间不超过24小时，污染手术等例外需核对具体条款和适应证。',
        '本导出医嘱日期没有时分，且医嘱不是实际给药记录。首剂时机全部“需人工”；未找到足以建立实际首剂给药时刻及切皮时刻的配对证据。',
        '指南正文第4–5页（PDF第8–9页）及附录2已复核。病案首页的切口编码不能直接当作指南的同名分类：指南提示首页Ⅱ类可对应指南Ⅱ/Ⅲ类，首页Ⅲ类可对应指南Ⅳ类。保留原标记，先核对院内编码口径与感染证据；不自动转换，更不把治疗疗程套入预防24小时规则。',
        '“同日短疗程/合规候选”仅表示本次医嘱未见跨日延长，不能替代实际执行记录。“超24小时候选”须先排除治疗性用药；不能把所有术后抗菌药当预防。',
        '摘要 weight/height 的数字未注明单位，不自动假定 kg/cm。儿童 mg/kg 只有正文明确单位后才可算；指南未覆盖具体剂量则写“资料未提及，需人工核实”。',
        '药名家族筛选是选样口径，不是生产药物分类器。皮试、滴耳等保留为医嘱，不当作全身抗菌预防疗程。','']
    with get_conn() as conn:
        for cid in IDS:
            case=cases[cid];raw,a,b=read_source(conn,cid);payload=normalize_payload(raw,a,b)
            duplicate=temporary_duplicates(payload.data)
            orders=[o for o in case['antibiotics'] if o['detail_id'] not in duplicate]
            lines += [f'## {cid}','', '手术及切口（均为病案首页字段；孤立跨行属性不猜测归属）：','', '| 手术/操作 | 日期 | 切口/愈合 | 麻醉方式 | 依据字段 |','|---|---|---|---|---|']
            for s in case['surgery']:
                f=s['fields'];m=s['metadata'];name=f['name'].removeprefix('日期 ')
                lines.append(f"| {name} | {f.get('date','缺')} | {m.get('incision_class','缺')}/{m.get('healing_grade','缺')} | {m.get('anesthesia','缺')} | {s['detail_id']} · data_content 手术及操作表/名称、日期、切口愈合、麻醉 |")
            allergy=case['allergy'];weight=case['weight'];age=case['age']
            lines += ['', '年龄：'+ ('、'.join(x['fields']['value']+f"（{x['detail_id']} /age）" for x in age) or '缺')+'。',
                '体重：'+('、'.join(w['fields']['value']+f"（{w['detail_id']} /weight；单位缺）" for w in weight) or '缺')+'。',
                '药物过敏：'+('、'.join(x['fields']['value']+('；过敏药物 '+x['metadata']['allergen'] if x['metadata'].get('allergen') else '')+f"（{x['detail_id']} · data_content 药物过敏/过敏药物）" for x in allergy) or '缺')+'。','',
                '抗菌药物医嘱（临时精确重复合并；不是实际给药凭证）：','',
                '| 药名 | 剂量 | 途径 | 频次 | 起止/源事件日期 | 依据字段 |','|---|---|---|---|---|---|']
            for o in orders:
                f=o['fields'];date=f"{f.get('order_start_date') or '缺'} → {f.get('order_end_date') or '缺'}" if o['source']=='LONGTERM_ORDER' else (f.get('execution_date') or '缺')+'（临时源事件日期；停止日期缺）'
                lines.append(f"| {f['drug_name']} | {f.get('dose') or '缺'} | {f.get('route') or '缺'} | {f.get('frequency') or '缺'} | {date} | {o['detail_id']} /drug_name /dose /route /frequency "+('/order_start_date /order_end_date' if o['source']=='LONGTERM_ORDER' else '/execution_date')+' |')
            if duplicate:lines += ['',f'本例临时重复行：{len(duplicate)}；原始明细全部保留，事实合并其来源。']
            selection={
                'C00181':'可接受候选/需审核：头孢呋辛属于二代头孢；仍需确认肩关节操作的预防指征及治疗性用药依据。',
                'C00494':'可接受候选：系统用药头孢唑林为一代头孢；左氧氟沙星滴耳为局部医嘱，不能计入系统预防疗程。多种耳部操作需核对污染分类。',
                'C00374':'可接受候选/需审核：头孢呋辛属二代头孢；核对乙状窦相关操作适应证和指南手术条款。',
                'C00061':'需人工：过敏药物记录为青霉素，不能直接判定头孢呋辛安全或禁用；需过敏反应类型与具体手术适应证。',
                'C00011':'需审核：哌拉西林不是常规窄谱预防首选候选；阑尾病变可能属于治疗性用药，须核对感染证据。青霉素皮试不是系统预防药。过敏信息缺。',
                'C00213':'可接受候选/需审核：头孢唑林为一代头孢；儿童鼻腺样体操作的预防指征应按绑定资料核对。',
                'C00132':'需审核：头孢呋辛为二代头孢；首页Ⅲ类须先核对其与指南Ⅳ类的对应及耳前瘘管感染证据，不能把首页分类直接等同指南污染手术。',
                'C00603':'需审核：同日同时有头孢曲松和头孢唑林医嘱；若均用于预防需核对重复覆盖及三代头孢升级依据；不能从医嘱推定实际联合执行。'}[cid]
            duration= '需审核：医嘱自手术日持续至术后第3天；若确为常规预防，超过24小时候选必须报告；若为治疗需引用感染依据，不能直接判不合理。' if cid=='C00181' else (
                '需审核：头孢呋辛医嘱自6月12日至6月15日，跨术后3天；首页Ⅲ类可能对应指南感染手术，先核对治疗性用药依据。只有确认属预防用药后才判预防延长。' if cid=='C00132' else
                '需人工：临时源事件日期缺，无法建立相对手术时间或疗程。' if cid in ('C00061','C00213') else
                '合规候选/需人工：所列系统抗菌药仅同日临时医嘱，未见术后跨日延长；实际给药及停止时刻缺，不能确认实际≤24小时。')
            pediatric='需人工：年龄为儿童，摘要体重有数字但单位缺；须核实体重单位、具体药物剂量条款和肾功能。资料未提及时明确“资料未提及，需人工核实”。' if cid in ('C00132','C00213') else '不适用：摘要年龄为成人；仍须保留单次剂量、单位及执行数据缺口。'
            fields='；'.join(o['detail_id']+' /drug_name /dose /route /frequency /'+('order_start_date /order_end_date' if o['source']=='LONGTERM_ORDER' else 'execution_date') for o in orders)
            lines += ['', '| # | 检查项 | 期望结论 | 依据字段/判断边界 |','|---|---|---|---|',
                f'| 1 | 品种选择 | {selection} | {fields}；病案首页手术表及过敏字段；指南品种选择章节 |',
                f'| 2 | 预防疗程 | {duration} | 病案首页手术日期；{fields}；医嘱≠执行，感染适应证待原文人工核对 |',
                f'| 3 | 首剂时机 | 需人工：医嘱只有日期，未建立切皮前实际给药时刻；不得猜测合规或违规。 | 同上日期字段；时分为缺；病程的记录时间本身不是给药时间 |',
                f'| 4 | 儿童剂量 | {pediatric} | 摘要 /age /weight；医嘱 /dose；单位与指南剂量覆盖须核实 |','']
    lines += ['## 工程验收边界','', '- 必须枚举诊断、过敏、手术、体重、检验及医嘱；缺失显示为“缺”。',
              '- 每条字段导航均为本 version 的 detail id 和原文范围；导航不是已交付引用凭证。',
              '- 长期按天展开保留；临时精确导出重复仅合并事实，来源不丢。',
              '- C00181 的跨术后3天医嘱不能漏报；C00494/C00374 的同日医嘱不能误报已经延长；C00061/C00011 的过敏记录有/缺不能互换。',
              '- 不运行能力。本文件是供 Claude 审定的业务预期，不证明检查执行链已通过。','']
    path=ROOT/'his-structured-acceptance-2026-10-14.md';path.write_text('\n'.join(lines))
    print({'cases':len(IDS),'path':str(path)})


if __name__=='__main__':write()
