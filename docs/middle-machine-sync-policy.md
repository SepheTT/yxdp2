# 中间机同步规范（Middle-Machine Sync Policy）

适用范围：开发机（远端 GitHub）与中间机（如 `/opt/yxdp2-main.new`）之间的代码同步。目标是把"中间机更新到远端 main"从一句口头指令变成带回执、可证明的标准流程。

背景：中间机曾出现 `origin` 被指向旧的本地 bundle 文件（`/tmp/yxdp2-main-*.bundle`）、直连 GitHub 超时等情况，导致"中间机是否对齐远端 main"说不清。本规范固定两条同步路径，并要求每次同步输出 `middle-sync-report/v1` 报告。

## 1. 事实源

- **远端 `main`（`https://github.com/SepheTT/yxdp2.git` 的 `main` 分支）是代码的唯一事实源。**
- **中间机不是事实源。** 中间机上的仓库只是远端 `main` 的一个消费侧副本。
- 唯一例外：在中间机上明确做热修（hotfix）。热修提交必须**随后回推**到远端 `main`；在回推完成之前，中间机处于"领先未回推"状态，此时执行同步会因 ff-only 失败而被安全拒绝（见第 6 节），这是预期行为，不是故障。

## 2. 术语约定

> **"中间机更新到远端 main" = 把远端 `main` 的提交放到中间机（方向：远端 → 中间机）。**

这句话**不**表示把中间机上的任何内容同步回远端。回推（中间机 → 远端）是另一个独立动作，必须显式提出、显式执行。

## 3. 路径 A：GitHub 直连

前提：中间机能直接访问 GitHub，且 `origin` 指向 GitHub URL（不是任何本地 bundle 文件）。

标准命令（在中间机仓库内执行，要求当前分支是 `main`、工作树无未提交改动）：

```bash
# 0. 自检：origin 必须指向 GitHub，绝不能是 /tmp/*.bundle 之类的本地文件
git remote get-url origin          # 期望: https://github.com/SepheTT/yxdp2.git

# 1. 自检：无未提交改动（已跟踪文件）
git status --porcelain --untracked-files=no   # 期望: 空输出

# 2. 标准同步命令
git fetch origin main && git merge --ff-only origin/main
```

任何一步失败的处理见第 6 节。直连路径如需出报告，`source_mode` 填 `github_direct`，字段同第 5 节 schema。

## 4. 路径 B：bundle 同步（中间机无法直连 GitHub 时）

流程：开发机生成 bundle → `scp` 上传中间机 → 中间机 `git fetch <bundle> main` + `git merge --ff-only FETCH_HEAD`。

统一使用脚本，不要手敲：

```bash
./scripts/sync_middle_from_main_bundle.sh --host ops@<中间机IP> [--port 22] \
  [--ssh-key ~/.ssh/id_xxx] [--middle-repo /opt/yxdp2-main.new] \
  [--remote-bundle-dir /opt/yxdp2-sync-bundles] [--dry-run]
```

前提：开发机到中间机必须配置**免密 SSH**（密钥或 agent）。脚本以 `BatchMode=yes` 运行，不支持交互式输密码，并带 10 秒连接超时，连接不通时快速失败并照常输出报告。

脚本保证：

1. 本机当前分支必须是 `main`，且 `git fetch origin main` 后本地 `main` 与 `origin/main` 完全一致，否则拒绝继续（开发机本身没对齐远端时，bundle 不能代表远端 `main`）。
2. 生成 bundle 并计算 SHA256，上传后在中间机复核 SHA256，防止传输损坏。
3. 同步前检查中间机：仓库存在、当前分支是 `main`、工作树无未提交改动（已跟踪文件）。发现脏工作树 **fail-fast** 并写入报告，绝不执行 `reset` / 强制 `checkout`，绝不覆盖中间机未提交改动。
4. 中间机只执行 `git fetch <bundle> main` + `git merge --ff-only FETCH_HEAD`。ff-only 合并要么干净快进、要么原样失败，不会把工作树改到不明状态。
5. 同步后校验 `middle_after_commit == remote_main_commit`，并输出报告（本地 `tasks/`，并尽量在中间机 `<middle-repo>/tasks/` 同名归档一份）。
6. 成功与失败都输出报告；失败时 `ok=false` 且 `blockers` 说明原因。
7. 脚本成功后自动清理远端 bundle（用完即弃，见第 7 节）；失败遗留的 bundle 仅用于排障，不得配置为 remote。

