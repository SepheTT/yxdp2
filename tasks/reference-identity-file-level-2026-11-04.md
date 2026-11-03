# 资料身份按文件计算：修复与验证报告

结论：READY（代码及本机验证完成，尚未提交、部署）。

工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-refident`；分支：`fix/reference-identity-file-level`；起点：`87e3923cee52412d535551d5279cb9b0f03be83f`。开始时工作区干净。

## 目标、根因与方案

验收条件：同一来源文件和内容哈希，重新解析、重新切片后，已发布版本试跑以及源端/目标端内容发布预检仍通过；文件 ID、内容哈希变化仍被拒绝；已有快照、回执和历史试跑证明不被改写。

根因：旧 `_identity` 同时哈希文件 ID、文件内容 SHA256、当前解析 ID、当前切片 ID、切片哈希。后三项是可重建视图，却被当成资料本体。`validate_members` 直接比较身份，发布预检直接比较包含身份的 scope hash，因此切片重建会造成假漂移。

采用以下最小兼容方案：

1. 新 `_identity` 只哈希 `source_file_id`、`file_sha256`，其余成员字段及 `scope_hash` 算法保持原样。
2. 旧 digest 不可逆，不能直接从摘要中删除字段。比较时先尝试新身份、旧公式的当前身份；仍不匹配时，从 `document_retrieval_projections JOIN document_parse_runs` 复算旧身份。历史查询限定同一 doc、**当前文件 ID 与当前内容 SHA256**；只有旧 digest 准确命中才认定文件相同。不会仅凭 file_id 放行。
3. 比较当前资料与旧 basis/baseline 时，使用文件级语义比较，同时继续检查成员范围、角色、作用域、启用状态、优先级及原始 hash 完整性。
4. 旧 `members[].identity`、`hash`、`baseline.hash` 全部作为历史审计锚点保留。兼容发生在比较阶段，不落库、不重写文件，不改变原始 trial descriptor、复核证明、发布快照和部署回执。

Now：新身份、旧身份读取兼容、所有当前/历史 scope 比较入口、针对性验证。

Later：若未来清理历史解析/切片记录，需先解决仍依赖这些记录的旧摘要证明；本次不增加迁移设施。

Not needed：写库迁移、启动迁移、重发技能、前端改动、重建知识库、调整模型或检索策略。

## 依赖核实清单

以下是此次搜索到的生成、存储、比较和消费位置；行号以此次补丁后的工作区为准，函数名作为定位依据。

| 环节 | 文件/入口 | 身份或 hash 的用途、处理 |
| --- | --- | --- |
| 身份与成员生成 | `skill_reference_scope_service.py` 的 `_identity/member/current/baseline/build_candidate` | 新成员用文件级身份；basis/baseline 均由成员计算 hash |
| 草稿保存与编译 | `authoring_form_service.py` 的重开/编辑草稿；`authoring_form_compile_service.py` 的 prepare/generate | `generation_json.reference_baseline`、`generations[].reference_basis` 保存原始快照；生成时经 `validate_members`，旧快照自动兼容 |
| 版本接线/复制 | `skill_reference_scope_service.attach_candidate`；`general_authoring_service.py:1474,1511,1544` | 接线持久化至 `authoring_meta_json`；复制流程显式处理 host-owned basis，不从业务内容推断身份 |
| 结构完整性 | `candidate/published_basis/canonical/scope_hash` | 仍验证原始成员与保存 hash；不把读取兼容结果写回 |
| 试跑冻结与工具授权 | `freeze/trial_doc_ids/resolve_run_doc_ids` | `_reference_trial` options 中保存原 basis_hash；精确匹配 run/skill/version/user/source 和 kb_scope 后再核验文件。外部 options 仍被 `reject_external` 拒绝 |
| 运行调用入口 | `general_task_service`、`skill_run_service`、`deep_agent_tool_runtime_service`、`document_retrieval_gateway`、`tool_runtime/read_skill_kb_section_tool` | 均消费中心服务的冻结/校验结果，无另一套资料身份公式 |
| 运行及规则证明 | `general_task_service.py:430`；`decision_rules_lifecycle.py:237` | 前者保存 `skill_version_snapshot.reference_basis_hash`；后者把原 hash 纳入 `version_fingerprint`。本次保留原 hash，历史证明不失效 |
| 发布与重复请求 | `skill_service.publish_version`；`skill_reference_scope_service.publish` | baseline 和当前 scope 比较改为文件语义；published 与 candidate 的原始快照相等检查保留 |
| 不可变快照 | `skill_snapshot_service`；`verify_published_snapshot` | `source/authoring_meta.json` 原始字节进入 source_files SHA256、快照 content_digest；verify 仍精确核验文件字节、manifest 和原 basis，不放宽、不重写 |
| 源端内容发布 | `content_release_service._resolve_general_release_closure` | 改用文件语义检查当前 scope；原始 published/candidate 相等检查保留 |
| 内容 hash 与 payload | `general_skill_release_codec._META_HOST/_project_meta`；`content_release_service._portable_general_skill` | basis 为 host 字段，不进入通用技能 content_hash；导出 payload 的主 authoring_meta 与 authoring_bundle 镜像均剥离两个 basis |
| 内容包 manifest/回执 | `content_release_contract` 的 desired_state_hash/manifest_hash；`content_release_service._portable_general_skill` 的 source-provenance | 资产 content_hash 不含 basis；但 source-provenance 携带不可变 snapshot manifest，包文件校验/manifest_hash 会间接锚定旧快照摘要。因此不能改写旧快照。本方案完全保留这些字节及回执，无须重算链 |
| 目标端安装与预检 | `content_deployment_service._rebuild_general_skill_kb_bindings/_general_target_payload/_check_general_target` | 安装按目标文件生成本地 basis/restore_anchor；已安装旧 basis 的 baseline 和当前 scope 比较改用文件语义 |
| 目标端试跑与复核 | `content_deployment_service._verify_general_run/_general_saved_run_proof`（2186起、2237起）、`validate_content_deployment_asset`（2557起） | snapshot、review、reviewed_basis_hash 仍逐字比较原 basis hash，trial_doc_ids 内部兼容旧身份 |
| 部署发布记录与回滚 | `content_deployment_service` 的 publication（2376）、restore（3135）；中心服务 `restore/_legacy_scope_unchanged/restore_deployment` | before/after_reference_hash 和 restore_anchor 原样保留。只有当前已发布 basis 的原 hash 能作为旧 after_hash 的证人，且必须与当前文件语义相同；不接受任意历史 hash |
| 前端/API | `api/v1/skill_test.py:353`；`frontend/src/lib/api.ts:6842`；`ContentGeneralValidation.tsx:59`；`use-authoring-form.ts:88` | API 暴露 basis hash；前端仅将它保存并回传复核，不向用户直接展示 identity/hash；草稿展示资料状态与 baseline_changed。仅修正后端状态比较即可 |

`verify_published_snapshot`、规则 fingerprint、试跑 options 和人工复核证明因此继续保留精确校验。若采用直接改写旧 basis/hash 的办法，即使通用 content_hash 不变，也会打断这些历史锚点；这是选用读取兼容的原因。

## 改动文件

- `backend/app/services/skill_reference_scope_service.py`：新身份、旧身份历史核验、文件级 scope 比较、发布/草稿/回滚兼容。
- `backend/app/services/skill_service.py`：发布重试使用文件级 scope 比较。
- `backend/app/services/content_release_service.py`：源端发布预检。
- `backend/app/services/content_deployment_service.py`：目标端发布预检与 baseline 比较。
- `backend/tests/unit/test_skill_reference_identity.py`：14 项无真实数据库写入的回归测试。
- 本报告。

## 单测命令与结果

已先从 worktree 根运行用户指定解释器和 PYTHONPATH：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-refident/backend:/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-refident \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-c "import app,sys;print(app.__file__)"
```

