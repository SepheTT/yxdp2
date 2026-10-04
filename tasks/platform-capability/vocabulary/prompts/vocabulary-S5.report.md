# S5 最小词库管理与批量审核界面

日期：2026-10-05。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab`。分支：`feat/terminology-s5`。

**实现与用户指定自动检查 READY。** 本片生产代码已实现，后端全量相对 origin/main 新增失败/错误 0；具体结果见下文。**方案 §7 / §8.5 的真实浏览器验收 NOT READY：浏览器访问被审批拒绝，不能宣称通过浏览器闭环。**

## 冻结目标、基线与边界

唯一目标：让管理员和现有获授权药师在管理页完成“选择医院 → 核对可访问的原词/出处 → 批量人工决定 → 草稿增改/停用 → 核对发布差异 → 发布”的 S5 流程。完成条件是服务端权限与出处 ACL 不扩大、批量操作原子性与 revision 冲突可见、草稿不影响当前快照、发布可供既有选取边界读取、旧 release / 固定材料不变，以及用户指定的自动检查完成。

依据用户 2026-10-05 已批准方案 `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md` §7。开工 HEAD 与 `origin/main` 均为 `b5e368afec5e0227b8a27c49b4f81e3ac1e2ee0f`（#639 已合并；包含 S1/S2/S4）。没有 fetch 或声称远端最新状态。

观察到的缺口：S2 已有 scope、人工草稿校验、不可变发布与固定引用；S4 已有候选/物理出现位置及来源 ACL。缺的是 API、页面和两者之间的审核状态协调。因此复用这些层，不新建数据库表、队列、模型建议或组织权限体系。

未修改 `.env`、模型配置、Skill 源/编译包、患者资料、S1/S2/S4 消费/收集实现；没有模型/OCR 请求、正式词库审批/发布、提交、推送或部署。实际索引保持不变。开工已有 S1/S2/S4/S5/v1 日志及 S5 prompt 均保留。

S3、S6、S7 不属于本片。新版本可见性的结论只适用于已有 S2 选取/冻结边界及其已接线消费者；不能称所有病历整理、用药清单和旧处方引擎已迁移。当前 Excel 表审核没有病历医院确认链，仍按原 S2 规则使用公共层，不从上传者单位推断医院。

## 交付与用户操作

入口 `/vocabulary`，沿用 Header/Main、PageSectionCard、Table、Select、Dialog、Input/Textarea 和 Toast。标准工作模式下，管理员或 `member + is_clinical_reviewer` 可见导航；管理中心提供管理员入口。普通 member、viewer 和 `chat_first` 不开放本页。

页面四块：

1. **来源医院**：列表、当前是否发布、医院名称核对依据；管理员可登记/修改医院名称对应。公共基础词库只读，来源不明单独显示。名称按既有 `match_key` 对应、唯一性约束和 revision 更新，不创建医院同义词自动合并机制。
2. **待审核写法**：选择医院后，每行是该院 × 类别 × 原始写法；显示可见出现次数、可访问出处、审核说明。支持 50 项分页、选择本页/清除选择；待审核、草稿、已发布、拒绝可分别查看。病历出处保留 version/page/unit 参数，表格出处通向原运行，并显示工作表/位置。
3. **草稿**：添加、修改、停用/恢复收录；类别和含义从已有概念底座选取，不能编辑概念定义。频次缩写以中文含义显示，保留每日两次与每 12 小时一次的区别、静滴与静注的区别。保存后明确提示“发布后才生效”。
4. **发布差异**：显示新增、修改、停用，以及前后含义和收录依据。首次发布与此前公共回退版本比较；公共底座落后时提示，不自动升级。管理员用页面内 Dialog 最后确认发布；相同内容可再次确认，S2 幂等逻辑不创建重复版本。

批量确认只允许同院、同类别、同目标概念；填写人工依据。拒绝和“标记含义不清”同样必须有理由。来源医院不明的候选不能直接变成医院别名或公共别名；待分类余文不能跳过原文类别/位置核对直接收入词库。它们仍可拒绝或保留含义不清。没有新增分类推断或公共别名提升流程。

全页不使用 `window.alert`、`window.confirm`、`window.prompt`。操作冲突用中文提示刷新；Dialog 内也显示失败原因，避免错误被弹层遮住。选择医院/状态/页面时清空旧选择和含义，迟到请求不能覆盖新页面数据。

## API 与权限

新增 `backend/app/api/v1/vocabulary.py`、`schemas/vocabulary.py`、`services/vocabulary_admin.py`，并注册到现有 `/api/v1`。

| API | 作用 | 权限 |
|---|---|---|
| `GET /vocabulary/scopes` | scope / 医院名称对应列表 | 管理员或指定药师 |
| `POST /vocabulary/scopes` | 人工登记医院名称与依据 | 管理员 |
| `PATCH /vocabulary/scopes/{id}/hospital` | 修改名称对应，校验 revision | 管理员 |
| `GET /vocabulary/scopes/{id}` | 草稿、概念选项、当前发布引用、差异、草稿 hash | 管理员或指定药师 |
| `PUT /vocabulary/scopes/{id}/draft` | 校验并保存草稿 | 管理员或指定药师 |
| `GET /vocabulary/candidates` | ACL 过滤后的分组列表/分页 | 管理员或指定药师；逐出处 ACL |
| `POST /vocabulary/candidates/batch` | 确认/拒绝/标歧义 | 管理员或指定药师；逐候选出处 ACL |
| `POST /vocabulary/scopes/{id}/publish` | 校验 revision + 预览 hash 后发布 | 管理员 |

API 不接收客户端指定的审核人身份。除既有 `get_current_user` / `get_db` 外，还从现有 users 表实时验证角色、`is_active`、`access_profile`、`is_clinical_reviewer`；能力撤销或账号停用后立即拒绝。指定药师不获得跨上传者患者访问权。

读请求使用 `Cache-Control: private, no-store`。先调用 S4 `visible_occurrences`，按原病历/文件/运行 ACL 过滤，再计算总数、每行次数和分页。因此不可读资料的原词、标识、短片段和计数不会进入候选响应。源引用经既有 `safe_ref` 筛选，不返回患者全文、服务端文件路径或患者姓名。

词库中已经人工批准的医院别名仍是 scope 级词库数据；不把草稿修改转化为额外患者访问授权。未授权候选 ID 直接提交也返回 404。

## 事务、差异与版本不变量

- 批量请求携带所有 candidate revisions；确认还携带 scope revision。按 scope → 排序后的 candidate 锁顺序执行。任一权限、状态、版本或概念校验失败，整批回滚，没有部分成功。
- 确认仅写医院草稿和候选 `draft`，不更新 active pointer。模型建议仍为空，没有模型写接口。
- 歧义使用已有表的 `status=pending, decision=ambiguous`，不为 UI 新建状态枚举；它仍不参与匹配/计算。拒绝保留 `rejected`，新出现位置或发布不会自动批准它。
- 草稿校验复用 S2 `_effective_payload` / `save_draft`：目标维度、完整概念、公共覆盖的人工确认、标准含义保护、禁止重复冲突全部保持。
- 差异比较不可变当前有效 payload 与拟发布有效 payload，先 `_plain`，避免冻结的 tuple 与 JSON list 导致伪修改。依据变更也进入差异。
- 发布校验页面预览的 `draft_hash` 和 revision，复用 S2 同一事务的不可变 release + active pointer。发布后只协调当前候选视图：精确匹配人工有效医院别名者关联本 release；已改义/停用者更新当前视图；拒绝项和待分类余文不被自动批准。原始 observations、历史 release、旧运行输入不改。
- 发布后候选状态更新若失败，release 插入、pointer 与候选状态全部回滚；无半发布。
- 新任务的选取边界读 active pointer，已有引用按 release/hash 加载，绝不回落最新版本。S2 的真实宿主材料重建回归本轮重跑通过；没有通过改历史 marker 或重算旧患者任务证明“旧运行不变”。

## 必需的页面声明与发现的问题

`frontend/src/lib/product-capability-registry.json` 注册一个页面，`product-capabilities.ts` 只对该页面判断 admin 或指定药师；sidebar/auth guard沿用现有职责字段。

第一次完整后端对照发现 3 项新增问题：新 `backendPolicyRef` 未登记，以及新增页面不在现有来源覆盖账中。修复限于该页面的两个审计声明：

- `security/product_capability_policy_catalog.py` 添加实际授权实现的审计 locator；它从不授予权限。
- 现有离线 compiler 和生成的 `runtime_capability_catalog_policy.json` 添加导航与策略来源键，均为 **support**、带本次 S5 授权来源；不新增 runtime 工具、可调用能力、执行器或全局策略。

另两项实现问题由定向验证/复核闭合：冻结 payload 比较产生伪 diff；草稿改义/停用后的候选视图与发布不同步。对应测试已通过。

## 自动检查

所有后端检查从 `backend/` 运行，使用用户指定的：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test \
  PYTHONPYCACHEPREFIX=/tmp/vocabulary-s5-pycache \
  .venv/bin/python -m unittest discover -s tests -t . -p 'test_*.py' -v
```

