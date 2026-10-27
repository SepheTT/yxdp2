"""同一真实只读快照：e90302afd逐份解析与257d19a82批量解析逐字段比较。

PostgreSQL只读事务禁止FOR SHARE。仅剥离行锁子句，保留真实SELECT、ACL、
源指针、chunk计数、结构限制及所有上下文字段；不证明锁/并发语义，也不调用模型。
"""
import safety
import ast
import hashlib
import re
import subprocess
import sys
import types
from types import SimpleNamespace
from unittest.mock import patch
import current as q
r=q.r
sys.path.insert(0,str(r.ROOT/'backend'))
from app.core import config
settings=SimpleNamespace(pg_schema='public',document_source_quote_experiment_enabled=True,
    default_agent_composable_qfo_enabled=True,document_source_quote_retrieval_strategy='lexical_only',
    document_source_quote_semantic_external_authorized=False)

class ReadOnlySnapshot:
    def __init__(self,conn):self.conn=conn;self.lock_clauses_removed=0;self.calls=0
    def execute(self,sql,params=()):
        assert sql.lstrip().upper().startswith('SELECT'), '核对适配器仅接受SELECT'
        sql,n=re.subn(r'\s+FOR SHARE OF [a-z,]+\s*$', '',sql,flags=re.I)
        self.lock_clauses_removed+=n;self.calls+=1
        return self.conn.execute(sql,params)

def load_old(path,name):
    raw=subprocess.check_output(['git','show',q.PREVIOUS+':'+path],cwd=r.ROOT)
    module=types.ModuleType(name);module.__file__='git-object:'+q.PREVIOUS+':'+path
    exec(compile(raw,module.__file__,'exec'),module.__dict__)
    return module,hashlib.sha256(raw).hexdigest()

def leaf_count(v):
    return sum(leaf_count(x) for x in v.values()) if isinstance(v,dict) else sum(leaf_count(x) for x in v) if isinstance(v,list) else 1

