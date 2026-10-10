import sys,json,logging,hashlib
from pathlib import Path
logging.disable(logging.CRITICAL)
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT)]
from app.core.database import get_conn,fetch_one,fetch_all,loads_json
from app.services.patient_record_run_context import start_run_context
from app.services.tool_runtime.bound_record_reader import BoundRecordReader
with get_conn() as c:
 c.execute("SET TRANSACTION READ ONLY")
 v=fetch_one(c,"SELECT * FROM skill_versions WHERE skill_version_id=%s",("48a93a9a-a6d1-49ad-8640-da8209224c5c",))
 ctx,rv,run=start_run_context(c,"79f4c88f-6623-4c02-b733-f20563870776")
 docs=BoundRecordReader.sections(ctx)
 types={"手术记录","麻醉记录","入院记录","体温单","病案首页","出院记录"}
 out=dict(draft_exists=bool(v),published=bool(v["is_published"]),runtime_mode=v["runtime_mode"],execution_protocol=v["execution_protocol"],check_count=len(loads_json(v["output_schema_json"],{})["result_contract"]["checks"]),input_field_count=len(loads_json(v["input_schema_json"],{})["fields"]),directory_complete=ctx["directory"]["document_structure"]["status"]=="complete",documents=[dict(document_type=d["document_type"] if d["document_type"] in types else "other",start_page=d.get("start_page"),end_page=d.get("end_page"),units=len(d["unit_ids"])) for d in docs],skill_count=fetch_one(c,"SELECT count(*) AS n FROM skills")["n"],package_count=fetch_one(c,"SELECT count(*) AS n FROM skill_packages")["n"])
 Path(__file__).with_name("inventory.json").write_text(json.dumps(out,ensure_ascii=False,indent=2))
 print("inventory_saved")
