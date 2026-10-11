"""Content owner materializes implicit version defaults without relaxing drift."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
from dataclasses import replace
from app.core.config import get_settings
from app.services.content_release_contract import sha256_uri

from app.services import content_release_service as service
from app.services import general_skill_release_codec as codec
from app.services import skill_service
from app.services.content_release_contract import ContentReleaseError
from tests.unit.test_general_skill_release_codec import fixture


class FormDefaultsTests(unittest.TestCase):
    def raw(self):
        p = fixture()
        v = p['version']
        v['output_schema'].pop('skill_meta')
        v['output_object_types'] = None
        v['authoring_bundle'] = None
        return p

    def normalize(self, p):
        service._normalize_general_version_defaults(p['skill'], p['version'])
        return p

    def test_defaults_use_version_owner_and_are_deterministic(self):
        for runtime in ('default', 'deep_agent'):
            with self.subTest(runtime=runtime):
                source = self.raw(); source['version']['runtime_mode'] = runtime
                source['version']['runtime_adapter'] = 'deep_agent' if runtime == 'deep_agent' else None
                source['version']['output_object_types'] = []
                if runtime == 'deep_agent':
                    source['skill']['skill_kind'] = 'package'
                    source['bundle_files'] = [{'path': 'SKILL.md', 'size_bytes': 1, 'sha256': 'sha256:'+'0'*64}]
                a = self.normalize(deepcopy(source)); b = self.normalize(deepcopy(source))
                self.assertEqual(a, b)
                self.assertEqual(a['version']['output_object_types'], skill_service._normalize_output_object_types(
                    [], execution_profile='general_flexible', runtime_mode=runtime))
                self.assertEqual(a['version']['authoring_bundle']['authoring_meta'], a['version']['authoring_meta'])
                self.assertEqual(a['version']['output_schema']['skill_meta']['declared_patterns'], [])
                self.assertNotIn('detected_at', a['version']['output_schema']['skill_meta'])
                self.assertEqual(codec.general_skill_content_hash(a), codec.general_skill_content_hash(b))

    def test_explicit_three_fields_remain_content(self):
        base = self.normalize(self.raw())
        changes = [
            lambda v: v['authoring_bundle']['authoring_meta'].update(evidence_required=True),
            lambda v: v.update(output_object_types=['custom_result']),
            lambda v: v['output_schema']['skill_meta'].update(declared_patterns=['review']),
        ]
        for mutate in changes:
            changed = deepcopy(base); mutate(changed['version'])
            self.normalize(changed)
            self.assertNotEqual(codec.general_skill_content_hash(base), codec.general_skill_content_hash(changed))

    def test_other_business_fields_remain_content(self):
        base = self.normalize(self.raw())
        for field, value in [('logic_notes', 'changed'), ('skill_config', {'flag': False}),
                             ('agent_policy', {'custom': 0}), ('input_schema', {'fields': ['changed']})]:
            changed = deepcopy(base); changed['version'][field] = value; self.normalize(changed)
            self.assertNotEqual(codec.general_skill_content_hash(base), codec.general_skill_content_hash(changed))

    def test_unknown_metadata_still_rejected(self):
        p = self.normalize(self.raw())
        p['version']['output_schema']['skill_meta']['unknown_business'] = False
        with self.assertRaises(ContentReleaseError):
            codec.general_skill_content_hash(p)

    def test_normalization_does_not_mutate_row_or_explicit_configuration(self):
        p = self.raw(); before = deepcopy(p)
        service._general_configuration(p['skill'], p['version'])
        self.assertEqual(p, before)
        explicit = fixture()
        explicit['version']['authoring_bundle'] = {'explicit': False}
        before = deepcopy(explicit)
        self.normalize(explicit)
        self.assertEqual(explicit, before)

    def test_publish_generated_batch_entry_completes_only_matching_mirror(self):
        from tests.unit.test_general_skill_release_codec import dependency
        p = fixture()
        dependency(p, family='general_workflow_v2', key='skill:batch')
        intent = {'draft_id': 'draft-table'}
        entry = {'skill_id': 'source-batch', 'skill_version_id': 'source-batch-version'}
        p['version']['authoring_meta'].update(table_batch_intent=intent, table_batch_entry=entry)
        p['version']['authoring_bundle'] = {'authoring_meta': {
            **deepcopy(p['version']['authoring_meta'])}}
        p['version']['authoring_bundle']['authoring_meta'].pop('table_batch_entry')
        self.normalize(p)
        self.assertEqual(p['version']['authoring_bundle']['authoring_meta']['table_batch_entry'], entry)
        codec.general_skill_content_hash(p)
        judge = deepcopy(p)
        judge['dependencies'] = []
        for meta in (judge['version']['authoring_meta'], judge['version']['authoring_bundle']['authoring_meta']):
            meta.pop('table_batch_intent'); meta.pop('table_batch_entry')
        self.assertEqual(codec.general_skill_judge_content_hash(p), codec.general_skill_content_hash(judge))
        p['version']['authoring_bundle']['authoring_meta'].pop('table_batch_entry')
        p['version']['authoring_bundle']['authoring_meta']['table_batch_intent'] = {'draft_id': 'different'}
        self.normalize(p)
        with self.assertRaises(ContentReleaseError):
            codec.general_skill_content_hash(p)


class UploadedKnowledgeReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.path = self.root / 'source.txt'
        self.path.write_bytes(b'Public reference original.')
        self.row = dict(doc_id='public-doc', doc_title='Public reference', doc_type='other',
                        original_name='source.txt', stored_path=str(self.path),
                        file_sha256=sha256_uri(self.path.read_bytes()), is_searchable=True,
                        index_status='success', availability_state='ready_with_warnings')
        self.enterContext(patch.object(service, 'get_settings', return_value=replace(get_settings(), storage_root=self.root)))
        self.enterContext(patch.object(service, 'fetch_one', side_effect=lambda *a: self.row))
        self.enterContext(patch.object(service, 'require_local_path', return_value=self.path))

    def export(self):
        return service._portable_uploaded_knowledge(None, {'doc_id': 'public-doc'})

    def test_warning_ready_exports_the_same_original_and_metadata(self):
        warned = self.export()
        self.row['availability_state'] = 'ready'
        ready = self.export()
        self.assertEqual(warned, ready)

    def test_unready_unsearchable_and_index_failure_still_block(self):
        for field, value in [('availability_state', 'processing'), ('availability_state', 'failed'),
                             ('availability_state', 'deferred'), ('availability_state', None),
                             ('is_searchable', False), ('index_status', 'failed')]:
            with self.subTest(field=field, value=value):
                before = self.row[field]; self.row[field] = value
                with self.assertRaisesRegex(ContentReleaseError, 'uploaded_knowledge_not_ready'):
                    self.export()
                self.row[field] = before