使用既有 `tests.support.test_env`：仅本地 `*_test` PostgreSQL、测试专用 Redis/存储、mock 模式与网络隔离；没有连接生产患者库或模型服务。新增 API 测试使用真实 PG 独立 schema + FastAPI TestClient，测试结束清理自己的 schema。

### 定向与前端

| 检查 | 实际结果 |
|---|---|
| S5 新增 API | 12 项通过 |
| S1 / S2 / S4 | 19 / 20 / 22 项通过 |
| 权限映射 / 当前能力来源覆盖 | 4 / 13 项通过 |
| 上述最终后端定向合计 | **90 项通过** |
| `frontend/` 下 `npx tsc --noEmit` | **通过** |
| Vitest：S5 | **6 项通过** |
| Vitest：现有 PPI / batch-check / fixed-workflow | **7 / 7 / 7 项通过** |
| Vitest 四文件合计 | **27 项通过** |
| sidebar 既有 target-state 检查 | **通过**（管理员预期入口相应增加） |
| 页面 route ledger | **76 physical = 76 tracked = 76 registered，通过** |
| 离线 capability compiler `--check` | **通过** |
| `git diff --check` | **通过** |

S5 API 覆盖：权限矩阵；停用/chat_first/职责撤销；可见次数与出处链接；不可见 ID 写拒绝；批量确认进入草稿；publication diff；scope / candidate CAS；拒绝/歧义理由；未知医院/待分类/跨维度/标准保护；医院名称登记/修改/重复；公共层只读；分页；草稿改义/停用后当前候选同步但不自动批准拒绝项；发布中途失败全事务回滚。

