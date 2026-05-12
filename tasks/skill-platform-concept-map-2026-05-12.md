# Skill Platform Concept Map（Phase 0b，2026-05-12）

> Standalone artifact promoted from `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` v15 §3.  
> Purpose: prevent ProductRegistry, SkillSurface, SkillResources, SkillRunArtifacts, Capability Ledger, and ReadinessChecklist from drifting into overlapping truth sources.

## 1. Status Vocabulary

| Status | Meaning |
|---|---|
| `stable` | current code fact and intended to remain the owner |
| `existing` | current code fact, but not yet the target abstraction |
| `planned` | target abstraction not implemented yet |
| `tentative` | named for planning only; final owner/boundary must be decided by a later PR |

Reserved but not implemented in V0:

- `deprecated`
- `sunset`

## 2. Concept Ownership

| Concept | Owner | Source | Solves | Does not solve | Status |
|---|---|---|---|---|---|
| ProductRegistry | backend product catalog | `backend/app/services/skill_normalizer/product_registry_v1.py` | product state, create entry, product-level missing capabilities | per-skill resources or publish readiness | stable |
| CapabilityMatrix | admin product matrix UI | `frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx` | product overview and current product availability | per-skill readiness or per-resource actionability | existing |
| Capability Ledger | repo governance | future yaml + lint | endpoint/frontend/flag accountability | runtime truth | planned |
| SkillSurface | skill instance routing view | skill/version/product/launch_contract facts | edit/run/report shell selection | product readiness | planned |
| SkillResources | skill instance durable resources | per-kind permission-aware fan-out | KB/package/rule/data resources | run/dryrun artifacts | planned |
| SkillRunArtifacts | run/dryrun artifact view | candidate sources only; PR47a chooses final set | authoring dryrun/formal run outputs | durable skill resources | tentative |
| ReadinessChecklist | publish gate explanation | typed publish errors + mapping table | publish blockers and fix path | replacing publish_gate | planned |

## 3. Priority Rules

1. ProductRegistry status wins for product card state.
2. CapabilityMatrix may display ProductRegistry state, but must not invent a lifecycle state not present or derived from ProductRegistry payload.
3. SkillSurface wins for editor/run/report shell selection.
4. SkillResources action state wins for specific durable-resource actions, constrained by SkillSurface.
5. SkillRunArtifacts owns dryrun/formal-run outputs; dryrun is artifact/readiness, not resource.
6. `publish_gate` remains the enforcement truth for publishing.
7. ReadinessChecklist explains typed publish-gate errors; it must not override or soften gate decisions.
8. If publish-gate mapping is missing, UI displays the stable error code plus “请联系管理员处理此发布阻塞”.

## 4. Common Conflict Cases

| Conflict | Resolution |
|---|---|
| ProductRegistry says product is planned, but a historical skill exists | historical skill can still route by SkillSurface; product card remains planned |
| ProductRegistry says pilot + available + `pilot_signoff_required=true` | matrix action remains enabled while backend allows creation; display `Pilot` + `需 Pilot 签核` copy |
| SkillSurface says no logic editing, but SkillResources says a resource action is ready | resource action may remain ready only if it does not imply logic editing |
| SkillResources says resource edit is blocked by permission | blocked resource action wins over generic surface capability |
| ReadinessChecklist says all mapped items pass, but publish_gate rejects with unmapped typed code | publish_gate wins; checklist must show fallback admin-facing unmapped error |
| ProductRegistry missing capability is raw enum | UI must map to doctor-facing reason text; raw enum is engineering-only |

## 5. Future PR Owners

| PR | Concept responsibility |
|---|---|
| PR42a | Capability Ledger schema/lint; endpoint/surface accountability |
| PR45a | SkillResources V0 API for durable resources |
| PR46a | typed publish-gate errors and mapping source for ReadinessChecklist |
| PR47a | final SkillRunArtifacts source set and run/report routing diagnosis |
| PR48a | overlay/hash ADR; must not redefine production `method_compile_hash` in V0 |

## 6. Not In V0

- No DB column for `SkillSurface`.
- No user-editable overlay UI.
- No backend enforcement change for `pilot_signoff_required`.
- No merger of run artifacts into SkillResources.
- No replacement of `publish_gate` with checklist state.

