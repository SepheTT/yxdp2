# Workflow V2 隔离 PoC

结论：**逻辑与现有扩展点可行，PoC PASS；生产接线尚未实现。**

## 真实候选复核

- Skill：`ga_1abf081037716457cd092613`（简洁回答生成器）
- exact Version：`422a79fc-fa3a-4393-90e6-7ee181d1de8d`
- snapshot：`sha256:299e472b74e3714ecdb628aeaebc43e3893361076c5f0572e6e6f69700fc33ea`
- graph：`start → llm → output`，无 child Skill、KB scope、external operation。
- 真实 full `studio_eval`：`84c0f9d2-bc37-4f8b-bda4-a701bc770d0d`，status `success`，owner `default`。
- 当前 publish gate 在 PostgreSQL read-only transaction 内重新执行并通过。
- proof 固定 logical route `general_task/chat`，源端解析到 `deepseek-v4-flash`、model `llmm_fd28938daa834fe4953913234105722e`、provider `llmp_0129f5bdaaf34b03bc89f4185efb68ef`、config version `23`。不携带 credential 或完整 API base。

## 隔离 staged-child PoC

可复现命令：

```bash
PYTHONPATH=backend backend/.venv/bin/python \
  tasks/offline-content-release-phase-minus-1/poc_contracts.py
```

PoC 使用当前 `validate_general_workflow_v2_definition` 和 dependency-resolver 注入，只使用临时对象：

| 检查 | 结果 |
|---|---|
| 指定 deployment + exact staged child + owner 的 full `studio_eval` 可执行 | PASS |
| production purpose 拒绝 staged child | PASS |
| wrong deployment / Version / owner | PASS，全部拒绝 |
| test freeze 与 publish freeze exact child/hash 相同 | PASS |
| test/publish model snapshot 相同 | PASS（合成 child graph 不使用 LLM，均为 `used=false`） |
| child 进入 active 后走当前 normal publish-proof gate | PASS（隔离 gate 复核） |
| `publish_version` 是否内部 commit/rollback | PASS：数据库事务由 caller 拥有 |
| publish filesystem snapshot 是否可随数据库回滚 | NO：这是不可回滚 side effect，Phase 4 必须先暂存并在失败时清理 orphan |

PoC 的 deterministic hashes：

- execution definition：`d59e26e0bde2ead5b9455de41b8a814e4a7a4d369383517afe28d57724c2fd1c`
- dependency manifest：`c953fe14608a09e93d7aaa694022896d79ced9ef58e5abc47da6db85950d4e0b`
- input schema：`9606cd1ac4964d47e9f9f242fff54baeaa214841f990c6be68a04dbd839cb1b8`

## 必须按此接线

1. Import 创建目标端 staged Skill/Version；source owner ID 不直接复用。
2. 管理员明确把 parent/child 映射给院内获准操作者；空 owner、静默 `default`、源端用户 ID 均拒绝。
3. staged resolver 只在同一 deployment 的 `studio_eval` scope 可见；production resolver 继续只见 active/published。
4. 目标测试完成后，重新 freeze live dependencies 和本地 model route，生成 host-written proof。
5. child 先正常 publish/active，parent 再走现有 `publish_version` gate；不增加“跳过 proof”分支。
6. source proof、source model ID 仅作审计参考；目标 proof 与院内 registry identity 才是发布事实。

## 未证明为已交付的部分

- 当前 `skill_asset_import_service` 仍明确禁止 V2 direct activation，这是正确的安全边界。
- deployment-scoped staged resolver 尚未接入 saved-version executor 和 production resolver。
- 当前真实候选没有 child；child 行为由隔离 PoC 验证，不冒充真实端到端部署。
- UI、上传 ZIP、目标 import state machine、receipt 尚未实现。

因此，Workflow V2 可以留在 V1 `Now`，但只有 Phase 4 接线及其集成测试通过后才算可用。
