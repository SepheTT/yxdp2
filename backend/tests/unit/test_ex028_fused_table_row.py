from tests.support import test_env  # noqa: F401
import unittest
from app.services.document_retrieval_projection_service import build_table_row_context
from app.services.source_qa_model_view import compact_source


class FusedRowTests(unittest.TestCase):
    def context(self, key='8788'):
        cells={};rows=[]
        for i,(number,name,condition) in enumerate((('86','前项','前项条件'),(key,'对象甲对象乙','条件甲条件乙'),('89','后项','后项条件')),1):
            ids=[]
            for col,value in enumerate((number,name,condition),1):
                cid=f'{i}-{col}';ids.append(cid)
                cells[cid]=dict(cell_id=cid,row_index=i,column_index=col,text=value)
            rows.append(dict(row_id=f'r{i}',table_id='t',row_index=i,cell_ids=ids))
        return build_table_row_context(dict(table_id='t',column_count=3),rows[1],rows,cells)

    def test_fused_sequence_is_not_a_confirmed_target_row(self):
        view=self.context()
        self.assertEqual(view['relation_status'],'row_key_conflict')
        source=compact_source(dict(source_ref='S1',source_type='table_row',text=view['rendered_text'],
            evidence_text='条件甲条件乙',table_semantics=view))
        self.assertNotIn('条件甲条件乙',str(source))
        self.assertIn('不能确认',source['text'])

    def test_normal_sequence_remains_usable(self):
        self.assertEqual(self.context('87')['relation_status'],'explicit_row_and_headers_only')