输出为 worktree 的 `backend/app/__init__.py`，导入路径有效。

仓库 `backend.tests` 导入时默认启动私有 Redis、创建/初始化测试库，不满足本次“数据库只读”约束。因此只对下列无数据库集成用例的模块运行单测，并在 `/tmp` 创建启动保护：跳过 PG/Redis bootstrap、禁止 psycopg 建连、禁止读取环境文件，Settings 只返回合成字段。没有修改仓库测试启动设施。

可重建保护文件：

```bash
mkdir -p /tmp/refident-unit-guard
cat > /tmp/refident-unit-guard/sitecustomize.py <<'PY'
import builtins
from types import SimpleNamespace
builtins._yxdp2_test_bootstrap_done = True
builtins._yxdp2_test_isolated = True
builtins._yxdp2_test_mode = True

def denied(*args, **kwargs):
    raise AssertionError('offline tests forbid database connections and environment files')

import psycopg
psycopg.connect = denied
psycopg.Connection.connect = denied
from app.core import config
config.get_settings = lambda: SimpleNamespace(
    sandbox_host_storage_root='', sandbox_staged_dir='/tmp/refident-unit-guard/staged',
    nsjail_bin='unused', nsjail_cfg='unused', nsjail_rootfs='unused')
config._load_env_file = denied
PY
```

最终命令（清空继承环境，只显式提供 PATH 和 Python 路径；尾部增加保护目录，worktree backend/root 优先级不变）：

```bash
env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin \
PYTHONPYCACHEPREFIX=/tmp/pycache \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-refident/backend:/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-refident:/tmp/refident-unit-guard \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
backend.tests.unit.test_skill_reference_identity \
backend.tests.unit.test_general_skill_release_codec \
backend.tests.unit.test_decision_rules_lifecycle -v
```

结果：**52 项通过**（新增 14、内容投影/内容包 29、规则生命周期 9），无跳过。日志：`/tmp/refident-unit-tests.log`。早期运行因合成 Settings 缺沙箱目录字段有一项报错，补全测试启动保护后最终整组通过；没有为测试错误修改生产实现。

