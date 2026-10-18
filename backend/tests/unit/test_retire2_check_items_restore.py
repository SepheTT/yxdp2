"""Current record result contracts survive authoring and normalization, offline."""
from copy import deepcopy
import unittest
from jsonschema import validate
from app.schemas.general_authoring import ResultContract
from app.services.check_items_contract import declaration, MARKER, PER_OBJECT_MARKER
from app.services.general_authoring_agent_service import _SKILL_TOOL_SCHEMAS
from app.services.general_authoring_service import _draft_skill_config, _output_schema
from app.services.material_blocks.templates import normalize_material_config
from tests.unit.test_check_items_contract import version


class RecordItemsRestoration(unittest.TestCase):
    def spec(self):
        v = version(2)
        v['output_schema']['result_contract']['description'] = '逐项病历核对'
        return dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
                    evidence_required=True, system_prompt='按原文逐项检查',
                    input_schema=dict(fields=[dict(key='record', label='病历', type='encounter', required=True)]),
                    output_schema=v['output_schema'])

    def test_authoring_schema_and_tool_transport_record_declaration(self):
        spec = self.spec()
        contract = spec['output_schema']['result_contract']
        validate(spec, _SKILL_TOOL_SCHEMAS['set_skill_spec'])
        self.assertEqual(ResultContract.model_validate(contract).model_dump()['checks'], contract['checks'])

    def test_normalization_keeps_full_record_contract_and_marker(self):
        spec = self.spec()
        normalized = _output_schema(spec)
        # Nothing of the declaration is lost; the default display policy is filled in.
        from app.services.result_display import display_for
        self.assertEqual(normalized['result_contract'], dict(spec['output_schema']['result_contract'], display=display_for()))
        cfg = _draft_skill_config(dict(skill_spec=spec))
        self.assertEqual(cfg['record_reading_contract'], MARKER)
        self.assertEqual(declaration(dict(output_schema=normalized, skill_config=cfg))['checks'],
                         spec['output_schema']['result_contract']['checks'])

    def test_resave_preserves_per_object_marker(self):
        spec = self.spec()
        cfg = normalize_material_config(dict(record_reading_contract=PER_OBJECT_MARKER),
            spec['input_schema'], runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', new_version=True)
        self.assertEqual(cfg['record_reading_contract'], PER_OBJECT_MARKER)
        self.assertIsNotNone(declaration(dict(skill_config=cfg, output_schema=_output_schema(spec))))

    def test_mismatched_marker_still_fails_closed(self):
        spec = self.spec()
        for marker in (None, 'bound_document_v1'):
            with self.subTest(marker=marker), self.assertRaisesRegex(ValueError, 'mismatched_check_items_contract'):
                declaration(dict(skill_config=dict(record_reading_contract=marker), output_schema=_output_schema(spec)))

    def test_invalid_check_roles_still_rejected(self):
        contract = deepcopy(self.spec()['output_schema']['result_contract'])
        contract['checks'][0]['assessed_basis_roles'] = ['object_original']
        with self.assertRaises(ValueError):
            ResultContract.model_validate(contract)
