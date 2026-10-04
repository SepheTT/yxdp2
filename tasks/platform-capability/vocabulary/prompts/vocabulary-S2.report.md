# vocabulary S2 实施报告

日期：2026-10-05。范围：已批准方案 §7 的 **S2：医院 scope＋草稿／不可变 release 存储**。**结论：S2 READY；全量不是全绿，相对两轮 main 均无新增失败。**

## 冻结目标与因果链

S1 已有经过审核的公共 seed、纯整格 matcher 和 supply-days 消费者，但没有医院命名空间、草稿发布和数据库 release。若医院别名直接覆盖公共 seed，医院之间会串词；若重建材料时重新读取最新指针，发布又会改变旧运行的材料和 hash。

本片完成条件：两院隔离；只有已确认上传版本的医院且命中管理员审批名称才使用院内词表；draft CAS；原子、幂等、不可覆盖的发布；新运行无需重启取得新指针；旧材料、marker 与冻结处方按旧 release 重建一致；指定 PG 库上的全量与 main 失败集合比较。

Now：两张表、人工名称登记、草稿编辑／校验／发布、公共 seed 幂等导入、宿主一次选择／固定引用和 S1 消费者接收 release。

Later：S3 的 M4/generation、用药清单、material blocks 全链接线和 identity provenance 持久化；S4 的 candidates/occurrences、收集；S5 的管理 API／UI；S6 旧引擎；S7 真实样例。

Not needed：组织管理系统、词项行级数据库、Redis 指针缓存、新服务、模型调用、临床规则或单位换算改造。

## Git 与授权边界