S5 前端测试覆盖：批量选择与 revision 请求；来源位置链接；批准不发布；药师无名称/发布按钮；拒绝/歧义；混合维度/未知医院禁确认；发布 Dialog 与预览 hash；原生 dialog 零调用；409 刷新说明；草稿停用与导航权限。Select 在局部 DOM 测试中替换为可访问的选择控件，Dialog/页面交互保留真实组件；这不是浏览器渲染验收。

依赖目录是指向主工作树的只读 symlink。Vitest 使用仓库外临时安装及配置，将 cache、Vitest 入口和 jsdom 指向可用位置；没有修改共享 node_modules、package.json 或 lockfile。最终临时 Vitest 为 3.2.7。实际运行命令：

```bash
# cwd=frontend；临时配置沿用 vitest.vocabulary.config.mjs，并包含现有三个 Vitest 文件。
/tmp/vocabulary-s5-vitest/node_modules/.bin/vitest run \
  --config /tmp/vocabulary-s5-all-vitest-config.mjs --configLoader native
```

route ledger 要求新页出现在 Git 索引，故只在 `/tmp` 使用独立 `GIT_INDEX_FILE`、object directory 和只读 alternate objects 运行检查；真实工作树索引未 stage。

### 中间轮测试残留的定位与清理

冻结代码后的独立全量诊断轮运行 11,823 项，87 failures / 149 errors / 66 skipped，344.728 秒；相对最初 main 基线多出 4 个 worker fixture `skills_skill_code_key` 冲突。本轮之前曾有两次全量诊断重叠运行，是测试安排失误，不能把这轮当作干净最终结果。

