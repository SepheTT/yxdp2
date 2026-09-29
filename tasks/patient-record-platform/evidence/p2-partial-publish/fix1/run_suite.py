"""Run each requested module in its own guarded interpreter."""
import os, pathlib, subprocess, sys
root=pathlib.Path(__file__).resolve().parents[5]
out=pathlib.Path(__file__).resolve().parent
phase=sys.argv[1]
dest=out/phase
dest.mkdir(exist_ok=True)
patterns=("test_chat_*","test_host_*","test_document_source_*","test_agent_controlled_excerpt*","test_source_qa*","test_partial_publication.py","test_partial_publication_fix1.py")
modules=sorted({p.stem for pattern in patterns for p in (root/"backend/tests/unit").glob(pattern+".py" if not pattern.endswith(".py") else pattern)})
(out/"modules.txt").write_text("\n".join(modules)+"\n")
python="/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python"
for module in modules+["offline_tests"]:
    env={**os.environ,"PYTHONPYCACHEPREFIX":"/tmp/pycache-prp","PYTHONPATH":str(out/"guard")+":"+str(root/"backend"),"FIX1_RESULT":str(dest/(module+".json"))}
    cmd=[python,"-m","unittest","backend.tests.unit."+module] if module!="offline_tests" else [python,str(out.parent.parent/"p2-sourceqa-trial/offline_tests.py")]
    with (dest/(module+".log")).open("w") as log:
        result=subprocess.run(cmd,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT)
    print(phase,module,result.returncode,flush=True)
with (dest/"PartialPublication.log").open("w") as log:
    result=subprocess.run(["node","--import","tsx","src/components/chat/PartialPublication.test.tsx"],cwd=root/"frontend",stdout=log,stderr=subprocess.STDOUT)
print(phase,"PartialPublication",result.returncode,flush=True)
