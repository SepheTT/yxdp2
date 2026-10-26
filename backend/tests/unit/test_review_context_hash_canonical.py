"""Review-context hashes use the same RFC 8785 form the Agent Runtime recomputes."""
from tests.support import test_env  # noqa: F401
import hashlib
import json
import unittest

from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_limited_explanation_service import _object_hash


def plain_json_hash(value):
    return "sha256:" + hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


class ReviewContextHashTests(unittest.TestCase):
    def test_float_free_contexts_keep_their_existing_hash(self):
        value = {"中文": "图中文字：程序识别、未人工核对", "units": [{"page_no": 2, "z": None, "a": True}],
                 "n": -5, "s": 'line\nbreak\t"quoted"\\', "empty": {}}
        self.assertEqual(_object_hash(value), plain_json_hash(value))

    def test_integral_float_coordinates_hash_like_the_runtime(self):
        with_floats = {"node_bbox": [30.0, 430.0, 230.0, 470.0]}
        self.assertEqual(_object_hash(with_floats), _object_hash({"node_bbox": [30, 430, 230, 470]}))
        self.assertEqual(_object_hash(with_floats), "sha256:" + canonical_sha256(with_floats))
        self.assertNotEqual(_object_hash(with_floats), plain_json_hash(with_floats))


if __name__ == "__main__":
    unittest.main()
