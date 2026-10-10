"""Read-only exercise of the report whitelist against the prior persisted run."""
import logging,json
logging.disable(logging.CRITICAL)
from pathlib import Path
from run_real_s4 import capture,obj
from diagnose import project
from analyze_context import project_context
from analyze_delivery import project_delivery
run='0695866a-0103-4442-a3c4-e903da33b424';evidence=capture(run)
parent=next(r for r in evidence['runs'] if r['run_id']==run);report=obj(parent['output_object_json'])
packets=project(evidence,report);context=project_context(evidence,report);delivery=project_delivery(evidence)
out=dict(packet_count=len(packets),context_packet_count=len(context),delivery_packet_count=len(delivery),unexpected_status_count=sum(p['final'] not in ('manual_required','issue','no_concern','out_of_scope','not_applicable','not_checked') for p in packets))
Path(__file__).with_name('analysis-preflight.json').write_text(json.dumps(out,indent=2));print('analysis_preflight_saved')
