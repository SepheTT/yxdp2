"""Ephemeral 8017 backend. Transport captures in the repo contain hashes only."""
import hashlib
import json
import os
from pathlib import Path
import sys
sys.path[:0]=[str(Path(__file__).resolve().parents[3]/'backend')]
# The parent invokes this ONLY after main run-with-local-env.sh has loaded the
# model configuration. No configuration file or credential is opened here.
from app.llm import registry_runtime


def metadata_capture(*,logical_call_id,attempt,request_payload,response_payload=None,error=None):
    def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
    root=Path(os.environ['LLM_EVALUATION_CAPTURE_DIR'])
    body=dict(schema_version='packplain-private-safe-capture/v1',logical_call_id=logical_call_id,attempt=attempt,
        request_hash=digest(request_payload),response_hash=digest(response_payload),
        message_count=len(request_payload.get('messages',[])),
        usage={k:v for k,v in ((response_payload or {}).get('usage') or {}).items()
               if k in ('prompt_tokens','completion_tokens','total_tokens') and type(v) is int},
        error_type=type(error).__name__ if error else None)
    root.mkdir(parents=True,exist_ok=True)
    name=''.join(c for c in logical_call_id if c.isalnum() or c in '-_')
    (root/(name+'-'+str(attempt)+'.json')).write_text(json.dumps(body,indent=2))


registry_runtime._write_evaluation_capture=metadata_capture
from app.core.config import get_settings
settings=get_settings()
if settings.llm_mock_mode:raise RuntimeError('real_model_required')
if settings.agent_runtime_pg_schema=='agent_runtime':raise RuntimeError('runtime_schema_not_isolated')
if Path(settings.storage_root).resolve()!=Path(__file__).resolve().parents[3]/'.private-run/storage':
    raise RuntimeError('patient_artifact_storage_must_be_private')
from app.main import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=8017,log_level='warning')
