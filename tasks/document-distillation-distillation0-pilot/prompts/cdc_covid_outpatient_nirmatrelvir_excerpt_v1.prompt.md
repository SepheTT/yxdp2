# distillation-0 Prompt

prompt_version: distillation0_prompt_v1
source_id: cdc_covid_outpatient_nirmatrelvir_excerpt_v1
source_doc_type: guideline
source_packet: tasks/document-distillation-distillation0-pilot/source_packets/cdc_covid_outpatient_nirmatrelvir_excerpt_v1.md

You are distilling a clean source excerpt into evidence-grounded knowledge item
drafts. The output will be parsed programmatically.

Return exactly one fenced JSON object with:

```json
{
  "source_id": "cdc_covid_outpatient_nirmatrelvir_excerpt_v1",
  "model_or_agent_used": "hardcoded_scaffold_fixture",
  "items": [
    {
      "source_record_id": "...",
      "item_type": "dose | ddi | contraindication | conditional_indication | policy_constraint | evidence_summary | definition | other",
      "claim_text": "...",
      "subject": {},
      "normalized_payload": {},
      "condition_expression": {},
      "required_facts": [],
      "source_ref_paragraph_ids": [],
      "proposed_outlets": [],
      "confidence": "high | medium | low",
      "extraction_notes": "..."
    }
  ]
}
```

Rules:

- Every claim must be supported by quoted source text from the packet.
- Do not invent medical facts outside the packet.
- Bibliography-only text cannot support a medical claim.
- Use `required_facts` for patient or plan facts needed before a skill can act.
- Validator candidates are candidates only; do not mark anything approved or published.
- If evidence is insufficient, emit an item only when the insufficiency itself is useful for review.
