# 病历 skill 绑定指南检索为空：修复报告

状态：**READY**。修复、指定验证及清理已完成。

分支 `fix/record-skill-kb-empty`，基线与当前 HEAD 均为 `2536ad4512292e9b08592dcd32de7b455beb6a82`。未 commit/push。既有 `.codex-out/` 未改动。

## 目标与完成条件

修复 encounter / `skill_loop_v1` / `deep_agent` / `tool_runtime_v1` 中，已召回且已授权的绑定指南/共识在交付前被全部丢弃的问题。完成条件：同形回归返回原文，实际进入模型输入后能通过 `basis_refs` 来源核验；说明书身份门槛及未交付依据底线保留；指定平台验收与根目录全量测试零失败/错误；删除本次创建的测试库及 pycache。

只修共享运行时交付链；不创建、改写、发布或重新接线任何 skill，不改变专业检查规则、模型路由、数据库资料状态或服务进程。

## 确切因果链

1. `backend/app/services/tool_runtime/search_skill_kb_tool.py:build_search_skill_kb_payload_executor` 从检索网关获得带 `doc_id` 的宿主候选。
2. 返回给模型的结果只投影标题、页码、原文、chunk locator 等；`_attach_source_receipts` / `_build_generic_kb_receipt_minter` 用宿主身份登记本运行凭据，将不透明 `source_ref` 附到结果。这个结果没有 `doc_id`。
3. `backend/app/services/material_blocks/skill_input.py:RecordSkillInput.dispatch` 在工具返回之后调用 `LabelReader.general_references`。
4. 原来的 `general_references` 仅从结果的 `h.get('doc_id')` 收集 ID，并据此读文档类型、过滤命中。真实返回没有该字段，所以 ID 集合为空，所有指南结果被删除。
5. 过滤只覆盖 `results`，未更新 `total`，因而持久化出现 `results=[] / total=8 / candidate_count=8`。`DeliverySet` 没有收到指南内容，后续报告无可交付的指南依据。

普通非 encounter skill 不走这个二次过滤，解释了对照运行仍能返回原文。

三个历史运行的只读记录均确认存在该形态：`fe542a94-2f77-4e58-b850-11b4c963eeca`、`b2f2c8f6-37fd-4a7e-a441-d2705afc988d`、`70322747-74fb-4c49-88a8-bb4c11fbc05f`。最后一个历史运行状态为 failed，前两个为 success；这些终态不是指南交付成功的证明。

## 三个嫌疑的结论

| 嫌疑 | 当前代码与只读证据 | 结论 |
|---|---|---|
| `context_token_budget=0` | skill 工具显式传 0；网关只将其交给 `_expand_parent_contexts`，候选原文独立保留。修复后同样的 0 仍返回 8 条原文 | 不是病历材料占满预算，也不是这次清空的根因；只关闭父上下文扩展 |
| 说明书身份门槛误用 | `general_references` 使用错误的身份字段；原 SQL 还将非说明书卡的 `product.generic_name` 当排除条件 | 根因在交付适配。改用本运行宿主凭据身份，按文档类型识别说明书，指南药物主题不触发产品身份门槛 |
| `source_default_excluded=2` | `resolve_retrieval_scope` 先统计全部可读文档的默认来源排除，再与 requested / frozen pins 求交。3 个绑定文档当前均 current、success、searchable 且未默认排除 | 不是“这 3 份绑定指南被排除 2 份”。保留该排除政策；修复后同样计数仍交付指南 |

业务库连接均先执行 `SET default_transaction_read_only=on` 并提交设置；实际检索前后 `SHOW transaction_read_only` 都为 on。不读取、不打印 `.env`。

## 最小改动

- `label_sections.py`：通过本运行 `HostReceiptRegistry.get(source_ref)` 获取文档身份；未知或跨运行凭据不能用结果里的 `doc_id` 绕过；保留既有无凭据宿主 raw-hit 路径。实际 `drug_label` 和待改为 `drug_label` 的资料仍走精确产品读取器；删除以非说明书卡药物主题判定产品说明书的条件。
- `skill_input.py`：更新过滤后的 `total` 与 `model_visible_count`，记录身份排除数。病历搜索原文总量上限为 `min(4000, max(1, max_input // 2))` 字符，按排名保留精确前缀、必要时减少条数，显式给出 `kb_content_truncated`、预算说明和原文范围。该字符上限按已有 0.5 tokens/char 估算，占请求 token 上限至多四分之一；完整请求仍接受既有预算 admission 与已交付历史压缩。
- `kb_delivery.py`：共享原文渲染器支持更小的调用方上限，默认 4000 字符不变；截短说明不计入可引用原文。
- `test_record_skill_kb_delivery.py`：新增 4 项离线回归，登记到 `scripts/acceptance/offline_manifest.json`。
- `scripts/test-all.sh`：尊重调用方的 `PYTHONPYCACHEPREFIX`，使指定缓存目录及结束清理对整个脚本生效。

