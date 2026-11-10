# 病程整理段身份由宿主绑定

结论：NARRATIVE_FIX_READY。最终树 220 项定向测试通过，Claude 一次独立只读审查 APPROVE、无 P0/P1；零调用重放已消除原段身份拒收。补齐 4 次真实小样后，4 段均 HTTP200、合法 JSON、completed，模型均不回传段 ID，身份由平台按请求绑定。合计提议 18 条、采纳 17 条、去重后保留 16 个原文片段；1 条摘录找不回原文仍被拒收。业务库只读，未跑全量、未提交。

## 目标、根因与范围

- 工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-stamp`，分支 `fix/narrative-host-segment`，基线 `a34565ef70384fd177d48717c314dec4e256ac18`。
- 完成条件：新冻结请求不再要求抄回不透明段 ID；缺失或错误 ID 不阻断有效原文；旧冻结请求/校验、缓存/恢复/outcome_unknown 边界不变；指定测试、封存回答重放、4 次真实小样完成，再交 Claude 只读审查。
- 原始证据：`/Users/ryan/.yxdp2/ppi-small-model-exp/realrun2/REPORT.md` 第 3 节与 `MC00761-failure.json`。单请求只有一段；段 0 HTTP200、合法 JSON，64 位 ID 少抄一位，触发 `narrative_response_shape_invalid` → `material_preparation_incomplete` → 40 项未完成。
- 只改通用病程准备契约。未修改业务技能、模型策略、UI、R1 文件、主仓或服务；未提交、暂存、部署或写业务库。

## 改法与版本隔离

1. 新冻结快照显式加入 `narrative_request_contract=host-segment/v1`，并纳入 `bound_content`、冻结哈希与请求封存。未携带此字段的历史快照不补默认值。
2. 不能复用 `input_projection=packet-input/v2`：失败批量已携带该值，复用会改变已有快照的请求和校验。独立字段能隔离到此次之后的新冻结快照。
3. 新模型请求不含 `segment_id`，JSON 示例也不要求回传。请求的宿主封存对象仍保留真实段 ID、单元映射和契约版本。处理回答时核对宿主段与请求段一致，再用封存段身份归属。
4. 模型可不回 ID。若仍回且不一致，记录 `narrative_segment_id_mismatch_ignored`，保存预期段 ID 与返回值哈希；警告进入段结果、聚合与报告的准备覆盖，不使摘录作废。
5. 原始 SYSTEM 文本和旧身份校验分支保留。旧消息、完整请求、计划、处理结果和缓存键均以修改前取得的固定哈希验证逐字相同。
6. 不改变 `RESULT_POLICY`、缓存键算法或 `packet_narrative_runtime`。新消息与请求元数据自然改变 plan_hash/preparation_key，故不会复用旧契约结果。原封存回答只可恢复到完全相同的请求；已发送但结果未知的分支继续禁止重发。
7. `recover`、unit_map、栏目归属与事实字段校验未改：原文必须在本次实际发送的单元范围内唯一找回。跨段、跨单元、越界、拼接与歧义摘录照常拒收。

长编号排查：病程回答契约只要求长 `segment_id`；单元使用请求内短号 `U0001`，关系使用本请求 facts 下标。source_identity/unit_key/proposal_hash 均由宿主生成，不要求模型回传。真实冻结栏目 ID 长度为 31，属于已声明栏目归属，本次不改栏目契约。

## 改动文件

- `backend/app/services/packet_narrative_preparation.py`：版本化请求、宿主绑定、差异警告与聚合审计。
- `backend/app/services/per_check_packet_contract.py`：新冻结入口标记。
- `backend/app/services/packet_v2_contract.py`：冻结内容投影保留可选标记。
- `backend/tests/support/packet_v2.py`：显式新契约夹具；历史夹具继续保持旧身份。
- `backend/tests/unit/test_packet_narrative.py`：新增冻结隔离、错误/缺失 ID、宿主身份漂移、摘录边界、旧字节与键哈希测试。
- `backend/tests/unit/test_packet_narrative_pg.py`：新格式模型桩与实际 PG 台账/警告/缓存恢复测试。
- 本目录：最小只读取证脚本、安全回执、测试日志与审查记录。不保存患者正文、密钥或完整模型回答。

## 测试

仅使用 `narrative_host_segment_test` 隔离库，测试夹具另建独立 schema；业务库连接强制 `default_transaction_read_only=on`。本工作树没有 venv，使用主仓现成解释器，测试以 `PYTHONPATH=$PWD/backend:$PWD` 固定加载本工作树源码。

- `test_packet_narrative`、`test_packet_narrative_policy`、`test_packet_narrative_pg`：最终 61/61 通过，58.932 秒。含实际 PG 台账、错误 ID 警告、跨 run 缓存复用、响应后崩溃恢复、响应前结果未知不重发、拒绝请求变更等验证。见 `narrative-tests.log`。
- 其余指定模块通过 `regression-modules.txt` 一次以 xargs 传给 unittest：最终树补跑 159/159 通过，93.434 秒。按 Claude 建议在全部生产代码修改后重新执行，最终结果见 `regression.log`。包含 `test_packet_v2*`、`test_b6b_background*`、`test_packet_material_selection*`、`test_bound_snapshot_session`。无后端全量测试。
- `git diff --check` 通过。
- 最初边界测试的合成输入恰好未超过 180 字 cap，测试错误假设为 2 段；把该用例 cap 调为 140 后通过。旧的 `unit.log` 是该次失败日志，已由最终定向日志替代。

## 零调用重放

`verify_readonly.py` 默认不调用模型。读取持久化请求和回答，先验证原签名并以 `replay_checkpoint` 按旧请求重放；再在内存构造新契约请求，对已验证回答做反事实处理。没有改写、迁移或重新封存历史业务记录，也不把新请求冒充原请求。

| 病案号 / 段 | 旧状态 | 新状态 | 提议 / 采纳 / 拒收 |
| --- | --- | --- | --- |
| MC00761 / 0 | 身份失败 | completed | 11 / 8 / 3 |
| MC00761 / 1 | completed | completed | 14 / 0 / 14 |
| MC00761 / 2 | completed | completed | 2 / 2 / 0 |
| MC00473 / 0 | completed | completed | 2 / 1 / 1 |

段 0 原请求哈希 `3bce15011859681b3144d4f1deafe74a7f7a4c76d69d304b6d8326e00346451d`、原回答哈希 `7298307e0383aa069f72e206661424f31810e332473c58dbf57dde6d74e97e20`，与原故障证据一致。3 条拒收为 ambiguous×2、not_found×1，未放松原文证据。段 1 的 14 条为既存 fact_shape_invalid，本次不改其他输出容错。

4 段原签名均通过，4 次“用旧签名恢复到新请求”均被 `narrative_response_request_changed` 拦截。安全明细见 `replay.json`。这些结果证明段身份问题可被消除，不证明整病例 40 项完成或完整输入容量。

## 真实小样与审查

用户已明确确认沿用本机业务环境现有模型网关。执行前从业务环境/注册表只读解析提供方，验证 `config_version=65`、模型 `qwen3.6-35b-a3b` 与四段原冻结 route_identity 完全一致；地址和密钥仅在内存中使用，不打印、不落盘。MiniMax 禁用门禁正常保留。

实际调用 **4/4 次**：MC00761 三段各一次，MC00473 一段一次，上海时间 2026-11-11 01:32:27—01:32:44。无重试、不经业务写入接口；调用前先记录次数，已有 `real-sample.json` 会阻止重新执行。

请求复用平台 `payload_for` 和冻结提取配置（关思考），回答复用非流响应解析器与 `response_thinking_metadata`。4 次均 HTTP200、finish_reason=stop、JSON 对象解析成功、病程处理 completed；均未返回独立或内联思考。供应商未单列 reasoning_tokens，不将缺失字段记为 0。

| 病案号 / 段（0 起算） | 解析 / 状态 | 提议 | 采纳（去重前） | 去重后片段 | 拒收及原因 |
| --- | --- | ---: | ---: | ---: | --- |
| MC00761 / 0 | JSON 成功 / completed | 4 | 4 | 3 | 0；1 条重复原文归并 |
| MC00761 / 1 | JSON 成功 / completed | 11 | 10 | 10 | 1，not_found：摘录未在本段实送原文中找到 |
| MC00761 / 2 | JSON 成功 / completed | 1 | 1 | 1 | 0 |
| MC00473 / 0 | JSON 成功 / completed | 2 | 2 | 2 | 0 |
| 合计 | 4/4 完成 | 18 | 17 | 16 | 1 |

段身份核验 **4/4 通过**：实送正文不含 `segment_id`；模型回答均未返回该字段；处理结果及全部采纳摘录的 annotations 段 ID 均等于封存请求中的宿主段 ID。身份差异警告 0，column_invalid 0。错误 ID 的容错则由单测、PG 测试及原失败回答零调用重放覆盖。本轮唯一拒收仍是原文校验，未放松摘录边界或扩大采纳范围。

安全回执 `real-sample.json` 只保存参数身份、请求/回答哈希、布尔核验、数量、原因码和 token 用量；`real-sample.log` 只记录脱敏汇总。无患者正文、完整回答、网关地址或密钥。4 次输入 51,649、输出 3,019，合计 54,668 token。

Claude 已独立读取 git/代码/日志，未写文件、库或服务；一次审查结论为 `implementation verdict: APPROVE`，无 P0/P1，见 `claude-review.txt`。其要求的最终树回归补跑已通过，审查后没有改动生产代码。本次只补齐已计划的四段真实整理验收，不证明整病例 40 项判断或完整输入容量。

Now：本次完成条件已满足，交 Claude 提交；Later：栏目短别名、额外恢复断言与其他事实格式容错另题评估；Not needed：新模块、新服务、模型切换、重跑完整批量或旧库迁移。

verdict: NARRATIVE_FIX_READY