- 工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab`，分支 `feat/terminology-s2`。
- 开工 HEAD 与当时 `origin/main` 都是 `52eec6add34cef6abae4ea5d2cdedd8ac1f7afd5`（S1 #635 已合并）。首轮 main 基线固定此 SHA。
- 测试期间外部把 `origin/main` 更新为 `b5548bcfad422bd7dee2e80904d707fc5a523226`（#636 PPI 引文关联）。已读取完整增量文件清单和重叠文件 diff。它修改模型响应保存／执行及引文协议，S2 修改 release 读取／验证，当前工作树没有被合并或改写。另运行该 SHA 的完整基线，明确区分两轮。
- 最终复核时 `origin/main` 又推进到 `8b7b0cd5f44eaf904650dbb1d00619e2da0598f0`（#637）。已核对增量：仅新增 `scripts/dev/run-with-local-env.sh`，未改 backend 生产／测试文件或 S2 接线。完整对比基线明确冻结在 `52eec6ad` 和 `b5548bcf`，不宣称执行过 `8b7b0cd5` 的第三轮 main 全量；没有调用该读取本地环境的脚本。
- 用户原有未跟踪 `vocabulary-S1.codex.log`、`vocabulary-S2.codex.log`、`vocabulary-S2.prompt.md`、`vocabulary-v1.codex.log` 均保留。没有暂存、提交、推送、部署或重启服务。
- 没有编辑 `.env`、选择真实模型或改 Skill 配置／编译资产。数据库写入仅为指定 `pharmacy_review_vocab_test` 的合成测试和其隔离 schema。测试 fixture 清理自己的临时 schema，不涉及患者业务库。

## 实现与必要性

| 文件 | 本片行为 |
|---|---|
| `backend/app/core/database_pg.py` | metadata 定义两张表；`metadata.create_all` 创建新表；startup 增加 release 不可变函数／触发器及公共 seed 导入，不新增破坏性迁移 |
| `backend/app/services/terminology_store.py` | 宿主存储服务：人工权限、名称映射、draft CAS、有效快照验证、原子发布、幂等导入、固定 ref 解析、上传版本医院选择 |
| `backend/app/services/terminology_vocabulary.py` | `VocabularySnapshot` 附加可选 release/base 引用，仍是不可变纯数据；保留原 seed ref 及 legacy 行为 |
| `backend/app/services/table_prescription_material.py` | 宿主可传 `terminology_snapshot`；与显式 ref 不同则失败；继续由纯 supply-days 计算消费同一快照，无行内 DB 查询 |
| `backend/app/services/table_review_service.py` | 新 PPI 运行无医院身份，选数据库公共 release；有 marker 时只解析 marker 固定 release／seed／legacy；revalidate 校验原 release |
| `backend/tests/unit/test_terminology_vocabulary_s2.py` | 合成两院、权限、来源、CAS／并发、原子性、不可变、发布／重建存储回归 |
| `backend/tests/unit/test_table_review_pg.py` | 增加医院 release 的实际 freeze／marker／处方账本／重建／恢复 PG 回归，回调为合成函数 |
| `backend/tests/unit/test_terminology_vocabulary_s1.py` | S1 离线宿主 fixture 显式提供 seed，避免用空连接测试新的 DB 指针；仍验证历史 seed 和 legacy 重建 |

### 表与不可变边界

`terminology_scopes` 保存 public/hospital、经审批的原医院名与匹配键／审批依据、完整 draft JSON、revision、active_release_id 和更新人／时间。医院名使用 S1 的宽度／大小写／空白规范化键后精确匹配，没有模糊检索、登录组织或 encounter 汇总回退。同一名称键唯一；不新增组织层级或多名称别名系统。

`terminology_releases` 保存 scope、base_public_release_id、schema/matcher version、完整有效 payload、content_hash、draft_hash、发布人／时间。`(scope_id,draft_hash)` 唯一保证同草稿版本幂等；scope 的 active pointer 用 `(scope_id,release_id)` 复合外键，不能指到另一院。

DB BEFORE UPDATE／DELETE 逐行触发器拒绝覆盖／删除 release，BEFORE TRUNCATE 语句触发器拒绝整表清空。服务只提供追加与读取，没有 release 修改／删除接口。停用和回退均通过新草稿发布／移动指针，旧 release 保留。新增 startup 逻辑没有 DROP、删除旧数据或缩减字段／约束的迁移。

### 草稿、来源、发布与幂等

- admin 才能登记医院名称与发布；admin 或非 viewer 且 `is_clinical_reviewer=true` 的既有用户可编辑。用户身份读既有 users 表，不新增角色、能力机制或正式模型建议写入入口。静态种子导入只读取已审核的 S1 文件，不接收外部模型内容。
- 医院 draft 仅允许 `base_public_release_id` 与 aliases；医院不能提交概念、grammar、timing 或计算含义。alias 需要维度、目标概念、原词、人工理由；可显式停用及确认公共别名覆盖。同键重复目标、错误维度／不存在概念、缺来源理由拒绝。
- 官方标准、HL7／发行方明确词义、规范 concept token、参数 grammar 与非固定频次语义受到保护；bid、q24h、必要时、术中、ivgtt 等不能被改成另一个计算概念。公共裸 iv 的歧义只能在本院明确确认 override 后解除；公共仍 ambiguous。上位 route 的院内别名仍 `broader_only`，不会被发布为可计算的 matched 注射途径。
- 编辑和发布均在事务内锁 scope，校验 expected_revision，CAS 更新。编辑成功 revision 加一；过期编辑／发布为 HTTP 409，不写半份状态。
- 发布重新验证固定公共底座与整个 draft，追加完整有效 release，再 CAS 移动 pointer。步骤在同一 savepoint／事务内完成；调用方负责提交。相同 draft hash 重发复用 release ID；当前 pointer 已相同则不再更新审计时间。公共新版不自动 rebase 医院；医院显式选底座并再发布。
- startup 与 `import_public_seed` 均幂等。公共 release 的内容 hash 是规范 JSON 的 SHA-256；原 seed bytes hash 保留在 public draft 的 seed_ref。重复启动／导入不覆盖草稿、不重设已有 pointer；不同 seed 的导入也不自动激活新版公共底座。

### 医院身份与运行固定

`select_for_version(conn, version_id)` 查询该上传版本的 `encounter_identity_confirmations`，只读人工确认的 hospital。保留 confirmation IDs、原医院名、选择原因供后续宿主持久化；S2 没有迁移病历事实 generation。

确认缺失、空医院、未登记名称、未发布医院、多条确认矛盾、无人工依据的 manual 或不合法来源引用均只选公共 release。追加上传时忽略旧 `encounters.hospital`；不能从 `source`、患者编号、上传者组织或 PPI 文件名推断医院。PPI 没有上述 identity 链，因此现有 PPI host 默认公共；具备已确认医院来源的宿主可把服务返回 snapshot 传给纯材料 builder／supply-days。

新运行每次查询 active pointer，没有“医院→当前版本”的永久缓存。freeze 把 ref 放入 material／marker／每张 frozen prescription，ref 纳入材料 hash；恢复按 release_id、scope、base、schema/matcher、hash 精确解析，不回落到当前词表。S1 已保存 seed 与 legacy marker 继续用原路径；未知 hash／缺失 release／未知版本为可见失败。

## 已执行验证

测试均通过既有 `tests.support.test_env`：忽略本地 `.env`、mock 模型、清理 API 凭据、隔离 storage 和 Redis、限制 loopback，并验证测试 PG DSN。测试写入合成数据，不是生产数据库只读检查；没有浏览器或真实模型验收声明。

定向命令从当前 `backend/` 执行，使用工作树 `.venv/bin/python`、`PYTHONPATH=.:..`、`PYTHONPYCACHEPREFIX=/private/tmp/vocabulary-s2-pycache` 及指定 `TEST_PG_DSN`：

```bash
.venv/bin/python -m unittest \
  tests.unit.test_terminology_vocabulary_s2 \
  tests.unit.test_terminology_vocabulary_s1 \
  tests.unit.test_ppi_review_s1s2 \
  tests.unit.test_ppi_review_s3s4 \
  tests.unit.test_table_review_pg -v
