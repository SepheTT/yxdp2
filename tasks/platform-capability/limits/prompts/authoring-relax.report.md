# 创建助手限额放宽报告

日期：2026-10-05。分支 `fix/limits-authoring`；worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-auth`。
开工时冻结基线 `origin/main = HEAD = 32f9c4f35a47287cf1e993d4a7ebce48335343e2`。审计三节仅作为只读定位依据，已核实当前代码。未提交、未调用真实模型、未改模型路由或生产运行状态。

## 冻结目标与根因

目标：新创建／修订对话的合法需求、回复、机器校验信息不因纯格式限额丢失；必要预算省略有确定标记；展示裁剪能获取全量。
完成条件：定向复现通过；最终 worktree 全量与 origin/main 干净导出逐 test id 对比新增失败为 0；前端 `tsc --noEmit` 通过。

观察到的链路：API 接受 8000 字 → run_turn 所有保存分支只存 2000 字 → Redis 的三个完成分支只留末 40 项且没有其他全量会话持久副本 → Skill／Workflow 上下文再取末 16 项。校验器多处只留前 20 项，工具循环又把结果 JSON 裁为 4000 字，导致尾部原因缺失或 JSON 残缺。schema 的名称、说明、字段和备注上限让原本合法草稿失败，历史字段投影还会再次裁剪。

## 七项落实

1. 成功、ask/refuse、失败、异常分支的 user／assistant 内容全量保存；初始 description 不裁剪。既有丢失内容无法凭空恢复，本次保证后续写入。
2. Skill 与 Workflow 共享 `_model_conversation`：预算内全部历史；超预算保留最早 user 需求及可容纳的最长连续近期后缀，中间为 `已省略 N 条（第 a–b 条）`。编号是过滤后的用户／助手消息的 1-based 顺序；不把宿主失败事件当用户需求。原始历史始终留在会话中。
   估算为 `0.5 × 字符`；选取预算 40000 token（80000 字符），计入历史 JSON 外壳、省略标记和本轮需求字符；工具步骤不占历史正文预算。理由是用户提供的 qwen3.8-27b 首／中／尾查找实测：56643 实际输入 token 通过、113242 失败，40000 留出系统提示、能力目录、当前候选与工具结果余量。此实验是输入查找下界，不是长文推理认证。这里是历史／本轮需求预算，不是全调用精确 tokenizer 或总输入保证。
3. Redis 没有额外全量副本，故三个存储完成路径移除末 40 项切片。沿用原 Redis TTL、WATCH/MULTI、一轮原子晋升；未新增存储机制。模型省略不影响完整会话 API 读取。
4. 标准输入及审计 schema 内消息边界同步到 32000 字；超出 422 的中文提示为“单条需求最多支持 32000 字；请分段发送，已输入内容不会被截断。”前端按 Unicode code point 计数，与 Python len 一致；移除会静默裁剪粘贴的 HTML maxLength，以计数、分段提示和禁止超限提交落实准入。
5. Skill／Workflow 原始 blocking 完整返回模型，包含 session 联合校验；移除工具结果 JSON 的 4000 字切片，错误参数回显／诊断也完整交付。公共错误仍仅发布既有宿主错误码与安全中文说明，原秘密值／内部路径隔离机制不变。
6. `build_diff` 和会话 trace 全量保存。公共 diff 预览前 200 项，附 `total/truncated`，超限携带 `entries_all`；trace 预览前 32 项，附 `tool_trace_total/tool_trace_truncated/tool_trace_all`。均由现有受 ACL 保护的 session 响应提供全量，前端可展开，无新端点。前端 12 项 diff 预览明确显示总数、截断提示和“查看全部变更”。
7. 下面逐项列出审计“创建助手schema”的全部 29 个 d 类上限。没有任意换一组更大的名称／说明数字；纯格式硬上限移除，内容全量保留，不需伪造截断标记。机器非空／类型／成员校验和外层输入、模型输出、bundle、资源成本保护仍成立。输入的 32000 和上下文 40000 是本任务明确给定的防失控预算。

## schema d 类逐项处理（位置为审计基线行号）

| 字段 | 原上限 | 处理 | 理由 |
|---|---|---|---|
| `backend/app/schemas/general_authoring.py:19`<br>label字段/数组约束 | max_length=120 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:20`<br>value字段/数组约束 | max_length=200 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:27`<br>label字段/数组约束 | max_length=80 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:30`<br>description字段/数组约束 | max_length=300 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:31`<br>options字段/数组约束 | max_length=50 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:50`<br>description字段/数组约束 | max_length=500 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:51`<br>required_keys字段/数组约束 | max_length=32 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:70`<br>fields字段/数组约束 | max_length=32 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:88`<br>fields字段/数组约束 | max_length=32 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:126`<br>display_name字段/数组约束 | max_length=255 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:131`<br>index_status字段/数组约束 | max_length=80 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:138`<br>path字段/数组约束 | max_length=240 | 移除 240 字格式上限；路径完整保留。 | 安全路径、秘密文件、重复路径规则与 bundle 字节预算继续由原校验器执行。 |
| `backend/app/schemas/general_authoring.py:163`<br>prompt_template字段/数组约束 | max_length=8000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:166`<br>system_prompt字段/数组约束 | max_length=8000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:276`<br>purpose字段/数组约束 | max_length=300 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:278`<br>default字段/数组约束 | max_length=2000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:303`<br>AuthoringDisplayName字段/数组约束 | max_length=120 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:304`<br>AuthoringDescription字段/数组约束 | max_length=1000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:310`<br>open_questions每条字段/数组约束 | max_length=2000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:311`<br>open_questions字段/数组约束 | max_length=8 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:328`<br>assistant_text字段/数组约束 | max_length=2000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:330`<br>display_name字段/数组约束 | max_length=120 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:331`<br>description字段/数组约束 | max_length=1000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:354`<br>description字段/数组约束 | max_length=8000 | 改为 32000 字防失控准入；完整保留，超限明确中文提示分段。 | 初始需求、标准对话及 schema 内实验消息采用一致边界；不通过浏览器 maxLength 裁粘贴内容。 |
| `backend/app/schemas/general_authoring.py:362`<br>display_name字段/数组约束 | max_length=120 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:363`<br>description字段/数组约束 | max_length=1000 | 移除纯格式硬上限；完整接受、保存和交付。 | 长度或条数本身不证明内容无效；保留原非空、类型、唯一性、成员及秘密值校验。 |
| `backend/app/schemas/general_authoring.py:402`<br>message字段/数组约束 | max_length=8000 | 改为 32000 字防失控准入；完整保留，超限明确中文提示分段。 | 初始需求、标准对话及 schema 内实验消息采用一致边界；不通过浏览器 maxLength 裁粘贴内容。 |
| `backend/app/schemas/general_authoring.py:437`<br>description字段/数组约束 | max_length=8000 | 改为 32000 字防失控准入；完整保留，超限明确中文提示分段。 | 初始需求、标准对话及 schema 内实验消息采用一致边界；不通过浏览器 maxLength 裁粘贴内容。 |
| `backend/app/schemas/general_authoring.py:463`<br>message字段/数组约束 | max_length=8000 | 改为 32000 字防失控准入；完整保留，超限明确中文提示分段。 | 初始需求、标准对话及 schema 内实验消息采用一致边界；不通过浏览器 maxLength 裁粘贴内容。 |

