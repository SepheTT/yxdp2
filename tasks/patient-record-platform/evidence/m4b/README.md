# M4-B 前端验证

工作目录：`frontend/`。本次只执行前端检查，没有启动或停止服务，没有运行后端测试。

| 命令 | 结果 | 记录 |
|---|---|---|
| `npm run test:patient-records` | 退出码 0；29/29 通过 | `test-patient-records.log` |
| `npm run test:route-ledger` | 退出码 0；75/75 路由登记一致 | `test-route-ledger.log` |
| `npm run test:phase0-capabilities` | 退出码 0；登记检查通过，Node 测试 8/8 通过 | `test-phase0-capabilities.log` |
| `npx tsc --noEmit -p tsconfig.json` | 退出码 0；无诊断输出 | `tsc.log` |

覆盖的新增 DOM 情形：七维度计数和空状态；检验按名称、单位和时间分组；医嘱组合提示；多处来源及页级定位说明；四种整理状态；分类阶段轮询；从出处回到对照并调用定位回调。

浏览器实机验收未在此工作中运行；1366、1440 和窄屏的视觉表现仍需在 M4 浏览器验收中复核。
