# yxdp2 v2 Backend Refactor Plan

## Strategy

Do not rewrite existing Skill Runtime. Add Enterprise Domain Layer.

## New Domains

```
organization
workspace
auth/membership
agent
knowledge
task
```

## Database direction

Add:

- organizations
- workspaces
- workspace_members
- agents
- agent_skills
- tasks
- artifacts

Gradually add workspace ownership fields to existing resources.

## Compatibility

Existing:

- Skill
- Skill Run
- Chat
- Workflow

remain operational.

New domain objects wrap existing execution capability.
