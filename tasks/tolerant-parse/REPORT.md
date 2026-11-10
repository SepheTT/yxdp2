# 判断回答解析容错

已实现：重复 JSON 键同值采纳并留警告，异值仅该项不采纳并走现有补问；basis 多余字段忽略并留警告，来源硬拦保留。MC03844 两页封存回答零调用重放，原未完成 10 项中恢复 8 项，另 2 项确有引用值冲突，进入补问。没有提交、调用模型、写业务库、重启服务或操作两机；交 Claude 审核和提交。

## 范围和根因

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-stamp`。
- 分支：`fix/packet-tolerant-parse`；起点：`09d6506a04e6b9fdab4fe2e4917dafcd940375ca`。
- 原证据：`/Users/ryan/.yxdp2/ppi-small-model-exp/realrun3/REPORT.md` 第 3 节，以及 `incomplete-items.json`、`rejected-items.json`；批量 `c66272f1-0b79-4ed6-80f2-c90e1d019791`，MC03844 子运行 `a33ca9c1-ef40-41b3-87de-874030c98387`。
- 完成条件：格式容错不再牵连正常兄弟项；不放宽来源编号、实送范围、对象、ACL 等检查；原两页零调用重放可核对，旧冻结回放保持原结果，相关回归通过。
- 原因一：`packet_v2_codec.unique_keys` 在整页解码期间遇任意重复键就抛错，外层转成 `packet_invalid_json`，尚未识别逐项身份便丢了整页。
- 原因二：`packet_layered_evidence.evidence` 将 basis 允许字段之外的键直接归为 `invalid_basis_claim`，没有继续核对其有效字段。

## 实现和替用户作的技术决定

1. 判断页使用可保留重复键位置的解码器。值完全相同（递归且区分布尔/数字等类型）时采纳并记 `packet_duplicate_json_key_ignored`；不同值记 `packet_duplicate_json_key_conflict`，该项 `not_adopted/not_checked`，由现有 `repair_targets` 和至多一次补问处理。没有静默选择某个冲突值形成结论。若身份字段本身冲突，丢弃该歧义候选、保留正常兄弟项，并通过缺答覆盖补问。若根 `items` 容器冲突、JSON 语法无效或截断，仍整页失败。
2. 诊断随宿主 submission envelope 传递，不塞进模型回答字段。逐项保存 `parse_diagnostics`；重核和补问历史保留诊断，避免 JSON 落盘丢失 Python 属性后误采纳。原始含重复字段的回答字节仍在既有签名 response checkpoint 内，原始字段内容没有被覆盖。
3. basis 先剔除允许字段外的键，仅在本次核对的临时副本中处理，原 `raw_answer` 保留原字段；记 `basis_extra_fields_ignored`（basis 下标、字段名）。再按原路径检查 ref、role、quote 类型、start/end、实送窗口、对象和 ACL。格式冲突与来源硬错误并存时，来源硬错误仍拒收且不进格式补问。
4. **需要版本隔离。** `_adopt_v2` 会从签名 checkpoint 的原回答重建结果；如果全局换解析器，旧结果确会改变。所以新运行冻结宿主字段 `output_parse_policy=tolerant-output/v1`，加入现有 `packet_spec_hash`、snapshot hash 和 `bound_content`；执行与重放都读冻结字段，basis 校验读同一覆盖快照。字段缺失的历史运行保持旧规则。已发布技能无需重发；同一旧技能今后启动的新运行也会冻结新策略，已经冻结的旧运行继续旧规则。
5. `unique_keys` 原有严格函数保留：其另外两个消费者是材料挑选和叙事整理，不在本次判断页修复范围，未改变其行为。没有新增业务规则、服务、UI、数据库字段或全局模型配置。

共享字段的构造/消费链已核对：`freeze_packet_version` → `bound_content`/逐项覆盖快照 → `_execute_v2_page`/`_adopt_v2` → `qualify/evidence` → `revalidate`/已保存报告校验；来源 manifest、transport、checkpoint 的原有签名与权限检查继续使用原路径。

## 改动文件

| 文件 | 变化 |
| --- | --- |
| `backend/app/services/packet_v2_codec.py` | 判断页重复键容错、逐项诊断、宿主提交封套 |
| `backend/app/services/packet_layered_evidence.py` | basis 多余键警告、冲突进入格式补问、诊断重核与历史保留 |
| `backend/app/services/packet_v2_contract.py` | 解析策略常量和覆盖快照绑定 |
| `backend/app/services/per_check_packet_contract.py` | 新运行冻结解析策略 |
| `backend/app/services/per_check_packet_service.py` | 执行和封存重放读取冻结策略 |
| `backend/tests/unit/test_packet_v2_tolerant_parse.py` | 9 项针对性单测 |
| `backend/tests/unit/test_packet_v2_pg.py` | 2 项真实隔离 PG/签名 checkpoint/补问恢复测试，响应为本地桩 |
| `tasks/tolerant-parse/` | 本报告、只读重放脚本、脱敏结果与验证日志 |

## 验证

测试只使用独立 `packet_tolerant_parse_test`，不与其他执行会话共享测试库；测试默认隔离启动、模拟响应，不调用真实模型。测试导入路径显式指向本 worktree 的 `backend`，仅复用主仓 venv 解释器，未修改主仓。

- 首轮指定相关模块：18 个模块、257 项全部通过（140.657 秒）。
- 新增 PG 集成：2/2 通过（5.319 秒），证明重复同值与多余 basis 字段在签名重建后仍保留警告，冲突只对 1/6 项补问，其他 5 项不改，恢复运行没有额外调用桩。
- 最终针对性测试：9/9 通过（0.895 秒），覆盖同值、异值、兄弟项、重复身份、页容器、类型差异、字段忽略、实送/越界/跨对象/ACL 硬拦、旧策略与保存字节。
- 最终相关回归 **23 个模块、320/320 通过，165.393 秒**，包含上述模块及实际改动 owner 的 v1 合同/执行/输入/病历和表格 PG 消费方。完整模块列表见 `test-modules.txt`，最终结果见 `regression.log`；没有跳过项。数据库连接审计仅出现 `packet_tolerant_parse_test`，测试进程没有非本机网络尝试。
- `git diff --check` 通过。不跑后端全量，不启动业务服务。

可复跑命令（仓库根目录，多个模块通过 xargs 传参）：

    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/packet_tolerant_parse_test
    export TEST_ISOLATION_REPORT_DIR=/private/tmp/packet-tolerant-final-regression-isolation
    export PYTHONPATH="$PWD/backend"
    export PYTHONPYCACHEPREFIX=/private/tmp/packet-tolerant-pycache
    xargs /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest -v < tasks/tolerant-parse/test-modules.txt

## MC03844 封存回答零调用重放

使用业务库只读事务（`default_transaction_read_only=on`，执行时断言为 on）；原响应、请求、delivery 和签名 checkpoint 均从封存记录读取。先用真实 `_adopt_v2` 按原冻结规则重建，对照原封存 items 完全相同；新规则对照只在内存里的覆盖快照添加策略字段。新规则仍使用原请求 manifest、真实来源授权、实送窗口和对象核对，只有父运行生命周期检查沿用先前已完成的旧运行核对，未向数据库伪造新冻结状态。脚本禁止除本地 PG 外的 socket 连接；不保存原始患者材料。

| 页号（0 起算） | 目标项 | 旧采纳 | 新采纳 | 恢复 | 留给现有补问 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | 8 | 0 | 6 | 6 | 2 |
| 8 | 8 | 6 | 8 | 2 | 0 |
| 合计 | 16 | 6 | 14 | 8 | 2 |

**实际证据修正：第 0 页有两项重复 quote 的值不同。** 因此不能宣称该页 8 项全部直接采纳。两项按批准语义留为技术未完成并进入格式补问，其余 6 项已采纳；这 6 项中另有 2 项也包含可忽略的 basis 多余键。第 8 页原来拒收的 2 项现在均采纳，另外 6 项保持采纳。两页新规则均无来源硬失败。

新增恢复 8 项的标签为：正常 5、不适用 2、待人工 1；按平台 `automatic_pairs`（issue/no_concern）口径，新增自动明确结论为 5/8=62.5%，不适用另计 2/8，主动待人工 1/8。若只代入这次解析变化，整例完成度为 66→74/76（97.4%），自动明确结论为 38→43/76（56.6%）；这是冻结回答的解析对照，**不是一次新的模型运行或临床精度测量**，没有写回旧结果。

同一输入重复零调用重放两次，结果文件 SHA256 相同、逐项结论一致率 100%。`replay-results.json` 留有请求/响应哈希、原封存 items 哈希、完整报告哈希、逐项状态及警告码；`repeatability.json` 记录重复验证。旧冻结两页 `_adopt_v2` 重建与原签名结果一致；旧完整报告通过 `validate_saved`，前后哈希不变。

复跑（只读，依赖本机现有封存记录）：

    PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -B tasks/tolerant-parse/replay.py

## 边界、回退与交付

- Now：本次格式容错、现有补问、冻结版本隔离和上述验证。
- Later：2 项冲突回答的真实补问可在今后正常新运行中发生；本次禁止调用模型，未执行。
- Not needed：新提示词、业务规则、模型切换、服务重启、UI、两机部署、旧结果重算或全量评测。
- 未跟踪旧产物 `tasks/snapshot-stamp/`、`tasks/publish-proof-v2/regression.log` 未动。没有 git add/commit/push/merge，提交由 Claude 做；本报告不代替 Claude 的独立审核。
- 回退：尚未提交，Claude 审核前可仅退回本报告列出的本任务文件；合并后可反向提交本补丁。没有数据迁移或业务数据写入需要回滚。保留带容错策略的新运行封存数据时，不应在撤回解析实现后继续将其当作同一策略重放。
- 用量：真实模型调用 0、模型 token 0；本次任务没有可读取的编码会话 token 统计，不编造额度数值。

verdict: TOLERANT_PARSE_READY