```

最终定向：**118 项全部通过，4.800s**；本片新增 **21 项**（S2 存储 20 项＋医院冻结账本 1 项）。首轮 114 项时，两项 S1 离线 fixture 因空 conn 不能读新指针而报错，已修正 fixture 并完整重跑；不把该首轮写成通过。

| 风险 | 实际验证 |
|---|---|
| seed／代码／hash | 重复导入与重复 startup 幂等；公共 scope 未改变；前导零 `01` 保存；规范 hash 一致 |
| 医院隔离 | 同原词“院频”：甲 bid、乙 tid；甲新版 qd 不改变乙或公共；unknown-source 仅公共 |
| 来源误选 | 同 encounter 的两个上传版本分别确认甲／乙，汇总医院仍甲但乙上传选乙；空／未知／矛盾／缺 manual 依据／坏确认 JSON／错误 source 字段只公共 |
| 草稿提前生效 | 已人工编辑但未 publish 的医院 pointer 为空，来源匹配仍公共且院内词无法计算 |
| 编辑／发布并发 | 两连接同时编辑一胜一 409；两连接同时发布相同 draft 得同 ID、只一条 release／pointer；同 hash 后续 revision 重发仍同 ID |
| 原子失败 | DB 人工故障触发器在 insert 后、pointer 写入时抛错；release 插入和 pointer 均回滚，无半发布 |
| 真不可变／防串 scope | 直接 SQL UPDATE、DELETE、TRUNCATE 被 DB 拒绝；给乙 pointer 指甲 release 被复合 FK 拒绝 |
| 改义／上位 | 标准与 grammar／q24h／非固定／ivgtt 改义失败；裸 iv 需明确人工局部约定；上位 route 仍 broader_only 且容器供药 gap |
| 停用／公共升级 | 停用只改变新 release；旧 release 仍 matched。合成公共 v2 导入不自动激活，显式公共升级也不改旧院内快照；显式医院 rebase 才看到新词 |
| 不重启／旧材料 | 同一进程发布甲新版；下一连接的新选择供药 14 天，旧 release 仍 7 天；旧整份 material JSON/hash 一致，真实 marker／账本重建与合成 callback 恢复成功 |
| 固定引用失败 | missing release、错 hash／scope／matcher、snapshot/ref 冲突失败；没有回落最新公共／医院版本 |
| 权限 | viewer／普通 member 不能编辑；clinical reviewer 可编辑但不能管理名称／发布；未知“model-suggestion”身份不能写正式草稿／发布 |

### 完整后端套件与 main 比较

每轮均从各自 checkout 的 `backend/` 运行，相同 venv、相同指定 DSN、相同 discover 参数。main 使用独立临时 Git clone，保留 Git 元数据；不切换用户工作树。两条 full suite 不同时使用测试库运行。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test \
TEST_ISOLATION_REPORT_DIR=<该轮证据目录> \
PYTHONPATH=<该checkout>/backend:<该checkout> \
PYTHONPYCACHEPREFIX=/private/tmp/vocabulary-s2-pycache \
<工作树>/backend/.venv/bin/python -m unittest discover -s tests -t . -p 'test_*.py' -v
```

