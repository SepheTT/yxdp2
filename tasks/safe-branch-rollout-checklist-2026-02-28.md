# 安全分支与实施清单（CP 方案）

> 日期：2026-02-28  
> 适用范围：`tasks/unified-integration-plan-claude-review-2026-02-28.md` 的 Canonical Plan（CP-1~CP-9）

## 1. 目标

在不破坏 `main` 稳定性的前提下，按 CP 方案分阶段落地（PR1→PR7），保证每一步可验证、可回滚、可追踪。

## 2. 总原则

1. 不做“大分支一次性交付”，只做“小步单主题 PR”。
2. 每个 PR 默认 `feature flag = OFF`，合并后系统行为应与当前主线一致（除 schema 增量外）。
3. 每个 PR 必须有回滚路径（代码回滚 + 配置回滚 + 迁移兼容说明）。
4. 任何未确认的变更不直接进 `main`。

## 3. 分支规划

## 3.1 基线冻结

1. 同步主分支并确认干净：
```bash
git switch main
git pull --ff-only origin main
git status -sb
```
2. 打基线 tag（建议）：
```bash
git tag baseline-cp-2026-02-28
git push origin baseline-cp-2026-02-28
```

## 3.2 分支命名（固定）

1. `codex/cp-canonical-freeze`（仅文档冻结）
2. `codex/pr1-db-foundation`
3. `codex/pr2-profile-router`
4. `codex/pr3-admin-auth`
5. `codex/pr4-skill-market`
6. `codex/pr5-general-engine`
7. `codex/pr6-github-importer`
8. `codex/prk-kb-flex-binding`
9. `codex/pr7-linearrag`（Wave 2）

说明：每个分支都从最新 `main` 切，不从功能分支串切。

## 4. 实施顺序（风险最小）

1. 文档冻结 PR（仅 `tasks` 文档）
2. PR1（数据基座 + flag + 配置）
3. PR3（管理员鉴权）
4. PR4（市场闭环）
5. PR2（profile router）
6. PR5（general engine）
7. PR6（github importer）
8. PR-K（KB flex）
9. PR7（独立里程碑）

注：PR2/PR3/PR4 在依赖满足后可并行评审，但合并顺序仍建议按上面串行。

## 5. 每个 PR 的硬门禁（必须全部满足）

1. 变更范围单一：一个 PR 只解决一个主题。
2. `feature flag` 默认关闭。
3. 单元测试通过（新增测试 + 回归测试）。
4. 关键路径手工验证通过（写在 PR 描述里）。
5. 迁移脚本可重复执行（幂等）。
6. PR 描述必须包含：
   - 影响面
   - 风险点
   - 回滚步骤
   - 验收步骤

## 6. 迁移执行安全策略（PR1/后续涉及 DB）

1. 仅做向后兼容增量：加列/加表/加索引/加约束（幂等）。
2. 不在早期 PR 删除旧字段或改语义字段类型。
3. 先在 staging 全量演练再生产执行。
4. 执行前备份：
   - schema backup
   - 数据快照（至少关键表）
5. 执行后立即运行验证 SQL（CP-5 中已列出）。

## 7. 发布策略（Flag 驱动）

1. 合并到 `main` 时保持 flag 全关。
2. 在测试环境逐个开启：
   - `feature_skill_profile_router`
   - `feature_skill_market`
   - `feature_general_engine`
   - `feature_kb_flex_binding`
3. 生产环境灰度开启，异常立即关 flag 回退行为。
4. `feature_linearrag` 单独作为 Wave 2 发布，不与 Wave 1 混发。

## 8. 回滚手册（最小集）

## 8.1 代码回滚

1. 回退到上一个稳定 commit 或 baseline tag。
2. 关闭对应 feature flag。

## 8.2 数据回滚

1. 优先“逻辑回滚”（关 flag，保留新增 schema）。
2. 仅在必须时执行 DDL 回滚（按 CP-5 逆序）。
3. 若涉及数据写入语义变更，先导出受影响数据再回滚。

## 8.3 应急原则

1. 先止损（关 flag）再修复。
2. 不在故障窗口做结构性重构。

## 9. 协作机制（你 + Claude + Codex）

1. Claude 负责实现：按本清单逐 PR 提交。
2. Codex 负责评审：每个 PR 做严格 review（契约一致性、回滚性、测试充分性）。
3. 任何 PR 若出现“需求漂移”，先回文档（Canonical）再改代码。

## 10. 开工前最终检查（Go/No-Go）

1. Canonical 文档已冻结并合并。
2. 当前 `main` 可通过测试。
3. 所有参与者认同 PR1→PR7 顺序。
4. 已确认 staging 与生产的迁移窗口。

满足以上四项后，进入 `codex/pr1-db-foundation` 开工。
