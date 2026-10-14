"""Synthetic UI contract tests; never read clinical contents or call models."""
from tests.support import test_env  # noqa: F401
import io
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from openpyxl import load_workbook
from app.services import vocabulary_io as exchange, patient_record_chat as chat
from app.services import chat_service, library_file_service as library, skill_run_control_service as runs
from app.services import patient_record_prerun_refresh as refresh


class UiWalkthroughTests(unittest.TestCase):
    def test_blank_template_has_import_headers_and_meaning_choices(self):
        scope={'kind':'hospital','draft_json':{'aliases':[]}}
        payload={'concepts':[{'concept_id':'bid','label':'每日两次','dimension':'frequency','kind':'times_per_day','n':2}], 'aliases':[]}
        with patch.object(exchange.admin,'reviewer'),patch.object(exchange.store,'get_scope',return_value=scope),patch.object(exchange.store,'_effective_payload',return_value=payload):
            data=exchange.export(None,'synthetic','owner','xlsx',template=True)
        workbook=load_workbook(io.BytesIO(data))
        self.assertEqual([c.value for c in workbook['词库'][1]],exchange.HEADERS)
        self.assertEqual(workbook['词库'].max_row,1)
        self.assertEqual(workbook['可选含义'].max_row,2)
        self.assertEqual(workbook['可选含义']['C2'].value,'bid')

    def test_chat_titles_distinguish_encounters_and_keep_custom_history(self):
        e={'encounter_id':'12345678-rest','encounter_time':'2026-10-01T00:00:00Z'}
        title=chat.patient_record_chat_title(e,{'upload_sequence':1})
        self.assertEqual(title,'病历 · 2026-10-01 · 12345678 · 第 1 版')
        self.assertNotEqual(title,chat.patient_record_chat_title({**e,'encounter_id':'87654321-rest'},{'upload_sequence':1}))
        self.assertNotIn('private-name',chat.patient_record_chat_title({**e,'encounter_time':'private-name'},{'upload_sequence':1}))
        with patch.object(chat_service,'fetch_all',return_value=[{'session_id':'old',**e,'upload_sequence':1}]) as read:
            items=chat_service.patient_record_session_titles(None,[{'session_id':'old','title':'病历 · 第 1 版','session_type':'patient_record'},{'session_id':'custom','title':'自定义标题','session_type':'patient_record'}])
        self.assertEqual(items[0]['title'],title);self.assertEqual(items[1]['title'],'自定义标题')
        self.assertEqual(read.call_args.args[-1],(['old'],))

    def test_version_references_do_not_promise_live_rebinding_is_enough(self):
        blocked=[{'reference_type':'version_attachment','reason':'能力版本随附文件'}]
        text=library.FileDeleteReferenced({'delete_blockers':blocked}).detail['message']
        self.assertIn('修改当前版本不会解除旧版引用',text)
        self.assertNotIn('请先解除引用',text);self.assertNotIn('内容发布管理',text)
        self.assertIn('内容发布管理',library.file_delete_reference_advice([{'reference_type':'content_managed_asset'}]))

    def test_refresh_fallback_reports_safe_cause_without_private_errors(self):
        version={'source_kind':'mda_medcase','version_id':'v','uploaded_by':'owner','source_metadata_json':{'source':{'source_read_completed_at':'2026-01-01','inst_id':'synthetic','source_record_key':'synthetic'}}}
        result=refresh.refresh(version,SimpleNamespace(user_id='default',role='admin'))
        self.assertEqual(result['reason'],'owner_required')
        with patch.object(refresh,'get_conn',side_effect=RuntimeError('private-source-error')):
            result=refresh.refresh(version,SimpleNamespace(user_id='owner',role='member'))
        self.assertEqual(result['reason'],'source_unavailable');self.assertNotIn('private',str(result))

    def test_original_chat_link_uses_stored_options_and_current_session_acl(self):
        row={'status':'success','user_id':'owner','options_json':{'chat_session_id':'synthetic-chat'},'run_purpose':'pinned_skill_chat'}
        with patch.object(runs,'read_run',return_value=('general',row)),patch.object(runs,'get_settings',return_value=SimpleNamespace(skill_runs_create_accept=True)),patch.object(runs,'prepare_rerun',side_effect=ValueError('请返回对话重新运行。')),patch.object(runs,'fetch_one',return_value={'session_id':'synthetic-chat'}) as read:
            result=runs.controls(None,'run',user_id='owner',role='member')
            self.assertEqual(result['chat_session_id'],'synthetic-chat');self.assertFalse(result['can_rerun'])
            self.assertEqual(read.call_args.args[-1],('synthetic-chat','owner'))
            read.return_value=None
            self.assertIsNone(runs.controls(None,'run',user_id='owner',role='member')['chat_session_id'])
