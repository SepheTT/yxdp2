"""F: real bounded thread boundary, synthetic scorer, no model weights."""
from threading import Event
import time
import unittest
from app.retrieval.reranker import rerank_before_deadline


class BoundedOptionalRerankTests(unittest.TestCase):
    def test_timeout_never_mutates_candidates_or_queues_another_inference(self):
        release, done = Event(), Event()
        candidates = [{'text': 'complete source', 'nested': {'score': 1}}]
        def slow(_query, documents):
            release.wait(3)
            documents[0]['text'] = 'late mutation'
            documents[0]['nested']['score'] = 99
            done.set()
            return documents
        try:
            start = time.monotonic()
            result, reason = rerank_before_deadline('query', candidates, deadline_monotonic=start+0.05, rerank_fn=slow)
            self.assertIsNone(result)
            self.assertEqual(reason, 'deadline_exhausted')
            self.assertLess(time.monotonic()-start, 0.5)
            second, reason = rerank_before_deadline('query', candidates, deadline_monotonic=time.monotonic()+1, rerank_fn=lambda *_: self.fail('must not start'))
            self.assertIsNone(second)
            self.assertEqual(reason, 'busy')
        finally:
            release.set()
            self.assertTrue(done.wait(2))
        self.assertEqual(candidates, [{'text': 'complete source', 'nested': {'score': 1}}])

    def test_expired_does_not_call_and_completed_ranking_is_retained(self):
        self.assertEqual(rerank_before_deadline('query', [], deadline_monotonic=time.monotonic()-1,
                         rerank_fn=lambda *_: self.fail('expired')), (None, 'deadline_exhausted'))
        result, reason = rerank_before_deadline('query', [{'text':'full'}], deadline_monotonic=time.monotonic()+2,
                                                rerank_fn=lambda _, docs: docs)
        self.assertEqual(result, [{'text':'full'}])
        self.assertIsNone(reason)
