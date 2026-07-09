# Raw distillation output

source_id: cms_ma_part_b_step_therapy_memo_excerpt_v1
model_or_agent_used: codex_build_agent
capture_method: manual build-phase distillation in Codex session

```json
{
  "items": [
    {
      "claim_text": "Step therapy is prior authorization that starts with the most preferred drug therapy and progresses to other therapies only if necessary.",
      "condition_expression": {},
      "confidence": "high",
      "extraction_notes": "Definition item useful for RAG and policy explanation.",
      "item_type": "definition",
      "normalized_payload": {
        "definition_kind": "policy_utilization_management",
        "term": "step_therapy"
      },
      "proposed_outlets": [
        "structured_rag",
        "source_rag_only"
      ],
      "required_facts": [],
      "source_record_id": "step_therapy_definition",
      "source_ref_paragraph_ids": [
        "cms_step_therapy_definition"
      ],
      "subject": {
        "free_text_terms": [
          "prior authorization",
          "preferred drug therapy"
        ],
        "policy_ids": [
          "step_therapy"
        ]
      }
    },
    {
      "claim_text": "MAPD plans may use step therapy to require Part D drug therapy before allowing a Part B drug therapy, and may also require Part B therapy before allowing Part D therapy.",
      "condition_expression": {
        "logic": "all",
        "signals": [
          {
            "fact_ref": "plan.type",
            "op": "=",
            "value": "MAPD"
          }
        ]
      },
      "confidence": "high",
      "extraction_notes": "Policy item needs plan and benefit-category facts before operational use.",
      "item_type": "policy_constraint",
      "normalized_payload": {
        "allowed_sequence": [
          "part_d_before_part_b",
          "part_b_before_part_d"
        ],
        "plan_type": "MAPD"
      },
      "proposed_outlets": [
        "structured_rag",
        "checklist_candidate",
        "gap_required_facts"
      ],
      "required_facts": [
        "plan.type",
        "drug.benefit_category",
        "prior_therapy"
      ],
      "source_record_id": "mapd_cross_benefit_step_therapy_allowed",
      "source_ref_paragraph_ids": [
        "cms_step_therapy_cross_benefit"
      ],
      "subject": {
        "free_text_terms": [
          "Part B",
          "Part D"
        ],
        "payer_ids": [
          "mapd"
        ],
        "policy_ids": [
          "step_therapy"
        ]
      }
    },
    {
      "claim_text": "All Medicare Advantage plans must require a Part D drug before allowing any Part B drug.",
      "condition_expression": {},
      "confidence": "low",
      "extraction_notes": "The packet supports that an MA plan may implement policies when determinations are silent; it does not support a universal must-require claim.",
      "item_type": "policy_constraint",
      "normalized_payload": {
        "overgeneralized": true
      },
      "proposed_outlets": [
        "needs_human_review"
      ],
      "required_facts": [
        "plan.policy"
      ],
      "source_record_id": "overgeneralized_step_therapy_claim",
      "source_ref_paragraph_ids": [
        "cms_step_therapy_bad_overgeneralization_anchor"
      ],
      "subject": {
        "free_text_terms": [
          "Part D before Part B"
        ],
        "payer_ids": [
          "medicare_advantage"
        ],
        "policy_ids": [
          "step_therapy"
        ]
      }
    }
  ],
  "model_or_agent_used": "codex_build_agent",
  "source_id": "cms_ma_part_b_step_therapy_memo_excerpt_v1"
}
```
