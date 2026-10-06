# 病历用药类别确认稳定性修复（Claude 评审修订）

## 目标与根因

目标：宿主未分类的药行，模型已明确类别并明确不属于本次需求时，稳定输出 `not_applicable`，不因类别词表缺项落到 `not_checked/partial`；需求范围内药物不被模型的 `no` 误排，已形成的临床判断保留，旧格式回放不变。

原始 A/B 输出每轮 60 个药，宿主均为 18 个范围外、42 个未分类。模型把“药物类别认识”与“是否人工确认”混在药级 verdict 中，造成碳酸钙、泰它西普的 verdict 波动。上一轮新增结构化分类后，仍要求每个类别映射到有限词表才允许范围外豁免，导致利尿剂、镇痛药、生物制剂等被稳定留在未检查。这处映射前提就是本次修订的根因。

本次仅修订宿主报告运行时契约、提示与类别决策，不创建或接线 Skill，不改类别资产、批量流程、病历事实层或 PPI。不调用真实生成模型，不读取 `.env`，不使用或配置 MiniMax，不 commit/push。

## 修订后的契约与决策

```json
{"drug_classification":{"status":"known","classes":["利尿剂"],"in_requirement":"no"}}
{"drug_classification":{"status":"known","classes":["头孢菌素类"],"in_requirement":"yes"}}
{"drug_classification":{"status":"unknown","classes":[]}}
```

- 药行提示直接使用宿主 `scope_screen.requirement`，例如“本药是否属于抗菌药物？”，known 时回答 `yes/no`。类别自由填写，23 类词表仅供交叉校验。unknown 时省略该字段或填 `unknown`。
- 先检查已有 `relation()`、类别父子关系及需求的现有同义词。任一类别命中范围内，就强制正常检查，忽略 `no`；另一类别无法映射也不影响这一保护。包括 literal 需求原名匹配。结构化行的正向范围判断也不会被宿主原范围外筛查覆盖。
- 宿主未分类时，known 且 `no` → `not_applicable/category_code=outside_requirement`，不要求类别映射。reason 写模型类别，审计保留原理由、需求/hash、直接回答以及 `pharmacist_review_required=true`。
- `yes` → 正常检查；误填整药不适用或人工确认时撤销该豁免。未交付正常结论仍为 `not_checked`，不凭分类生成“已查”。
- 真正 unknown → `class_confirmation_required`；宿主已确认范围内时仍走正常检查。原宿主已确认范围外的结论，在没有正向范围判断或已有临床判断时继续使用原资产规则。
- 已有 `dimensions.checked/issue:*` 或药级 issue 不被新的范围判断删除，继续原临床汇总与证据门。
- 没有 `drug_classification` 的旧格式完全保留原逻辑；上一轮格式有 classification 但缺 `in_requirement` 时保留原映射逻辑。字段非法则契约拒绝，不回退到理由推断。
- JSON Schema 仅约束字段类型，`in_requirement` 为可选字段；语义取值仍由宿主校验。L7 已有新字段白名单整对象保留机制继续使用，无需再次修改 L7。

## 抗菌子类资产核对

核对了 `material_blocks/scope.py` 的 `LABELS/PARENTS/HEADINGS`、临床 `drug_classes.json/drug_master.json`、Linearrag `drug_names.txt/drug_aliases.txt` 和 `material_blocks/label_catalog.py`。

| 类别名称 | 现有可复用的子类到 antibiotics 关系或类别词根 |
|---|---|
| 头孢菌素类、青霉素类、碳青霉烯、喹诺酮、大环内酯、氨基糖苷、硝基咪唑 | 未找到 |

资产中有具体抗菌药名和 `antibiotic_hp → antibiotics` 关系，但药名覆盖不能推导任意类别词根。`label_catalog` 负责说明书产品匹配，不提供药理类别关系。未从药名造词根，也未新增词典。

