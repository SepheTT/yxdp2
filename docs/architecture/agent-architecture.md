# yxdp2 Agent Architecture

## Principle

Agent is product object. Skill is execution capability.

```
Agent
 |
 +-- Skill
 |
 +-- Knowledge
 |
 +-- Tool
 |
 +-- Workflow
 |
 +-- Policy
```

## Runtime

Agent Runtime manages:

- Context
- Tool calls
- Execution state
- Audit trace
- Artifact generation

## Workflow

First stage focuses on deterministic workflow orchestration.

Avoid over-designing autonomous multi-agent systems.

Use existing Skill/Workflow capabilities as foundation.
