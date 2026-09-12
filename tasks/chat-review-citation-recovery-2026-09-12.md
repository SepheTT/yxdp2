# Chat 逐段引用审核失败：局部修复与离线验收

基线：`ecb04a2f873c29f93fd928c6bed0401618547c83`。以下为提交前的离线验收记录；提交及中间机发布以后续 Git 和发布回执为准。

## 目标与已证实的因果链

目标：当审核返回的唯一结构问题是 supported 段引用了本次已读、但未绑定到该段的证据时，拒绝这份审核，同时将准确诊断送回既有的一次候选修订流程。不得自动补引用或直接发布。

原会话：`10f72051-1c04-43ab-9c2b-467f06bd8793`。

1. 原生运行 `agent_run_b02050a5217a24e8e8dd9ae47ac3a67d38030b95d6c8e7d7` 的实际失败是 `agent_review_output_truncated`。本次不声称已经解决这一失败。
2. 上轮原请求复测 `review-ablation-baseline-110c62b5effd4412ab585e0f8fb429ed` 返回了完整审核，但第二段 supported 加入该段未绑定的第一档引用。
3. 本轮将原冻结候选、完整上下文和这份保存的审核返回交给生产 `execute_controlled_excerpt_tool` 函数。存储与源重验证使用测试替身，没有向原会话写入工具结果。
4. 修改前得到 `publication.status=no_qualified_excerpt`、`failure_kind=limited_explanation_review_invalid`、`allowed_actions=[]`、`qfo_closed_for_parent_turn=true`。这是局部文献任务结束，不是证明知识库缺失，也不能等同于整个 Chat 的最终 UI 状态。

## 修复

- 所有审核行、引用身份、候选哈希、证据哈希检查通过后，才单独识别“已读引用未绑定到该 supported 段”。混有未知引用、格式错误或过期绑定时仍然关闭。
- 校验仍抛出错误，不把原审核转换为有效的 supported/unsupported 结论。
- v19 将这类错误接到既有 `single_revision` / full-candidate revision。返回受影响段、原绑定、审核引用和越界引用；明确这不是源无依据或候选事实错误的判定。
- 保留原冻结候选和完整已读证据。修订需要当前 `base_candidate_hash`、完整新候选和重新审核；不接受原样重复候选，不在发布后补引用。
- 诊断在 Find/Read 和协议纠正后仍保留，提交新候选后清除。
- 既有工具/模型预算不变；没有剩余预算则不给修订操作；修订后再次失败则关闭。

生产修改仅两个 Python 服务；Node 仅新增投影回归测试，没有修改生产 Node、模型配置、提示词、输出上限或发布规则。

## 验收结果

- 新增 11 项 Python 测试，包含冻结不变、诊断返回、重新审核、二次失败关闭、预算、源变化、过期哈希、未知引用、混合错误、导航保留和否定审核诊断引用。
- 相关 Python 回归共 **137 项通过**。
- 原问题冻结上下文与持久化审核上下文完全相等。保存的审核返回现在得到 `candidate_rejected_revision_available`，具体指出 `segment-2` 的越界引用 `unit:e2df3c377010e62817d16ebb815ea8a3`。原候选未变，拒绝时没有发布结果；测试提交新绑定候选后得到 `review/stop`，必须重新审核。
- Node 上下文与终端输入预算测试 **40 项通过**，包含新测试：诊断内容经过上下文压缩和生成模型请求投影保持不变；可用操作、候选哈希、已读引用及原有数量上限正确，不能绕过到 Review/Select。
- TypeScript 编译与 `git diff --check` 通过。
- 验收未发起真实模型调用；未写入原会话、审核或发布记录；未手动重启任何服务。Node 编译输出置于 `/tmp/yxdp2-citation-tests.z1YCcv/agent-runtime/dist`，没有覆盖运行中的 `agent-runtime/dist`。

Python 重现命令：

```sh
PYTHONPATH=backend:scripts backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_composable_review_citation_recovery \
  backend.tests.unit.test_document_source_limited_explanation_service \
  backend.tests.unit.test_evidence_model_view \
  backend.tests.unit.test_composable_candidate_reference_protocol \
  backend.tests.unit.test_agent_composable_completion_loop \
  backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_agent_composable_qfo_integration -q
```

测试启动说明：首次 Python 命令未带 `scripts` 导致已有 runner 的模块导入失败，补齐测试路径后 137 项全过。临时 Node 输出需保留 `agent-runtime/dist` 与仓库 contracts 的相对位置，并使用锁定 Node 22.19.0；最初环境启动错误不计作通过，也没有为此修改生产代码。

## 边界与下一步

- Now：本次局部引用失败处理已完成离线验收。
- Later：原始审核输出截断仍需独立定位；真实模型能否按诊断正确修订，以及整个浏览器业务流程，尚未进行本轮真实验收。
- Not needed：当前不排序证据、不提高输出额度、不切换/特配模型、不扩大检索、不增加重试、不修改医学规则。

本次采用 context-degradation 的固定上下文与分层核对方法，避免把控制流通过当作模型质量通过。程序能拒绝越界引用，不代表能独立发现所有“段内事实未被引用覆盖”的语义问题。

判定：**局部引用协议修复离线 READY；截断修复及整体真实业务验收 NOT READY。**
