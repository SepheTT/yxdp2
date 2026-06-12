# Skill 模板 source-of-truth 规范（首例：yibao_appeal）

> 状态：生效（Phase 1 交付确定性 PR5，2026-06-12）。
> 适用范围：所有以"模板目录 → publish → runtime bundle"方式交付的 package/deep_agent skill；
> 本文以 `yibao_appeal` 为首例写定规则，因为它是当前唯一已发生"双份分叉"的 skill。

## 1. 结论（canonical source）

**canonical source = `backend/app/data/skill_templates/<skill_code>/`（git 跟踪）。**

对 `yibao_appeal`：canonical 是 `backend/app/data/skill_templates/yibao_appeal/`
（`git ls-files` 可证明该目录全部文件被 git 跟踪，含 `SKILL.md`、`scripts/`、`references/rule_export.db`）。

`storage/skill-templates/yibao_appeal/`（仓库工作区内的未跟踪目录）**不是源码**，
是历史上一次 publish staging 的落盘产物，已与 canonical 实质分叉（见 §5）。

## 2. 调查证据（4 个问题，file:line）

### 2.1 publish 读取哪份？

publish 脚本是 `scripts/publish_yibao_appeal_skill.py`，分两步：

1. **staging（canonical → storage 副本）**：`--stage-from/--stage-to`
   （`stage_bundle`，`scripts/publish_yibao_appeal_skill.py:196-274`）把
   `SKILL.md + scripts/ + references/` 从源目录复制到 storage 卷。脚本自带的标准用法
   （epilog，`scripts/publish_yibao_appeal_skill.py:760-761`）明确写的是：
   `--stage-from backend/app/data/skill_templates/yibao_appeal --stage-to /data/storage/skill-templates/yibao_appeal`。
2. **publish（DB 写入）**：`--execute` 时 preflight 校验并使用的是 `--bundle-root`
   指向的 **staged storage 副本**（默认 `DEFAULT_BUNDLE_ROOT = "/data/storage/skill-templates/yibao_appeal"`，
   `scripts/publish_yibao_appeal_skill.py:73`；preflight 见 `:164-188`），随后把这个路径写进
   `skill_versions.bundle_root_path`（UPDATE 语句，`scripts/publish_yibao_appeal_skill.py:509-533`）。

即：**publish 的 DB 写入只看 staged 副本；canonical → staged 的唯一桥梁是 staging helper。**
如果跳过 staging、直接 `--bundle-root` 指向一份旧目录，发布出去的就是旧内容——这是本规范要堵住的口子。

### 2.2 seed/export 的资产引用哪份？

runtime seed 导出**不直接读任何模板目录**，而是从 DB 行反查 bundle：

- `scripts/runtime_seed_lib.py:664-684`：遍历 `skill_versions` / `skill_packages` 行，
  对 `bundle_root_path` 调 `add_bundle_ref()`（`:677`、`:683`）。
- `scripts/runtime_seed_lib.py:686-706`：解析该路径（`_resolve_existing_dir`，`:304`），
  位于 storage 下的按 `storage/<相对路径>` 归档进 seed 包。
- 导入侧：`_prepare_row_for_import`（`scripts/runtime_seed_lib.py:864-882`）把
  `bundle_root_path`/`snapshot_path` 经 `_rebase_storage_path`（`:851`）重写到院内 `STORAGE_ROOT`。

即：**seed/export 引用的是 publish 时 DB 指向的那份 staged storage 副本**。
staged 副本错，seed 包就错，院内导入后也错——错误会沿链路无声传播。

### 2.3 运行时 bundle 来源是哪份？

deep_agent tool runtime 执行时读取版本元数据里的 `bundle_root_path`：

- `backend/app/services/deep_agent_tool_runtime_service.py:694`：
  `bundle_root_raw = _resolve_bundle_root_path(version_meta.get("bundle_root_path"))`；
- 路径解析函数 `_resolve_bundle_root_path` 见 `:378-402`（优先用已存在的本地目录，
  否则经 `normalize_stored_path` 重定位到 STORAGE_ROOT）。

即：**运行时执行的就是 `skill_versions.bundle_root_path` 指向的 staged 副本**，
不会回头读 `backend/app/data/skill_templates/`。

### 2.4 `storage/skill-templates/` 在代码里扮演什么角色？

代码里对它只有四类引用，没有任何一处把它当作"可编辑源码"：

