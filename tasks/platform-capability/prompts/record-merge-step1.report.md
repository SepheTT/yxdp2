# 病历并入通用文档读取：第 1 步交付报告

**READY：第 1 步工程交付完成。** 临床检查尚未真实复跑，不能据此宣称临床可用。

## 冻结目标与范围

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordm1`。
- 分支：`feat/record-merge-step1`；基线及交付 HEAD：`e6b0395d5871ed139cb87cdde5dea34cc1b9f367`。未 commit/push。
- 用户已确认第 1–3 步方向，本任务仅实施第 1 步。按给定方案第 2、3、6 节及验收对照表执行；已读优先开发文档、架构规范、skill 创建协议及能力来源索引，不再重复请求已取得的接线批准。
- 完成条件：新精确版本可以用现有 Python 工具循环的目录、搜索、读节及续读读取冻结病历；身份 owner 保持病历域；跨身份、权限撤回、作废及内容变化拒绝；旧版本不升级。离线测试、平台验收、仓库根全量零失败/错误，最后删除两个测试库。
- 原因链：通用读节原来只接受 KB canonical projection；病历已经具有运行冻结绑定、物理页/单元和可验证的域回执，却只能通过专用工具读取。本次只增加数据适配与旧消费桥接，不把病历伪装成 KB，也不改读取底座。

判断硬边界是运行/版本/权限/原文定位与角色资格。临床合理性与严重问题检出为 N/A：未调用真实模型、未由药师核验。本次固定的业务对照就是用户提供的 `record-merge-acceptance-reference-2026-10-08.md`，不将旧 issues 数量当金标。

## 实现与责任边界

1. `tool_runtime/bound_record_reader.py` 为病历薄适配。每次目录、读取及续读通过 `patient_record_run_context.revalidate` 复核宿主冻结的 run/user/encounter/version、文件/解析/页清单、权限与作废状态；发布前再次复核。病历目录仍取冻结 `directory`，不跟随新 structure/generation 指针。
2. 复用 `search_skill_kb` 与 `read_skill_kb_section`，没有新工具名称。新版本显式 `source_kind=record` 才走对象适配；默认仍读绑定规范资料。搜索只导航。没有绑定指南时病历仍可搜索，规范搜索保持关闭，不回落全库。
3. `read_skill_kb_section(operation=directory)` 提供 documents → sections → pages → units 四层目录，`total / next_cursor / complete` 分页。病历文书用 `record_document_id`，页号是物理 `page_no`，单元用原 `unit_id`。规范资料也能通过同一目录操作导航。目录不产生 `source_ref` 或 Evidence Token，`citation_eligible=false`。
4. 文书读取严格选择冻结 `unit_ids` 与页范围，缺失单元明确拒绝；没有完整可靠结构时 `reading_mode=physical_pages`，章节目录为空，但物理页目录/读取可用。按原文顺序、绝对字符区间续读；cursor 只属当前工具实例的精确运行，不能跨实例/运行复用，已消费 cursor 不可重放。
5. 读取保留物理页、unit、原页 PNG 链接、坐标、质量限制及已交付完整表格行和单元格。整表 `raw_structure` 不随局部窗口泄露。病历来源由宿主标记 `source_role=object`；不伪造 `projection_id`，不复制进公共 KB，不铸造 KB 回执。
6. 保持旧 `patient_record_qa_evidence` 登记及旧报告验证/出口。`skill_input` 仅做必要桥接：新名字返回的病历 items 仍由原 actual-send observer 交给原 DeliverySet；通用 results 不进入规范资料内容集合。DeliverySet、HostReceiptRegistry、结果验证主体和共同出口均未改造。报告只按新版本标记读取合同，schema 与审核责任不变。
7. `templates.normalize_material_config` 保存时保留显式新标记；未显式启用的新版本仍取原默认 `skill_loop_v1`。旧 `skill_loop_v1` 及更早版本的工具 schema/分支不升级。既有说明书身份读取能力为新合同保持可用。

现场复用依据：`deep_agent_tool_runtime_service._build_tool_runtime_tool_set`、通用读节 builder、病历 tool catalog、run_context/access、structure_storage、medication service/tool 与 `general_task_service.build_skill_version_snapshot`。runtime allowlist 及 publish gate owner 保持原样；已检查仓库 package/template 库存，不新建医学 package、规则资产或 skill。在线服务的代码 SHA、API readiness 与部署可用性未验证，本任务没有重启或部署。

## 新版本如何启用（供 Claude 真实复跑）

从固定基线版本 `f0f88c90-baaa-42c7-84ad-582da74d57c4` 复制业务说明、输入/输出 schema、material_plan 与三份绑定资料，**新建未发布测试版本**，不要原位更新基线或已发布版本。通过现有 `POST /api/v1/skills/{skill_id}/versions` 的创建 payload 保存：

```json
{
  "skill_config": {
    "record_reading_contract": "bound_document_v1"
  }
}
```

上面只展示新增字段；其余原配置必须一并保留。主轨仍为 `runtime_adapter=deep_agent`、`execution_protocol=tool_runtime_v1`，输入仍是 encounter 精确版本。保存后确认返回版本的 `skill_config_json` 中仍为 `bound_document_v1`，以及启动快照 `_material_plan_snapshot.record_reading_contract` 同值。工具由宿主自动加入，不要求用户另选病历模式。

调用示例：

```json
{"operation":"directory","source_kind":"record","level":"documents"}
{"operation":"directory","source_kind":"record","level":"sections","cursor":0,"page_size":10}
{"operation":"directory","source_kind":"record","level":"pages","record_document_id":"目录返回的文书ID","page_size":10}
{"operation":"directory","source_kind":"record","level":"units","page_no":1,"record_document_id":"目录返回的文书ID"}
{"source_kind":"record","record_document_id":"目录返回的文书ID","max_chars":12000}
{"source_kind":"record","page_no":1,"unit_id":"目录返回的unit_id","max_chars":12000}
{"source_kind":"record","continuation":"上次返回的continuation","max_chars":12000}
```

以上均调用 `read_skill_kb_section`。续读只传 `source_kind / continuation / max_chars`，不混入其他定位。`search_skill_kb` 可传 `source_kind=record, query, cursor, page_size`；默认不传 source_kind 则仍搜规范资料。对象来源只放旧报告 `facts.record_refs`，不可放 `issues.basis_refs`。

Claude 后续需在包含本次代码的运行环境，新建测试版本并分别用 s1/s4 固定病历版本真实复跑。本任务未创建版本、未改发布状态、未启动真实 run；第 2 步的交付/预取/预算合并和第 3 步的逐项结果合同仍待实施。

## s1/s4 冻结结构离线统计

业务库连接第一条语句均为 `SET default_transaction_read_only=on`，随后使用 `REPEATABLE READ READ ONLY`，只 SELECT 与读取原 artifact，不调用会登记来源的业务工具。

| 指标 | s1 | s4 |
|---|---:|---:|
| 基线 run | `d78372a5-aa05-4e08-9396-e5d446129925` | `4cdf494f-ee61-403a-b8b4-aeebd322e01c` |
| 精确病历版本 | `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` | `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` |
| 冻结文书目录 | **34** | **51** |
| 目录重复 | 0 | 0 |
| 物理页 | 49 | 80 |
| 物理存储单元（所有表示） | 2,963 | 4,716 |
| 物理存储表格单元 | 100 | 113 |
| 冻结文书选中/唯一单元 | 1,408 / 1,408 | 2,641 / 2,641 |
| 文书单元找不到物理 owner | 0 | 0 |
| 物理页读取错误 | 0 | 0 |
| 离线文书读取回放调用 / 其中续读 | 191 / 157 | 355 / 304 |
| 离线回放结果窗口 | 1,408 | 2,641 |
| 离线回放实际交付字符 | 46,625 | 69,862 |
| 回放漏单元 / 多出单元 / 正文差异 | 0 / 0 / 0 | 0 / 0 / 0 |
| 回放结束未消费 cursor | 0 | 0 |
| 用药导航对象 / 基线台账对象 | **21 / 21** | **8 / 8** |
| entry_id 集合差异（新增 / 移除） | **0 / 0** | **0 / 0** |

冻结结构是已选择的文书读取单元，不等于所有物理存储表示；物理目录保留其他表示的导航入口，两类分母不混用。用药投影仍为 `medication_projection/6`，同一冻结术语 release，未发生代次变化。

读取回放在内存中使用只读取得的冻结结构及 hash 校验后的物理页，调用实际 adapter 的文书选择、窗口与 cursor 实现；**QA/回执登记使用 mock，未写业务库**。逐单元核对完整文本与窗口连续性。191/355 是离线遍历调用数，不是真实模型工具调用数，不证明现有循环预算内已完成临床检查。统计仅保存数量与身份，不保存患者正文。

## 验证记录

新增 `backend/tests/unit/test_bound_record_reader.py`，覆盖真实域身份校验、跨 run/encounter/version/页/单元负例、权限撤回/作废/内容变化、目录无漏无重、续读及消费 cursor、结构缺口回退、表格物理定位和局部读取不泄露后文、旧 schema/默认版本兼容，以及真实隔离 PostgreSQL 中的工具注册与原回执验证。已登记在 `scripts/acceptance/offline_manifest.json`。

平台离线验收最终：**467 项，失败 0，错误 0，跳过 0，通过**（59.323 秒）。首次验收发现新搜索 wrapper 重复传入 `citation_eligible`，修复后重新执行；收尾另修正表格续读的 `context_supplied`，防止未交付表头却声称上下文已提供，并保留文书 ID 到域回执，再次按完整命令执行。以上为最终代码结果。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm1_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根最终全量：**13,221 项，失败 0、错误 0，跳过 114，通过**（598.853 秒）。首轮也为 13,221 项、零失败/错误（607.136 秒）；由于最后的表格元数据修正发生在首轮启动后，最终代码已复用 `recordm1_full_test` 按同命令重新完整验证。

114 项未执行，原因是现有 opt-in 集成开关、未交付的历史/外部真实夹具、退役路径，以及本环境不可用的 OS 进程元数据、Docker/Node 投影；未为本任务新增跳过。它们不计为验证通过的路径。平台必跑套件没有跳过。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm1_full_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordm1/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

测试进程由 `tests.support.test_env` 在 app 导入前隔离，忽略 `.env`、mock 模型并阻断非本机网络/业务 Redis/Qdrant，使用私有 Redis。最终平台/全量连接审计的数据库名称集合分别只有 `recordm1_acc_test` / `recordm1_full_test`。两个测试进程均已正常结束。

已执行 `DROP DATABASE recordm1_acc_test` 与 `DROP DATABASE recordm1_full_test`，维护库 `pg_database` 查询确认两者均不存在。受测 8 个代码/测试/manifest 文件的 SHA-256 与最终全量启动后的冻结哈希全部一致，没有并发漂移。`git diff --check` 已通过。详细过程日志位于 `/tmp/recordm1-platform-final.log`、`/tmp/recordm1-full-final.log`；报告中的计数及状态来自实际执行结果。

## 保留项与未实施项

- Now：本步代码、离线验证与新版本启用说明；未修改用户已有 `.codex-out/` 和两份输入文档。
- Later：按已确认第 2、3 步实施共享交付/预取/预算与逐项合同；真实 s1/s4 复跑、药师核对、版本发布及部署另行执行。
- Not needed：新服务/数据库迁移/公共病历 KB/伪 projection/新模型路由/重解析/旧发布版本改写。
- 本轮真实模型调用 0；业务库写入 0；未重启服务、未 commit/push、未读取/打印 `.env`，未使用或配置禁用模型。
