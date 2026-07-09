# v3b-0 Skill Usage Contract

Status: target contract only. This is not runtime implementation.

## Knowledge Needs Declaration

```json
{
  "skill_id": "sample_medication_review",
  "knowledge_needs": [
    {
      "purpose": "acid_suppression_review",
      "subjects": ["ppi", "drug_label", "gastroprotection", "local_policy"],
      "allowed_outlets": ["validator", "structured_rag", "source_rag", "checklist"],
      "available_facts": ["medications", "dose", "route", "frequency"],
      "hard_finding_requires": ["published_validator_asset"]
    }
  ]
}
```

## Payloads

- Validator assets: closed, signed, published assets only. These may support hard findings.
- Structured knowledge RAG: reviewed knowledge item drafts or future approved support items. These provide context, not hard findings.
- Source RAG: original source passages or evidence tokens. These ground answers but do not make hard findings by themselves.
- Checklist/candidate: prompts to inspect missing facts or uncertain applicability.
- Gap: explicit missing fact or missing capability.

## Current Runtime Gap

The existing evidence-token KB examples (`search-kb-evidence-token-demo-v1` and
`authoring-trial-drug-label-kb-qa-v1`) demonstrate KB search and platform-owned
evidence expansion. They do not implement structured knowledge RAG or a
`knowledge_needs` resolver.

The current PPI deterministic engine does not cleanly present all
checklist/candidate/insufficient_info lanes. v3b-2 must implement that result
surface before these lanes can be shown as first-class runtime outputs.

## Hard Finding Rule

RAG, checklist, candidate, and reasoning context cannot produce a hard finding.
Hard findings require a published validator asset and evidence binding.