读取指定测试库发现两条 `skill_category=test`、`skill_name=skill-skill-a-/b-`、固定 `code-skill-a-/b-` 记录，创建时间均为本轮 2026-10-04 20:18:25 UTC；没有 case_skill_run、qc_run 或 primary_skill 的引用。原测试使用随机 `skill-a-<uuid>` ID，却只取前八位生成相同 skill_code；复用同一个测试库的重叠执行可产生该冲突。origin/main 上同一 6 项 worker 测试独立复现了相同 4 个错误。

只在 `pharmacy_review_vocab_test` 删除这两条**精确 ID + code + category + name + 创建时刻**匹配且无引用的本轮合成残留，未 reset/truncate 测试库、未清理其他 fixture 或生产数据。随后 origin/main 同一 6 项全过。生产/测试代码未因这个环境冲突修改；最终全量串行独立重跑，清理前日志保留为诊断证据。

### 全量与 origin/main 对照

正式基线是 `/tmp/vocabulary-s5-main-git` 中带 Git 元数据的 origin/main 同 SHA 隔离 checkout，使用同一解释器、指定测试库、命令及隔离规则。初始 archive 诊断不作为正式基线。实现中间轮也不当作最终结果。

| 代码 | tests | failures | errors | skipped | 秒 |
|---|---:|---:|---:|---:|---:|
| origin/main `b5e368afe` | 11,811 | 87 | 145 | 66 | 342.233 |
| 最终 S5（清理本轮残留后，串行） | **11,823** | 87 | 145 | 66 | 340.231 |

按 unittest 正式错误段（70 个 `=` 后的 `ERROR/FAIL: <完整 test id>`）提取与比较：**新增 0，main-only 0，共有 232 项既有问题**。新增 12 项恰为 S5 API 用例，全部通过。全量没有全绿，不能把 232 项既有问题写成已修复；本片未改相关代码，也不把两秒差异当性能证据。

基线既有问题包括 local-only fixture / manifest 缺失、若干旧测试从 backend 执行的根路径假设、过时 mock 和既有功能断言失败。对照 JSON 保留全部完整 test IDs，不只比较汇总数。

最终证据在仓库外 `/private/tmp/`：`vocabulary-s5-main.log`、`vocabulary-s5-accepted.log`、`vocabulary-s5-comparison.json`、`vocabulary-s5-targeted-final.log`、`vocabulary-s5-all-vitest.log`、`vocabulary-s5-tsc.log`、`vocabulary-s5-ledger.log`、`vocabulary-s5-final-files.json`；中间环境冲突证据为 `vocabulary-s5-final-clean.log`、`vocabulary-s5-diagnostic-comparison.json`、`vocabulary-s5-main-worker-repro.log`、`vocabulary-s5-main-worker-clean.log`。

最终源码哈希与测试前冻结的 18 个文件一致；HEAD/origin/main 仍为 `b5e368afec5e0227b8a27c49b4f81e3ac1e2ee0f`，真实索引为空。本报告为第 19 个交付文件；没有覆盖开工已有日志/prompt。

## 浏览器验收与未决项

按 Playwright 技能尝试了独立合成资料浏览器验收。只为此启动临时 Vite 页面和测试 PG schema 的 FastAPI；没有启动/替换 canonical 服务，也没有加载生产 `.env` 或患者数据。临时服务已停止，合成 schema 清理由测试 fixture 执行。

Playwright 默认用户缓存写入先被沙箱拒绝；改用临时 daemon/cache 后 Chrome 子进程因当前运行环境退出。随后 Computer Use 访问 `http://127.0.0.1:18081` 被浏览器自动审批明确拒绝，理由是用户未允许该地址访问。遵从“不得换途径绕过”的要求，停止所有浏览器尝试。

**没有截图、浏览器视觉验收、真实“收集→批准→发布→创建运行”浏览器闭环通过证据，也没有真实模型运行。** API/DOM 与 S2 固定材料回归各自证明其范围，不能替代浏览器验收。

Now 已交付 S5 代码和上述自动检查。Later 保留 S3/S6/S7、公共别名提升、来源不明词的人工类别/位置补充链以及额外跨用户患者授权；没有顺带实施。候选读取复用 S4 逐来源 ACL，没有进行大型队列性能评测或新增检索/缓存服务。

**结论：实现与用户指定自动检查 READY；方案要求的浏览器验收 NOT READY（审批阻断）。**
