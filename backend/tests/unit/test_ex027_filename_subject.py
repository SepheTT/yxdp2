from tests.support import test_env  # noqa: F401
import unittest


class FilenameSubjectTests(unittest.TestCase):
    def test_subject_conflict_is_generic_and_does_not_rename(self):
        from app.services.file_subject_conflict_service import subject_conflict
        for name, text in [('阿奇霉素胶囊-华北制药-0.25g.pdf','【药品名称】\n通用名称：磷酸奥司他韦胶囊\n【适应症】'),
                           ('采购管理办法-2026.pdf','标题：设备报废管理办法\n第一条 本办法适用')]:
            result = subject_conflict(name,text)
            self.assertIsNotNone(result)
            self.assertEqual(result['filename'],name)
            self.assertIn('主体不一致',result['message'])

    def test_matching_subject_and_unknown_body_do_not_report_conflict(self):
        from app.services.file_subject_conflict_service import subject_conflict
        self.assertIsNone(subject_conflict('盐酸某药片-甲厂.pdf','通用名称：盐酸某药片\n【规格】10mg'))
        self.assertIsNone(subject_conflict('甲资料.pdf','这是没有识别出主体的普通段落'))

    def test_list_uses_only_active_projection_for_subject_warning(self):
        from unittest.mock import patch
        from app.services.file_subject_conflict_service import attach_subject_conflicts
        items=[dict(file_id='f',doc_id='d',original_name='采购管理办法-2026.pdf')]
        with patch('app.services.file_subject_conflict_service.fetch_all',return_value=[
            dict(file_id='f',evidence_text='标题：设备报废管理办法')]) as query:
            attach_subject_conflicts(object(),items)
        self.assertEqual(items[0]['document_identity_conflict']['body_subject'],'设备报废管理办法')
        self.assertIn('k.parse_run_id=d.active_parse_run_id',query.call_args.args[1])
        self.assertIn('k.projection_id=d.active_retrieval_projection_id',query.call_args.args[1])
