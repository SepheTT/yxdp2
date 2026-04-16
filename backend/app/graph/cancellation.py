from __future__ import annotations


class ReviewRunCancelled(Exception):
    """Raised when a case review run is cancelled at a stage boundary."""

    def __init__(self, run_id: str):
        self.run_id = str(run_id or "")
        super().__init__(f"review run cancelled: {self.run_id}")
