已完成 M1.4 界面与准入，以及 M1.5 的作废、恢复界面。未改后端，未连接应用库、启动服务、提交或推送。浏览器与真实 PDF 验收尚未进行。

### 文件

- **新增页面：**[列表](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/app/(reviewer)/patient-records/page.tsx)、[上传与身份确认](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/app/(reviewer)/patient-records/uploads/[uploadId]/page.tsx)、[详情](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx)。
- **新增共享组件与逻辑：**[按页原件阅读器](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordReader.tsx)、[状态横幅](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordStatusBanner.tsx)、[操作确认框](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordActionDialog.tsx)、[身份与筛选逻辑](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/lib/patient-records.ts)，以及对应的两个新增测试文件。
- **修改接线：**[API 客户端](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/lib/api.ts)、[导航及测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/layout/sidebar-data.ts)、[准入](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/lib/auth-context.tsx)、[能力登记表](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/lib/product-capability-registry.json)、能力类型及现有测试、[测试脚本](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/package.json)。
- 检查记录见 [M1.4 证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.4/README.md)。

### 实际页面结构

```text
列表：Header
      标题                         [上传病历]
      [搜索] [处理情况] [有效/已作废] [上传人·管理员]
      患者 | 就诊信息 | 处理情况 | 查看/去确认 · 更多
                                     [上一页] [下一页]

上传：Header → 拖放/选择 PDF → 字节进度 → 已接收状态
      ┌ 身份确认：候选号码、出处、修改依据、保存方式 ┐
      └ 原件核对：单页、翻页、页码跳转、缩放、高亮 ┘
      窄屏时两区上下排列

详情：Header → 患者/医院/号码摘要  [上传版本] [操作]
      真实状态或作废横幅
      单页原件阅读器：翻页、页码跳转、左右键、缩放
```

复用了 `Header`、`Main` 和现有的 `Button`、`Input`、`Table`、`DropdownMenu`、`Dialog`。原页使用后端单页 PNG 接口按需加载；`SourcePdfCanvas` 需要先获取整份 PDF，不适合这里近 100 MB 文件的首次阅读。

**状态处理：**上传显示已发送字节和服务端保存等待；身份识别进行中可先看原件，未找到或失败可手工添加。冲突候选须选择，手工添加或更正须选择修改依据；追加已有就诊时展示匹配依据与冲突，且不预选。确认后直达详情。有效、已作废、只读、无权限、页图加载失败和接口错误均有明确显示；写入使用版本修订号，冲突提示“内容已被更新，请刷新后重试”。地址栏只保存页码、版本和筛选引用，不写入搜索的姓名或证件号。

### 检查结果

在 `frontend` 执行：

| 命令 | 结果 |
|---|---|
| `npm run test:patient-records` | **8/8 通过** |
| `npm run test:route-ledger` | **通过**，75 个页面与登记路由一致 |
| `npm run test:phase0-capabilities` | **通过**，含 75 条能力记录、25 个 feature flag 检查 |
| `npx tsc --noEmit -p tsconfig.json` | **通过**，零诊断 |

**仍不理想：**后端暂无列表关键词搜索接口，当前搜索需逐页读取可见记录后在浏览器筛选；记录量大时会慢。管理员的上传人筛选目前需输入账号编号。单页 PNG 放大到较高倍率时也可能模糊。这些需要在真实浏览器和样例 PDF 验收中观察，再决定是否扩展接口或阅读器。