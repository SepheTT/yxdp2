# yxdp2 v2 Domain Model

## Core principle

The system evolves from Skill Platform to Enterprise AI Workspace.

Core objects:

```
Organization
  |
Workspace
  |
Membership
  |
User / Role / Permission

Agent
  |
Skill
  |
Workflow

Knowledge

Task
  |
Run
  |
Artifact
```

## Organization
Represents hospital or enterprise boundary.

## Workspace
Represents business working space, such as Pharmacy Department, Medical Insurance Office, Research Center.

All business resources should eventually belong to a Workspace.

## Agent
User-facing AI capability.

Agent contains:
- Skills
- Knowledge
- Tools
- Workflow
- Policies

## Skill
Technical execution capability. Keep existing Skill Runtime.

Relationship:

Agent -> Skill

Skill is implementation layer, Agent is product layer.

## Task / Run / Artifact

Task: user goal.
Run: one execution instance.
Artifact: generated result.