## 5. 同步报告（middle-sync-report/v1）

存放位置：本地 `tasks/middle-sync-report-<timestamp>.json`；bundle 路径下脚本会尽量在中间机 `<middle-repo>/tasks/` 归档同名副本。

```json
{
  "schema_version": "middle-sync-report/v1",
  "created_at": "2026-06-10T00:00:00+08:00",
  "source_mode": "github_direct | local_bundle",
  "remote_main_commit": "...",
  "local_main_commit": "...",
  "middle_before_commit": "...",
  "middle_after_commit": "...",
  "bundle_path": "...",
  "bundle_sha256": "...",
  "operator": "...",
  "ok": true,
  "warnings": [],
  "blockers": [],
  "next_actions": []
}
```

字段说明：

| 字段 | 说明 |
|---|---|
| `source_mode` | `github_direct`（路径 A）或 `local_bundle`（路径 B）。 |
| `remote_main_commit` | 远端 `main` 的 commit（事实源）。 |
| `local_main_commit` | 开发机本地 `main` 的 commit（bundle 路径下必须等于 `remote_main_commit`）。 |
| `middle_before_commit` / `middle_after_commit` | 中间机同步前/后的 HEAD。 |
| `bundle_path` / `bundle_sha256` | 中间机上的 bundle 路径与 SHA256（路径 A 留空字符串）。 |
| `ok` / `warnings` / `blockers` / `next_actions` | Phase 1 报告统一字段；不另起 `errors` 字段。 |

**对齐证明：`middle_after_commit == remote_main_commit` 即证明中间机已对齐远端 `main`。** 报告中禁止出现任何 key/token/密码明文。

## 6. 同步失败处理

总原则：**失败时中间机工作树保持原状**（ff-only 的原子性 + 脏树 fail-fast），同时报告必须照常输出（`ok=false` + `blockers`）。禁止用 `git reset --hard`、`git checkout -f`、`git clean -fd` 去"修复"同步失败。

| 现象 | 含义 | 处理 |
|---|---|---|
| 本机 `main` 与 `origin/main` 不一致 | 开发机自己没对齐远端，bundle 不可信 | 在开发机执行 `git merge --ff-only origin/main`，或排查本地 `main` 上的多余提交，处理后重跑 |
| 中间机工作树有未提交改动 | 有人在中间机直接改了已跟踪文件 | 人工到中间机判断：该回推的按热修流程 commit + 回推远端 `main`；不要的由人工显式还原。处理干净后重跑同步 |
| `merge --ff-only` 失败（histories diverged） | 中间机有未回推的本地提交（多半是热修没回推） | 先按第 1 节把热修回推远端 `main`，等远端包含该提交后重新同步 |
| `scp` 失败 / SHA256 不一致 | 网络问题或传输损坏 | 删除中间机上的残留 bundle 文件，重跑脚本（重新生成 + 上传） |
| 中间机当前分支不是 `main` | 有人切走了分支 | 人工确认后在中间机 `git checkout main`（前提是工作树干净），再重跑 |

## 7. 禁止事项

1. **禁止把旧 bundle 当作远端 `main`。** 绝不允许 `git remote add` / `git remote set-url origin` 指向任何 bundle 文件（如 `/tmp/yxdp2-main-*.bundle`）。bundle 只能作为一次性 fetch 来源（`git fetch <bundle> main` 产生 `FETCH_HEAD`），用完即弃；旧 bundle 只代表"生成那一刻的快照"，不代表远端 `main` 的现状。
   - 自检命令：`git remote -v`，`origin` 必须是 GitHub URL。
2. 禁止在中间机执行 `reset` / 强制 `checkout` / `clean` 来覆盖未提交改动；脏工作树只能 fail-fast 后人工处理。
3. 禁止在非 `main` 分支上执行同步合并。
4. 禁止无报告同步：每次同步（无论成败）都应留下 `middle-sync-report/v1` 回执。
