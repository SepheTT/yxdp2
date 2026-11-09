"""Loopback-only temporary UI harness. No database, model, auth or application server.

This exercises production React components against the pure creation contract.
Actual transaction/owner/source guarantees are proved by the isolated PG tests.
"""
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
from collections import Counter
import json
import runpy
import sys
import time
from uuid import uuid4

from app.schemas.authoring_questions import QuestionnaireEdit
from app.schemas.author_shape import AuthorShape
from app.services import authoring_questions as q, authoring_question_groups as g

ROOT=Path(__file__).resolve().parent
fixture=runpy.run_path(str(ROOT/'burden-fixtures.py'))
evidence=[]

class SyntheticSession:
    def __init__(self,name):
        self.name=name;self.draft,self.state,self.items=fixture['case'](name)
        self.plans=fixture['package'](name,self.draft,self.state,self.items);self.index=0;self.revision=0
        self.shape=None;self.complete=False;self.can_next=False;self.started=time.monotonic();self.stage()
    def stage(self):
        edit=fixture['edit_for'](self.state,self.plans[self.index]);g.save_group(self.draft,self.state,edit)
        self.revision+=1;self.can_next=False
    def view(self):
        from app.schemas.authoring_form import AuthoringFormInput
        p=q.projection(self.draft,self.state)
        form=AuthoringFormInput(name='隔离合成工程稿',authoring_questions=self.state).model_dump();form.update(p['sections'])
        form['authoring_questions']={k:self.state[k] for k in ('schema_version','original_requirement')}
        form['author_shape']=self.shape
        result=dict(form_draft_id=self.draft,schema_version='authoring_form_v1',revision=self.revision,state='editing',form=form,
            authoring_flow='questions_v1',registered_items=self.state['items'],questionnaire=g.compact_public_projection(p),assist={})
        plan=self.plans[self.index]
        return dict(draft=result,kind=self.name,plan_index=self.index,plan_count=len(self.plans),group_id=plan['group']['group_id'],
            focus=plan['group']['members'][0]['question_id'],can_next=self.can_next,complete=self.complete)
    def confirm(self,gid,payload):
        if payload['expected_revision']!=self.revision:raise ValueError('revision changed')
        projected=q.projection(self.draft,self.state);group=next(v for v in projected['groups'] if v['group_id']==gid)
        g.validate_group(self.state,projected,group,payload,{})
        g.confirm_state(self.state,projected,group,payload,confirmation_id=str(uuid4()),user_id='browser-synthetic-author',now='2026-11-08T00:00:00Z',revision=self.revision)
        self.revision+=1;self.can_next=gid==self.plans[self.index]['group']['group_id']

session=None
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def json(self,value,status=200):
        raw=json.dumps(value,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        global session
        path=urlparse(self.path)
        if path.path in {'/current','/reset'}:
            if session is None or path.path=='/reset':session=SyntheticSession(parse_qs(path.query).get('kind',['ppi'])[0])
            self.json(session.view());return
        if path.path=='/':
            raw=b'<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>B1 synthetic engineering acceptance</title><link rel="stylesheet" href="/app.css"><div id="root"></div><script src="/bundle.js"></script></html>'
            mime='text/html'
        elif path.path in {'/bundle.js','/app.css'}:
            raw=(Path(sys.argv[1])/path.path[1:]).read_bytes();mime='application/javascript' if path.path.endswith('.js') else 'text/css'
        else:self.send_error(404);return
        self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_POST(self):
        try:
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path=='/edit':
                for raw in body['edits']:
                    edit=QuestionnaireEdit.model_validate(raw).model_dump()
                    if edit['action']!='save_group':raise ValueError('harness only supports table candidates')
                    g.save_group(session.draft,session.state,edit)
                session.revision+=1;session.can_next=False
            elif self.path=='/confirm':session.confirm(body['group_id'],body['payload'])
            elif self.path=='/shape':
                shape=AuthorShape.model_validate(body['shape']);session.confirm('G8.shape',body['payload']);session.shape=shape.model_dump()
                last=g.receipts(session.state)
                session.state['shape_receipt']=dict(output_decisions={r['question_id']:last[r['question_id']]['confirmation_id'] for r in q.manifest(session.draft,session.state) if r['template_id'] in q.OUTPUT|{'G8.labels'}})
            elif self.path=='/next':
                if not session.can_next:raise ValueError('current table not confirmed')
                session.index+=1;session.stage()
            elif self.path=='/complete':
                p=q.projection(session.draft,session.state)
                if not p['requirements_complete']:raise ValueError('incomplete')
                session.complete=True
                evidence.append(dict(kind=session.name,content_confirmations=p['confirmation_count'],independent_answers=p['independent_answer_count'],
                    resolved_count=p['resolved_count'],total=p['total'],complete_saves=1,by_group=dict(Counter(c['family_id'][:2] for c in session.state['group_confirmations'])),
                    automated_seconds=round(time.monotonic()-session.started,3),preauthored_registration_and_answers=True,real_member_or_human_acceptance=False))
                (ROOT/'burden-browser-evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')
            else:raise ValueError('unknown harness action')
            self.json(session.view())
        except Exception as exc:self.json(dict(error=str(exc)),422)

if __name__=='__main__':
    server=HTTPServer(('127.0.0.1',0),Handler)
    (Path(sys.argv[1])/'address.txt').write_text('http://127.0.0.1:'+str(server.server_port))
    print('Temporary isolated UI harness listening on loopback port',server.server_port,flush=True)
    server.serve_forever()
