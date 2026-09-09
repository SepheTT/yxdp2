from __future__ import annotations

import unittest

from scripts.active_kb_snapshot import (
    ActiveKbSnapshotError,
    _parent_first_structure_nodes,
)


class ActiveKbSnapshotTests(unittest.TestCase):
    def test_structure_nodes_are_inserted_parent_first(self) -> None:
        rows = [
            {
                "annotation_id": "ann-1",
                "structure_node_id": "child",
                "parent_node_id": "parent",
                "level": 2,
            },
            {
                "annotation_id": "ann-1",
                "structure_node_id": "parent",
                "parent_node_id": None,
                "level": 1,
            },
        ]

        ordered = _parent_first_structure_nodes(rows)

        self.assertEqual([row["structure_node_id"] for row in ordered], ["parent", "child"])

    def test_structure_parent_cycle_fails_closed(self) -> None:
        rows = [
            {
                "annotation_id": "ann-1",
                "structure_node_id": "a",
                "parent_node_id": "b",
                "level": 1,
            },
            {
                "annotation_id": "ann-1",
                "structure_node_id": "b",
                "parent_node_id": "a",
                "level": 1,
            },
        ]

        with self.assertRaisesRegex(ActiveKbSnapshotError, "snapshot_structure_node_parent_cycle"):
            _parent_first_structure_nodes(rows)


if __name__ == "__main__":
    unittest.main()
