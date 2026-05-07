# Archetype Versioning Strategy

状态：Phase 0 草案

## 1. 基本原则

`archetype_version` 一旦被 published skill 使用，不得原地改变语义。

原因：

- 已发布 skill 的运行结果需要可解释。
- Editor / compiler / validator 必须能复现旧版本行为。
- 医生确认过的配置不能被平台升级静默改义。

## 2. 版本规则

| 变化 | 处理 |
|---|---|
| 增加可选字段 | 可保留同一 `archetype_version` |
| 修复文案 / UI 展示 | 可保留同一 `archetype_version` |
| 改变字段语义 | 新增版本 |
| 删除字段 | 新增版本 |
| 改变 compiler 行为并影响结果 | 新增版本 |
| 改变 validator 使旧配置不合法 | 新增版本 |

示例：

```text
decision_tree@1
decision_tree@2
```

## 3. 旧版本保留

旧版本必须保留：

- schema reader
- validator
- compiler
- 最小 editor read-only 或 editable mode

保留期限：

- 至少到该 archetype/version 下所有 published skill 被迁移或下线。

## 4. 迁移策略

V1 不做自动迁移。

允许做：

- 显示“可升级到新版本”。
- 复制旧 skill version，生成新 draft。
- 医生在新 Editor 中确认。
- 新 draft 发布后替代旧版本。

禁止做：

- 后台自动改 published skill 的 archetype_config。
- compiler 根据最新版本解释旧配置。

## 5. 存储建议

`skill_versions.authoring_bundle_json` 必须保留：

```json
{
  "builder_version": "archetype_v1",
  "archetype": "decision_tree",
  "archetype_version": 1,
  "archetype_config": {}
}
```

artifact `_meta` 也应回写：

```json
{
  "builder_version": "archetype_v1",
  "archetype": "decision_tree",
  "archetype_version": 1
}
```

