import os
import unittest
from unittest.mock import patch

from app.retrieval import vector_qdrant as vq


class QdrantCollectionHnswTest(unittest.TestCase):
    def setUp(self):
        vq._QDRANT_READY.clear()

    def tearDown(self):
        vq._QDRANT_READY.clear()

    def _create(self, on_disk_env, put_result=(200, {"result": True})):
        calls = []

        def fake_request(method, url, payload=None, *args, **kwargs):
            calls.append((method, url, payload))
            if method == "PUT" and url.endswith("/collections/c1"):
                return put_result
            if method == "GET":
                return 200, {"result": {"payload_schema": {}}}
            return 200, {"result": True}

        env = {"QDRANT_ON_DISK": on_disk_env}
        with patch.dict(os.environ, env), patch.object(vq, "_qdrant_request", side_effect=fake_request), patch.object(vq, "_get_embed_dim", return_value=8):
            ok = vq._ensure_qdrant_collection("http://q", "c1")
        create = [c for c in calls if c[0] == "PUT" and c[1].endswith("/collections/c1")]
        self.assertEqual(len(create), 1)
        return ok, create[0][2]

    def test_on_disk_true_keeps_vectors_on_disk_and_hnsw_default(self):
        ok, payload = self._create("true")
        self.assertTrue(ok)
        self.assertTrue(payload["vectors"]["on_disk"])
        self.assertNotIn("hnsw_config", payload)

    def test_on_disk_false_vectors_in_memory(self):
        ok, payload = self._create("false")
        self.assertTrue(ok)
        self.assertFalse(payload["vectors"]["on_disk"])
        self.assertNotIn("hnsw_config", payload)

    def test_existing_collection_409_is_ready(self):
        ok, payload = self._create("true", put_result=(409, {"status": {"error": "Collection already exists"}}))
        self.assertTrue(ok)
        self.assertNotIn("hnsw_config", payload)
        self.assertIn("http://q|c1", vq._QDRANT_READY)


if __name__ == "__main__":
    unittest.main()
