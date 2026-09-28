"""Regression against untouched identity/figure/node values from the live IR.

The fixture selects figure 1 and its nodes/edges, plus original top-level scalar
fields from 01_live.json.ir. Unrelated blocks/tables are omitted. ir_hash is the
original immutable IR identity, not a claim that this subset is a full artifact.
"""
import json
import unittest
from pathlib import Path
from app.services.document_structure_contract import FIGURE_TEXT_POLICY, figure_text_binding
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_retrieval_projection_service import (
    build_document_retrieval_projection_v3, validate_document_retrieval_projection_v3,
)


def real_ir():
    return json.loads((Path(__file__).parents[1] / 'fixtures/source_qa_figure_text_real_ir.json').read_text())


class RealFigureTextTests(unittest.TestCase):
    def test_real_ir_identity_binds_and_projects_target_node(self):
        ir = real_ir()
        self.assertNotIn('source_document_id', ir)
        figure = ir['figures'][0]
        node = next(n for n in ir['figure_nodes'] if n['node_id'] == 'fnode_f7001d677a413a4b38716800')
        binding = figure_text_binding(ir, figure, node)
        self.assertIsNotNone(binding)
        self.assertEqual(binding['document_id'], ir['source_id'])
        annotation = build_document_structure_annotation(ir, source_document_id=ir['source_id'],
            parse_run_id=ir['parse_run_id'], annotation_id='dsa-real-fixture')
        projection = build_document_retrieval_projection_v3(ir, annotation,
            source_document_id=ir['source_id'], parse_run_id=ir['parse_run_id'],
            projection_id='drp-real-fixture', embedding_identity={'model':'fixture','revision':'fixture','dimension':8},
            figure_text_policy=FIGURE_TEXT_POLICY)
        chunks = [c for c in projection['chunks'] if c['source_ref'].get('unit_kind') == 'figure_node_text'
                  and c['source_ref']['node_id'] == node['node_id']]
        self.assertTrue(chunks)
        self.assertTrue(any(all(w in c['evidence_text'] for w in
            ['缺血性脑卒中史', '糖尿病', '高血压', '超高危']) for c in chunks))
        self.assertEqual(''.join(c['evidence_text'] for c in chunks), node['text'])
        validate_document_retrieval_projection_v3(projection, document_ir=ir, structure_annotation=annotation)

    def test_wrong_alias_cannot_substitute_for_source_id(self):
        ir = real_ir()
        ir['source_document_id'] = ir.pop('source_id')
        self.assertIsNone(figure_text_binding(ir, ir['figures'][0], ir['figure_nodes'][0]))