| 引用 | 角色 |
|---|---|
| `backend/app/services/bootstrap.py:637`（`PPI_SINGLE_AGENTIC_TEMPLATE_DIR = ... / "storage" / "skill-templates" / "ppi-single-agentic"`） | bootstrap 种子模板（**特例**：该子目录连同 `bingli-zhikong-new`、`shuguan-notice` 是 git 跟踪的，属历史遗留的"源码放在 storage 下"做法，不作为新 skill 的范式） |
| `backend/app/services/skill_package_service.py:243`（`_allowed_package_roots` 把 `<repo>/storage/skill-templates` 列入白名单） | 允许的 bundle 读取根（**只读白名单**，不是写入目标的语义承诺） |
| `scripts/runtime_seed_lib.py:121`（`STORAGE_KEY_RE` 含 `skill-templates/` 前缀） | seed 归档/还原时识别 storage key（**搬运用**） |
| `scripts/publish_yibao_appeal_skill.py:73`（`DEFAULT_BUNDLE_ROOT=/data/storage/skill-templates/yibao_appeal`） | publish staging 的**落盘目标**（构建产物） |

结论：对 `yibao_appeal` 而言，`storage/skill-templates/yibao_appeal/` 是
**构建产物/staging 落盘 + 历史快照**，git 不跟踪
（`git ls-files storage/skill-templates/` 只列出 ppi/bingli/shuguan 三个目录，没有 yibao_appeal）。

## 3. 目标链路（写定）

```
canonical source（backend/app/data/skill_templates/<skill_code>/，git 跟踪、可 review）
   │  publish 脚本 staging（--stage-from canonical --stage-to storage 卷）
   ▼
staged bundle（/data/storage/skill-templates/<skill_code>/ 等 storage 路径）
   │  publish --execute：preflight + 写 skill_versions.bundle_root_path
   ▼
immutable runtime bundle（DB 行 + storage 目录；发布后不得手改）
   │  runtime：deep_agent_tool_runtime_service 按 bundle_root_path 执行
   │  seed/export：runtime_seed_lib 按 bundle_root_path 归档 → 院内 import 重定位
   ▼
院内运行（bundle 内容与中间机发布内容逐字节一致，sha256 在 seed manifest 中可核）
```

## 4. 非 canonical 副本的角色定位与禁令

- `storage/skill-templates/<skill_code>/` 等 staged 目录的角色**只能是**：
  缓存 / 构建产物 / 历史快照。**不得继续承担源码角色。**
- **任何业务修改（SKILL.md、scripts/、references/）必须发生在 canonical
  （`backend/app/data/skill_templates/`），经 git review 后通过 publish 脚本 staging + publish 流转。**
  直接编辑 staged 目录后发布 = 绕过 review 的影子源码，禁止。
- 重新 publish 时**必须重新执行 staging**（`--stage-from canonical`），不得复用旧 staged 目录直接
  `--execute`（旧目录可能是任意历史时点的快照）。
- `publish_yibao_appeal_skill.py` 已加守卫：顶部注释块声明 canonical 路径；
  `stage_bundle` 在 `--stage-from` 不在 `backend/app/data/skill_templates/` 之下时向 stderr 打印大写 WARNING
  （保留 warning 而非硬失败，是为了不破坏中间机/容器内挂载路径的合法变体，但任何此类用法都应在交付记录里说明）。
- bootstrap 特例（`storage/skill-templates/ppi-single-agentic` 等 git 跟踪目录）维持现状，
  但**新 skill 不得再把源码放进 `storage/`**；后续迁移这些遗留目录到 `backend/app/data/` 属独立工作，不在本 PR 范围。

**门禁声明：本规范生效（即本文档与 publish 脚本守卫合入）之前，不启动 Phase 4 `yibao_appeal` 回归 MVP。**
本文档合入即视为该前置项完成。

## 5. yibao_appeal 两份副本当前差异（事实记录，2026-06-12 diff 核验）

canonical（`backend/app/data/skill_templates/yibao_appeal/`）相对
storage 份（主工作区 `storage/skill-templates/yibao_appeal/`，2026-05-27 落盘）的
关键差异包括（**非穷举**）：

1. **scripts/ 差一个文件**：canonical 独有 `assemble_external_result.py`
   （external API `artifact_json` 结果 `/output/yibao_appeal_result.json` 的组装脚本）；storage 份没有。
