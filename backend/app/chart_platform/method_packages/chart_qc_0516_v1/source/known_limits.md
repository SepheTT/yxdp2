# 病历质控0516 Known Limits

- PR1 is an equivalence snapshot of the current published `病历质控0514` runtime payload.
- PR2 adds explicit deterministic formal-QC checkpoint markers for the `shandong_checklist` subset.
- Deterministic short-circuiting only runs when document `field_hints` provide a matching confidence-qualified result with evidence.
- Unresolved, unsupported, or low-confidence formal checkpoints fall back to the existing LLM path.
- The source `rule_pack.json` is a compiled-rule snapshot projection; executable behavior remains in the copied compiled/runtime artifacts.
- JSON stability contract version `2026-05-15-v1` is preserved, not upgraded, in PR1/PR2.
- Examples and expected outputs are PHI-free stubs.