| 代码 | 项数 | failures | errors | skipped | 时间 |
|---|---:|---:|---:|---:|---:|
| 开工 main `52eec6ad` | 11858 | 96 | 130 | 66 | 346.036s |
| S2 最终代码（同 HEAD＋本片未提交 diff） | 11879 | 96 | 130 | 66 | 330.665s |
| 更新后 main `b5548bcf` | 11872 | 96 | 130 | 66 | 330.791s |

按 unittest 正式错误段首行提取 `(ERROR/FAIL, 完整测试标识)`，不会把测试期间故意打印的 CLI ERROR 算成套件失败。开工 main 与最终 S2 的 **226 条失败／错误集合完全相同**：新增 0、只在基线出现 0。项数多出的 21 项恰为本片新增用例，全部通过。全量套件原有失败没有被修复，不能宣称全量全绿；330/346 秒也不是产品性能改善证明。

更新后 main 对比：同样 **新增 0、只在 main 出现 0**，226 条失败／错误标识集合完全相同。#636 为 main 增加了 14 项测试（11872−11858），它们在更新后的 main 中执行；当前 S2 工作树没有合并 #636，不把这 14 项称为当前 S2 已执行的用例。S2 的 21 项增量由当前全量和定向证据单独证明。

既有失败包含未提供的 local-only fixtures／seed 模板、旧测试 mock 仍引用已删除的 `choose_retrieval_path`，以及部分药师材料 fixture 默认写到沙箱不可写的 `~/.yxdp2/pharmacist-review`。相同测试条件下三轮均出现；未修改这些测试或申请扩大文件权限。失败集合比较按标识，不要求包含 checkout 路径、随机临时名、UUID／对象地址的异常全文相同。

日志 SHA-256：

- 开工 main：`8fb7c61bb073ce65d722e925a3206a478f240c6b61aa5344a90a3af04dbc1e41`。
- 最终 S2：`95cfb98bc8805d48cf70c6636750dd306d2a7ed2415d6eadb1ebd43d1cbff46c`。
- 更新后 main：`6513c438cb5386e4cd668d2109329bba3c267f60662b9d88ab285ec22b078d6d`。

隔离记录：首轮 main 5421、最终 S2 5503、最终定向 425 条连接记录，数据库名称都只有 `pharmacy_review_vocab_test`；三轮非 loopback／被禁应用端口拦截记录均 0。更新后 main 的记录：5450 条连接记录，数据库仍只有 `pharmacy_review_vocab_test`，拦截记录 0 条。

全量开始前固定的 8 个实现／测试文件 hash 在测试结束后复核一致；`git diff --check` 通过，index 没有暂存。HEAD 保持开工 SHA；没有为外部 #636 擅自改写实现基线。

证据目录：`/private/tmp/vocabulary-s2-evidence/`。首轮 main `main.full.log`；最终 S2 `final.full.log`；更新后 main `main-latest.full.log`；定向 `final-targeted.log`；逐测试失败比较 `full-comparison.json`；代码冻结 hash `final-files.json`；各轮隔离日志在 `main-isolation/`、`final-isolation/`、`main-latest-isolation/`、`final-targeted-isolation/`。不将完整日志、原患者资料或外部标准全文搬入仓库。

## 完成边界

S2 提供正式的存储与宿主入口；没有新增管理 UI／API 或后台收集，不宣称病历 M4／L7／旧临床引擎已接通医院词表。未运行真实样例、模型或真实患者重处理。后续依计划逐片实施；本片到完成条件即停止。

**READY：S2 完成。**两院隔离、人工来源选择、CAS、并发／原子／幂等发布、DB 不可变、公共底座固定、新运行可见与旧运行重建均有合成 PG 验证。全量与两轮 main 相比无新增失败／错误，但保留既有 226 条问题；不将本片扩大为全量旧问题修复。未提交代码。
