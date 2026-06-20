# PPI Prescription Table Review v3 Weak-Model Smoke Closeout

Date: 2026-06-20

Branch: `main`

## Purpose

Verify that the strong-authored PPI prescription table review skill can be executed by a weaker configured model on the real `tool_runtime_v1` path, without relying on mock mode or hand-written artifacts.

This smoke does not validate clinical correctness. It only checks whether the model can follow the skill instructions well enough to stage the uploaded file, run the deterministic parser, and produce the expected artifact.

## Preflight

- Local dev stack was already running and healthy.
- `LLM_MOCK_MODE=false`.
- `MODEL_REGISTRY_ENABLED=true`.
- Requested model override: `MiniMax-M2.7`.
- Input file: `/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx`.
- Input data was user-confirmed simulated/deidentified data.

Note: the run service accepts `model_override`; the database trace does not persist the selected model as a first-class field. The model assertion here is based on the service invocation used for this smoke.

## Run

- Package ID: `07402601-faec-45e8-8a9d-732b93416d4e`
- Skill ID: `c57110e9-ef0c-4547-aa65-94a9d3065b54`
- Version ID: `9b207529-2caa-4099-907d-8fe20b00a955`
- Uploaded file ID: `f2267f7b-10ad-42f3-80ca-5472356236c4`
- General run ID: `2139b96d-8d44-485b-9e13-cabd135752cc`
- Run status: `success`
- Duration: `10779 ms`
- Warnings: none

Artifact:

- `/Users/ryan/.yxdp2/storage/artifacts/2139b96d-8d44-485b-9e13-cabd135752cc/result.json`
- SHA256: `35efc35e09f09f21b20812406352422604226eab4d3d72bcf7cabe1fdaa945fb`

## Trace Evidence

The run used `tool_runtime_v1` and executed three tool steps:

1. `list_files` on `/input`
2. `execute_command`:
   `python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/ppi-v3-weak-model-smoke.xlsx --output /output/result.json`
3. `read_file` on `/output/result.json`

This proves the model did not need to hand-write the result JSON; it invoked the deterministic parser.

## Artifact Checks

Result counts:

- `screen_clear`: 18
- `needs_review`: 42
- `suspected_inappropriate`: 0
- prescriptions: 60
- loaded rules: 12

The artifact was compared against a direct parser rerun. The only structural difference was the environment-derived file name:

- direct rerun: `2026第一季度PPI处方点评表-上传.xlsx`
- runtime upload: `ppi-v3-weak-model-smoke.xlsx`

After accounting for that filename difference, the parsed result matched.

PHI/output hygiene scan:

- `患者ID`: not present
- `医生工号`: not present
- `001409`: not present
- `c[0-9]{7}` pattern: 0 hits

## Conclusion

The current PPI v3 skill passes a weak-model execution smoke with `MiniMax-M2.7`: the model followed the runtime-file instructions, called the parser, and produced the expected deterministic artifact.

This is a runtime-authoring success signal, not a professional clinical validation. The existing guardrail still applies: suspected-inappropriate rules require pharmacist validation before real prescription use.

## Next Decision

Do not build more authoring infrastructure from this smoke alone.

The next valuable work should be one of:

- run the same skill on another simulated quarterly file to test format drift, or
- let a pharmacist/domain expert review the rule text when one becomes available, or
- pick a second real business skill only if there is a concrete business target.
