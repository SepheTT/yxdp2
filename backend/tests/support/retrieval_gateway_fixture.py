"""Gateway transport stand-in for graph consumer tests (no authorization claims)."""
from unittest.mock import MagicMock

from app.services.document_retrieval_gateway import RetrievedContextBundle


class GatewaySearchMock(MagicMock):
    def __call__(self, *args, **kwargs):
        value = super().__call__(*args, **kwargs)
        if isinstance(value, list):
            return RetrievedContextBundle(tuple(value), (), None, {}, {})
        return value
