```text
请审查并完成本次创建入口修复的交接。

工作区：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-createfix
分支：fix/create-entry-routing
基线/当前 HEAD：a34565ef70384fd177d48717c314dec4e256ac18
所有修改仍未提交，先自行执行 git status、git diff 和读取新增文件，不以报告结论代替审查。
报告：tasks/create-entry-routing/REPORT.md
原始回归：/Users/ryan/.yxdp2/ppi-small-model-exp/create-regress/REPORT.md

范围：仅修入口分流。普通新建，只有选择“逐条检查病历”且同一个 authoring_bridge_runtime 批准函数成功，才进入 v3 → Bridge；表格、资料/文档及未批准机器走旧 DescribeFirst/表单。已有 v3 未批准时首屏提示并提供原方式新建入口。工作流、后端门禁、既有版本不变。
非目标：模型或批准配置变更、数据迁移、运行协议/生成器重构、全量测试、两机操作、业务库写入、服务重启。
不要调用真实业务模型，不要修改本机注册表或批准。业务库只读，写测试仅 *_test。

先做只读 review，不改代码、数据库、运行状态、分支或计划。没有指定待关闭 finding，本次审查限定当前 diff 与上述因果链，不重开平台架构。仅将直接阻断目标/安全/一致性/合并的问题定为 P0/P1；P2 另列，不能自行扩范围。
重点：静态只读路由不被 UUID 草稿路由遮挡；批准结果复用真实 owner；未批准/查询失败不挂载问卷或 Bridge；旧 DescribeFirst 按钮与旧材料步骤恢复；表格与问答不会进病历 Bridge；批准病历选择不会因自动保存被旧草稿挤掉；已有草稿在首屏拦截、内容不改；工作流不走新门禁。

已完成自动化：test:authoring-forms 398、test:b2-bridge 79、test:workflow-cards-runs 23；tsc 通过；相关后端 27 模块 569 项通过。详见 evidence/test-summary.json 和日志。不要把这些称为浏览器或真实模型生成通过。

尚缺真实浏览器复核：本轮 Chrome 启动被沙箱拒绝，内置浏览器宿主不可用。请在可用浏览器环境运行本工作树独立预览，用接口拦截模拟批准/未批准，不改真实配置，不连接真实业务后端写接口。
独立预览可参考（只启动本工作树测试进程，避免重启既有服务）：
    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-createfix/frontend
    WATCHPACK_POLLING=1000 NEXT_DIST_DIR=.next-dev-createfix NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:3017/api/v1 API_PROXY_TARGET= node node_modules/next/dist/bin/next dev --hostname 127.0.0.1 --port 3017
浏览器请求 /api/v1/general-authoring/forms/bridge-availability 时分别返回：
    {"success":true,"data":{"available":true}}
    {"success":true,"data":{"available":false,"reason":"bridge_runtime_approval_required"}}
认证、目录、草稿和其他 API 也必须用合成响应拦截；不允许透传生成/试跑或真实写请求。
浏览器场景：三类型×两状态；资料类可在旧表单选 document；已有 v3（带/不带 checkpoint）未批准首屏提示且没有 /forms/{id}/bridge；获批病历仍可进入原问卷/Bridge；工作流不受影响；保存/返回可用。留实际 URL、可见结果、请求摘要、确认存在的截图路径。浏览器无法运行就继续标未完成，不合并。

R1 冲突：LightQuestionnaireWorkspace 仅 recordOnly 参数、初始 record、材料选择禁用三处；api.ts 新函数为相邻四行。BridgeWorkspace、其 DOM 测试及 R1 后端文件都未改。packet_narrative_* 未改。

输出用一个完整外层代码块，不嵌套代码块。列 Scope Verdict、P0/P1（无则明确无）、P2、真实验证与未测项、Now/Later/Not needed；最后给 APPROVE / CHANGES REQUIRED，并另给 READY / NOT READY。
只有审查通过和浏览器通过后，才按用户授权由你提交、合并。Sol 未提交也未合并。若有实质修复，保持同一范围并复核受影响测试，不覆盖其他分支工作。
```