因此这七种子类的自由名称，在现有资产中不能触发额外交叉保护：`in_requirement=yes` 正常检查；`no` 则按模型明确范围外处理、保留药师复核。尤其 `classes=["头孢菌素类"], no` 当前会不适用，这是遵守本次明确规则的已知资产缺口；若 classes 同时包含“抗菌药物/抗生素”等现有同义词，则忽略 no。没有直接回答的上一轮子类格式仍为待检查。

## 验证与证据

新增回归先跑红灯：46 项，44 个错误（上一轮契约拒绝 `in_requirement`，含 subTest）。随后相关回归 129 项通过，0 failures/errors/skips，22.172 秒。一次新增 issue 测试错误使用了不合法 `issue:Q1`，已改为带真实 fixture 问题的 `issue:I1`，没有改变生产 issue 规则或弱化保留断言。

测试涵盖自由类别 no、抗菌映射和混合类别覆盖 no、七种未映射子类 yes/no、literal 需求交叉保护、yes 正常维度保留、checked/issue 保留、unknown、旧格式、strict gate/L7、字段取值、Schema 可选性，以及模型收到实际需求问句。

脱敏 fixture 的原始药名、verdict、理由未改；另附合成的 `revision_classification/revision_verdict`。泰它西普改用“生物制剂”、碳酸钙改用“矿物质补充剂”，均直接回答 no。这些字段是测试输入，不能宣称为原模型生成；B 痰热清原理由没有明确类别，本次合成中成药仅用于规则验证。

两份完整 60 药行离线重放结果：

| 1223249 输入 | 旧格式重放：不适用 / 人工确认 | 四个目标药补入结构化字段：不适用 / 人工确认 |
|---|---|---|
| A | 59 / 1 | 59 / 1 |
| B | 56 / 4 | 59 / 1 |

两种模式均 `analysis_completion=completed`，未把目标药转换成 not_checked。原始输入 SHA-256 与结果在 `.codex-out/scope-class-r2/replay.json`。此次并未为其余药行合成类别，更没有宣称模型实际认识全部 42 个宿主未分类药。

**最终全量后端：12,800 项，0 failures、0 errors、114 skipped（实际执行 12,686 项），532.667 秒，退出码 0。** 从仓库根、专用新建空库 `scope_class_r2_full_20261006_test` 完整执行。最终 8 个实现/测试文件及 A/B 原始输入在全量前后 hash 完全一致，HEAD 未变。证据见 `.codex-out/scope-class-r2/verification.json`、`manifest-before.json/manifest-after.json` 与 `full-backend.log`。

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/scope_class_r2_full_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/scope-class-r2/full-isolation" \
TMPDIR="$PWD/.codex-out/scope-class-r2/tmp" \
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache \
backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

测试 bootstrap 跳过 `.env`，启用 mock，限制 PostgreSQL 到 loopback `_test` 库、使用私有 Redis，阻断应用 Redis/Qdrant 与外联。连接日志仅包含本次全量专用库，外联尝试 0。两个库仅供本次任务，已在所有进程结束后删除，`pg_database` 复核残留数 0；`git diff --check` 通过。原全量启动曾因命令中测试 DSN 密码重复导致认证失败，纠正后在同一专用空库重新完整执行；该失败不算测试验收结果。

## 文件与限制

本次在上一轮基础上修订：

- `backend/app/services/material_blocks/scope.py`：直接需求判断、正向类别交叉校验、审计。
- `backend/app/services/material_blocks/assembly.py`：使用实际需求的人话问句。
- `backend/app/services/material_blocks/runtime.py`：提示增加直接回答。
- `backend/app/services/patient_record_result_contract.py`：提示、Schema 与兼容字段校验。
- `backend/tests/unit/test_material_scope_ledger.py`：新增正反例并更新回放断言。
- `backend/tests/fixtures/scope_class_stability_rows.json`：新增合成分类与预期。
- 本报告。

上一轮的 `l7_report.py`、`test_material_large_record_batches.py` 未提交实现继续保留，本次没有再改。没有真实模型复验，未证明实际模型每次填写新字段或其类别认识正确；模型范围外结论保留药师复核。现有子类资产缺口如上。运行中应用服务未切换到本 worktree。

最终结论：**READY**。本次授权的离线修订与全量验证已完成。
