# AI 批注真实模型输出诊断修复

状态：BLOCKED。本次尚未证明或修复真实模型三栏失败的根因，不能上线验收。

## 冻结目标与现场证据

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-anaout`，分支 `fix/annotation-real-model-output`。开始 HEAD 与本地 `origin/main` 都是 `101b2a0239cce4036b241c57d016a4090ff06bc2`；未 fetch。已有未跟踪 `.codex-out/` 未修改。

目标：相同表单用途/输入/输出三栏通过有效提交；“自动发邮件/定时推送”样例至少得到有原文定位的建议；失败原因可安全区分并展示；保持单个 `submit_annotations`、严格 schema、原文核对和 PR3 must_fix 降级规则。完成条件还包括真实改前/改后对比、平台验收零跳过与 test-all 通过。

已读 AGENTS.md 的 Decision and Execution Standard、两份优先开发/架构文档、AI 批注计划与 skill 创建协议。本任务修现有分析运输/校验，不创建、改造或接线业务 skill；输入、主轨和权限边界沿用已有代码，没有新增 skill/资产/运行轨。

现场 GET `/general-authoring/readiness`：HTTP 200，authoring_ready=true，同一路由 `qwen3.8-27b`、config_version=57，route_fingerprint=`b07db00ed5e663ffc6017cfdb827522b8178beaba9db2af494e56e3117b58d07`。

现场 GET 原分析 `ana_f3c5f0a6af4de3a83bf50fff38be4f49`：HTTP 200，整体 partial；purpose/input/output 均 failed、analysis_invalid_output、attempt_count=1、model_analyzed=false；checks/steps/basis/notes 均 completed、empty_target、零调用。安全状态证据：`/tmp/anaout-fix/live-analysis-status.json`。未打印或落盘表单原文。

已证因果链：HTTP 成功后的多个合同/投影校验原来共同落入 `except (ValueError, TypeError, KeyError)`，只保存 analysis_invalid_output；旧尝试记录不能判断实际触发哪一个条件。**未证**：非空正文、额外键、schema/gateway 表达或引文差异中的哪一项造成真实三栏失败。

## 阻塞与未完成项

1. 当前任务进程没有 `SETTINGS_ENCRYPTION_KEY`，也没有直接 provider API key。STUDIO_USER/STUDIO_PASS 仅能登录本机 API；API 不导出 registry 密钥。系统拒绝读取服务进程环境。禁止读取 `.env`、`.env.*` 和 `secrets/` 的约束保持有效，没有读取这些文件。独立复放在凭据预检处退出 2，新增真实模型调用 **0/12**。需要通过安全进程环境提供同一 registry 解密凭据或可调用的同路由环境，不能在聊天粘贴密钥。
2. 开始时 main 没有 PR5；验证期间外部将 origin/main 推进到 `c89d959fbbdb7e2259ac442ae181e991db77e674`（#835，PR5）。已只读核对增量仅为 PR5，并将该上游增量投影到本工作区文件（保留现有修复、没有 commit/rebase/ref 写入），实际接通 AnnotationList 失败文案。分支 HEAD 仍为最初的 `101b2a023`；因此普通 HEAD diff 含上游 PR5，不应把它当作本修复新增设计。最终检查采用 c89d959fb 的文件基线 + 本修复；早期两套通过仅属于原 101b2a023 基线。

因此没有真实三栏及邮件/推送样例的改前/改后证据，没有声称正文容忍、参数规范化、引文空白规范化或 prompt/schema 修改解决问题。现在放宽其中任一项会缺少用户要求的真实证据。

## 本轮已完成的必要诊断

- `authoring_annotation_service.py` 抽出原提交校验，保持原接受条件；只增加固定分类：invalid_finish_reason、non_empty_content、tool_call_count、tool_call_name、arguments_type、arguments_json、arguments_keys、schema_error、envelope_location_mismatch、envelope_quote_mismatch、envelope_error。公共 target.reason_code 和原 CAS attempts_json 内的 reason_code 同时可见；旧通用 fallback 保留。
- 分类不保存原文、provider 输出、schema error input/message 或异常文本。失败仍 failed、model_analyzed=false、无“没发现明显问题”成功文案。原文精确匹配、多次/缺失引用的既有建议回退、模型 must_fix 降级与平台固定理由不变。
- `AnalysisFailureMessage.tsx` 按固定白名单展示“模型返回格式不对，可重试”等中文文案；未知 reason 不回显，采用通用提示。已将 AnnotationList 中 `<p>本栏分析未完成。</p>` 替换为 `<AnalysisFailureMessage reasonCode={target?.reason_code} />` 并导入同目录组件。现已完成 AnnotationList 接线；服务端 schema_error 的填写页展示/重试路径已通过 DOM 验证。
- `scripts/annotation_output_replay.py` 使用同一个 chat_tools_exact、任务、messages/context、工具描述、schema、exact qualified route 和冻结分析预算。通过 API 冻结原表单三栏及新建邮件/定时推送样例；原文及模型输出仅在内存。结构、校验和成本元数据记入 `/tmp/anaout-fix/real-model-structure.jsonl`，每次 provider HTTP 尝试（包括重试）累计计数并限 12。脚本用只读 PG 会话解析原路由，离线审计 sink 避免写主库；不修改生产模型路由/预算/证据门。
- `scripts/acceptance/offline_manifest.json` 只在末尾追加新测试组，已有分组顺序及内容保留。

Now：补齐上述进程凭据后实测根因，再做证据支持的最小修复与改前/改后验证。Later：计划 §8 更完整的真实质量回归。Not needed：新服务、运行轨、模型/预算/证据门变更、医学资产、自动邮件执行、引文模糊匹配或无证据容错。

## 验证记录

| 已执行检查 | 结果 | 证据 |
| --- | --- | --- |
| 改前 analysis + annotations 定向回归 | 104 项通过 | `/tmp/anaout-fix/baseline-tests.log` |
| 改后 analysis + 新分类/文案 + annotations + transport | 120 项通过，零跳过 | `/tmp/anaout-fix/focused-tests.log` |
| 新文案渲染测试 | 3 项通过，包含未知 reason 不回显 | 纳入上行的 frontend wrapper |
| 独立复放语法 | AST 校验通过 | 不证明能访问真实 provider |
| 真实复放预检 | exit 2，缺进程凭据，调用 0 次 | 本轮工具输出 |
| 原基线平台验收 | 2115 项通过，失败 0、错误 0、跳过 0；exit 0，485.871 秒 | `/tmp/anaout-fix/platform.log` |
| 原基线 test-all | 后端 14441 项通过，既有跳过 114；HMAC 3 项通过；exit 0，979.021 秒 | `/tmp/anaout-fix/all.log` |
| PR5 填写页接线定向回归 | unittest 8 项通过；包含填写页 70、高亮 6、安全文案 3 个前端用例 | `/tmp/anaout-fix/pr5-dom.log` |
| c89d959fb 文件基线平台验收 | 2116 项通过，失败 0、错误 0、跳过 0；exit 0，491.193 秒 | `/tmp/anaout-fix/final-platform.log` |
| c89d959fb 文件基线 test-all | 后端 14442 项通过，跳过 112；HMAC 3 项通过；exit 0，984.888 秒 | `/tmp/anaout-fix/final-all.log` |

两套脚本由 `/tmp/anaout-fix/run-suites.py` 串行启动，启动前查询 pg_stat_activity，达到 60 时每分钟等待一次；平台及 test-all 启动值均为 31。各自使用新的 `anaout_acceptance_20261009_test` / `anaout_all_20261009_test`，定向回归使用 `anaout_focused_20261009_test`；私有 Redis、临时 STORAGE_ROOT、测试模式避免加载环境文件和访问真实 provider。平台及定向测试的 database-connections.log 各只出现对应测试库，nonlocal-attempts.log 都是 0 条；原基线 test-all 隔离日志同样只出现对应测试库、非本机访问记录 0；原三个测试库及依赖软链已删除，证据 `/tmp/anaout-fix/cleanup.json`。随后为最新 main 文件基线重建同样的临时依赖软链，使用 `anaout_pr5_focused_20261009_test`、`anaout_final_acceptance_20261009_test`、`anaout_final_all_20261009_test`；最终平台启动前连接数 31，最终 test-all 启动前 45；三个最终隔离日志只出现各自测试库，非本机访问记录均为 0。最终三个测试库及三处临时依赖软链也已删除，剩余本轮测试库 0；证据 `/tmp/anaout-fix/final-cleanup.json`。没有改 skip 标记；最终全套 112 项跳过不等于这些路径已验证。

未写 pharmacy_review、创建测试表单、重启服务、修改主仓、SSH、stage/commit/push。复放尚未越过凭据预检，因此脚本中的 API 测试表单创建也未执行。临时依赖软链仅在本工作区，用后删除。

## 最终冻结与可审增量

最终检查时 origin/main 已再次推进为 `5af57bc14e4f9edcadd99968e70466829af4b603`（#836）。实读 c89d959fb..5af57bc14：只有 Library UploadDialog 的药品说明书选项及对应 DOM 测试；本修复服务/schema/AnnotationList/填写页测试/manifest 没有增量。没有导入这段不相关变化或继续追逐 main。最终两套通过明确属于 c89d959fb 文件基线 + 本修复，不是 5af57bc14 的全套证明。

可审最小补丁：`/tmp/anaout-fix/fix-against-c89.patch`（10 文件，基于 c89d959fb；排除直接沿用上游的 PR5 其他文件）。补丁在独立临时目录用原始基线逐文件校验应用，结果与本工作区交付文件一致。由于禁止创建提交/修改受保护 Git 元数据，HEAD/index 未改，工作区普通 HEAD diff 仍含上游 PR5；不要将这段上游代码重复算作本修复。未来进入提交阶段前需另外对齐 Git 基线，不能直接把本工作区全部 diff 提交。

最终未决项只有真实模型根因与改前/改后验收：当前进程解密密钥仍不存在，调用数 0/12。分类/页面接线与离线回归完成，不代表真实 qwen 输出已接受，也不代表邮件/定时推送识别已通过。
