# 病历检查并入通用文档读取工具：第 3 步实施报告

状态：READY（第 3 步工程实施及指定离线验收完成；真实临床 s1/s4 复跑未执行）。

## 目标与边界

分支 `feat/record-merge-step3`，基线 `ea3bea8d2da9c0ff53ac2940297d7e0eaa2ed3e2`。本次完成设计的三批内容：逐项合同/累计、唯一资格出口/消费接线、离线验收。完成条件是冻结对象集合 × 明确检查项，单项格式/引文错误不能删除其他项或整项问题提示，各消费者使用相同宿主结果并验封，指定离线及全量测试零失败/错误。

根因：旧报告的 facts → issue 整条资格链，使一个事实格式错误能消灭问题或范围结论。新版本直接提交独立对象检查项；宿主只降级该项，保留原判断、有效引用和缺口，不再走旧整份事实/问题报告验证链。

未创建业务 skill 版本、未改已发布版本、未调用真实模型、未重启服务、未写业务库、未 commit/push。旧格式继续原读取/执行/导出路径；本步骤不迁移全部 workflow 默认引用。`.codex-out/` 原有未跟踪内容未动。

## 实际接口与实施

- 显式 marker `skill_config.record_reading_contract=bound_document_items_v1`；结果 `schema_version=check_items/v1`，仍是 `kind=patient_record_report`。保存与运行前检查 marker/schema 对齐、唯一检查键、角色声明、对象集合；不猜测检查项。
- 沿用第 1/2 步 `BoundDocumentInput`、共享 `HostReceiptRegistry`、`DocumentDelivery` 及真实发送窗口；不新增 reader、工具或平台注册协议。对象来自已枚举完成的 `delivery.expected`，冻结 entry_id、名称、order/discharge 来源、位置和 generation/structure/parse/terminology 身份。上限 100 检查项、10,000 组合；枚举未完成先阻断。
- 扩展现有 `TableRowAccumulator` 与 `append_table_rows`，固定六列 `object_id,check_id,conclusion_code,conclusion,reason,recommendation`；cells 全字符串，`basis[]` 与 cells 并列。分批回执包含 saved_rows、接受/拒绝/重放组合；完全相同重放幂等，冲突保留首项并降为需人工。模型最后只输出 `{"complete":true}`。
- `evidence_floor_service.qualify_item` 是唯一单项资格判断。角色由宿主回执映射为 object_original/reference_original，引用只限本次实际发送的窗口。复用已有引文及字面断言 helper；增加数值边界、否定词保护。字面核验不宣称医学蕴含已验证；未关联本项的模型计算不能当宿主计算依据。
- 好引用保留；坏引用局部拒绝。缺角色/字面断言不支持时，仅该项 manual_required，并保留 proposed_conclusion/code。编造 ref 局部拒绝；真实跨 run/版本、撤权、作废、窗口 hash/快照身份变化终止运行，已接受项只进故障审计，不能发布为有效报告。
- `common_result_exit.submit_result` 唯一收尾：补齐剩余项、按 resolved 算 complete/partial/not_completed、保留停止原因、固定 pending_pharmacist_review、生成确定性正文与 seal。所有未检查不算完成；零对象明确“无对象”。取消保留 cancelled。预算、输出截断或执行中断保留已完整提交项。本步骤不承诺进程崩溃后逐批恢复。
- 新 detail、批次投影、table/workflow 子结果采用、发布试跑证明强制验 seal、精确 run/version 和持久化原输入；不重匹配历史原文。父流程更严的明确 check_id/角色要求只追加组合层缺口，子报告及 completion 不改。父结果另封存。
- 单份 `CheckItemsReport`、批次摘要和 XLSX 展示/导出相同 items、两种依据状态、原判断、补缺与人工原因。药数和组合数分开；全 N/A 独立展示。XLSX 包含逐项明细、原文依据、检查状态，长引文分段保全并沿用公式防护。原页/补充资料继续既有 ACL；单份产物下载已有 `object_access_policy → bound_run_read_access` 覆盖绑定和补充资料撤权，无需重复加一个权限 owner。
- 发布门识别新合同、coverage、seal、输入、完成状态，not_completed 拒绝；partial 只能进入原有人工批准路径。真实模型审计和管理员事实核对要求保留，没有把合成证明当真实试跑。

