# C2：本机业务环境的能力取证与成员资格

结论：**C2_READY**。代码与离线回归已完成；业务取证、Claude 代审回执和业务范围审批尚未登记。本次没有模型调用、业务库写入、服务重启或 Git commit。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-bizacc`；分支：`feat/b2-business-acceptance`；HEAD 保持 `d450cccbf0e296a58fc8740f59d82b07db73245b`。

## 改动与边界

- `LocalAcceptanceScope` 新增 `local_business`；目录在 main 生成业务环境身份，仍逐字段比较 environment / branch / worktree / database / host / port / storage。任何不符、Git 不可读、远程地址或 hostaddr 重定向，都不授予该审批的资格。代码指纹过期仍只提示。
- 审批主键改为 **`(record_id, 完整 approval_scope)`**。理由：保留精确绑定的既有 record_id，同时允许隔离、业务各有一条独立审批；同一主键已审批则拒绝覆盖。只允许未审批、无 scope 的历史 pending 占位被填充；不能消费或重标隔离批准。
- `prepare_c_acceptance.py --scope ...` 支持两种授权。业务登记仅限主工作区 main、回环 `pharmacy_review`；完整管理员证据、当前 snapshot、业务授权引用和 Claude 独立回执缺一不可。业务清单必须显式声明相同 scope，隔离清单及隔离回执不能复用。没有手填 passed 的入口。
- 新增 `collect_admin_evidence.py`：只收指定现有 run 及其子运行；只读 SQL、原管理员真实会话 GET API。核对原 run 的 `studio_eval` / `skill_studio_preview` / 管理员身份 / v2 冻结内容；按冻结来源类别核对 medication、laboratory，不能把两个用药运行改标签凑成两类证据。
- 复用原取证器的请求 manifest、整理签封、采纳、报告 API/数据库回读核验。只增加连接、指定 run 集合和输出目录参数；隔离流程仍默认原行为。run 自身成功但证据核验失败时改记 `evidence_incomplete`，不会发布成可登记的成功清单。
- 取证器只接受新空输出目录；token 只从仓库外 owner-only 现有文件读取，或在交互终端隐藏输入；不复制、不输出、不写入凭据。API 禁止代理和重定向，只允许 GET 白名单；SQL 强制 READ ONLY，并显式固定回环 hostaddr。保留 MiniMax 禁用检查。

现有 `runtime_capability_acceptance.json` **未改动**，SHA256：`15890d089064b2dc7338d8669e87f9557c52ca7747b95f3c3aa258c722be6226`。没有迁移原五条隔离批准。平台生产代码没有新增业务规则、业务技能、API 或配置项。

## Claude 执行：业务取证

前提：Claude 提交并将本变更纳入主工作区 main 后，再在主工作区执行下列命令；本 feature 工作区会拒绝业务登记。先确认现有后端已加载相应代码，C2 没有操作服务。收证和登记之间若代码、依赖或 Git revision 改变，重收证据；可继续复用原 run，无需重跑模型。

范围文件 `tasks/b2-bizacc/local-business-scope.json` 使用本次只读确认的实际配置：

```json
{
  "environment": "local_business",
  "git_branch": "main",
  "worktree": "/Users/ryan/Documents/dev/vscodeprjs/yxdp2",
  "pg_database": "pharmacy_review",
  "pg_host": "127.0.0.1",
  "pg_port": 5432,
  "storage_root": "/Users/ryan/.yxdp2/storage-rebuilt-20260923"
}
```

实际 storage 不是默认 `~/.yxdp2/storage`。取证器会再与当前有效配置核对；配置变化时应先如实修订范围文件，不能关闭校验。

以下是 zsh 命令。`ADMIN_TOKEN_FILE` 是**已经存在**的管理员会话 token 文件路径，权限须为 600 且在仓库外；不要把 token 字面量放进命令。也可省略 `--token-file`，在真实交互终端隐藏输入。必须使用发起原 run 的管理员身份。

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
PY=backend/.venv/bin/python

# 本次只读预检过的用药 v3 运行；Claude 可换成另一个已发生的合格运行。
MEDICATION_RUN_ID=8a56d47b-6b30-4cd2-b3fc-b722a3f996b5
read -r 'LABORATORY_RUN_ID?已发生的检验 run_id: '
read -r 'ADMIN_TOKEN_FILE?现有管理员 token 文件路径: '
EVIDENCE_DIR="tasks/b2-bizacc/evidence-$(date -u +%Y%m%dT%H%M%SZ)"

PYTHONDONTWRITEBYTECODE=1 "$PY" tasks/b2-bizacc/collect_admin_evidence.py \
  --scope tasks/b2-bizacc/local-business-scope.json \
  --run-id "medication=$MEDICATION_RUN_ID" \
  --run-id "laboratory=$LABORATORY_RUN_ID" \
  --token-file "$ADMIN_TOKEN_FILE" \
  --api-base http://127.0.0.1:8000/api/v1 \
  --output-dir "$EVIDENCE_DIR"

PYTHONDONTWRITEBYTECODE=1 "$PY" tasks/b2-runtime/offline/prepare_c_acceptance.py \
  --scope tasks/b2-bizacc/local-business-scope.json \
  --evidence "$EVIDENCE_DIR/admin-evidence.json" \
  --output-dir "$EVIDENCE_DIR/precheck"
```

