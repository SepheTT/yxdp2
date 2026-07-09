# Raw distillation output

source_id: cdc_covid_outpatient_nirmatrelvir_excerpt_v1
model_or_agent_used: codex_build_agent
capture_method: manual build-phase distillation in Codex session

```json
{
  "items": [
    {
      "claim_text": "Ritonavir-boosted nirmatrelvir is given twice daily for 5 days and should be started as soon as possible within 5 days of symptom onset.",
      "condition_expression": {
        "logic": "all",
        "signals": [
          {
            "fact_ref": "symptom_onset_days",
            "op": "<=",
            "value": 5
          }
        ]
      },
      "confidence": "high",
      "extraction_notes": "Dose frequency and duration are direct, but eligibility facts are needed for use.",
      "item_type": "dose",
      "normalized_payload": {
        "drug": "nirmatrelvir_ritonavir",
        "duration": "5 days",
        "frequency": "twice daily",
        "start_window": "within 5 days of symptom onset"
      },
      "proposed_outlets": [
        "structured_rag",
        "checklist_candidate",
        "gap_required_facts"
      ],
      "required_facts": [
        "medications",
        "symptom_onset_days",
        "age",
        "weight"
      ],
      "source_record_id": "nirmatrelvir_timing_and_duration",
      "source_ref_paragraph_ids": [
        "cdc_paxlovid_timing_eligibility"
      ],
      "subject": {
        "condition_ids": [
          "covid_19"
        ],
        "drug_ids": [
          "nirmatrelvir_ritonavir"
        ],
        "free_text_terms": [
          "within 5 days of symptom onset"
        ]
      }
    },
    {
      "claim_text": "Clinicians should screen eligibility criteria and potential drug interactions before using ritonavir-boosted nirmatrelvir; interactions may preclude use or require temporary discontinuation of other medications.",
      "condition_expression": {},
      "confidence": "high",
      "extraction_notes": "Useful checklist knowledge; not a closed deterministic interaction rule by itself.",
      "item_type": "recommendation",
      "normalized_payload": {
        "action": "screen_interactions",
        "possible_management": [
          "avoid_use",
          "temporarily_discontinue_other_medications"
        ]
      },
      "proposed_outlets": [
        "structured_rag",
        "checklist_candidate"
      ],
      "required_facts": [
        "medications",
        "eligibility_criteria"
      ],
      "source_record_id": "nirmatrelvir_interaction_screening",
      "source_ref_paragraph_ids": [
        "cdc_paxlovid_interactions"
      ],
      "subject": {
        "condition_ids": [
          "covid_19"
        ],
        "drug_ids": [
          "nirmatrelvir_ritonavir"
        ],
        "free_text_terms": [
          "drug interactions"
        ]
      }
    },
    {
      "claim_text": "Real-world studies of ritonavir-boosted nirmatrelvir for mild or moderate COVID-19 showed reduced hospitalization and death risk in the Omicron era.",
      "condition_expression": {},
      "confidence": "medium",
      "extraction_notes": "Supportive evidence summary only; not a hard finding.",
      "item_type": "evidence_summary",
      "normalized_payload": {
        "direction": "reduced_risk",
        "evidence_topic": "outpatient_outcomes"
      },
      "proposed_outlets": [
        "structured_rag",
        "source_rag_only"
      ],
      "required_facts": [],
      "source_record_id": "nirmatrelvir_outcome_evidence_summary",
      "source_ref_paragraph_ids": [
        "cdc_paxlovid_evidence_summary"
      ],
      "subject": {
        "condition_ids": [
          "covid_19"
        ],
        "drug_ids": [
          "nirmatrelvir_ritonavir"
        ],
        "free_text_terms": [
          "hospitalization",
          "death",
          "Omicron era"
        ]
      }
    }
  ],
  "model_or_agent_used": "codex_build_agent",
  "source_id": "cdc_covid_outpatient_nirmatrelvir_excerpt_v1"
}
```
