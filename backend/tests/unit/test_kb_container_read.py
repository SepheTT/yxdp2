"""A hit opens its container: the whole table, a section that fits one read, its paragraph group, or the rest of its page."""
from tests.support import test_env  # noqa: F401
import json
import unittest

from app.services.tool_runtime.read_skill_kb_section_tool import MAX_CHARS, container_read


def unit(uid, page, *, path=(), table=None, figure=None, parent=None, chars=100):
    ref = json.dumps({'table_id': table} if table else {'figure_id': figure} if figure else {'block_id': uid})
    return dict(kb_chunk_id=uid, page_no=page, section_path_json=json.dumps(list(path)), semantic_parent_id=parent,
                source_ref_json=ref, chars=chars)


def ids(units):
    return [u['kb_chunk_id'] for u in units]


class ContainerReadTests(unittest.TestCase):
    def test_a_table_row_opens_the_whole_table_in_order(self):
        units = [unit('h', 6, path=('1',)), unit('cap', 7, table='t13'), unit('r1', 7, table='t13'),
                 unit('r2', 7, table='t13'), unit('other', 7, table='t12'), unit('p', 8, path=('2',))]
        paths = [['1'], ['1'], ['1'], ['1'], ['1'], ['2']]
        scope, _, opened = container_read(units, paths, 3)
        self.assertEqual((scope, ids(opened)), ('table', ['cap', 'r1', 'r2']))

    def test_a_figure_node_opens_every_node_of_that_figure(self):
        units = [unit('n1', 3, figure='f1'), unit('p', 3), unit('n2', 3, figure='f1'), unit('m1', 4, figure='f2')]
        scope, _, opened = container_read(units, [[]] * 4, 2)
        self.assertEqual((scope, ids(opened)), ('figure', ['n1', 'n2']))

    def test_a_hit_in_a_section_that_fits_one_read_opens_the_whole_section(self):
        units = [unit('a', 1, path=('3', '3.2')), unit('b', 1, path=('3', '3.2')), unit('c', 2, path=('4',))]
        paths = [['3', '3.2'], ['3', '3.2'], ['4']]
        scope, section, opened = container_read(units, paths, 1)
        self.assertEqual((scope, section, ids(opened)), ('section', ['3', '3.2'], ['a', 'b']))

    def test_a_long_section_opens_only_the_hit_paragraph_group(self):
        big = MAX_CHARS // 2 + 1
        units = [unit('a', 2, path=('1',), parent='g1', chars=big), unit('b', 3, path=('1',), parent='g2', chars=big),
                 unit('c', 3, path=('1',), parent='g2'), unit('d', 4, path=('1',), parent='g3')]
        paths = [['1']] * 4
        scope, _, opened = container_read(units, paths, 2)
        self.assertEqual((scope, ids(opened)), ('paragraph_group', ['b', 'c']))

    def test_without_section_or_group_the_rest_of_the_page_is_opened(self):
        units = [unit('a', 1), unit('b', 1), unit('c', 1), unit('d', 2)]
        scope, _, opened = container_read(units, [[]] * 4, 1)
        self.assertEqual((scope, ids(opened)), ('page', ['b', 'c']))


if __name__ == '__main__':
    unittest.main()
