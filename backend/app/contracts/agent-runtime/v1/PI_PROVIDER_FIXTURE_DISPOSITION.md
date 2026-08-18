# Pi provider fixture disposition

Scope: Phase 0 removal of the direct MiniMax provider surface and the
`forbidden_models.py` M2.7 identifiers. This does not broaden the model ban to
M2.5 or M3 when they are reached through an otherwise allowed governed route.

## The 12 registered AI test files

| File | Old fixture disposition | Replacement or retained invariant coverage |
|---|---|---|
| `abort.test.ts` | Removed the direct provider case. | Existing `Anthropic Provider Abort` still covers mid-stream and immediate abort over Anthropic Messages. |
| `cache-retention.test.ts` | Removed the prohibited OpenCode model entry. | Added allowed same-catalog `opencode/deepseek-v4-flash-free`; it is generated with `supportsLongCacheRetention=false` and exercises the same payload omission assertion. |
| `context-overflow.test.ts` | Removed the direct provider case. | Existing `Anthropic (API Key)` covers overflow error detection; the generic recognizer's explanatory MiniMax pattern remains because it is not a provider route. |
| `cross-provider-handoff.test.ts` | Replaced the two direct provider entries. | Added `deepseek/deepseek-v4-flash` and `openrouter/deepseek/deepseek-v3.2`, retaining two handoff rows across direct and aggregated routes. |
| `empty.test.ts` | Removed the direct provider case. | Existing `Anthropic Provider Empty Messages` covers empty array, empty string, whitespace, and empty assistant replay. |
| `qwen-token-plan-models.test.ts` | Retained `MiniMax-M2.5`. | It is an allowed M2.5 fixture reached through Qwen Token Plan and is not forbidden by the Python single source. |
| `stream.test.ts` | Removed the direct provider case. | Existing Anthropic provider cases retain text, tool-call, streaming, thinking, and multi-turn Anthropic Messages coverage. |
| `together-models.test.ts` | Replaced the prohibited model. | Allowed same-catalog `MiniMaxAI/MiniMax-M3` preserves the always-on reasoning metadata assertions. |
| `tokens.test.ts` | Removed the direct provider case and its dead special branch. | Existing `Anthropic Provider` retains aborted-stream usage accounting coverage. |
| `tool-call-without-result.test.ts` | Removed the direct provider case. | Existing `Anthropic Provider` retains orphaned tool-call filtering on Anthropic Messages. |
| `total-tokens.test.ts` | Removed the direct provider case. | Existing `Anthropic (API Key)` retains the total-equals-components invariant across cached turns. |
| `unicode-surrogate.test.ts` | Removed the direct provider case. | Existing `Anthropic Provider Unicode Handling` retains emoji, real-world text, and unpaired-surrogate coverage. |

The focused local run executed 99 assertions and skipped 603 live-provider
assertions because no external provider credentials were supplied. No test file
was skipped, quarantined, deleted, or excluded from TypeScript checking to make
the fork pass.

## Coding-agent and documentation follow-through

| File | Disposition |
|---|---|
| `src/core/model-resolver.ts` | Removed the two direct default entries. |
| `test/model-resolver.test.ts` | Replaced direct assertions with exact equality between default-map keys and the current built-in provider IDs. |
| `src/cli/args.ts`, `pi-test.sh`, `pi-test.ps1` | Removed only the two obsolete credential instructions/cleanup entries. |
| `test/model-registry.test.ts` | Retained the generic non-direct M2.5 registry fixture, as required by the Python single source. |
| `packages/ai/README.md`, `packages/coding-agent/README.md`, `packages/coding-agent/docs/providers.md` | Removed active-use claims for the deleted direct providers and credentials. |
| `CHANGELOG.md` | Unchanged upstream history; it is outside all three delivered tarballs. |

`packages/ai/test/yxdp-provider-policy.test.ts` adds a generated-catalog/runtime
registry Gate: direct provider IDs and credential mappings must be absent, and
every generated provider catalog must exclude the prohibited M2.7 markers.