执行偏差：首次运行既有内容包套件时，其 `test_offline_and_backend_use_identical_rules_in_standalone_delivery` 内部复制了继承的进程环境（`os.environ.items()`）；没有在工具输出/测试日志中打印这些值。发现后用上述 `env -i` 命令重跑，最终 52 项全部通过，测试仅接触显式提供的合成环境。未读取实际环境文件。

新增用例覆盖：新旧身份重建前冻结的历史试跑继续可读；重建后的新试跑；源端发布预检；目标端已发布/未发布预检；文件 ID、SHA256 改变；原文件字节变动；历史缺失与伪造摘要拒绝；成员语义/原 hash 校验；候选发布/发布重试/草稿 baseline；历史版本与部署回滚；不可变快照字节校验；content_hash 与历史 fingerprint 稳定。

没有运行会写测试库的 PG 集成套件，没有调用模型或真实业务执行。第三方 SWIG/Jieba 弃用警告不影响通过结果。`git diff --check` 通过。

## 本机只读复现

数据库连接使用代码中已公开的本机开发连接参数，并在连接启动参数设置 `default_transaction_read_only=on`；未调用应用 Settings、未读取任何环境文件/环境变量值。实际只执行 SELECT，没有 `FOR UPDATE/FOR SHARE` 或任何写 SQL。

扫描 `skill_versions.authoring_meta_json` 存在两个 basis 键的版本，再由新代码 `_matches_identity/matches_current` 核验；同时按旧公式重新计算当前 scope 作为对照。

| 指标 | 结果 |
| --- | --- |
| 相关技能版本 | 10 |
| reference/published basis 数量 | 13 |
| 成员身份通过 | 30/30 |
| 其中旧公式当前状态可直接匹配 | 6 |
| 需历史解析/切片记录核验 | 24 |
| baseline 成员通过 | 30/30 |
| 已发布版本与当前 scope 一致 | 4/4 |
| 读取前后原始 metadata 摘要不变 | 10/10 |
| 历史 trial descriptor 的 basis_hash 与原 basis 一致 | 11/11 |

本机原样复现两个假漂移：

| 技能 | 本机版本 | 旧严格比较 | 新文件级比较 |
| --- | --- | --- | --- |
| 检查住院病历PPI使用 | `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8` | 不一致 | 一致 |
| PPI 处方点评（表格批量） | `d0a16e63-e848-4c46-bcea-32644385d55c` | 不一致 | 一致 |

其余两个批量包装版本两种比较均一致。以上是本机数据证据，不是验证机 `158c60a2` / `3f95478f` 的实测结果。

可在既有**只读连接** `conn` 上重复以下核心核验；不要为此加载应用 `.env` 或启动服务：

```python
from app.services import skill_reference_scope_service as refs

versions = refs.fetch_all(conn, """SELECT skill_id,skill_version_id,is_published,authoring_meta_json
    FROM skill_versions WHERE authoring_meta_json::jsonb ? 'reference_basis'
       OR authoring_meta_json::jsonb ? 'published_reference_basis'""")
for version in versions:
    for get_basis in (refs.candidate, refs.published_basis):
        basis = get_basis(version)
        if basis is None:
            continue
        for scope in (basis, basis.get('baseline') or {}):
            for member in scope.get('members', []):
                assert refs._matches_identity(conn, member, refs._document(conn, member['doc_id']))
    if version['is_published']:
        basis = refs.candidate(version) or refs.published_basis(version)
        assert refs.matches_current(conn, version['skill_id'], basis)
print('通过版本数:', len(versions))
```

## 两机操作与剩余风险

此次没有提交、合并、推送、重启服务、访问中间机/验证机，也没有改数据库或旧快照。

后续由操作人按既有代码发布流程，将四个后端文件作为同一补丁部署至中间机和验证机；这是后续独立发布动作，本次未执行。两机都不需要运行数据迁移脚本、不需要备份后改写 basis，也不需要重新发布已有技能。新后端加载后，已有 basis 在比较时自动兼容，新生成 basis 直接使用文件身份。

两机各自步骤：

1. 确认运行后端已加载同一补丁，保留旧解析/切片历史、不可变技能快照及原回执。
2. 在各自既有只读诊断入口，按上面的 SELECT 与核心核验检查本机旧 basis。若有无法复算项，保留拒绝结果，调查文件真实变化或历史记录缺失；不要把当前身份直接覆盖成历史身份。
3. 由操作人按正常验收流程验证对应已发布版本试跑、源端导出预检与目标端发布预检；验证机重点复核先前两条漂移记录。这些业务操作会产生正常业务数据，未在本次只读实库验证中执行。

旧 digest 的兼容依赖原状态仍可复算：若曾存的是无 projection 的旧解析状态、或原历史 projection/parse 记录已被清除，且当前状态已变化，现有摘要不提供足够信息证明原文件哈希。本方案会继续拒绝，不能无证据放行。本机扫描没有这种情况；远端尚未核验。

旧记录验证失败时会多查历史 projection；新身份及仍匹配当前旧状态的记录不查历史。未增加缓存、索引、后台迁移或全量基准测试。本次没有实测线上延迟。

READY：本次代码修复、针对性单测、本机只读复现已完成；远端部署和业务验收待独立执行。
