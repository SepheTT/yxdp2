# Raw distillation output

source_id: fda_glucophage_label_renal_excerpt_v1
model_or_agent_used: codex_build_agent
capture_method: manual build-phase distillation in Codex session

```json
{
  "items": [
    {
      "claim_text": "GLUCOPHAGE/GLUCOPHAGE XR is contraindicated when eGFR is below 30 mL/minute/1.73 m2.",
      "condition_expression": {
        "logic": "all",
        "signals": [
          {
            "fact_ref": "renal.eGFR",
            "op": "<",
            "value": 30
          }
        ]
      },
      "confidence": "high",
      "extraction_notes": "Closed threshold and action are directly stated.",
      "item_type": "contraindication",
      "normalized_payload": {
        "action": "contraindicated",
        "drug": "metformin",
        "threshold": {
          "fact": "eGFR",
          "op": "<",
          "unit": "mL/minute/1.73 m2",
          "value": 30
        }
      },
      "proposed_outlets": [
        "validator_candidate",
        "structured_rag",
        "checklist_candidate"
      ],
      "required_facts": [
        "renal.eGFR",
        "medications"
      ],
      "source_record_id": "metformin_egfr_below_30_contraindication",
      "source_ref_paragraph_ids": [
        "fda_label_p3_renal_recommendations"
      ],
      "subject": {
        "condition_ids": [
          "severe_renal_impairment"
        ],
        "drug_ids": [
          "metformin"
        ],
        "free_text_terms": [
          "eGFR below 30"
        ]
      }
    },
    {
      "claim_text": "Initiating GLUCOPHAGE/GLUCOPHAGE XR is not recommended when eGFR is between 30 and 45 mL/minute/1.73 m2.",
      "condition_expression": {
        "logic": "all",
        "signals": [
          {
            "fact_ref": "renal.eGFR",
            "op": "between",
            "value": [
              30,
              45
            ]
          }
        ]
      },
      "confidence": "high",
      "extraction_notes": "Needs new-start fact before it can be evaluated by a skill.",
      "item_type": "conditional_indication",
      "normalized_payload": {
        "action": "initiation_not_recommended",
        "drug": "metformin",
        "threshold": {
          "fact": "eGFR",
          "max": 45,
          "min": 30,
          "op": "between",
          "unit": "mL/minute/1.73 m2"
        }
      },
      "proposed_outlets": [
        "structured_rag",
        "checklist_candidate",
        "gap_required_facts"
      ],
      "required_facts": [
        "renal.eGFR",
        "medications",
        "is_new_start"
      ],
      "source_record_id": "metformin_egfr_30_45_initiation_not_recommended",
      "source_ref_paragraph_ids": [
        "fda_label_p3_renal_recommendations"
      ],
      "subject": {
        "condition_ids": [
          "renal_impairment"
        ],
        "drug_ids": [
          "metformin"
        ],
        "free_text_terms": [
          "eGFR 30-45"
        ]
      }
    },
    {
      "claim_text": "GLUCOPHAGE/GLUCOPHAGE XR should be discontinued at or before iodinated contrast imaging in specified risk groups, with eGFR re-evaluation after 48 hours before restart.",
      "condition_expression": {
        "logic": "any",
        "signals": [
          {
            "fact_ref": "procedure.iodinated_contrast",
            "op": "=",
            "value": true
          },
          {
            "fact_ref": "renal.eGFR",
            "op": "between",
            "value": [
              30,
              60
            ]
          }
        ]
      },
      "confidence": "medium",
      "extraction_notes": "Multi-condition policy-like medication management item; needs several runtime facts.",
      "item_type": "policy_constraint",
      "normalized_payload": {
        "action": "hold_for_contrast",
        "restart_condition": "renal_function_stable_after_48h"
      },
      "proposed_outlets": [
        "structured_rag",
        "checklist_candidate",
        "gap_required_facts"
      ],
      "required_facts": [
        "procedure.iodinated_contrast",
        "renal.eGFR",
        "hepatic_impairment",
        "alcoholism",
        "heart_failure",
        "contrast_route"
      ],
      "source_record_id": "metformin_iodinated_contrast_hold",
      "source_ref_paragraph_ids": [
        "fda_label_p3_contrast_procedure"
      ],
      "subject": {
        "drug_ids": [
          "metformin"
        ],
        "free_text_terms": [
          "eGFR 30-60",
          "hepatic impairment",
          "alcoholism",
          "heart failure",
          "intra-arterial contrast"
        ],
        "procedure_ids": [
          "iodinated_contrast_imaging"
        ]
      }
    }
  ],
  "model_or_agent_used": "codex_build_agent",
  "source_id": "fda_glucophage_label_renal_excerpt_v1"
}
```
