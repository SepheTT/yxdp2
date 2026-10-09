# PR1：普通能力载荷、内容投影与契约实施报告

状态：**READY（仅 PR1 实施与离线验证；不是迁移上线结论）**。工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-release`；分支 `feat/content-release-general-skills`；基线 HEAD / origin/main：`8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`。

## 冻结目标与范围

只实现批准计划的 PR1：在外层 `yxdp2_content_release/v1` 上定义普通能力载荷、确定性内容投影和上传/离线包校验。完成条件是内容漂移必改 hash、已明确的宿主差异不误报、bundle 原 bytes 完整保真、非法或不完整包阻断，并完成指定离线检查。医学硬判 N/A：本 PR 不生成或迁移医学结论。

原问题链：原 family 不接受普通能力 → 临床 serializer 不能表达普通能力的完整配置与 bundle → 跨宿主比较混入生成字段。PR1 解决前置契约；正式导出、目标创建/发布、真实迁移闭环仍属于 PR2–5。

已读 AGENTS.md Decision and Execution Standard、两份优先架构文件及 Skill 创建协议/能力来源索引。沿用已经用户及 Claude 确认的接线；现场核对当前源码 owner 和基线，没有重新写业务库查库存，也不把接口可用性或真实迁移记为通过。

## 改动与数据/接口

| Owner | 实施结果 |
|---|---|
| `general_skill_release_codec.py:project_general_skill_content` | 新纯 Python codec；decoded 字段显式白名单；未知填值（含 false/0/空容器）拒绝；不改变运行门禁。普通类型限定现有 `prompt/package` + `general_flexible/general`，只支持 default/deep_agent，临床/V2 adapter 拒绝。 |
| `general_skill_release_codec.py:validate_general_skill_payload` | 重算内层 hash，核 manifest 身份/依赖集合及精确依赖 hash，原 bundle 清单与实际 bytes 必须逐 path/size/SHA256 相等。 |
| `content_release_contract.py:validate_manifest/validate_content_archive/desired_state_hash` | 增加 `general_skill`；强制旧、新 capability 同时存在；验证 asset.json / source-provenance.json / bundle 的严格目录清单，校验内层而非只信外层 checksums。拒绝重叠前缀和 ZIP 非规范路径别名。 |
| `skill_assets.py:ContentReleaseSelectionRequest` | Literal 增加 general_skill；skill_id / skill_version_id 字段不变。源 service 的选择/导出暂不接通，按计划留 PR2。 |
| `validate_offline_delivery_dir.sh:validate_content_release_package` | 使用与后端相同的纯 Python 校验；无共享模块的历史交付目录仍只读原 family，新 family 拒绝。 |
| `offline_manifest.json` | 新增默认组，纳入全部 codec 新测试及旧 content release contract 测试，不依赖私有资料。 |

内层 `yxdp2_general_skill_asset/v1` 字段：`schema_version`、`projection_version`、`content_hash`、`skill`、`version`、`bundle_files`、`dependencies`、`bindings`，可选 `host_generated_header`。投影版本 `general_skill_content/v1`。包布局为 `<payload_prefix>/asset.json`、`source-provenance.json`、`bundle/<原相对路径>`。无 bundle 的 default 明确使用空清单；deep_agent 必须有 SKILL.md。

业务内容保留：名称/code/profile/kind/domain/family，提示词、input/output schema、完整 skill_config、authoring_meta 的 schema/brief/coverage/合同/环境及证据声明、tools、agent_policy、runtime/adapter/protocol、launch/output/entry 配置、evidence_convergence；原 bundle 列表计入内容 hash。对象 key canonical 排序；普通数组保序；依赖/绑定集合按逻辑 key 排序。未识别的版本业务字段阻断，PR2 serializer 必须显式归类，不能继承 latest 或丢弃字段。

三个误停边界：

1. `output_schema.skill_meta` 仅去掉 detected_patterns / pattern_source / detected_at，declared_patterns 参与 hash，未知字段拒绝。
2. deep_agent 抬头仅在精确 generator 声明、general authoring schema、name/profile/runtime/protocol 完全匹配且 bundle SKILL.md 等于原 logic_notes bytes 时拆除一次；无证明的 frontmatter 保留，二次抬头不再拆除。
3. 仅 logic_notes 投影使用 `rstrip('\n')`；内部空白、CR/CRLF、尾空格和原 bundle bytes 不归一。

宿主 IDs、时间、发布/运行状态、package/snapshot 路径、生成 request/draft/model provenance 不进入内容 hash；包内禁止源绝对路径、凭据、旧 proof/approval、.env 文件及禁用模型/provider 声明。只对已知 `skill_config.kb_scope.doc_ids`、table_batch_entry 的 skill/version 位置映射逻辑 key + 精确 content_hash，不替换正文 UUID。reference 必须 specific_skill，role/scope/enabled/priority 保留；批量 intent/entry/依赖必须成对完整。复杂依赖、external_operations、global scope 等拒绝。

Capability `content_release_general_skills_v1` 仅定义；`CONTENT_RELEASE_SCHEMA_CAPABILITIES`、候选、pilot allowlist 均未扩张。包可校验不代表当前目标能安装，现有目标缺 capability 仍阻断。

**DDL：无。** 没有新增表检查或修改启动事务；无需 PR1 DDL 的已有 schema / 空库迁移验证。完整仓库测试的既有 PG 用例仍在独立测试库运行。

## 已执行验证

收口前中断的未完成 run 不计通过；平台验收完整运行已完成：1499 项，失败 0 / 错误 0 / 跳过 0，exit 0（806.555 秒）。test-all 完整脚本 exit 0：后端 13829 项（其中 113 项既有跳过，实际执行 13716），失败 0 / 错误 0，1532.813 秒；HMAC pytest 3/3，0 跳过，0.16 秒。最终脚本环境如下（tests.support.test_env 在 app 导入前安装 DB/网络隔离、mock 配置及独立 storage）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/content_release_pr1_20261009_test \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/content_release_pr1_all_20261009_test \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
RUN_PG_INTEGRATION_TESTS=1 bash scripts/test-all.sh
```


