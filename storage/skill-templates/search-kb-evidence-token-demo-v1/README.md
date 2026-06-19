# Search KB Evidence Token Demo

This is the minimal bundle-shaped plumbing example for the platform-governed
evidence path:

```text
tool_runtime_tools: ["search_skill_kb"]
  -> search_skill_kb
  -> evidence_token_id
  -> token-only evidence in /output/result.json
  -> platform Evidence Token finalizer expands canonical source fields
```

It is intentionally tiny. The unit tests mock the KB search payload, so this
demonstrates declaration, dispatch, token minting, and finalization rather than
a full real-KB/LLM skill run. It needs platform KB documents bound to the skill
at runtime; it does not ship a local SQLite KB.
