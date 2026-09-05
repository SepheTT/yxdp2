"""Shared helpers for sandbox package identification, normalization, and hashing.

All sandbox package parsing/normalization should go through this module.
No DB access here — pure functions only.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

# ── Distribution name → import name mapping ────────────────────────
# Keys must be normalized (lowercase, hyphens replaced with underscores).
# To add a new mapping: normalize the PyPI name and map to the import name.
# Only needed when dist name != import name after normalization.
_DIST_TO_IMPORT: dict[str, str] = {
    "python_pptx": "pptx",
    "python_docx": "docx",
    "pillow": "PIL",
    "python_dateutil": "dateutil",
    "pyyaml": "yaml",
    "scikit_learn": "sklearn",
    "beautifulsoup4": "bs4",
    "opencv_python": "cv2",
    "opencv_python_headless": "cv2",
    "pymupdf": "fitz",
    "attrs": "attr",
    # google-cloud-* packages all import as top-level "google"
    "google_cloud_storage": "google",
    "google_cloud_bigquery": "google",
    "google_cloud_pubsub": "google",
    "msgpack_python": "msgpack",
    "pycryptodome": "Crypto",
    "gitpython": "git",
    "python_magic": "magic",
    "python_jose": "jose",
    "python_multipart": "multipart",
    "pysocks": "socks",
}

# ── Regex for validating package specs ──────────────────────────────
# Accepts: "package", "package==1.2.3", "package>=1.0", "package~=2.0"
_PYTHON_SPEC_RE = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?"
    r"(\[[A-Za-z0-9._-]+(,[A-Za-z0-9._-]+)*\])?"
    r"(\s*(==|>=|<=|!=|~=|>|<)\s*[A-Za-z0-9.*+!]+)?$"
)
# Accepts: "package", "package@1.2.3", "@scope/package", "@scope/package@1.2.3"
_NPM_SPEC_RE = re.compile(
    r"^(@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+(@[A-Za-z0-9.^~>=<*-]+)?$"
)

# Default seed packages — used as fallback when DB is unavailable.
DEFAULT_PYTHON_PACKAGES: list[str] = [
    "defusedxml", "duckdb", "numpy", "openpyxl",
    "pandas", "Pillow", "PyMuPDF==1.26.4", "pdf2docx==0.5.8",
    "python-docx", "python-pptx", "markitdown[pptx]==0.1.7", "jsonschema",
]
DEFAULT_NPM_PACKAGES: list[str] = ["pptxgenjs@4.0.1", "docx"]


def normalize_python_name(name: str) -> str:
    """Normalize a Python distribution name for comparison.

    PEP 503: lowercased, runs of [-_.] replaced with single underscore.
    """
    return re.sub(r"[-_.]+", "_", name).lower()


def extract_python_name(spec: str) -> str:
    """Extract the distribution name from a pip requirement spec.

    'Pillow>=10.0' → 'Pillow', 'markitdown[pptx]==0.1.7' → 'markitdown'
    """
    return re.split(r"[\[><=!~\s]", spec, maxsplit=1)[0]


def normalize_npm_name(spec: str) -> str:
    """Normalize npm package name for comparison (lowercase, strip version)."""
    name = spec.split("@")[-1] if not spec.startswith("@") else spec
    # Strip version: "pkg@1.2.3" → "pkg", "@scope/pkg@1.2.3" → "@scope/pkg"
    if spec.startswith("@"):
        parts = spec.split("@")  # ['', 'scope/pkg', '1.2.3'] or ['', 'scope/pkg']
        name = f"@{parts[1]}"
    else:
        name = spec.split("@")[0]
    return name.lower()


def validate_python_spec(spec: str) -> str | None:
    """Validate a Python package spec. Returns error message or None."""
    spec = spec.strip()
    if not spec:
        return "空的包名"
    if not _PYTHON_SPEC_RE.match(spec):
        return f"无效的 Python 包名: {spec}"
    return None


def validate_npm_spec(spec: str) -> str | None:
    """Validate an npm package spec. Returns error message or None."""
    spec = spec.strip()
    if not spec:
        return "空的包名"
    if not _NPM_SPEC_RE.match(spec):
        return f"无效的 npm 包名: {spec}"
    return None


def dist_to_import_name(dist_name: str) -> str:
    """Convert a PyPI distribution name to its primary Python import name.

    Uses the known mapping table, falls back to normalize_python_name.
    """
    normalized = normalize_python_name(dist_name)
    return _DIST_TO_IMPORT.get(normalized, normalized)


def dist_to_import_candidates(dist_name: str) -> set[str]:
    """Return all plausible import names for a distribution.

    For scanner allowlist expansion, we need to cover common patterns
    where dist name != import name:
      python-dotenv → {python_dotenv, dotenv}
      python-pptx   → {pptx}  (from mapping)
      requests      → {requests}
    """
    normalized = normalize_python_name(dist_name)
    candidates: set[str] = set()

    # Explicit mapping (highest priority)
    if normalized in _DIST_TO_IMPORT:
        candidates.add(_DIST_TO_IMPORT[normalized])

    # Normalized name itself
    candidates.add(normalized)

    # python_X → X (very common pattern: python-dotenv→dotenv, python-magic→magic)
    if normalized.startswith("python_") and len(normalized) > 7:
        candidates.add(normalized[7:])

    return candidates


def build_manifest_hash(python_packages: list[str], npm_packages: list[str]) -> str:
    """Compute a deterministic hash of a package manifest.

    Packages are sorted by normalized name for stability.
    """
    py_sorted = sorted(python_packages, key=lambda s: normalize_python_name(s))
    npm_sorted = sorted(npm_packages, key=lambda s: normalize_npm_name(s))
    payload = json.dumps({"python": py_sorted, "npm": npm_sorted}, sort_keys=True)
    return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()[:16]


def deduplicate_python_packages(specs: list[str]) -> list[str]:
    """Deduplicate Python packages by normalized name, keeping first occurrence."""
    seen: set[str] = set()
    result: list[str] = []
    for spec in specs:
        key = normalize_python_name(extract_python_name(spec))
        if key not in seen:
            seen.add(key)
            result.append(spec.strip())
    return result


def deduplicate_npm_packages(specs: list[str]) -> list[str]:
    """Deduplicate npm packages by normalized name, keeping first occurrence."""
    seen: set[str] = set()
    result: list[str] = []
    for spec in specs:
        key = normalize_npm_name(spec)
        if key not in seen:
            seen.add(key)
            result.append(spec.strip())
    return result


def parse_required_packages(frontmatter: dict[str, Any]) -> dict[str, list[str]]:
    """Extract required-packages from SKILL.md frontmatter.

    Supports two formats:
      required-packages: [python-pptx, Pillow]          → {python: [...], npm: []}
      required-packages: {python: [...], npm: [...]}     → as-is
    """
    raw = frontmatter.get("required-packages", {})
    if isinstance(raw, list):
        return {"python": [str(x) for x in raw], "npm": []}
    if isinstance(raw, dict):
        return {
            "python": [str(x) for x in raw.get("python", [])],
            "npm": [str(x) for x in raw.get("npm", [])],
        }
    return {"python": [], "npm": []}


def active_packages_to_import_names(python_packages: list[str]) -> frozenset[str]:
    """Convert a list of PyPI distribution specs to their import names.

    Used to build the extra_allowed set for compatibility_scanner.
    Generates multiple candidates per package to cover common dist≠import patterns.
    """
    names: set[str] = set()
    for spec in python_packages:
        dist = extract_python_name(spec)
        names.update(dist_to_import_candidates(dist))
    return frozenset(names)
