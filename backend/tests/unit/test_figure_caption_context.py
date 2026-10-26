"""Figure node text is searched together with its figure's caption; evidence stays the node text."""
from tests.support import test_env  # noqa: F401
import unittest

from app.services.document_retrieval_projection_service import figure_caption, projection_v3_identity_hash
from app.services.document_structure_contract import FIGURE_CAPTION_POLICY, FIGURE_TEXT_POLICY


def block(order, text, page=3):
    return dict(block_id=f'b{order}', page_no=page, page_order_index=order, text=text)


class FigureCaptionTests(unittest.TestCase):
    IR = dict(blocks=[block(14, '1. 合成正文段落'), block(15, '注：合成缩写说明'), block(16, '图 1 合成流程图的标题'),
                      block(4, 'Figure 2 Synthetic chart', page=4), block(9, '图 3 远处的另一张图')])

    def test_the_caption_block_next_to_the_figure_is_used_when_the_figure_has_none(self):
        self.assertEqual(figure_caption(self.IR, dict(page_no=3, page_order_index=15, caption=[])), '图 1 合成流程图的标题')
        self.assertEqual(figure_caption(self.IR, dict(page_no=4, page_order_index=3, caption=[])), 'Figure 2 Synthetic chart')

    def test_an_own_caption_wins_and_far_or_unnumbered_blocks_are_not_captions(self):
        own = dict(page_no=3, page_order_index=15, caption=[dict(text='自带标题'), dict(text=None)])
        self.assertEqual(figure_caption(self.IR, own), '自带标题')
        self.assertEqual(figure_caption(self.IR, dict(page_no=3, page_order_index=12, caption=[])), '')
        self.assertEqual(figure_caption(self.IR, dict(page_no=3, page_order_index=None)), '')

    def test_the_caption_policy_is_part_of_the_projection_identity_only_when_present(self):
        base = dict(tokenizer_version='t', child_max_tokens=384, token_overlap=48, parent_max_tokens=1800,
                    sentence_boundary_policy='s', figure_text_policy=FIGURE_TEXT_POLICY)
        args = dict(document_ir_hash='ir', annotation_hash='an', lexical_analyzer_version='lex',
                    embedding_identity=dict(model='m', revision='r', dimension=8))
        old = projection_v3_identity_hash(chunk_policy=base, **args)
        new = projection_v3_identity_hash(chunk_policy={**base, 'figure_caption_policy': FIGURE_CAPTION_POLICY}, **args)
        self.assertNotEqual(old, new)
        self.assertEqual(old, projection_v3_identity_hash(chunk_policy=dict(base), **args))
        with self.assertRaises(Exception):
            projection_v3_identity_hash(chunk_policy={**base, 'figure_caption_policy': 'other/v9'}, **args)


if __name__ == '__main__':
    unittest.main()
