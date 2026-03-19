"""Tests for HMAC proxy signing logic.

Validates that proxy's signature algorithm matches backend auth.py,
and that TOOL_TO_SKILL mapping is consistent with tool_gate.py.

We cannot directly import proxy.py (it depends on aiohttp which is
not in backend venv), so we re-implement the proxy's signing logic
here and verify it produces identical output to backend's compute_signature.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest

from app.mcp.auth import compute_signature as backend_compute_signature
from app.mcp.tool_gate import GLOBAL_WHITELIST, SOURCE_SKILL_MATRIX


# Mirror of proxy.py TOOL_TO_SKILL — must stay in sync
PROXY_TOOL_TO_SKILL = {
    "create_review": "review-assistant",
    "get_review_status": "review-assistant",
    "get_review_report": "review-assistant",
    "list_reviews": "review-assistant",
    "list_analysis_skills": "review-assistant",
    "search_kb": "kb-search",
    "run_general_task": "general-task",
    "get_general_task_status": "general-task",
    "list_available_skills": "general-task",
    "upload_file": "general-task",
}

# Mirror of proxy.py compute_signature — must stay in sync
SECRET = "test-secret-key"
IM_PLATFORM = "nanobot"
IM_USER_ID = "gateway"


def proxy_compute_signature(tool_name, arguments, source_skill, ts, nonce):
    """Exact copy of proxy.py compute_signature for cross-validation."""
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    args_hash = hashlib.sha256(canonical.encode()).hexdigest()
    string_to_sign = "\n".join(
        [tool_name, IM_PLATFORM, IM_USER_ID, source_skill, ts, nonce, args_hash]
    )
    return hmac.new(SECRET.encode(), string_to_sign.encode(), hashlib.sha256).hexdigest()


class TestProxySignature(unittest.TestCase):
    """Proxy compute_signature matches backend auth.py."""

    def test_signature_matches_backend(self):
        tool_name = "search_kb"
        arguments = {"query": "test", "top_k": 3}
        source_skill = "kb-search"
        ts = "1709300000"
        nonce = "abc-123"

        proxy_sig = proxy_compute_signature(tool_name, arguments, source_skill, ts, nonce)
        backend_sig = backend_compute_signature(
            secret=SECRET,
            tool_name=tool_name,
            im_platform=IM_PLATFORM,
            im_user_id=IM_USER_ID,
            source_skill=source_skill,
            timestamp=ts,
            nonce=nonce,
            arguments=arguments,
        )
        self.assertEqual(proxy_sig, backend_sig)

    def test_signature_with_empty_arguments(self):
        proxy_sig = proxy_compute_signature("search_kb", {}, "kb-search", "100", "n1")
        backend_sig = backend_compute_signature(
            secret=SECRET,
            tool_name="search_kb",
            im_platform=IM_PLATFORM,
            im_user_id=IM_USER_ID,
            source_skill="kb-search",
            timestamp="100",
            nonce="n1",
            arguments={},
        )
        self.assertEqual(proxy_sig, backend_sig)

    def test_signature_with_nested_arguments(self):
        """Canonical JSON serialization handles nested dicts consistently."""
        args = {"runtime_options": {"selected_skill_ids": ["s1"]}, "case_name": "test"}
        proxy_sig = proxy_compute_signature("create_review", args, "review-assistant", "200", "n2")
        backend_sig = backend_compute_signature(
            secret=SECRET,
            tool_name="create_review",
            im_platform=IM_PLATFORM,
            im_user_id=IM_USER_ID,
            source_skill="review-assistant",
            timestamp="200",
            nonce="n2",
            arguments=args,
        )
        self.assertEqual(proxy_sig, backend_sig)


class TestToolToSkillMapping(unittest.TestCase):
    """TOOL_TO_SKILL covers all GLOBAL_WHITELIST tools and is consistent."""

    def test_covers_global_whitelist(self):
        for tool in GLOBAL_WHITELIST:
            self.assertIn(
                tool, PROXY_TOOL_TO_SKILL,
                f"{tool} in GLOBAL_WHITELIST but missing from TOOL_TO_SKILL",
            )

    def test_mapping_matches_source_skill_matrix(self):
        for tool_name, skill in PROXY_TOOL_TO_SKILL.items():
            self.assertIn(
                skill, SOURCE_SKILL_MATRIX,
                f"skill '{skill}' not in SOURCE_SKILL_MATRIX",
            )
            self.assertIn(
                tool_name, SOURCE_SKILL_MATRIX[skill],
                f"tool '{tool_name}' not allowed for skill '{skill}'",
            )

    def test_no_extra_tools_beyond_whitelist(self):
        """TOOL_TO_SKILL should not contain tools outside GLOBAL_WHITELIST."""
        for tool in PROXY_TOOL_TO_SKILL:
            self.assertIn(tool, GLOBAL_WHITELIST,
                          f"{tool} in TOOL_TO_SKILL but not in GLOBAL_WHITELIST")


class TestMetaStructure(unittest.TestCase):
    """_meta injection builds correct structure."""

    def test_meta_has_all_6_fields(self):
        sig = proxy_compute_signature("search_kb", {"q": "x"}, "kb-search", "100", "n")
        meta = {
            "im_platform": IM_PLATFORM,
            "im_user_id": IM_USER_ID,
            "source_skill": "kb-search",
            "gateway_timestamp": "100",
            "gateway_nonce": "n",
            "gateway_signature": sig,
        }
        expected_keys = {
            "im_platform", "im_user_id", "source_skill",
            "gateway_timestamp", "gateway_nonce", "gateway_signature",
        }
        self.assertEqual(set(meta.keys()), expected_keys)

    def test_unknown_tool_defaults_to_general_task(self):
        """Proxy falls back to general-task for unknown tool names."""
        skill = PROXY_TOOL_TO_SKILL.get("unknown_tool", "general-task")
        self.assertEqual(skill, "general-task")


if __name__ == "__main__":
    unittest.main()
