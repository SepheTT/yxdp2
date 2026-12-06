"""One authoring path through the production HTTP endpoints, with only the model replaced.

A path test drives what an ordinary member and an administrator click:

    describe -> identify -> confirm -> choose material -> trial -> final check
    -> hand to administrator -> administrator publishes -> member runs formally
    -> result page -> export

Everything below the HTTP layer is real: workspace actions, version generation,
the runtime and its evidence checks, publish gates, run detail projection and
exports. The model is replaced at the single transport choke point
(``general_task_service._call_llm_with_tools``) by a ``Responder``; the
description identifier (``draft_form_from_text``) is replaced by a recorded
suggestion. Each step asserts the fields the page needs to offer the next step,
and every reader payload is checked for internal structure and technical words.

Reuse for another kind:
    class MyKindPath(AuthoringPathPG, unittest.TestCase):
        def test_main_path(self):
            path = self.path('原话……', suggestion={...})
            path.identify()
            path.act('confirm_xxx', {...})
            ...
            trial = path.trial(responder)
            path.hand_to_admin(trial)
            path.admin_publish()
            run = path.formal_run(responder, payload)
            self.assert_reader_clean(run)
"""
from contextlib import ExitStack
from dataclasses import dataclass, field
import json
import re
from typing import Any, Callable
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1 import general_authoring, general_tasks, library, skill_runs, skill_test, skills
from app.schemas.auth import CurrentUser
from app.services import general_task_service as tasks
from app.services import skill_run_service as runner
from tests.unit.authoring_workspace_contract_pg import FrozenWorkspacePG

# Words and shapes a reader page must never show. Matched against reader-facing
# strings only (keys are structure, not text).
INTERNAL_TEXT = re.compile(
    r'"schema_version"|schema_version|ordinary_file_result|check_items/v1|source_required|'
    r'invalid_source_claim|authoring-revise|Traceback|\bNone\b|\bnull\b|\{"')
# Fields that hold reader prose on result pages.
READER_FIELDS = {'label', 'reason', 'recommendation', 'message', 'text', 'summary', 'scope_note',
                 'review_blocked_reason', 'output', 'error_text', 'title', 'conclusion', 'next_step'}


@dataclass
class Responder:
    """A replaced model: ``reply(messages, tools, **kwargs)`` returns one assistant message.

    ``calls`` keeps every request so a test can assert what was actually sent.
    """
    reply: Callable[..., dict]
    calls: list = field(default_factory=list)

    def __call__(self, messages, tools, **kwargs):
        self.calls.append(dict(messages=messages, tools=[tool['function']['name'] for tool in tools or []]))
        response = self.reply(messages, tools, **kwargs)
        response.setdefault('usage', {'prompt_tokens': 1000, 'completion_tokens': 100, 'total_tokens': 1100})
        return response


def tool_call(name, arguments):
    return dict(content='', tool_calls=[dict(id=f'offline-{uuid4().hex[:8]}', type='function',
        function=dict(name=name, arguments=json.dumps(arguments, ensure_ascii=False)))])


def delivered_windows(messages):
    """Windows the host actually sent in this request, in order."""
    windows = []
    for message in messages:
        if message.get('role') != 'tool':
            continue
        try:
            packet = json.loads(message['content'])
        except (TypeError, ValueError):
            continue
        windows.extend(packet.get('windows') or [])
    return windows


def reader_strings(value, key=None):
    """Yield (key, text) for reader prose found anywhere in a payload."""
    if isinstance(value, dict):
        for child_key, child in value.items():
            yield from reader_strings(child, child_key)
    elif isinstance(value, list):
        for child in value:
            yield from reader_strings(child, key)
    elif isinstance(value, str) and key in READER_FIELDS:
        yield key, value


