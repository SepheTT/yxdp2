# M2.5 前端实现与离线验证（2026-09-26）

## 完成条件

- 上传后、身份确认前后使用同一个 `RecordProgress`，只显示 `/progress` 的持久化计数；处理中每 2.5 秒轮询，`recognition_status=complete` 后停止。
- 详情页在当前上传版本内，按页读取转录，并可切换原件、转录、对照；页面列表可收起和按失败、低可信度筛选。
- 失败页可看原件和提交单页重试；进度、页面列表、原图、转录各自显示局部错误与重试入口。

## 接口及位置契约

- 后端页面列表使用 `filter=all|failed|low_confidence`；上传原页 PNG 使用 PyMuPDF 2 倍缩放。
- 原生内容坐标是 `pymupdf_unrotated_points`，用页面旋转矩阵换到显示坐标；`mineru_normalized_1000` 以显示宽高按千分比换算。覆盖层使用占图像宽高的百分比，因此图像的 2 倍像素缩放及 CSS 缩放会同步作用在高亮框上。
- 后端把当前 OCR 块映射标为 `pymupdf_unrotated_points_candidate`、`location_quality=needs_review`。这类位置只显示页级定位提示，不假装精确框选。
- 表格 HTML 只解析行、单元格文字及合并数量，由 React 重新渲染。脚本、事件属性和其他节点不会进入显示树。

## 验证

所有命令均从 `frontend/` 执行，原始输出保存在同目录日志中。

| 命令 | 结果 | 日志 |
|---|---|---|
| `npm run test:patient-records` | 16/16 通过（7 个测试文件） | `test-patient-records.log` |
| `npm run test:route-ledger` | 通过；75 个实际、登记与注册路由一致 | `test-route-ledger.log` |
| `npm run test:phase0-capabilities` | 通过；路由门禁、25 个旗标检查和 8 个 Node 子测试等通过 | `test-phase0-capabilities.log` |
| `npx tsc --noEmit -p tsconfig.json` | 通过，0 个诊断 | `tsc.log` |

`git diff --check` 通过；改动的阅读组件与页面 JSX 未发现超过 160 字符的单行。没有启动服务或运行浏览器验收，视觉与真实病历交互留给约定的浏览器验收。

## 边界与交互遗留

- 1366px 及更窄宽度下，对照视图上下排列；选择下方转录块后，用户可能需要向上滚动才看得到原页高亮。浏览器验收应重点检查这一点。
- OCR 候选坐标不提供精确框选，因为后端明确标记位置需核对。
- 本步使用临时页面列表；文书目录属于 M3。
