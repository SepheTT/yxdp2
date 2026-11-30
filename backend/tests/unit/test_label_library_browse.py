"""Offline API acceptance with a synthetic, hashed label_package/v1."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.label_library import router
from app.schemas.auth import CurrentUser
from app.services import label_library
from scripts.labels.build_label_package import build


class LabelLibraryBrowseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.path = root / 'package'
        source = root / 'synthetic.json'
        records = []
        for index, name in enumerate(('Alpha片', 'Beta片', 'Gamma片'), 1):
            records.append({
                '主表': {'来源网站': 'test', '记录ID': str(index), '通用名称': name,
                       '商品名称': f'商品{index}', '英文名称': f'English {index}',
                       '企业名称': '测试厂家', '持有人名称': '测试持有人', '剂型': '片剂',
                       '适应症': '测试原文，不作临床用途', '用法用量': '不应覆盖条目的整节文字'},
                '规格列表': [{'序号': 2, '规格': '20mg'}, {'序号': 1, '规格': '10mg'}],
                '批准文号列表': [{'序号': 1, '批准文号': f'H0000000{index}',
                              '原文': f'国药准字 H0000000{index}'}],
                '分类路径': [{'成分ID': f'i{index}', '成分名称': f'合成成分{index}',
                          '英文名称': f'Ingredient {index}'}],
                '章节条目': [
                    {'字段名': '用法用量', '条目序号': 2, '内容': '第二项',
                     '表格JSON': {'headers': ['项目', '值'], 'rows': [['测试', None], ['另一项', 0]]}},
                    {'字段名': '用法用量', '条目序号': 1, '内容': '第一项',
                     '表格JSON': [['列一', '列二'], ['值一', '值二']]},
                ],
                '质检': {'结论': '通过'},
            })
        source.write_text(json.dumps({'meta': {'db': 'synthetic'}, '说明书': records}), encoding='utf-8')
        manifest = build(source, self.path, package_version='browse-test-v1')
        # Unknown headings are valid package data, independent from the export adapter.
        with sqlite3.connect(self.path / 'labels.sqlite') as conn:
            conn.execute('DELETE FROM sections WHERE label_id=?', ('test:1',))
            conn.executemany('INSERT INTO sections VALUES (?,?,?)', [
                ('test:1', '附录Z', '未知章节先插入'), ('test:1', '贮藏', '测试贮藏原文'),
                ('test:1', '附录A', '未知章节后插入'), ('test:1', '用法用量', '整节备用'),
                ('test:1', '适应症', '测试原文，不作临床用途'),
            ])
            conn.executemany('INSERT INTO items VALUES (?,?,?,?,?)', [
                ('test:1', '条目附录', 0, '只有条目的章节', None),
                ('test:1', '药品名称', 0, '名称原文', None),
            ])
        manifest['sqlite_sha256'] = hashlib.sha256((self.path / 'labels.sqlite').read_bytes()).hexdigest()
        (self.path / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        self.manifest = manifest
        env = patch.dict(os.environ, LABEL_LIBRARY_PACKAGE=str(self.path), CHECK_RUNNER_LABEL_PACKAGE='')
        env.start()
        self.addCleanup(env.stop)
        self.package = label_library.load()
        self.addCleanup(self.package.close)
        self.app = FastAPI()
        self.app.include_router(router, prefix='/api/v1')
        self.app.dependency_overrides[get_db] = lambda: object()
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id='test-member', role='member', display_name='测试成员', auth_method='test')
        self.client = TestClient(self.app)

    def get(self, path):
        response = self.client.get('/api/v1/label-library' + path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_package_information(self):
        data = self.get('/package')
        self.assertEqual(data, dict(available=True, package_version='browse-test-v1',
                                   data_license='未确认（待商务确认）', label_count=3,
                                   source_label='synthetic · test · 未确认（待商务确认） · browse-test-v1'))

    def test_search_names_ingredients_and_approvals(self):
        for query in ('Alpha', '商品1', 'english 1', '合成成分1', 'Ingredient 1',
                      'H00000001', '国药准字 H00000001'):
            with self.subTest(query=query):
                response = self.client.get('/api/v1/label-library/labels', params={'q': query})
                self.assertEqual(response.status_code, 200)
                data = response.json()['data']
                self.assertEqual(data['total'], 1)
                self.assertEqual(data['items'][0]['label_id'], 'test:1')
                self.assertEqual(data['items'][0]['specs'], ['10mg', '20mg'])
                self.assertEqual(data['items'][0]['approvals'], ['国药准字 H00000001'])

    def test_empty_query_sorted_pagination(self):
        first = self.get('/labels?q=&limit=2&offset=0')
        second = self.get('/labels?q=&limit=2&offset=2')
        self.assertEqual([row['generic_name'] for row in first['items']], ['Alpha片', 'Beta片'])
        self.assertEqual([row['generic_name'] for row in second['items']], ['Gamma片'])
        self.assertEqual(first['total'], 3)
        self.assertEqual(second['offset'], 2)
        self.assertEqual(second['package_version'], 'browse-test-v1')
        self.assertEqual(self.get('/labels?offset=99')['items'], [])

    def test_approval_search_normalizes_prefix_and_all_whitespace(self):
        for query in ('国药准字H00000001', '国药准字 H00000001',
                      ' 国药准字：\t h00\n000001\u3000'):
            with self.subTest(query=query):
                response = self.client.get('/api/v1/label-library/labels', params={'q': query})
                self.assertEqual(response.status_code, 200)
                data = response.json()['data']
                self.assertEqual(data['total'], 1)
                self.assertEqual(data['items'][0]['label_id'], 'test:1')
        # A prefix alone normalizes to empty and must not match every approval.
        self.assertEqual(self.get('/labels?q=进口药品注册证号')['total'], 0)

    def test_package_queries_use_their_matching_policy_regardless_of_index_build_order(self):
        from app.services.material_blocks import label_catalog
        from app.services import packet_classification_preparation as classes, packet_classification_sources as sources

        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        self.package.conn.backup(conn)
        conn.row_factory = sqlite3.Row
        conn.execute("UPDATE labels SET generic_name='甲奧乙片' WHERE label_id='test:3'")
        package = label_library.Package(conn, self.manifest)
        for marker, name in ((sources.TARGET_LABEL_MATCHING_V1, '甲奧乙片'),
                             (sources.TARGET_LABEL_MATCHING_POLICY, '甲奥乙片'),
                             (sources.TARGET_LABEL_MATCHING_V1, '甲奧乙片')):
            policy = dict(classification_request_contract=classes.NAME_INFERENCE_CONTRACT,
                          **{sources.TARGET_LABEL_MATCHING_KEY: marker})
            with self.subTest(marker=marker), sources.matching_policy(policy):
                found = package.find({'name': name}, ['用法用量'])
                self.assertEqual(found['selection'].get('label_id'), 'test:3')
        with label_catalog.replay_legacy_matching():
            self.assertEqual(package.find({'name': '甲奧乙片'}, ['用法用量'])['selection'].get('label_id'), 'test:3')

    def test_search_is_literal_and_no_results(self):
        for q in ('missing', '%', '_', "' OR 1=1 --", '\\'):
            response = self.client.get('/api/v1/label-library/labels', params={'q': q})
            self.assertEqual(response.json()['data']['total'], 0)

    def test_detail_section_order_original_text_items_and_tables(self):
        detail = self.get('/labels/test:1')
        self.assertEqual(detail['package_version'], 'browse-test-v1')
        self.assertEqual(detail['holder'], '测试持有人')
        self.assertEqual(detail['ingredients'][0]['name'], '合成成分1')
        self.assertEqual([s['section'] for s in detail['sections']],
                         ['药品名称', '适应症', '用法用量', '贮藏', '附录Z', '附录A', '条目附录'])
        self.assertEqual(detail['sections'][1]['text'], '测试原文，不作临床用途')
        section = detail['sections'][2]
        self.assertIsNone(section['text'])
        self.assertEqual([i['content'] for i in section['items']], ['第一项', '第二项'])
        self.assertEqual(section['items'][0]['table_rows'], [['列一', '列二'], ['值一', '值二']])
        self.assertEqual(section['items'][1]['table_rows'], [['项目', '值'], ['测试', ''], ['另一项', '0']])

    def test_table_variants_preserve_cells(self):
        convert = label_library._browse_table
        self.assertEqual(convert({'columns': ['A'], 'data': [[1]]}), [['A'], ['1']])
        self.assertEqual(convert([{'A': 1}, {'B': 2}]), [['A', 'B'], ['1', ''], ['', '2']])
        self.assertEqual(convert({'unknown': '原文'}), [['{"unknown": "原文"}']])
        self.assertEqual(convert([]), [])
        self.assertEqual(convert(None), [])

    def test_missing_label(self):
        self.assertEqual(self.client.get('/api/v1/label-library/labels/missing').status_code, 404)

    def test_not_configured(self):
        with patch.dict(os.environ, LABEL_LIBRARY_PACKAGE='', CHECK_RUNNER_LABEL_PACKAGE=''):
            data = self.get('/package')
            self.assertFalse(data['available'])
            self.assertEqual(data['reason_code'], 'not_configured')
            self.assertIn('尚未配置', data['reason'])
            self.assertEqual(self.client.get('/api/v1/label-library/labels').status_code, 503)

    def test_legacy_package_setting(self):
        with patch.dict(os.environ, LABEL_LIBRARY_PACKAGE='', CHECK_RUNNER_LABEL_PACKAGE=str(self.path)):
            self.assertTrue(self.get('/package')['available'])

    def test_load_failure_is_readable_without_path_or_exception(self):
        with patch('app.services.label_library.load', side_effect=ValueError('private filesystem detail')):
            data = self.get('/package')
            self.assertFalse(data['available'])
            self.assertEqual(data['reason_code'], 'load_failed')
            self.assertIn('暂时加载不了', data['reason'])
            self.assertNotIn('private', json.dumps(data))
            for path in ('/labels', '/labels/test:1'):
                self.assertEqual(self.client.get('/api/v1/label-library' + path).status_code, 503)

    def test_corrupt_package_unavailable(self):
        self.package.close()
        with (self.path / 'labels.sqlite').open('ab') as stream:
            stream.write(b'corrupt')
        self.assertEqual(self.get('/package')['reason_code'], 'load_failed')

    def test_query_failure_is_unavailable(self):
        with patch.object(self.package, 'package_info', side_effect=sqlite3.DatabaseError('invalid')):
            self.assertFalse(self.get('/package')['available'])
        with patch.object(self.package, 'browse_labels', side_effect=sqlite3.DatabaseError('invalid')):
            self.assertEqual(self.client.get('/api/v1/label-library/labels').status_code, 503)

    def test_bounds(self):
        for query in ('limit=0', 'limit=101', 'offset=-1', 'offset=1000001', 'q=' + 'a' * 201):
            self.assertEqual(self.client.get('/api/v1/label-library/labels?' + query).status_code, 422)
        self.assertEqual(self.get('/labels?limit=100&offset=1000000')['items'], [])

    def test_all_endpoints_reject_anonymous(self):
        del self.app.dependency_overrides[get_current_user]
        with patch('app.api.deps.get_settings', return_value=SimpleNamespace(auth_debug_mode=False)):
            for path in ('/package', '/labels', '/labels/test:1'):
                self.assertEqual(self.client.get('/api/v1/label-library' + path).status_code, 401)

    def test_all_endpoints_reject_viewer(self):
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id='viewer', role='viewer', display_name='只读用户', auth_method='test')
        for path in ('/package', '/labels', '/labels/test:1'):
            self.assertEqual(self.client.get('/api/v1/label-library' + path).status_code, 403)

    def test_read_only_connection_and_http_methods(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.package.conn.execute('DELETE FROM labels')
        for method in ('post', 'put', 'patch', 'delete'):
            for path in ('/package', '/labels', '/labels/test:1'):
                self.assertEqual(getattr(self.client, method)('/api/v1/label-library' + path).status_code, 405)


if __name__ == '__main__':
    unittest.main()
