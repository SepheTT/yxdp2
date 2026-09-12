# Chat 资料依据阅读组织：开发与验收记录

结论：**READY — 已完成获批的 UI-only 开发和零真实模型调用验收。**

基线：`main / 6c188eeed8d2e334222d18c14fc9d4dec3a3d3cb`。本次修改未提交、未推送、未合并、未部署中间机；无关用户文件未改动。

## 实现与安全边界

- `chat_evidence_display_service.py` 从持久化消息批量恢复冻结契约，复用 publication 校验及当前文献 ACL；只查询本次已引用文献和固定 projection/parse。
- 固定 artifact 仍经 repository 哈希及成员校验；正文逐条对照固定 IR 的文本、页内顺序、范围、分片凭据；表格核对表/行/结构哈希、IR 行序、位置和原已发布的表格上下文绑定。
- 不查询 latest 代替历史版本。整份投影按当前表格线性化器重建时可遇到历史窗口范围错误，因此展示层只重放本次引用，而不重新生成全体切片；没有跳过 artifact 完整性或本次引用校验。
- CoreMessage 不携带 `runtime_ref_id`；在 UI 服务中按持久化消息 ID 批量查询冻结运行，未扩大 LLM 消息契约。适配器保留 publication 所属消息，不和前后普通助手消息混淆。
- 后端只传文献身份、引用哈希、组与顺序、相邻关系等元数据；前端仍读取 publication 原有正文。章节导航只采用编号，不输出未引用标题中的医学断言。
- 共用组件覆盖 composable、独立资料解释、完整原文摘录。摘录默认展开；章节间、非连续摘录与续段边界保留。阅读排版用 CSS 自动换行，原始文本节点、二级原文、复制和导出内容不改写。
- 表格按 `page_no / page_order_index / row_index / window_index` 排序；`unit_index` 是窗口序号，不能充当表格行号。重复行仅在原行身份、文本、上下文及识别状态一致时折叠，保留所有出处。
- 缺失、冲突、损坏或无权限的附加结构安全回退，不将有效答案改成“资料不足”。无数据库、索引、publication、模型/审核配置的修改。

## 持久化数据回放

运行 `scripts/chat_evidence_display_replay.py`，5 个会话、10 份 publication、47 条原始引用。

| 会话 | 验证结果 | 额外查询 | IR / projection 读取 | 展示数据字节 | 展示构建耗时 |
| --- | --- | ---: | ---: | ---: | ---: |
| `ac7e6d8d-94e5-453f-a243-531d1e0b526c` | 原案例：9 引用 → 4 小节；6.3.5 跨页续段、6.3.6 相接窗口 | 6 | 1 / 1 | 6102 | 772.97 ms |
| `265ce04d-d50c-4c7c-8b7e-5a4cfa3ecff2` | 第二条答案：7 引用 → 2 表、6 不同行；第一条答案也接入 | 6 | 1 / 1 | 8041 | 111.75 ms |
| `3d3f3cde-1927-4d4e-b212-60596fb75188` | 独立文献：4 表格引用 + 1 正文引用，2 文献分别组织 | 7 | 2 / 2 | 3236 | 222.06 ms |
| `0238c866-6d12-48d1-b3ec-3a5e5b8bd24f` | 固定单文档：两份结果分别为 3 / 5 组 | 6 | 1 / 1 | 10913 | 93.04 ms |
| `2d4b96c8-73b6-4445-b905-34bb83cbe1c9` | 固定多文档：4 份原文发布分别 4 / 1 / 1 / 1 组 | 8 | 3 / 3 | 7584 | 310.89 ms |

耗时是一次顺序回放实测；首个样本包含进程首次导入，不是线上延迟基准。每个请求每个固定 IR/projection 最多读取一次；查询按文献版本数增长，不按引用数重复加载。5 个会话的核心消息 JSON 摘要在回放前后完全一致。所有受测组均无需回退。

原案例 publication hash 保持：
`sha256:916a4336200545f3b2246c626c55c0011c622352583338d70301c0a5be185cd9`。

回放前后 `agent_host_runs`、`domain_tool_jobs`、`review_runs` 数量一致；该脚本在 PostgreSQL READ ONLY 事务中执行，且查询代理拒绝非 SELECT。**0 新业务任务、0 真实模型调用、0 新生成/审核 token。**

## 自动测试与真实页面

- 后端 95 项通过：新增组织/权限/故障/加载次数测试，加原消息适配器、资料权限测试。
- 前端资料套件通过：20 项消息/契约测试、34 项组件测试、原文字符安全测试、3 项复制测试；另含原案例、独立文献、7 引用表格 fixture 和 12 类篡改/回退检查。
- Pi 首轮、API、DOM 回归通过；TypeScript `--noEmit --incremental false` 和 `git diff --check` 通过。
- 覆盖原文位置乱序、表格真实行序、窗口缺口、跨页分片不完整、页内顺序冲突、父成员冲突、相同正文不同版本、错误哈希、无权限及 artifact 异常；有效范围继续显示。
- 浏览器实际回放上述 5 个已有会话：普通资料区原案例 4 组；旧表格真实 DOM 为 2 表 / 6 行 / 7 source refs；独立文献分开；固定单文档分组正确；固定多文档的 4 个原文卡全部默认展开。
- 原案例刷新、离开后重新进入均为 4 组。桌面和窄屏检查通过；请求 390px viewport 时浏览器缩放下实际 CSS 宽度为 312px，`scrollWidth == clientWidth == 312`，资料组和标题可换行。验收后已恢复 viewport。
- 首次终态到重新取数的可选字段保留由消息映射/组件测试及现有终态 hydration 路径验证；没有为此新发真实问答。真实页面验收证明的是持久化 GET 和历史重入，不冒充新生成全链路测试。

复现命令：

```sh
PYTHONPATH=backend backend/.venv/bin/python scripts/chat_evidence_display_replay.py
PYTHONPATH=backend backend/.venv/bin/python -m unittest backend.tests.unit.test_chat_evidence_display_service backend.tests.unit.test_unified_chat_artifacts backend.tests.unit.test_library_access_service -q
cd frontend
npm run test:document-grounded-chat
npm run test:chat-pi-runtime
./node_modules/.bin/tsc --noEmit --incremental false
```

## 交付边界

3000 端口已显示本次修改。没有重切片、重解析、迁移数据库或润色答案，也没有修改 Skill、模型路由、审核与导出协议。其他旧证据契约、Fast Answer 独立来源卡和临床审方报告仍未迁移。

独立运行状态观察：本地 status 脚本仍报告 distillation worker 与后端代码版本标识不一致。本次只读展示不经过该 worker，未为此重启或调整其他进程；这里的 READY 不表示整套服务或中间机已更新。

Now 已完成。提交/推送/合并/部署需另行授权；其余增强及独立运行状态问题不并入本次修改。
