# Weak LLM Execution Readiness

This checkpoint is deliberately modest.

It does not prove that a smaller hospital model can make expert clinical
judgments. It checks whether a strong-authored skill gives a weaker model a
stable execution path:

- explicit input location;
- explicit required tool/script workflow;
- explicit `/output/result.json` target;
- an output contract;
- token-only evidence rules when `search_skill_kb` is used;
- required-check coverage when a skill has mandatory operational steps.

## Static Artifact-Presence Evaluator

Run:

```bash
python3 docs/skill-authoring/validator/evaluate_weak_llm_readiness.py \
  storage/skill-templates/search-kb-evidence-token-demo-v1
```

The evaluator is a static artifact-presence check. It does not call an LLM, does
not run the skill, and does not read PHI. It returns JSON with `ok`, `errors`,
`warnings`, and `facts`.

## How To Interpret It

`ok: true` means the skill has the minimum files and instructions for a weak
model smoke to be worth attempting. It does not mean:

- clinical conclusions are correct;
- every edge case is covered;
- the skill has actually been run with a weak model;
- the model will never wander;
- ECL can be removed.

`warnings` are prompts for authoring hardening. They should be reviewed before
using a weak model in a real run.

## Current Examples

- `search-kb-evidence-token-demo-v1`: minimal platform-KB example. It should pass
  the static readiness check.
- `ppi-single-agentic`: script-heavy professional example. It should pass the
  static readiness check, but it warns about a high step budget and about having
  no `references/required_checks.json`, and it still depends on the model
  following a long Chinese domain prompt.

## Practical Guidance

For weak model execution, prefer skills where the model's job is to choose and
sequence deterministic tools, not invent hidden clinical logic.

Good signs:

- bundle scripts normalize inputs and validate outputs;
- instructions name exact `/input`, `/work`, and `/output` paths;
- evidence handling is token-only or otherwise deterministic;
- required checks observe whether mandatory operational work happened.

Bad signs:

- no output contract;
- output path is implicit;
- final evidence asks the model to handwrite source text;
- uploaded file handling is described only in prose without `/input/...` paths;
- the skill relies on broad medical memory instead of tools, references, or KB
  calls.