主要 owner：新增 `check_items_contract.py`；扩展 `structured_table_result_service.py`、`evidence_floor_service.py`、`common_result_exit_service.py`；运行接线 `deep_agent_tool_runtime_service.py`、`general_task_service.py`；消费接线 detail/batch/table/workflow/export/publish 原 owner。没有新增独立资格链。

## 新测试与验收证据

新增 `backend/tests/unit/test_check_items_contract.py` 并登记 `scripts/acceptance/offline_manifest.json` 的“病历逐项合同与唯一依据出口”。包含设计 T01–T19，以及真实 mock 工具循环、保存/详情/导出、取消/身份作废、输入篡改、父角色要求、缺 floor/seal 的 table 采用、作用域撤权和长引文无损导出。真实循环是本机隔离 PG + mock 模型，不是真实临床复跑。

T14 使用合成 21 对象全范围排除与 8 对象混合合格/人工状态；T08/T10 验证坏对象引用只降本项、规范引用仍保留。旧病历事实、报告、supplement、table、workflow、batch 和发布门由平台/全量原回归覆盖。

最终平台离线验收：567 项，失败 0、错误 0、跳过 0，72.373 秒，exit 0；其中新合同组 33 项。受影响合同/旧 floor/table 的定向检查实际执行 90 项，零失败/错误；以包含最终补充审计的 567 项平台验收为最终依据。根目录全量：13,321 项，失败 0、错误 0，跳过 114，606.065 秒，exit 0。跳过不计作通过，原因包括缺少仓库外真实证据、显式 opt-in 的集成检查、已退役协议以及 OS/Docker/Node 环境条件；具体 114 条原因保留在全量日志。日志仅在 `/tmp/recordm3-{platform,full,front,tsc,affected}-final.log`；不提交测试病历/业务数据。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm3_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm3_full_test \
PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

前端在 `frontend/` 用既有 tsx 执行以下五文件，全部通过；`node_modules/.bin/tsc --noEmit --incremental false` exit 0：

- `PatientRecordReport.items.dom.test.tsx`
- `PatientRecordReport.notes.dom.test.tsx`
- `PatientRecordReport.classConfirmation.dom.test.tsx`
- `PatientRecordRun.dom.test.tsx`
- `BatchCheckSummary.dom.test.tsx`

本 worktree 无依赖目录，使用忽略的 `frontend/node_modules` 符号链接指向主 checkout 已安装依赖；没有安装/修改依赖。没有浏览器实测声明。最终测试代码的 30 文件 SHA256 冻结在 `/tmp/recordm3-tested-hashes.json`，结束再核对漂移。

## 业务库只读核对

直接 psycopg 连接 `pharmacy_review`，连接后的第一条 SQL 是 `SET default_transaction_read_only=on`，随后 SHOW 确认 on，所有查询只 SELECT；不导出患者正文。

skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c` 当前：

| version | published | marker |
|---|---:|---|
| fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516 | 是 | 无 |
| f0f88c90-baaa-42c7-84ad-582da74d57c4 | 否 | skill_loop_v1 |
| bf5d7eac-a532-4f0f-8fd6-24c0ad575862 | 否 | bound_document_v1 |

旧基线 s1 run `d78372a5-aa05-4e08-9396-e5d446129925`：success、21 ledger、not_completed；s4 run `4cdf494f-ee61-403a-b8b4-aeebd322e01c`：success、8 ledger、partial。两者仍 pending_pharmacist_review。success 不等于检查完成。

s1 绑定 generation `1cdcf1fc0a884809bb52a8bf079a8df5`、structure `b6029df582214767a2a8f60aef67fa10`、parse `6d93a2b6-a3bc-4ef4-8091-4b3be612853c`；s4 generation `295918b1dd7c4d90b5cb625d914ef711`、structure `ca32a3eca46845eab672704755321fde`、parse `21a092e6-6d0b-4266-8ccb-52ad28538e81`。术语 release 均 `34ca596d-d599-5c80-8bbc-6f67cab8866b`，whole-cell/v1。新运行必须重新核对当前代次，不能拿旧快照强行沿用。

三份规范 doc_id 均 enabled、specific_skill、reference：`26725c22-5e95-4d79-b1ec-5b071ecf6d58`、`3c5ba92b-8d35-4fab-a53c-bfec1e42d687`、`aca10e4e-a985-4f80-b899-b015fc591d19`。这些是文档 ID，不是 skill_kb_bindings.binding_id。

## Claude 新建测试版本与真实复跑

先将本实现置于用户授权的测试服务环境；本次没有重启、提交或发布，当前运行服务是否装载本代码未验证。通过现有 `POST /api/v1/skills/{skill_id}/versions` 新建未发布测试版本，保留原 skill 逻辑、encounter input schema、material_plan 与三份 reference 绑定、deep_agent/tool_runtime_v1 路由；不要修改旧已发布版本。将以下字段合入完整新建 payload：

```json
{
  "skill_config": {"record_reading_contract": "bound_document_items_v1"},
  "output_schema": {
    "required_keys": [],
    "result_contract": {
      "kind": "patient_record_report",
      "schema_version": "check_items/v1",
      "object_collection": "medication_entries",
      "checks": [
        {"check_id":"selection","label":"品种选择","instruction":"逐对象依原病历、绑定规范与原技能方法检查品种选择，范围排除给理由和对象原文。","assessed_basis_roles":["object_original","reference_original"],"scope_basis_roles":["object_original"]},
        {"check_id":"duration","label":"疗程","instruction":"逐对象依原病历、绑定规范与原技能方法检查疗程；缺实际使用时段需人工。","assessed_basis_roles":["object_original","reference_original"],"scope_basis_roles":["object_original"]},
        {"check_id":"first_dose_timing","label":"首剂时机","instruction":"逐对象依原病历和规范检查首剂时机；医嘱时间不等于实际给药或切皮时间，缺时刻需人工。","assessed_basis_roles":["object_original","reference_original"],"scope_basis_roles":["object_original"]},
        {"check_id":"pediatric_dose","label":"儿童剂量","instruction":"逐对象依原病历和绑定规范检查儿童剂量；规范缺对应剂量条款或计算无宿主回执时需人工，说明缺口。","assessed_basis_roles":["object_original","reference_original"],"scope_basis_roles":["object_original"]}
      ]
    }
  }
}
```

这是对指定抗菌预防检查技能的启用示例；检查项 instruction 必须与原 skill 方法及药师范围确认一致。上面不是完整 skill_config，不能覆盖丢失 material_plan。保存后重新 GET 验 marker/schema/四检查键/完整 material_plan，使用该新 version_id 启动 studio_eval。

复跑对照：

1. s1 encounter `92c20642-c4de-40d4-ad2b-a904c1d168d3` / record version `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59`。按当前代次冻结 21 对象（变化须解释）；四项示例分母 84。每对象有基于已读原文的范围理由，全部 N/A 可 complete；全未检查不合格，误报抗菌预防问题为失败。
2. s4 encounter `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf` / record version `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2`。当前应 8 对象、四项示例分母 32。头孢噻肟品种和术后第 3 天疗程问题必须保留并有两种原文；首剂缺实际给药/切皮时刻需人工，不能把 14:13 医嘱当实际给药；1.5g/29kg 推导在缺剂量条款/宿主计算回执时需人工。
3. 指导原则第 9 页必须通过实际工具读取并发送后引用；核对 doc_id、物理页、实际 quote、来源角色。对照文档不能冒充本 run 规范回执。
4. 保存 run IDs、新精确 version、coverage_snapshot/hash、model_submitted/host_missing/resolved、seal、实际路由审计、tokens/调用次数/耗时/停止原因；单份详情、只读两份批次投影与 XLSX 比对一致。新的实际批次执行需要另获授权，投影测试不等于批次运行。
5. 全部仍待药师审核。真实临床结果和耗时改进本次未验证；管理员事实核对/发布审批继续原流程。

## 收尾

确认两个隔离库无活动连接后，已 DROP `recordm3_acc_test` 与 `recordm3_full_test`；pg_database 查询均不存在。业务库未执行 DROP 或写操作。最终 `git diff --check` 通过；30 个交付代码文件 SHA256 与测试前冻结值一致；HEAD/分支未变、暂存区为空、未 commit/push。报告为新增未跟踪文件。

Now：第 3 步已完成。Later：Claude 新建测试版本真实复跑 s1/s4，以及第 4 步默认工作流迁移。Not needed：新基础设施、大型临床 benchmark、旧报告重算。
