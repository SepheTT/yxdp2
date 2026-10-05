"""Opt-in historical patient recordings live only outside the repository."""
import os
import unittest
from pathlib import Path

REAL_EVIDENCE = Path(os.getenv("PRP_REAL_EVIDENCE_DIR", "~/.yxdp2/prp-real-evidence")).expanduser()


def require_real_recording(path):
    path = Path(path).expanduser().resolve()
    if not path.is_relative_to((Path.home() / ".yxdp2").resolve()):
        raise ValueError("patient recordings must be stored under ~/.yxdp2")
    if not path.is_file():
        raise unittest.SkipTest("historical patient recording missing under ~/.yxdp2; "
                                "set PRP_REAL_EVIDENCE_DIR with the original PDF/OCR/answer pack")
    return path