两条命令都应退出 0 且 errors 为空。只给一个 `--run-id` 也能先收证，但会退出 1 并标记缺另一类，不能登记；补齐后用新输出目录同时指定两类 run。失败、partial、缺编译候选或签封、身份漂移等均保留为不完整证据；不新建、不重试运行。

本次优先复用原管理员通过真实 **`POST /api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream`** 发起的运行；取证器核对其持久化入口及身份，再 GET `/api/v1/skill-editor/previews/{run_id}` 两次并比对数据库报告。没有新增 POST 入口，也没有以库造 run 或测试替身充当管理员运行。

产物为同格式的 `binding-snapshot.json`、`dataset.json`、`admin-evidence.json` 和两类各八项脱敏证据。完整清单中的 `model_calls` 是**既往运行的审计计数**；取证脚本新增调用数为 0。原始患者正文、模型消息和凭据均不写入这些文件。

## Claude 执行：独立代审与登记

Claude 独立查阅原运行、审计、请求、签封和八类证据后，亲自写 `$EVIDENCE_DIR/claude-review.json`。以下命令只打印回执所需的确定性指针和 hash，不生成审批决定、审核时间或依据：

```sh
"$PY" - "$EVIDENCE_DIR" <<'PY'
import hashlib, json, sys
from pathlib import Path
evidence_ref = sys.argv[1] + '/admin-evidence.json'
data = Path(evidence_ref).read_bytes()
manifest = json.loads(data)
print(json.dumps(dict(scope=manifest['approval_scope'],
    snapshot_hash=manifest['snapshot_hash'], evidence_ref=evidence_ref,
    evidence_hash=hashlib.sha256(data).hexdigest(),
    authorization_ref='user:2026-11-10:local-business'), ensure_ascii=False, indent=2))
PY
```

回执必须保留上述五个字段，并由 Claude 填写：`decision="approve_member_validation"`、`approved_by="Claude 代审"`、实际带时区 `approved_at` 和非空 `review_basis`。不能复制隔离回执，不能仅因 API 200 或本报告 READY 而代签。完成独立审核后执行：

```sh
PYTHONDONTWRITEBYTECODE=1 "$PY" tasks/b2-runtime/offline/prepare_c_acceptance.py \
  --scope tasks/b2-bizacc/local-business-scope.json \
  --evidence "$EVIDENCE_DIR/admin-evidence.json" \
  --review-receipt "$EVIDENCE_DIR/claude-review.json" \
  --register-approved \
  --output-dir "$EVIDENCE_DIR/registration"
```

只有此工具验证成功后才增加业务 scope 的五条 passed；已有隔离审批保持原样，业务 scope 再次提交不同审批会被拒绝。`passed` 只表示**允许普通成员进入终验**，`member_final_acceptance` 仍为 pending，不是成员终验、临床正确性、发布或部署批准。中间机、验证机没有获得授权。

## 已完成的验证

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_b2_c_acceptance_tool \
  backend.tests.unit.test_b2_business_evidence \
  backend.tests.unit.test_runtime_capability_catalog \
  backend.tests.unit.test_runtime_capability_catalog_acceptance \
  backend.tests.unit.test_runtime_capability_catalog_packet_v2 -q

PYTHONDONTWRITEBYTECODE=1 \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover \
  -s tasks/b2-accept -p test_admin_evidence.py -q
```

- **56 项通过**：双 scope 同 record_id 并存、同 scope 禁止覆盖、所有 scope 字段不匹配拒绝、隔离批准不授予业务资格、授权/清单/回执各自隔离、缺任一证据类别拒绝，以及目录、保存门与 v2 绑定回归。包含新业务适配器的合成 DB/API 全链测试：请求 manifest、签封、报告回读和分母不符拒绝。
- **13 项通过**：原隔离取证器计费、模型关闭、路由阶段及脱敏回归。以上测试均不是业务实测或真实审批。
- CLI 实跑：离线 dry-run 返回 0，生成 5 条未批准 pending；本 feature 分支登记返回 2；前后审批索引字节完全相同。`--help` 与 `git diff --check` 通过。
- 业务库只读预检：既有 run `8a56d47b-6b30-4cd2-b3fc-b722a3f996b5`、技能 `5be5da78-d48b-4381-8220-eb25086b0458` 第 3 版；原管理员 preview 身份、保存版本指纹、编译候选、来源文件与目录可读取，重枚举分母 **14**。在需要管理员 API 会话的位置主动结束；**API 调用 0、新模型调用 0、业务库写入 0**。未冒充完成完整管理员取证。

Now：C2 取证/登记工具与 scope 门已完成。Later：Claude 使用两类已发生 run 完整取证、独立代审，再登记业务资格并进行普通成员终验。Not needed：新服务、新路由、模型配置调整、全量评测、业务规则或审批数据迁移。

verdict: C2_READY