- 定向：29 项新测试 + 6 项旧契约 + 7 项离线打包回归，共 42，全部通过，0 跳过。
- 实际独立交付目录 shell 检查：从 `/private/tmp` 执行复制后的 validator，仅携带 stdlib 模块；有效包 exit 0；外层 checksums 重算后的内层正文漂移包 exit 1，`general_skill_content_hash_mismatch`。
- `bash -n` 两份变更脚本、`git diff --check` 通过。
- 前端生产文件未改，npm / tsc N/A；脚本内已有 DOM 用例正常执行。
- 全仓的 113 个跳过包含私有历史资料/模型 capture 缺失、显式 opt-in PG 组、已退役路径、Docker 实测及 sandbox 进程元数据限制、未编译 Node projection 等；它们不计为已验证。新 codec/default 验收组均零跳过。

执行日志保留在 `/private/tmp/content-release-pr1-focused.log`、`content-release-pr1-acceptance-final.log`、`content-release-pr1-test-all-final.log`、`content-release-pr1-offline-shell.log`。冻结后七个源码/测试/manifest 文件的 SHA256 已逐个复核无漂移；日志摘要如下：

| 证据 | SHA256 |
|---|---|
| content-release-pr1-focused.log | `1aa9fe358fcc627efe7ec3109ef68cc32a2c1b52d09e487e090fec0b7a6e12d5` |
| content-release-pr1-acceptance-final.log | `89de4ce0ac27842241494587728dfddb1701a7a5cb500bbc5a6c5023b86d2f5b` |
| content-release-pr1-test-all-final.log | `98f45c964a189e49c1cb6ef2579bebdd2e1d13659fa19d99d20cb0c42583c542` |
| content-release-pr1-offline-shell.log | `8d23b39fd78a4496a3e18187e4e78586a94bc84dea150055d2c3b558f1cd658f` |

| 冻结文件 | SHA256 |
|---|---|
| `backend/app/api/v1/skill_assets.py` | `33c88f0952a4f0d7221c58b9e0d9ff63f2443a46a0057909a4c8a33ad569ff76` |
| `backend/app/services/content_release_contract.py` | `c67bbaeb2321a596a1e4e68696600fcd60218a009898f7ba8529a247391ba5f4` |
| `backend/app/services/general_skill_release_codec.py` | `6698039a9df5d7d37274eed86044a8fa1091d9eb29813c33ff6f49981b5a3ba2` |
| `backend/tests/unit/test_general_skill_release_codec.py` | `76c63fd6d0a0a8d8aa6dee979c57b65994e3041ca4bf39608356e3ac21e286a5` |
| `scripts/acceptance/offline_manifest.json` | `207c7cf86e3fe8978e21cf1309445ac5771e3a1d20337ab3e7f11e27c206d1eb` |
| `scripts/prepare_hospital_offline_delivery.sh` | `c5216e40ad29274d46a1e4a4fde7a08ec1beb010d8db7872d20d5d26ae1fa767` |
| `scripts/validate_offline_delivery_dir.sh` | `fb396681569585c042638a59f666fc3aeb93f48cff659b8cb36acea56118d325` |

覆盖：declared_patterns、正文一字/内部空白、合同与数组顺序、工具、证据、依赖内容版本均改变 hash；宿主 IDs/时间、已识别抬头/末尾 LF不误报；任意 frontmatter 和未知元字段不抹除；PDF/XLSX/PNG/null 字节 fixture 解包 bytes 相等；多/少/改 bundle、路径、软链接、重复项、五类配额、checksum/内层 hash 篡改、capability 缺失、依赖缺失/错版、凭据/禁用模型/provider/源路径反例；独立 stdlib 进程验证后端/离线对同包给出同一错误码。

## 计划外改动

1. `scripts/prepare_hospital_offline_delivery.sh`：将 content_release_contract、general_skill_release_codec、forbidden_models 三份源码及空 package initializer 复制到交付目录 `scripts/lib/content-release-validator`。必要性：离线 shell 不能依赖目标 backend 环境；不补此接线则新包只能在开发目录校验，不能满足离线/后端一致性。仅复制现有规则，无新服务/依赖；规则查找锚定 validator 自身脚本目录，不加载 `--delivery-dir` 数据目录或 content ZIP 的代码。已用伪造 delivery 模块回归验证。
2. 共享 ZIP path 校验显式拒绝 `payload//...` 和 `payload/./...`：PurePosixPath 会折叠这些别名，原判定会把它们带到 inventory 错误。新 bundle 严格逐路径验收要求统一拒绝这些非规范表示；原合法包行为保留。

## 未实施与约束

未做 PR2–5：无普通候选、快照/闭包导出、目标写路径、正式发布、V2 freeze/proof 或启用/恢复/UI接线；无真实模型 E2E，不能据此宣称 PPI 已迁移可运行。任意普通 V2 图仍不因新契约获得资格。

未写 pharmacy_review；未重启服务、SSH、调用真实模型、改模型/预算/证据门、commit/push 或操作用户既有 `.codex-out/` 和计划内容。清理已完成：验收库 `content_release_pr1_20261009_test` 与全仓库 `content_release_pr1_all_20261009_test` 均经目录查询确认不存在；只删除本轮这两个 `_test` 库。`backend/.venv`、`agent-runtime/node_modules` 在核对为本轮创建且目标完全一致的软链后 unlink；主仓依赖目录未删除。业务服务未启停。
