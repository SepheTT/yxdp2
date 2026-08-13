from __future__ import annotations


ANYDOC_VERSION = "0.1.8"
ANYDOC_SUPPORTED_SUFFIXES = frozenset({".doc", ".docx", ".xls", ".xlsx", ".csv"})

# The comparison receipt found that percentage display semantics are not yet
# preserved for legacy Excel workbooks. Shipping the dependency must therefore
# not route those formats to the candidate parser until a later acceptance run
# proves that regression closed.
ANYDOC_ACTIVATED_SUFFIXES = frozenset({".doc", ".docx", ".csv"})
