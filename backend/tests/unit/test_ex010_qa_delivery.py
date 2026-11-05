from tests.support import test_env  # noqa: F401
import unittest
from app.services.author_result_service import materials


class QADeliveryTests(unittest.TestCase):
    def test_verified_visible_citations_survive_arrangement_as_clickable_sources(self):
        basis = dict(kind='kb', source_ref='src1', document_id='d', document_name='资料.pdf',
                     page_no=2, unit_id='u', quote='适用于成年人', original_page_url='/original?page=2')
        result = dict(output='回答：适用于成年人。\n依据：《资料.pdf》第2页\n原文：适用于成年人',
                      output_object=dict(schema_version='evidence_floor/v1', needs_manual=False,
                        findings=[dict(basis=[basis], gap_reasons=[])]))
        mats, refs = materials(result)
        self.assertEqual(len(refs.sources), 1)
        source = next(iter(refs.sources.values()))
        self.assertEqual(source['document_id'], 'd')
        self.assertEqual(source['original_page_url'], '/original?page=2')
        self.assertIn('适用于成年人', '\n'.join(mats['basis']))

    def test_unknown_marker_cannot_mint_a_source(self):
        _, refs = materials(dict(output='回答 [[source:invented]]'))
        self.assertFalse(refs.sources)

    def test_material_answer_has_no_check_display_shell(self):
        from app.schemas.authoring_form import AuthoringFormInput
        from app.schemas.author_shape import AuthorShape, shape_hash, output_hash
        from app.services.authoring_form_assembler import assemble_form_candidate
        shape = AuthorShape(kind='row', show='all', fields=[dict(key='answer',label='回答',type='cited_text')])
        form = AuthoringFormInput(name='资料问答', processing='material', purpose='按资料回答问题',
            checks='只依据原文作答', output='回答与出处', author_shape=shape,
            author_shape_confirmation=dict(shape_hash=shape_hash(shape),output_hash=output_hash('回答与出处')))
        candidate = assemble_form_candidate(form,checks=[],bundle_files=[dict(path='README.md',content='说明')],resources=[])
        self.assertNotIn('display',candidate['skill_spec']['output_schema']['result_contract'])

    def test_answer_uses_source_evidence_instead_of_treating_input_as_a_check(self):
        from app.services.evidence_floor_service import audit_evidence_floor, evidence_prompt
        version=dict(output_schema={'result_contract':{'kind':'text'},'author_shape':{
            'kind':'row','fields':[{'key':'answer','label':'回答','type':'cited_text'}],'show':'all'}})
        text='妊娠期禁用。\n依据：《资料.pdf》第2页\n原文：妊娠期禁用。'
        source=dict(source_ref='s1',document_id='d',document_name='资料.pdf',page_no=2,excerpt='妊娠期禁用。')
        audit=audit_evidence_floor(text,version=version,sources=[source],source_required=True)
        self.assertFalse(audit['needs_manual'])
        self.assertTrue(all(f['require']=='source_text' for f in audit['findings']))
        self.assertNotIn('逐项写检查项', evidence_prompt(version))
