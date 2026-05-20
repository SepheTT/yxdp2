# Chart-QC 0519 Selector Implementation Validation

Date: `2026-05-20`

Scope: post-implementation offline dry-run using the committed `checkpoint_evidence_selector.py`, generated 0519 `evidence_selectors`, and the three redacted Phase 0.5 sample runs. This does not mutate or republish the local DB skill version.

## Result

Proceed. The implemented selector still clears the Phase 0.5 prompt-size gate.

| sample | semantic hits | hit batches | original context chars | selector context chars | reduction |
| --- | ---: | ---: | ---: | ---: | ---: |
| `sample_small` | 38/55 | 14/20 | 55867 | 34458 | 38.3% |
| `sample_medium` | 47/55 | 17/20 | 75032 | 44344 | 40.9% |
| `sample_large` | 52/55 | 19/20 | 80273 | 46260 | 42.4% |

## Notes

- These numbers use the final prompt text produced by the helper, including checkpoint headings and snippet metadata; they are therefore slightly more conservative than the Phase 0.5 pre-implementation estimate.
- The runtime fallback remains batch-safe: if any checkpoint in a batch has no selector hit, the full original unit section context is used for that batch.
- This validation only proves selector hit and prompt-context reduction. A true API/runtime latency comparison requires publishing a new local skill version and re-running the full PDF flow.
