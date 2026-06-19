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

It is intentionally tiny. The unit tests mock the KB search payload for fast
contract coverage. Stage 1 also ran this bundle through a local synthetic
real-KB/LLM smoke: import/materialize/publish, bind a searchable platform KB
document, call `search_skill_kb`, mint one Evidence Token, and let the platform
finalizer expand canonical source fields. It needs platform KB documents bound
to the skill at runtime; it does not ship a local SQLite KB.