## 同步链路与范围

对应历史字段投影不再裁 label／value／description／options／fields；Workflow identity 保存完整名称说明，初始名称不再取前 60 字；legacy draft reply 与 Workflow 导入名称说明不裁剪。ask/refuse 和 finalize notes 工具 schema、解析与会话保存同步移除 2000 字／8 条门槛。校验／错误拼接不再取前 5／8／20 条。

未修改工具调用／模型轮次（Skill 41、Workflow 64）、墙钟、模型输出 8000 token、20 轮会话准入、bundle 文件数／字节数、并发／应用租约、Redis 超时与 TTL。标识符及秘密值 c 规则、证据绑定／ACL、运行时资源成本规则不变。
审计中“创建助手投影”列的 bundle 读取保护、generation token 参数与 V2 node label 属于其他资源／运行时兼容投影，本次不改其政策；“创建/V2 前端”和临床 solidify 入口不在本次七项范围。没有扩大到 V2 编译器／注册表或临床创建流程。

## 验证

最终全量：

| 代码 | tests | failures | errors | skipped | 耗时 |
|---|---:|---:|---:|---:|---:|
| 开工时 origin/main 的干净 git archive 导出 | 11884 | 91 | 296 | 66 | 477.219 秒 |
| 最终 worktree | 11902 | 90 | 294 | 66 | 398.539 秒 |

