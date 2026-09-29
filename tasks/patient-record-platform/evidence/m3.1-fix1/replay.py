"""Run from repository root with the documented TEST_PG_DSN/PYTHONPATH. No remote calls."""
from tests.support import test_env  # noqa: F401
import json
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from tests.unit import test_patient_record_pages as page_tests
from tests.unit.test_patient_record_structure_fix1 import run
from app.services.patient_record_processing import content_units

out=Path(__file__).resolve().parent
page_tests.PatientRecordPagesTests.setUpClass()
summary=[]
with patch('httpx.Client.post',side_effect=AssertionError('remote forbidden')):
    for number,result in page_tests.PatientRecordPagesTests.results.items():
        state,units,roles=run([(asdict(p),content_units(p)) for p in result.pages])
        boundary_calls=len(state['jobs'])
        item={'sample':number,'ruleset':state['ruleset'],'pages':len(result.pages),
              'model':'deterministic strong-signal double; no real model request',
              'boundary_calls':boundary_calls,'type_calls':len(state['audits'])-boundary_calls,
              'total_calls':len(state['audits']),
              'candidates':sum(len(j['targets']) for j in state['jobs']),
              'coverage':state['coverage'],'directory':state['nodes']}
        (out/f'sample-{number}.json').write_text(json.dumps(item,ensure_ascii=False,indent=2))
        lines=[f'# 样例 {number}：模型替身页级目录','',
               f"{len(result.pages)} 页；边界调用 {boundary_calls} 次；类型调用 {item['type_calls']} 次；合计 {item['total_calls']} 次。",
               '同页可含多份记录，因此页范围可能相交；实际 unit_ids 不重叠。页眉页脚等角色另计覆盖。',
               '', '| 序号 | 页范围 | 类型 | 正文单元数 |', '|---|---|---|---|']
        for index,node in enumerate(state['nodes'],1):
            lines.append(f"| {index} | {node['start_page']}–{node['end_page']} | {node['document_type']} | {len(node['unit_ids'])} |")
        lines.extend(['', '覆盖：'+json.dumps(state['coverage'],ensure_ascii=False),
                      '', '未识别表示替身无法从明确标题归入类型表，并非真实模型分类结论。单个表格单元可包含整页正文。'])
        (out/f'sample-{number}.md').write_text('\n'.join(lines)+'\n')
        summary.append({k:v for k,v in item.items() if k!='directory'})
(out/'replay-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print(json.dumps(summary,ensure_ascii=False,indent=2))
