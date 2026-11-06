# 病历问答页样式调整

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordqa`。
分支：`fix/record-qa-style`；基线：`539bf6834`。

目标：沿用普通对话页的视觉语言，只调整样式与布局。完成条件：保留现有元素、文案、aria-label、事件处理、表单提交、禁用逻辑和条件渲染，类型检查、相关现有前端测试与差异检查全部通过。

## 修改文件

- `frontend/src/components/chat/PatientRecordChat.tsx`：唯一修改的生产文件。
- `tasks/record-qa-style/report.md`：本报告。

参考了 `ChatView.tsx`、`ChatInputArea.tsx`、`PatientRecordDraftTag`、消息与执行过程组件，以及现有 UI 的 Button、Input、Select、Badge、Card、Alert。

## 区域变化

- 顶部病历信息：使用 surface 标题栏、细分隔线、outline 病历版本标签和次要说明文字；取消绑定使用小号 ghost Button，新版入口使用小号 link Button。
- 消息与空消息区：统一居中 760px 阅读宽度、滚动区域和留白；用户消息沿用普通对话的浅底圆角气泡，回答统一字号与行高。空消息时保留原有留白，不新增提示文案。
- 底部输入区：沿用普通输入区的 `max-w-[760px]`、`rounded-lg`、surface 背景、边框、轻阴影和聚焦边框。问题输入保持原有单行 input 和 Enter 提交行为，增高为主要输入区域；发送使用普通对话同款主色、36px 方形和圆角，保留“发送”文字。
- 次要工具：概况、分类、搜索和读原文收进紧凑工具行；使用小号 ghost/outline Button、32px Input 和同风格原生 select；重点输入放在其下。保留各自独立的 form、required、页码限制和原生 fieldset 禁用继承。
- 错误与刷新提醒：沿用普通对话的危险色/警告色浅底、细边框和小字样式；保持原有 role 和显示条件。
- 进度：改成与执行过程一致的浅底卡片、次要步骤文字和仅装饰的旋转提示；取消本次问答使用小号 outline Button，仍位于被禁用的 fieldset 外。
- 引用原明细：居中的浅底区域、小号主色链接及 ghost 关闭按钮；保留链接目标和 aria-label。
- 原件弹窗：说明文字统一为次要小字。

未改 API、状态管理、请求参数或接口类型；未新增依赖或设计 token。`source_kind !== "mda_medcase"` 的原文页码入口条件保留。

## 验证

以下命令在 `frontend/` 执行：

1. `./node_modules/.bin/tsc --noEmit --incremental false`：通过，退出码 0。
2. `npm run test:patient-records`：完整脚本通过，退出码 0；覆盖 27 个现有测试文件，包括 `PatientRecordChat.test.tsx`、`PatientRecordPicker.dom.test.tsx` 和 `PatientRecordSnapshotChat.dom.test.tsx`。历史版本引用、运行前刷新更新/回退等场景通过。
3. `node --import tsx src/components/chat/PatientRecordChat.live.dom.test.tsx`：通过，退出码 0；两种流式/轮询终态顺序回放通过，立即显示问题、显示终态答案、迟到进度不复活均通过。该文件不在上述 npm 脚本中，因此单独执行。

工作区根目录执行 `git diff --check`：通过，退出码 0。

另用 TypeScript AST 对比基线与修改后文件：请求和状态代码逐字一致；事件处理器、aria-label、表单属性、disabled 表达式、原有条件表达式及 JSX 文案一致。新增的消息外层仅按角色选择样式，旋转提示使用 aria-hidden。

首次验证发现原 `frontend/node_modules -> ../yxdp2/frontend/node_modules` 为失效相对链接，导致 tsc/tsx 无法找到。确认主仓依赖存在后，仅在本工作区将链接修正为 `../../yxdp2/frontend/node_modules`，随后以上检查全部通过；该链接未被 Git 跟踪，不涉及依赖安装。

验证范围为类型、静态对比和现有 DOM/回归测试，未进行真实浏览器视觉验收。未读取环境或密钥文件，未启动、重启或终止服务，未安装依赖，未执行 git add/commit/push。

VERDICT: READY