2. **SKILL.md 强制规范只在 canonical 存在**，storage 份均缺失：
   - `audit_result.json` 必须写入 `/output/audit_result.json`，禁止写 `/work/`；
   - 可用 `python3 /skill/scripts/validate_result.py` 自检并按错误迭代直至通过；
   - 禁止手工写入 `/work/validation.json`、`/output/yibao_appeal_result.json`、
     `/output/医保自查报告.md`、`/output/医保综合审核报告.md`、`/output/医保申诉报告.md`；
   - 禁止模型自行运行 `assemble_self_audit_report.py` / `assemble_comprehensive_report.py`，
     最终校验与报告生成由**运行时在收尾阶段确定性执行**；
   - 药品禁忌争议点必须绑定说明书/医保目录/规则库依据，否则输出 `insufficient_info`。
   storage 份的流程仍是旧版"校验通过后模型自己执行 assemble_*.py 生成最终报告"。
3. **其余 scripts 内容亦已整体漂移**：除上述 canonical 独有文件外，scripts/ 下还有
   11 个文件两份内容不同（canonical 为新），其中含行为性差异，例如：
   - `validate_result.py`：canonical 增加了 `/work/audit_result.json` 路径漂移的
     恢复回写（agent 误写 `/work` 时回迁到 `/output`）和药品政策证据类型集合
     `DRUG_POLICY_EVIDENCE_TYPES`；
   - `match_rules.py`：canonical 增加了"药品可能只有医嘱、尚未形成 fee_item"的
     医嘱项（order item）合并匹配；
   - `appeal_utils.py`：canonical 的患者库 sqlite 候选发现更宽（优先 `ENC-*.sqlite`，
     否则回退到任意非 `rule_export` 的 `*.sqlite`），storage 份只认 `ENC-*.sqlite`。

**风险定性**：storage 份缺上述强制规范，意味着**若被误当源发布（直接 `--bundle-root` 指旧目录，
或从它重新 staging），业务行为会回退**——模型可手工生成/伪造最终 artifact、绕过运行时确定性收尾校验，
且 external API 的 `yibao_appeal_result.json` 组装脚本缺失。这正是 §4 禁令存在的原因。

## 6. skill_code 与 external_skill_id 区分

两套命名属于不同层，**交付文档不得把 external ID 当内部 code**（反之亦然）：

| internal `skills.skill_code`（DB/发布脚本实际值） | 代码证据 | external_skill_id（调用方可见） |
|---|---|---|
| `chart_qc_0519` | `scripts/publish_chart_qc_0519_skill.py:20` | `chart_qc_0519.v1` |
| `chart_qc_0603` | `scripts/publish_chart_qc_0603_skill.py:20` | `chart_qc_0603.v1` |
| `platform-ppi-single-agentic-v1` | `backend/app/services/bootstrap.py:633` | （无已记录的现网 exposure） |
| `platform-ppi-single-json-v1` | `backend/app/services/bootstrap.py:2118` | `ppi_single.v1`、`ppi_single_0601.v1`（现网 DB exposure，均指向 version `c78edaca-…`） |
| `yibao_appeal` | `scripts/publish_yibao_appeal_skill.py:69` | `insurance_appeal.v2` |

说明：

- internal `skill_code` 是 `skills` 表主标识，发布脚本/bootstrap 用它做 upsert；
  external_skill_id 是 `external_skill_exposures.external_skill_id`，由管理员建 exposure 时指定，
  **存在于 DB，不在代码常量里**（PPI 两条的现网取值见
  `tasks/middle-machine-offline-release-prep-plan-2026-06-08.md:118-126` 的现网 DB 摘录：
  `ppi_single.v1` 与 `ppi_single_0601.v1` 均指向 version
  `c78edaca-1bd3-44bc-9d6d-930f56fd2b2e`，而该 version 属于
  `platform-ppi-single-json-v1`（同文 `:75-76`）；`platform-ppi-single-agentic-v1`
  目前无已记录的现网 exposure）。
- 注意混淆点：`scripts/build_chart_qc_0519_package.py:38` 里的
  `SKILL_CODE = "platform-chart-qc-0519-v1"` 是 **package 元数据 code**，
  不是发布到 DB 的 `skills.skill_code`（后者是 `chart_qc_0519`）。
- **verify/readiness 输出两者并列，引用之即可**：`scripts/hospital-offline-verify.sh:424-427`
  以 `{skill_code: external_skill_id}` 映射做期望表（`{"chart_qc_0519": "chart_qc_0519.v1", ...}`），
  按 `skill_code` 查 `skills`（`:462` 写入 `summary["skills"]`），按 `external_skill_id`
  查 exposures（`:487` 写入 `summary["exposures"]`），回执里两者并列；
  `insurance_appeal.v2` 为 optional exposure（`:430`），缺席不阻塞 Phase 1 交付。
