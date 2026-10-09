# PR5：PPI 迁移到验证机的真实验收

本文件是执行说明，**本轮未执行真实迁移或模型试跑**。Claude 须先取得用户对源、精确版本、脱敏材料、验证机发布及模型调用的确认，再执行。禁止把下面命令或离线 mock 结果写成已通过。

源：本机或中间机已正式发布的 PPI 通用逐项能力及其自动批量。目标：用户 2026-10-09 新部署的空库验证机，`https://myclaw-test.chocwell.com/api/v1`，admin 账号。脚本拒绝其它目标和重定向；没有 SQL、SSH、服务管理、模型配置或预算设置。目标须部署包含 PR1–PR5 的版本（至少在 main `8b898cb6c` 之后，**仅晚于该 SHA 不证明已包含 PR5**）；安装预检仍要求与导出清单中的完整构建 SHA 完全一致。不得以修改包内 SHA 绕过。

执行脚本：[content-release-general-skills-e2e.py](content-release-general-skills-e2e.py)。只用正式 API，分阶段执行；除 `--execute` 外，首次启动单对象或批量模型还须 `--allow-model`。重复 single/batch 命令只查询保存的原 run ID；首次 POST 在收到头部前失联时，保存 `start_pending` 并拒绝盲重发。GET 轮询次数有时限；流读取单次网络时限 60 秒，整个流等待受 `--wait-seconds` 控制，可能多等待一个网络读取时限。这个参数仅影响脚本等待，不改平台预算。

## 0. 执行前核对

- 验证机确为本次空库环境，已部署需要的 owner、worker、storage、检索服务，并已配置合格的模型路由。原有模型 qualification 未合格时停止；不得改模型、provider、预算或证据门来过验收。禁止 MiniMax 及其 provider。
- 两端 admin 已登录；使用正式 `/auth/login` 获取 JWT，不使用 debug 的 X-User-Id。脚本每次 discover 用 `/auth/me` 核 admin。令牌只放环境变量，密码不要放命令参数、报告或 Git。
- 目标管理员须通过现有「平台配置」保存知识文档 OCR 策略（`GET/PUT /settings/knowledge-ocr-policy`）。这是空库预检的既有前置要求；选项由用户的可信边界决定，不能自动替用户选外部 OCR。
- 确认源 PPI 精确已发布版本、八份原始资料、原文件 hash、单对象输入合同、8 项声明及自动批量精确版本。没有可读原文件、快照或 child 闭包时停止，不能用检索片段重建。
- 试跑材料用本机 `~/.yxdp2/ppi-general/middle-import/samples.json` 中用户确认的脱敏三对象（若不存在，用户另行提供等价脱敏材料）。不要把资料、患者文本、令牌或 Excel 提交到仓库。首个对象作为 single，三对象表作为 batch；列名/分组由原合同和实际文件决定。
- 所有 evidence 存在仓库外私有目录，脚本目录 0700、文件 0600。不要复用另一次迁移的状态目录。

以下示例用 bash。`PYTHON` 用含 openpyxl 的已有环境；不安装服务或依赖。源可以是 loopback HTTP 或已确认中间机 HTTPS。

```bash
export SOURCE_API='http://127.0.0.1:8000/api/v1'
export PYTHON='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
export SCRIPT='/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-release/tasks/platform-capability/acceptance/content-release-general-skills-e2e.py'
export EVIDENCE="$HOME/.yxdp2/content-release-pr5-verification-20261009"
# 在已登录 admin 的认证上下文中取得令牌；静默读取，不写凭据文件。
read -rsp '源 admin JWT: ' SOURCE_TOKEN; export SOURCE_TOKEN
read -rsp '验证机 admin JWT: ' TARGET_TOKEN; export TARGET_TOKEN
pr5() { "$PYTHON" "$SCRIPT" "$1" --source "$SOURCE_API" --evidence-dir "$EVIDENCE" --execute "${@:2}"; }
pr5 discover
```

