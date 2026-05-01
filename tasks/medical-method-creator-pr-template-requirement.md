# Medical Method Creator PR Template Requirement

日期：2026-05-01

状态：Phase 0 exit gate

v0.2.6 状态：

- 已创建实际 PR template 文件：`.github/pull_request_template.md`
- v0.2.6 已给三个视口 visual check 字段加入 inline 填写指引。
- 本文件保留为设计说明和 Phase 0 exit gate 依据。

## 1. 目的

Roadmap Ledger 不能只靠口头约定。Phase 1 开工前，所有 Medical Method Creator 相关实现 PR 都必须显式声明当前 phase 和 ledger 更新状态。

## 2. PR 模板字段

建议在项目 PR template 中加入：

```markdown
## Medical Method Creator Phase

- Active Phase:
- Phase exit gate affected:
- Ledger updated: yes/no
- If no, reason:

## Scope

- In scope:
- Out of scope:

## Compatibility

- chart_qc legacy path affected: yes/no
- runtime_bundle dual-read affected: yes/no
- finding schema affected: yes/no
- LLM audit/task_name affected: yes/no

## UI/UX

- UI/UX affected: yes/no
- If yes, referenced UI plan section:
- User path affected:
- New/changed visible copy:
- Readiness / warning / blocked state shown: yes/no
- Weak-model limitation explained to user: yes/no/not applicable
- Visual checks:
  - desktop 1440x900: pass/fail or screenshot link; if pass, name checked page + state
  - narrow 1024x768: pass/fail or screenshot link; if pass, name checked page + state
  - mobile 390x844: pass/fail or screenshot link; if pass, name checked page + state

## Validation

- Tests run:
- Dry-run scenario:
- Rollback / feature flag:
```

## 3. Phase 0 Exit Rule

Phase 0 不能退出到 Phase 1，除非：

1. PR template 或等价任务模板已经加入上述字段。
2. `tasks/medical-method-creator-roadmap-ledger.md` 已更新到 Phase 1 active 或明确说明仍 blocked。
3. Phase 1 的第一张实现任务引用该 ledger。

## 4. 不做 commit hook 的原因

第一版不强制 commit hook。原因：

- 当前优先级是让计划和 PR 审查有稳定入口。
- commit hook 对多人环境和不同客户端容易产生额外维护成本。
- 如果 Phase 1 执行中出现 ledger 漏更新，再升级为 CI / hook 检查。
