import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app import main
from app.backends.base import OcrBackendError
from app.models.schemas import LayoutParsingRequest
from app.config import get_settings


class MineruSharedConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_backends_share_slots_across_document_calls_and_release_on_error(self):
        for backend in ("mineru_api", "mineru_selfhost"):
            with self.subTest(backend=backend):
                active=0
                maximum=0
                calls=0
                class Backend:
                    async def call(self, *args, **kwargs):
                        nonlocal active, maximum, calls
                        active+=1
                        calls+=1
                        maximum=max(maximum,active)
                        number=calls
                        try:
                            await asyncio.sleep(0.03)
                            if number==1: raise OcrBackendError(504,"backend_timeout","synthetic")
                            return {"done":True}
                        finally:active-=1
                main.app.state.mineru_slots=asyncio.Semaphore(2)
                with patch.object(main,"get_settings",return_value=SimpleNamespace(ocr_backend=backend)), \
                     patch.object(main,"_require_internal_token"), patch.object(main,"_backend",return_value=Backend()):
                    req=LayoutParsingRequest(model="synthetic",file="data:application/pdf;base64,cGRm")
                    results=await asyncio.gather(*(main.layout_parsing(req,authorization=None,x_trace_context=None) for _ in range(7)),return_exceptions=True)
                self.assertEqual(maximum,2)
                self.assertEqual(active,0)
                self.assertEqual(len(results),7)
                self.assertEqual(calls,7)
                self.assertEqual(sum(isinstance(item,OcrBackendError) for item in results),1)

    async def test_waiter_cancellation_does_not_leak_capacity(self):
        semaphore=asyncio.Semaphore(1)
        main.app.state.mineru_slots=semaphore
        with patch.object(main,"get_settings",return_value=SimpleNamespace(ocr_backend="mineru_selfhost")), patch.object(main,"_require_internal_token"):
            await semaphore.acquire()
            task=asyncio.create_task(main.layout_parsing(LayoutParsingRequest(model="synthetic",file="data:application/pdf;base64,cGRm"),authorization=None,x_trace_context=None))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
            semaphore.release()
            await asyncio.wait_for(semaphore.acquire(),timeout=0.1)
            semaphore.release()