with patch.object(config,'get_settings',return_value=settings), \
     patch.object(config,'_load_env_file',side_effect=AssertionError('禁止配置文件加载')), \
     patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'):
    from app.services import library_document_chat_service as lib
    from app.services import agent_controlled_excerpt_contract_service as contract
    from app.services.agent_runtime_contracts import canonical_sha256
    oldlib,old_lib_hash=load_old('backend/app/services/library_document_chat_service.py','acceptance_old_library')
    oldcontract,old_contract_hash=load_old('backend/app/services/agent_controlled_excerpt_contract_service.py','acceptance_old_contract')
    oldcontract.resolve_library_document_chat_context=oldlib.resolve_library_document_chat_context
    with r.db() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        assert c.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']=='on'
        versions=sorted({x['skill_version_id'] for x in q.read(q.BASE/'inventory.json')})
        skill_ids=sorted({x['skill_id'] for x in q.read(q.BASE/'inventory.json')})
        bindings=c.execute('''SELECT b.skill_id,b.doc_id,b.enabled,b.binding_scope,b.binding_role,
            d.source_file_id FROM skill_kb_bindings b JOIN kb_documents d USING(doc_id)
            WHERE b.skill_id=ANY(%s) OR b.binding_scope='global' ORDER BY b.skill_id,b.doc_id''',(skill_ids,)).fetchall()
        doc_ids=sorted({x['doc_id'] for x in bindings if x['enabled'] and (x['binding_role'] in (None,'reference'))})
        assert doc_ids, '冻结技能未查到有效KB绑定'
        files=[x['source_file_id'] for x in bindings if x['doc_id'] in doc_ids and x['source_file_id']]
        files=list(dict.fromkeys(files));assert files
        adapter=ReadOnlySnapshot(c)
        kwargs=dict(user_id='synthetic-acceptance-admin-1027b',is_admin=True)
        contexts=[]
        for name,ids in [('frozen-skill-members',files),('reverse-duplicate-and-missing',list(reversed(files))+files[:1]+['synthetic-absent-file-1027b']),('empty',[])]:
            expected={};rejections={}
            for fid in ids:
                try:expected[fid]=oldlib.resolve_library_document_chat_context(adapter,file_id=fid,**kwargs)
                except ValueError as exc:rejections[fid]=str(exc)
            actual=lib.resolve_library_document_chat_contexts(adapter,file_ids=ids,**kwargs)
            assert expected==actual and list(expected)==list(actual), '资料上下文字段或顺序不一致'
            contexts.append(dict(case=name,input_count=len(ids),usable_count=len(actual),omitted_count=len(rejections),
                rejected_codes=sorted(set(rejections.values())),same_fields=True,same_order=True,
                old_sha256=canonical_sha256(expected),current_sha256=canonical_sha256(actual),compared_leaf_fields=leaf_count(actual)))
        contracts=[]
        scopes=[('frozen-kb-scope',{'doc_ids':doc_ids}),('empty-requested-set',{'doc_ids':['synthetic-absent-doc-1027b']})]
        for name,scope in scopes:
            args=dict(chat_session_id='synthetic-acceptance-session-1027b',actor_user_id=kwargs['user_id'],is_admin=True,kb_scope=scope,user_request='比较这些资料')
            previous=oldcontract.build_composable_qfo_contract(adapter,**args)
            current=contract.build_composable_qfo_contract(adapter,**args)
            assert previous==current, '冻结QFO合同不一致'
            document_context=current.get('document_context') if current else None
            contracts.append(dict(case=name,same_all_fields=True,old_sha256=canonical_sha256(previous),current_sha256=canonical_sha256(current),
                document_count=(document_context or {}).get('document_count',0),compared_leaf_fields=leaf_count(current),
                document_identity_hash_present=bool(document_context and any(isinstance(v,dict) and v.get('document_identity_hash') for v in document_context.values()))))
        # 读回上一轮落库运行；只冻结运行时真正持有的合同/资料字段，不伪造QFO曾被病历轨调用。
        frozen=[]
        for it in q.read(q.BASE/'inventory.json'):
            row=c.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(it['run_id'],)).fetchone()
            snap=r.obj(row['skill_version_snapshot_json'])
            keys=sorted(k for k in snap if any(t in k.lower() for t in ('material','kb','context','contract')))
            frozen.append(dict(run_id=it['run_id'],field_names=keys,projection_sha256=q.digest({k:snap[k] for k in keys})))
        out=dict(previous_revision=q.PREVIOUS,current_revision=q.TARGET,old_library_sha256=old_lib_hash,old_contract_sha256=old_contract_hash,
            current_library_sha256=hashlib.sha256((r.ROOT/'backend/app/services/library_document_chat_service.py').read_bytes()).hexdigest(),
            real_read_only_snapshot=True,synthetic_policy_settings=vars(settings),configuration_files_read=False,
            method='同一REPEATABLE READ/READ ONLY快照，旧Git对象真实单份owner vs当前批量owner；仅去FOR SHARE，所有数据查询、ACL及字段构造真实执行。完整上下文/标题/源ID仅在内存比较，落盘只存hash和计数。',
            limitations=['不测试行锁、并发重入、真实全局配置或普通聊天模型回答。','病历轨不调用该QFO builder；比较为受影响owner的只读数据回归，不计入8项真实成功运行数。','仅冻结技能现有KB绑定成员；无现实坏指针/重复doc成员的人工写入。'],
            bound_skill_count=len(skill_ids),bound_reference_document_count=len(doc_ids),context_cases=contexts,contract_cases=contracts,
            read_select_calls=adapter.calls,lock_clauses_removed=adapter.lock_clauses_removed,previous_run_frozen_projections=frozen,
            all_contexts_and_contracts_equal=True)
        r.dump('context-consistency.json',out)
        print('资料上下文一致：',len(contexts),'组；冻结合同一致：',len(contracts),'组；有效资料',max(x['usable_count'] for x in contexts),'；只读SELECT',adapter.calls)
