# yxdp2 v2 Migration Plan

## Phase 1

Introduce:

- Organization
- Workspace
- Membership

Create default workspace for existing users.

## Phase 2

Upgrade authentication context:

User -> Workspace Membership -> Role -> Permission

## Phase 3

Introduce Agent layer above Skill.

Keep Skill Runtime unchanged.

## Phase 4

Add Knowledge Scope and Task model.

## Principle

Use incremental migration. Avoid big-bang rewrite.
