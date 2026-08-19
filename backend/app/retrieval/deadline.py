from __future__ import annotations


class RetrievalDeadlineExceeded(RuntimeError):
    """Stable internal signal that one bounded retrieval stage exhausted its budget."""

    def __init__(self, stage: str):
        super().__init__("retrieval_deadline_exceeded")
        self.stage = str(stage or "unknown")
