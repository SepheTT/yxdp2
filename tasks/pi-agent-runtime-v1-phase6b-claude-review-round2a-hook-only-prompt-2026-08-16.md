你是独立只读 reviewer。不要修改文件、不要运行测试、不要提交。不要扩展搜索范围；最多读取下列文件和它们直接 import 的一个定义文件：

- `/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase3/packages/agent/src/harness/hooks.ts`
- `/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase3/packages/agent/src/harness/agent-harness.ts`
- `/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase3/packages/agent/test/harness/execution-primitives.test.ts`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/agent-runtime/src/runtime/manual-drive-adapter.ts`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/agent-runtime/package.json`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/agent-runtime/package-lock.json`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/agent-runtime/node_modules/@yxdp/pi-agent-core/dist/harness/hooks.js`

只回答一个命题：产品当前实际安装的 Pi 包，能否保证 `before_request` 或 `after_response` 的关键 Host/finalizer hook 抛错时，错误传播到调用方，且候选 assistant 文本不会被提交？必须区分 fork 源码与产品实际安装包。

输出不超过 600 字：
1. `Finding`（没有则写 None），必须含绝对文件路径和行号；
2. 因果链；
3. `Verdict: APPROVE` 或 `Verdict: CHANGES REQUIRED`。
拿到足够证据后立即停止，不要继续探索。
