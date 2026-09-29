"""Only three previously unattempted comparison arms; saved ranking, zero outbound."""
from app.services import agent_controlled_excerpt_tool_service as excerpt

def forbid_http(*a, **kw):
    raise StopMeasurement('all_model_and_vector_calls_forbidden_in_remaining_read_arms')
httpx.Client.send = forbid_http
qd._qdrant_request = forbid_http
excerpt._controlled_retrieval_kwargs = lambda *a, **kw: ({}, {})
for number,name in [(16,'old'),(17,'new'),(20,'old')]:
    captured=INPUT['saved'][str(number)]
    with read_conn() as c:
        persisted=database.fetch_one(c,"SELECT dispatch_context_json->'source_qa' AS f FROM chat_agent_turns WHERE turn_id=%s",(captured['turn_id'],))['f']
    base=contract.freeze(question=persisted['question'],actor=persisted['actor_user_id'],
        session_id=persisted['chat_session_id'],context=persisted['context'],history=persisted['history'],scope=persisted['scope'])
    base.pop('model_view_policy');base.pop('read_allocation_policy')
    base['supplement_input_policy']=contract.LEGACY_SUPPLEMENT_INPUT_POLICY
    base['hash']=contract.digest({k:v for k,v in base.items() if k!='hash'})
    f=upgraded(base) if name=='new' else base
    owner=qa if name=='new' else old
    dl.retrieve_dual_layer_candidates=lambda *a,**kw:(copy.deepcopy(captured['candidates']),copy.deepcopy(captured['meta']))
    query=retrieval_query(f['question'],f['history'],f.get('retrieval_policy'))
    budget=reading.ReadingBudget(max_total_bytes=24000,max_actions=3)
    read_events=[];local.read=None;deadline=time.monotonic()+180-captured['retrieval_seconds'];start=time.monotonic()
    result={'type':'unattempted_read_arm','number':number,'variant':name,'model_calls':0,'vector_calls':0}
    try:
        units,trace=owner.retrieve(f,query,budget,deadline,lambda:None)
        sources={};owner.admit_units(f,sources,units)
        with read_conn() as c:owner.revalidate(c,f,sources,deadline=deadline)
        result.update(source_count=len(sources),input_bytes=owner.generation_messages(f,sources,[trace],None,True)[1])
    except Exception as e:result.update(error=type(e).__name__+':'+str(e),stack=traceback.format_exc())
    result.update(read_events=read_events,elapsed_seconds=time.monotonic()-start,budget=vars(budget))
    emit(result)
database.close_pool()
