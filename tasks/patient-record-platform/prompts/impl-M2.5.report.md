M2.5 前端已实现，未提交、推送或启动服务。

```text
上传页：身份确认区 ─ 原页阅读器
        └─ 真实进度（展开：阶段、失败页、质量筛选）

详情页：病历标题与版本
        真实进度横幅
        [可收起页面列表] [原件｜转录｜对照]
                         原页 + 当前页转录
                         （窄屏对照为上下排列）
```

组件拆分为 [RecordProgress](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordProgress.tsx)、[RecordWorkspace](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordWorkspace.tsx) 和 [RecordTranscript](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordTranscript.tsx)。进度取自后端持久化计数，识别结束即停止轮询；页面转录按当前页加载。失败页保留原件查看和单页重试，原图、转录、页面列表及进度的读取错误各有局部提示和重试。

坐标换算见 [patient-record-reading.ts](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/lib/patient-record-reading.ts)：PyMuPDF points 经页面旋转矩阵转换，MinerU 千分比坐标按显示尺寸转换；乘以原页 PNG 的 2 倍缩放后，再用百分比定位覆盖框。后端标为“需核对”的 OCR 候选坐标只定位到页，不画精确框。表格仅提取单元格文字和合并关系后由 React 渲染，不插入原始 HTML。

从 `frontend/` 运行的四项检查均通过：`test:patient-records` **16/16**、`test:route-ledger` **75/75 路由一致**、`test:phase0-capabilities` 通过、`tsc --noEmit` **0 诊断**。日志及边界记录在 [M2.5 证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2.5/README.md)。

仍不理想的是：1366px 及窄屏下，对照视图上下排列，点击下方转录块后可能需要向上滚动才能看到原页高亮。按约定未做浏览器验收，需在 Claude 的视觉验收中重点检查。