既有证据底线未放松：检索召回和宿主凭据存在不等于实际交付；只有 `input_sent` 看见本次已返回的实际工具消息，才登记 `DeliverySet.kb_content`。报告仍经过 `_delivered_basis` 和最终结果契约，限定来源与已交付原文范围。

## 验证证据

修复前新增同形回归直接复现指南/共识结果从 1 条变成 0 条，且 `total` 未同步；低预算形态也返回空。修复后新增 4 项全部通过：

1. encounter + 真实测试库绑定关系 + guideline/consensus 类型 SQL + 实际 KB 工具 wire shape + 宿主凭据 + 实际交付观察器 + 报告 gate：原文非空；交付前依据被拒绝，交付后 `basis_refs` 可用，报告 `basis_status=source_verified`。
2. drug_label 不能经普通搜索交付；结果计数同步为 0。
3. 1200 token 上限形态保留非空精确原文前缀（不超过 600 字），截短说明与来源核验一致，说明文字不可引用。
4. 未知凭据及不能替代宿主说明书身份的结果 `doc_id` 不能绕过过滤。

测试边界：新增回归使用真实 PostgreSQL 文档类型/绑定查询，真实工具、凭据与报告代码；召回网关和患者原文存储使用合成 fixture，不调用模型。这证明交付和引用契约，不宣称临床判断正确。

另外在业务库进行了实际检索链只读复验：沿三个历史运行的用户、skill 与冻结运行身份，调用实际 scope resolver、PostgreSQL 词法检索、网关、KB tool、宿主 minter 和病历二次过滤。显式 `semantic_enabled=False`，并在该进程禁止 PostgreSQL 以外的网络连接，保证不调用 embedding / reranker / 真实模型。查询：`围手术期 预防用药 切皮前`，`top_k=8`。

| 冻结运行 | 网关候选 | 病历交付结果 | content 总字符 | 凭据均可解析 | 默认来源排除数 |
|---|---:|---:|---:|---|---:|
| fe542a94-2f77-4e58-b850-11b4c963eeca | 8 | 8 | 2905 | 是 | 2 |
| b2f2c8f6-37fd-4a7e-a441-d2705afc988d | 8 | 8 | 2905 | 是 | 2 |
| 70322747-74fb-4c49-88a8-bb4c11fbc05f | 8 | 8 | 2905 | 是 | 2 |

三次实际命中都来自已绑定的 `3c5ba92b-8d35-4fab-a53c-bfec1e42d687`《抗菌药物临床应用指导原则（2015年版）》，真实 wire 仍不含 `doc_id`。未产生新业务运行、模型请求、报告或业务库写入；历史报告没有回写。

平台离线验收：**402 项，失败 0，错误 0，跳过 0，exit 0**。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordkb_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
PYTHONPYCACHEPREFIX=/tmp/pycache-recordkb \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordkb_full_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
PYTHONPYCACHEPREFIX=/tmp/pycache-recordkb \
bash scripts/test-all.sh
```

根目录全量脚本：**exit 0**。后端 `unittest discover` 执行 **13,156 项，失败 0，错误 0，跳过 114**，耗时 573.563 秒；HMAC proxy **3 passed**，耗时 0.13 秒。跳过的是仓库现有 opt-in / 退役路径 / 本地数据等用例，不将跳过计为通过；新增 4 项均实际执行并通过。

收尾清理完成：任务开始时这两个库均不存在；结束时确认连接数均为 0，从管理库 `postgres` 分别执行 `DROP DATABASE recordkb_acc_test`、`DROP DATABASE recordkb_full_test`；再查询 `pg_database`，两者都不存在。删除 `/tmp/pycache-recordkb` 并验证目录不存在；`backend` / `infra` 未发现遗留 `.pyc`。`git diff --check` 通过，HEAD / 分支保持不变。没有修改业务库，没有模型请求、服务重启、commit、push 或暂存操作。

运行日志 `/tmp/recordkb-before.log`、`/tmp/recordkb-regression.log`、`/tmp/recordkb-acceptance.log`、`/tmp/recordkb-full.log`、`/tmp/recordkb-live-readonly.log`。

## Now / Later / Not needed

- Now：当前交付链修复、回归、指定离线验收与清理。
- Later：按用户独立授权部署后，可重跑业务报告；本任务禁止服务重启和真实模型调用，因此不做。
- Not needed：放宽来源排除、产品说明书确认、证据 gate；改动检索模型/服务/skill 规则；扩大为检索平台协议或新增基准评估。