**核对点**：`source-candidates.json` 和 `target-candidates.json` 的环境身份、40 位 SHA、capability `content_release_general_skills_v1`。这是公开 API 构建投影与 serializer 可用性的证据，不能证明数据库实际空库或服务解析能力；空库/基础服务由部署记录证明。两端候选 API 不可用或 PR5 未部署就停止，不自动换环境。

## 1. 选择、导出与逐文件核对

打开源 `/skill-assets` → 测试平台导出 → 查找 PPI。选单对象普通能力即可审阅随包八份资料及自动批量，不手选八份。页面和脚本均锁定精确 version，不追随 latest。源与目标 SHA 不能混用。

脚本方式（填写刚才 source-candidates 中的精确值）：

```bash
pr5 export --skill-id '<PPI单对象skill_id>' --version-id '<精确已发布skill_version_id>'
```

**核对点**：源 preflight 无 blockers、exported；`manifest.json` 恰有单对象、自动批量、八份资料，共 10 项；原8项 check_1…check_8 声明完整，原 check_8 和其余7项的证据角色配置原样保存。ZIP 每路径、大小、SHA256 与清单和 CHECKSUMS 一致；脚本再将导出 bundle 与源正式 `bundle-download` 的原 bytes/路径逐一比较（包含二进制）。记录 archive、manifest、content、source/target SHA。原资料真实原文在包内，不夹带历史患者材料或源 proof。

## 2. 上传、自动检查、安装与资料复用/补传

```bash
pr5 upload
pr5 preflight
# 核对 preflight.json 无阻断；确认维护窗口和目标所需备份后再执行。
pr5 install
pr5 status
```

页面方式：目标 `/skill-assets` → 院内部署 → 上传相同 ZIP → 自动检查 → 确认维护窗口/备份 → 安装到暂存区。

**核对点**：archive/hash/目标环境/精确构建/能力兼容检查通过；安装阶段一般先 installing，再 indexing，最后 validation_required。索引未完成时每隔 30 秒执行 status，**不要重复 install**。只等待既有 worker；不重启服务或自行启动正式队列。install_failed 时保存 error/generation/target_refs，先核根因，只有 allowed_actions 再开放 install 时可续跑原 deployment。

八份资料随 ZIP 自动导入或复用：同原文件 hash、正确元数据与权限、ready 的目标资料会复用；空库没有资料时由正式安装 owner 登记原文件并建索引。核对各 item 的 `target_refs`（file_id/kb_doc_id、知识元数据、是否复用），`binding_refs` 的 role/scope/enabled/priority 与源一致。不得按同名猜复用，不得覆盖同名异 hash 或归档复用资料。

**补传规则**：源丢原文件时通过源现有资料上传/绑定流程补回用户持有的精确原文件，核 hash 与原文件身份；重新 discover 并导出一份新包。目标索引/落盘失败走原 deployment 的故障续跑，不手工改 ZIP、SQL 或塞已索引标志。若确需预先补传目标资料，使用目标 `/library` 原文件上传与现有知识入库流程，等同 hash、元数据/权限兼容且可检索后再重新检查原包；手工上传本身不等于发布资料证明。冲突/复用不明确时停下，不能静默删资料。

```bash
# validation_required 后核对八份资料。调用既有原文及检索证明 owner。
pr5 knowledge
pr5 status
```

**核对点**：八份 uploaded_knowledge 均 validated；这是已有知识就绪/检索门的证明，单凭候选命中不能证明真实试跑已经读取原文，实际读取见下一步 report 的来源身份、位置及原文依据。

## 3. 单对象真实证明

先回读 deployment 中单对象 `source_payload.version.input_schema.fields`，按该合同制作私有 `single-input.json`，格式 `{"inputs": {"<实际字段key>": "<首个脱敏对象材料>"}, "input_files": []}`。本轮10-09只读元数据核对的通用逐项版字段是 `input`（一个审核对象的文字），可用 `{"inputs":{"input":"<首个脱敏对象文字>"},"input_files":[]}`；这不是对未来版本的硬编码承诺。不要误选另一个「PPI-Single Agentic点评」旧能力。若合同需要文件，先用正式 `/files` 上传，将返回的**目标 file IDs**传入合同字段及 input_files；不要传源 IDs、本机绝对路径或空的默认字符串。页面提供单对象材料及脱敏文件上传。