两次全量均非全绿；基线本身已有失败。按 test id（含失败的 setup/teardown hook）取集合，**新增失败 ID = 0**。本任务新增 18 项测试全部通过；另有 2 个旧测试改名，新增 ID 共 20、移除 ID 共 2。与基线相比 3 个失败 ID 未再失败，不把这一环境差异算作本次修复成果。
完整机器比较见 [authoring-relax.test-comparison.json](authoring-relax.test-comparison.json)，包含两边全部 test id、失败状态及增删差异。退出码均为 1，报告没有把继承失败说成全量通过。

实际命令（两次只增加 `-v` 以捕获逐 test id）：

```bash
# cwd: /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-auth/backend
PYTHONPYCACHEPREFIX=/tmp/pycache-auth /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
# cwd: /private/tmp/authoring-main-32f9c4f/backend，执行相同命令
# 导出采用开工时 origin/main 的 git archive，无主仓库 app 导入
# cwd: worktree/frontend；node_modules 只软链主仓库，没有 npm install
npx tsc --noEmit
```

全量原始日志：`/private/tmp/authoring-main-tests.log`、`/private/tmp/authoring-worktree-final-tests.log`；定向日志：`/private/tmp/authoring-focused-delivery.log`。测试自带隔离将 `LLM_MOCK_MODE=true` 并禁止非 loopback 网络，新增测试仅用伪模型和伪 Redis。没有真实模型调用。
第一遍 worktree 全量发现了新测试模块的临时导入错误；已修正后重新跑完整 discovery，以上表格仅使用最终重跑。

定向交付套件 320 项通过（含新增 18 项限额测试）；前端 `npx tsc --noEmit` 通过。现有 `AuthoringWorkflowFlagGate.dom.test.tsx` 6 项通过；没有声称做过浏览器人工视觉验收。
旧测试中两条纯格式拒绝断言已改为“长内容接受且完整、空／非法结构拒绝”，并更新 test 名称；没有删除秘密值、并发或资源反例。

## 收尾 Git 核实

`git diff --check` 通过，HEAD 保持 `32f9c4f35a47287cf1e993d4a7ebce48335343e2`，没有提交或暂存。
测试期间外部操作将共享 `origin/main` 推进到 `8ef4cc771a529f7ec378b8750c7fbcfdb5a9eb64`（术语 S3 与 PPI run-3 合并）。已重新读取该增量：没有本次修改文件的重叠，当前 worktree 文件未被外部修改；有 V2 下游服务变化，因此本报告不宣称验证了推进后的主线组合。保持原冻结基线，不自动 rebase、合并或改动其他任务。将来整合最新主线是独立 Git 阶段。
用户原有 `tasks/platform-capability/limits/` 审计／提示／日志保留；仅新增本报告及机器比较文件。无需新增服务、真实模型测量或扩大评测范围。

READY