class AuthoringPath:
    """One draft walked through the real endpoints by a member, then an administrator."""

    def __init__(self, case, text, suggestion):
        self.case, self.text, self.suggestion = case, text, suggestion
        self.member = case.client()
        self.admin = case.client(case.admin, 'admin')
        created = self.ok(self.member.post('/api/v1/general-authoring/forms/workspaces', json=dict(
            create_request_id=str(uuid4()), adapter_key=None,
            form=dict(name=suggestion.get('name') or '路径验收', authoring_entry=dict(original_text=text)))))
        self.root = created['form_draft_id']
        self.draft = created

    def ok(self, response, status=200):
        self.case.assertEqual(response.status_code, status, response.text[:2000])
        body = response.json()
        return body.get('data', body) if isinstance(body, dict) else body

    @property
    def workspace(self):
        return self.draft['workspace']

    def reload(self):
        self.draft = self.ok(self.member.get(f'/api/v1/general-authoring/forms/{self.root}'))
        return self.workspace

    def identify(self):
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=self.suggestion):
            result = self.act('identify', {})
        self.case.assertIsNotNone(self.workspace['adapter_key'], self.workspace.get('identification'))
        return result

    def act(self, action, payload, *, base=None):
        body = self.ok(self.member.post(f'/api/v1/general-authoring/forms/{self.root}/workspace/actions', json=dict(
            action=action, request_id=str(uuid4()), base=base, payload=payload,
            expected_workspace_revision=self.workspace['workspace_revision'])))
        self.draft = body['draft']
        return body.get('result')

    def update(self, **fields):
        self.draft = self.ok(self.member.put(f'/api/v1/general-authoring/forms/{self.root}/workspace', json=dict(
            fields, expected_workspace_revision=self.workspace['workspace_revision'])))
        return self.workspace

    def trial(self, responder, *, purpose='initial', base=None):
        """Start a trial and read it back as the page does."""
        with self.model(responder):
            response = self.member.post(f'/api/v1/general-authoring/forms/{self.root}/workspace/runs', json=dict(
                request_key=str(uuid4()), expected_workspace_revision=self.workspace['workspace_revision'],
                purpose=purpose, **(dict(base_run_id=base['run_id'], base_version_id=base['skill_version_id'])
                                    if base else {})))
            self.case.assertEqual(response.status_code, 200, response.text[:2000])
            run_id = response.headers.get('X-Run-Id') or response.json()['data']['run_id']
        preview = self.ok(self.member.get(f'/api/v1/skill-editor/previews/{run_id}'))
        self.reload()
        return preview

    def model(self, responder):
        """Replace the transport and keep its call audit, as a real remote call leaves one."""
        def transport(messages, tools, **kwargs):
            response = responder(messages, tools, **kwargs)
            if kwargs.get('packet_v2_snapshot'):
                self.case.audit_packet_call(kwargs['source_context'], kwargs['packet_v2_snapshot'], response.get('usage') or {})
            else:
                self.case.audit_call(kwargs.get('source_context') or {}, kwargs.get('task_name'), response.get('usage') or {})
            return response

        stack = ExitStack()
        stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=transport))
        return stack

    def hand_to_admin(self, preview):
        """The final check offers the hand-off only for a reviewable current trial."""
        ws = self.reload()
        self.case.assertEqual((ws['current'] or {}).get('run_id'), preview['run_id'],
                              'the trial result did not become the current version: no 最后检查 entry')
        self.case.assertTrue(ws['review_eligible'], ws.get('review_blocked_reason'))
        self.update(review_run_id=preview['run_id'])
        self.case.assertEqual(self.workspace['review_target']['run_id'], preview['run_id'])
        return self.workspace

    def admin_publish(self):
        current = self.workspace['current']
        skill_id = next(a['skill_id'] for a in self.workspace['attempts'] if a['run_id'] == current['run_id'])
        ready = self.ok(self.admin.get(
            f'/api/v1/skills/{skill_id}/versions/{current["version_id"]}/workspace-review-readiness'))
        self.case.assertTrue(ready['ready'], ready.get('message'))
        published = self.ok(self.admin.post(f'/api/v1/skills/{skill_id}/publish', json=dict(
            version_id=current['version_id'], release_note='路径验收', workspace_review_run_id=ready['run_id'],
            workspace_review_digest=ready['review_digest'])))
        self.skill_id, self.version_id = skill_id, current['version_id']
        return published

    def admin_publish_record_trial(self):
        """Record skills: the administrator checks the handed-in trial, approves it, then publishes."""
        current, target = self.workspace['current'], self.workspace['review_target']
        skill_id = next(a['skill_id'] for a in self.workspace['attempts'] if a['run_id'] == current['run_id'])
        base = f'/api/v1/skills/{skill_id}/versions/{current["version_id"]}'
        ready = self.ok(self.admin.get(base + '/encounter-trial-readiness', params={'run_id': target['run_id']}))
        self.case.assertTrue(ready.get('trial_valid') and ready.get('can_approve'), ready)
        self.ok(self.admin.post(base + '/encounter-trial-approval', json=dict(
            run_id=target['run_id'], note='路径验收', review_digest=ready['review_digest'])))
        published = self.ok(self.admin.post(f'/api/v1/skills/{skill_id}/publish', json=dict(
            version_id=current['version_id'], workspace_review_run_id=target['run_id'],
            workspace_review_digest=ready['review_digest'])))
        self.skill_id, self.version_id = skill_id, current['version_id']
        return published

    def formal_run(self, responder, **payload):
        # The run page streams the run; the stream ends when the run has been saved.
        with self.model(responder):
            response = self.member.post('/api/v1/skill-runs', json=dict(
                skill_id=self.skill_id, skill_version_id=self.version_id, runtime_options={'stream': True}, **payload))
        self.case.assertEqual(response.status_code, 200, response.text[:2000])
        return self.ok(self.member.get(f'/api/v1/skill-runs/{response.headers["X-Run-Id"]}'))