```bash
pr5 single --input "$EVIDENCE/single-input.json" --allow-model --wait-seconds 120
# 超时后相同命令只续查；不必再加 --allow-model，也不会读取新输入启动另一 run。
pr5 single --wait-seconds 120
```

**核对点**：立即保存 single_run_id；owner `/skill-editor/previews/{run_id}` 回读精确目标 skill/version、studio_eval、真实 success。持久 `check_items/v1` 单对象共8项、model_submitted_pairs=8、host_missing_pairs=0、8项原声明一致；manual_required 保留并单独计数，**不当医学正确率通过**。非人工项按原 assessed/no_concern/scope 角色要求核 verified，reference_original 来自本次目标八份资料，实际 quote/offset 不缺。脚本最后调用正式 `validations/{asset_key}`，必须 item validated 且 proof_refs.run_id 相同；流结束或单独 success 不替代此门。

## 4. 正式发布单对象并准备批量

```bash
pr5 prepare-batch
pr5 status
```

页面为单独的「发布单对象并准备批量」按钮。

**核对点**：前一步 validated proof 不变；单对象经原 `publish_version` 正式门发布，publication.before/after 精确记账；目标 batch 有 skill_id/version_id，judge_refs 精确指向本次目标单对象。源 workflow 的 frozen model/routes/proof 没有被复制；目标重新编译与 freeze。若返回 publish_failed/batch_prepare_failed，未完成本次迁移，禁止直接启用。单对象可能已发布而批量尚未准备：保留这个中间状态，用原 deployment 的 prepare_batch owner 续跑，**不得新建另一个批量或回发 publish 请求**。

## 5. 三对象表格检查、列对应确认及真实批量证明

```bash
pr5 table-inspect --file '<私有脱敏三对象CSV或XLSX的绝对路径>'
```

阅读 `table-inspection.json` 和 `mapping-suggested.json`；人工核对 sheet、表头行、数据起始行、列对应、分组键及可选供药计算列。把核对后的 mapping 保存为 `mapping-confirmed.json`。每个审核对象可能占多行，**三行不自动等于三对象**；不选分组键才是逐行。页面复用同一个现有表格组件执行上传→预览→确认。

```bash
pr5 table-prepare --mapping "$EVIDENCE/mapping-confirmed.json"
```

**核对点**：table-preview.ready=true、objects=3，全部对象 rows/fields 与原样例一致、material_hash 已保存。映射或文件变化须重新确认；不沿用空 file/mapping。

```bash
pr5 batch --allow-model --wait-seconds 120
pr5 batch --wait-seconds 120  # 等待结束时只续查原 run
```

**核对点**：batch、三个 child 版本均精确属于目标；frozen judge 与 child skill/version 一致；3个持久 check_items_report 各8项，总模型项24、宿主补缺0，原证据角色/来源校验相同。正式 workflow proof 和 submission 完整，通过内容 owner 验证。`batch-summary.json` 与平台导出的 `batch.xlsx` 每项理由、建议、模型/宿主计数一致，Excel hash 保存；人工项继续标为需人工。脚本不另起生产模型 smoke，避免增加第二套模型周期。

## 6. 启用、回读和回执

```bash
pr5 activate
pr5 status
pr5 receipt
```

**核对点**：仅全部 required items validated 时 activate；必须最终 activated，而不是 activating、activated_pending_smoke 或 activated_degraded。保存启用 receipt 和状态 receipt；回读两精确版本 is_published=true、runtime_status=ready；target compiled_dsl.frozen_dependencies.skills.judge 精确对应单对象，目标原 bundle 与包逐 bytes 一致。正式启用 owner 的 post-activation smoke 是发布/可见性证据，前面的真实 preview 是运行证据，分别记录。可在正式能力入口打开这两版本核可见性；不要为页面截图再启动模型任务。

