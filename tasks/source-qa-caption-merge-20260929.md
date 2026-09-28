# Source QA 表格读取修复：合并说明

## 目标和结论

READY：仅合并此前已完成的表题导航与同批来源编号误判修复。用户于 2026-09-29 明确授权提交、推送、合并；不包含部署或新的模型实验。

## 改动

- 已验证的独立表题允许在固定前向窗口内作为导航跨过，后续表格行和注释正常读取；表题不成为新的可引用证据。
- 验证文档/解析/投影、源文件与 IR、表题文本/hash、表格身份和紧邻表格行；无法验证仍停止。保留结构校验和扫描、动作、字节、单元额度。
- 新请求冻结表题导航策略；旧冻结请求维持旧行为，底层读取默认关闭。
- 同批 answer_fidelity/v2 修复仅排除本次已签发 S 编号的名称误报；未知引用和专业名称检查保留，旧 v1 行为兼容。

## 本次验证

在基线 c09d75aa7a1981a9df69be92e1fdc867e68766e9 上重新核对 8 个代码/测试文件，与此前验证清单 SHA-256 全部一致。

- Source QA 离线回归：112 项，111 通过、1 跳过（依赖未入仓私有历史材料）。
- 原文读取及锚点回归：48 项，全部通过。
- 合计 160 项，159 通过、1 跳过；diff 空白检查通过。
- 复核此前真实数据、修改后代码的固定证据只读回放：旧行为血脂指南仅交付 2 单元，新行为交付 8 单元（含目标表格行和注释）；累计读取仍为 2 次，4837→6249 字节；来源再验证通过。此项是已有回放证据复核，不是本次重新执行线上回放。
- 本次未调用模型，未启用思考模式，未更改模型配置。

复跑命令（Python 使用现有 backend 虚拟环境）：

```sh
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true python -m unittest discover -s backend/tests/unit -p 'test_source_qa_*.py' -v
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true python -m unittest backend.tests.unit.test_document_source_reading_service backend.tests.unit.test_document_source_anchored_reading -v
```

## 边界、纠正和下一步

本次关闭的是表题阻断证据交付及来源编号误判，不宣称完整答案正确性验收通过。适用条件保留、证据不足时的答案边界，以及 ASCVD 定义段被最终候选排名截断，留待独立处理。

此前报告把“交付给模型的来源未包含 ASCVD 包括缺血性卒中的描述”扩大为该说法本身错误，属于判断过度。后续只读核查已在当前生效指南 PDF 第 3 页/印刷 223 页找到“包括慢性冠心病、缺血性脑卒中和周围血管疾病的 ASCVD 患者”原文；该段在原运行中排名 14，未进入最终 12 条候选。此纠正不等于目标值的全部适用条件已经补齐。

主分支基线 CI run 36397079698 已失败：主要 regression 在安装后端依赖时磁盘不足（No space left on device），未执行测试；另一个允许失败的旧任务缺 psycopg。本次不改 CI 基础设施。PR 的 CI 状态另行如实记录，不把基线环境失败算作本修复测试通过。

合并后下一步：按独立任务处理答案可靠性；部署仍需独立安排。
