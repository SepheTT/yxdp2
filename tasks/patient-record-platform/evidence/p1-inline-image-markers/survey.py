"""Geometry-only original-PDF survey; contexts deliberately limited to 12 chars."""
import builtins
builtins._yxdp2_test_bootstrap_done=True
builtins._yxdp2_test_mode=True
import sys
import os
os.environ['YXDP2_TEST_MODE']='1'
def guard(event,args):
 if event in {'socket.connect','socket.bind','subprocess.Popen','os.system'}:raise RuntimeError('offline survey forbids external effects')
 if event=='open' and isinstance(args[0],(str,bytes)) and (Path(os.fsdecode(args[0])).name=='.env' or 'prp-gold' in os.fsdecode(args[0])):raise RuntimeError('private input forbidden')
from pathlib import Path
sys.addaudithook(guard)
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/'backend'))
import json
import copy
from dataclasses import asdict
from collections import Counter
import fitz
from app.services.patient_record_pages import inspect_page
from app.services.patient_record_processing import content_units
from app.services.patient_record_reading import page_reading_view
SOURCE=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出')
result={}
for sample,name in [('s4','山东省_济南市儿童医院_1238805_20260301.pdf'),('s5','山东省_济南市儿童医院_1212419_20260213.pdf')]:
 counts=Counter();instances=[];others=[]
 with fitz.open(SOURCE/name) as pdf:
  for n,page in enumerate(pdf,1):
   parsed=inspect_page(page,n,'survey')
   transcript=asdict(parsed); units=content_units(parsed)
   original=copy.deepcopy(units)
   for u in original:u['content'].pop('inline_images',None)
   old_transcript={**transcript,'quality_signals':[v for v in transcript['quality_signals'] if v['code']!='inline_handwriting']}
   assert page_reading_view(transcript,units)==page_reading_view(old_transcript,original)
   for values in parsed.inline_images.values():
    for m in values:
     counts[m['kind']]+=1
     entry=dict(page=n,left=m['left_context'],right=m['right_context'])
     if m['kind']=='handwriting_inline':instances.append(entry)
     if m['kind']=='other':others.append(entry)
 result[sample]=dict(pages=n,m4_native_page_inputs_equal=n,distribution=dict(counts),handwriting_inline=instances,other=others)
(ROOT/'tasks/patient-record-platform/evidence/p1-inline-image-markers/distribution.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False,indent=2))