## 7. 失败续跑与回退

| 情况 | 动作和核对点 |
|---|---|
| 任意脚本/网络超时 | 保留 state.json 和阶段响应；先 status。single/batch 只 GET 原 ID。收到 ID 前失联保留 start_pending，从正式运行记录找到原 ID后用 `--resume-run-id` 绑定；脚本核精确版本，不盲 POST。 |
| 需要停止真实试跑 | `pr5 cancel --kind single` 或 batch；只有后台真实 cancelled 才算停止，cancel_requested 不是完成。禁止同时 publish/prepare/activate。 |
| 真实终态 failed/blocked/cancelled | 留存 ID、错误阶段、持久报告；本脚本拒绝自动再跑。先核根因；新试跑须用户再次确认必要性，通过页面的“原运行已结束…重新试跑”留新 ID，脚本 `--resume-run-id` 续查该新 ID。不得改预算/证据门。 |
| 单对象发布失败/批量准备失败 | 原部署状态和 publication journal 为准；GET核 before/after 后只通过允许的 prepare_batch 续跑，禁止手工调 publish/create 或写发布位。 |
| activated_degraded | 只 `pr5 smoke-retry` 重查现有 smoke，或经正式恢复 owner 回退；不把 degraded 写成完成。 |
| 已发布中间态或恢复需要 | **恢复交接 POST 本身可能回退已发布能力，不是纯下载**。经用户确认回退后 `pr5 restore-handoff`，保留正式 journal；原 gate 有精确旧版本时按现有 rollback owner，缺旧版本时进入 restore_required，不能冒充回退成功。 |

**空库首包的回退限制**：没有旧发布版本/内容状态回执时，现有 PR4 的回退 gate 可能无法还原；restore-handoff 还要求真实 backup_id 和 prior release/desired-state/receipt 锚点。首次空库没有这些锚点，HTTP脚本不能伪造回执或自动删除新能力来解锁，也不能承诺可通过 restore-evidence 自动闭环。此时保留维护状态和已导入资料，报告具体缺口，交给用户授权的宿主运维按真实部署备份恢复；不要对活环境盲重放。若用户把“首包自动回退闭环”作为本次真实验收的必过项，应先判 **BLOCKED**，补齐已有恢复机制所需锚点或另批修复范围。本 PR 不扩张恢复协议。

有合法旧基线时，由目标宿主运维按已有恢复工具实际还原数据库/storage/索引/代码，并提供真实三文件（本脚本不 SSH、不重启、不执行宿主恢复）：

```bash
pr5 restore-reconcile --handoff '<真实handoff.json>' \
  --backup-receipt '<真实backup-receipt.json>' --restore-result '<真实restore-result.json>'
pr5 status
```

**核对点**：恢复结果的 hashes、target identity、backup_id 与旧状态锚点一致；原恢复 owner 承认后才能退出维护。代码回滚、重传同一 ZIP 或发 SQL 不是数据恢复。保留所有本次 refs/proof/publication/receipt，不删除、归档或覆盖目标复用文档与非受管能力。

## 8. Claude 交付记录

报告源/目标环境与精确 SHA、源单对象/批量版本、ZIP/manifest/content/hash、8份源→目标资料映射与复用结果、单对象/父/三个 child run IDs、原8项角色、8/24模型项与宿主0、manual_required数量、正式验证与启用回执、Excel比对/hash、失败/续跑/回退实际结果。每项明确已执行/未执行/失败。若需补图，截图只展示脱敏内容，仍不能替代 API proof。

本机离线 *_test DB、mock 和 headless DOM 测试只证明事务、门禁和交互；公开验证机的真实迁移结果由此 runbook 执行后另交付，不重新宣称临床完整验收。执行结束清掉 shell 令牌 `unset SOURCE_TOKEN TARGET_TOKEN`，按用户要求保留私有 evidence；不自动清库、服务、Colima 或资料。