class AuthoringPathPG(FrozenWorkspacePG):
    """PG schema, users and real endpoints shared by every path test."""

    def setUp(self):
        super().setUp()
        from app.services import batch_report_service, per_check_packet_service
        # Owners that open their own connection must reach this test's schema.
        for module in (runner, tasks, per_check_packet_service, batch_report_service):
            self.enterContext(patch.object(module, 'get_conn', self.connection))
        self.enterContext(patch.object(runner, 'get_settings', return_value=self.settings))

    def client(self, user_id=None, role='member'):
        app = FastAPI()
        for router in (general_authoring.router, skill_runs.router, general_tasks.router,
                       skill_test.router, skills.router, library.router):
            app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id or self.user, role, '路径验收', 'offline', 'standard', department=self.department)

        def db():
            with self.connection() as conn:
                yield conn

        app.dependency_overrides[get_db] = db
        return TestClient(app)

    def audit_call(self, source, task_name, usage):
        """The audit row the transport writes for one successful call of a run."""
        from app.core.database import loads_json
        from app.services.patient_record_models import SKILL_RUN_TASK

        run_id = source.get('run_id') or source.get('general_run_id') or source.get('source_id')
        if not run_id:
            return
        audit = uuid4().hex
        with self.connection() as conn:
            row = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            limits = (loads_json((row or {}).get('skill_version_snapshot_json'), {}) or {}).get('_runtime_limits') or {}
            conn.execute('''INSERT INTO llm_call_audit(audit_call_id,logical_call_id,source_kind,source_id,run_id,
                task_name,capability,provider_id,provider_name,api_base_fingerprint,model_id,model_alias,model_name,
                config_version,status_code,request_hash,prompt_tokens,completion_tokens)
                VALUES(%s,%s,'general_run',%s,%s,%s,'chat','offline','offline','offline','offline','offline',%s,1,200,
                       'offline',%s,%s)''',
                (audit, audit, run_id, run_id, task_name or SKILL_RUN_TASK, limits.get('model_name') or 'offline-model',
                 usage.get('prompt_tokens'), usage.get('completion_tokens')))
            conn.commit()

    def audit_packet_call(self, source, frozen, usage):
        """A packet page call is audited on its frozen route with the page's source metadata."""
        from app.core.database import dumps_json
        from app.llm.registry_runtime import _audit_metadata_from_source_context
        from app.services.patient_record_models import SKILL_RUN_TASK

        run_id = source.get('general_run_id') or source.get('run_id') or source.get('source_id')
        route = frozen['route_identity']
        audit = uuid4().hex
        with self.connection() as conn:
            conn.execute('''INSERT INTO llm_call_audit(audit_call_id,logical_call_id,source_kind,source_id,run_id,
                task_name,capability,provider_id,provider_name,api_base_fingerprint,model_id,model_alias,model_name,
                config_version,status_code,request_hash,prompt_tokens,completion_tokens,generation_params_json)
                VALUES(%s,%s,'general_run',%s,%s,%s,'chat',%s,'offline',%s,%s,'offline',%s,%s,200,'offline',%s,%s,%s::jsonb)''',
                (audit, audit, run_id, run_id, SKILL_RUN_TASK, route['provider_id'], route['api_base_fingerprint'],
                 route['model_id'], route['model_name'], route['config_version'], usage.get('prompt_tokens'),
                 usage.get('completion_tokens'), dumps_json(dict(audit_metadata=_audit_metadata_from_source_context(source)))))
            conn.commit()

    def path(self, text, *, suggestion):
        return AuthoringPath(self, text, suggestion)

    def assert_reader_clean(self, payload, *, where='reader page'):
        """No internal JSON, codes or technical words in reader prose."""
        for key, text in reader_strings(payload):
            self.assertIsNone(INTERNAL_TEXT.search(text), f'{where}: {key} shows internal text: {text[:300]}')
