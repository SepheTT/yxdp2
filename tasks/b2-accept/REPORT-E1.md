# 方案 C / sol D / E1 环境交付

**E1_BLOCKED：数据库、种子、真实账号、文件、Redis 和前端隔离已完成；仍需在宿主终端停止本轮隔离进程，再用修正配置重启并验证 B1/bridge 路由。当前运行后端漏开 Skill Studio 开关，不能把 `/health=200` 签成作者链可用。**

时间：2026-11-10 01:47 +08 左右；本轮约半小时，未达到 4 小时时限。代码工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int`，启动记录 HEAD `fec3f44ae4810662193d2f35c41f5cd888585ea9`。sol A 正在并行修改产品代码，本报告不把当前磁盘代码 hash 当作旧进程已加载的身份。

本轮模型调用 **0**、`llm_call_audit=0`、`general_runs=0`；不写业务库，不修改或重启正式服务，不改产品源码，不 add/commit。最初 Next 自动添加的工作区 tsconfig 路径和误生目录已精确清除，当前前端产品文件无本轮残留改动。未用轻量测试后端、mock 或伪造能力资格。

## 唯一当前阻点及恢复

原始链：最小环境没有 `FEATURE_SKILL_STUDIO=true` → `main.py` 不注册 general-authoring router → 当前 8111 的 OpenAPI 没有 bridge 路由。已补齐该开关、`FEATURE_GENERAL_ENGINE` 和私有 Studio 签名密钥；以修正环境导入完整 FastAPI 应用的零模型预检已看到 **4 条 bridge 路由**，但没有运行服务启动，不能当已部署证据。

当前管理沙箱对本轮已启动进程发送 TERM 返回 `Operation not permitted`；没有自动升级权限、强杀或绕过。已请求用户在普通宿主终端执行以下停止命令；尚未收到完成回执：

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-accept/manage.py stop
```

三个隔离端口释放后执行 `manage.py start`、`verify.py`，全部检查为 true 才能将本报告改签 E1_READY。不要重复 init/schema/种子创建，不要停止其他端口。具体命令见 [RUNBOOK.md](RUNBOOK.md)。

## 已搭建与现场证据

| 项目 | 实际状态 |
|---|---|
| 数据库 | `yxdp2_b2_accept`，约 25 MB，独立于业务库 |
| 数据库账号 | 同名受限 owner；非 superuser、无 createdb/createrole/replication；没有业务库 HIS SELECT 和模型表 UPDATE 权限 |
| 后端 | PID **53566**，仅 `127.0.0.1:8111`，完整 FastAPI，non-mock，E1 模型禁用和出站网络 guard 生效 |
| Redis | PID **53565**，独立进程，仅 `127.0.0.1:6391`，DB 0 |
| HIS worker | 启动 PID **53587**；仅确定性 snapshot 队列，并发 1；不运行 facts/KB/定时/沙箱 worker |
| 前端 | Next parent PID **53588**，当前实际 listener PID **54816**，仅 `127.0.0.1:3111` |
| 前端健康 | `/login=200`；经 Next rewrite 的真实 member 登录成功；编译客户端的 API 常量为 `http://127.0.0.1:8111/api/v1` |
| 文件 | `~/.yxdp2/b2-accept/` 下独立 storage、external、skill-assets、staged、frontend/dist、Redis、logs、pids；运行目录约 76 MB |
| Docker 清理 | janitor 入口被隔离启动器禁用，扫描 0；Docker socket 指向隔离目录中不存在的位置 |
| Qdrant | 未启用、未触碰业务 collection；保留私有 collection 名；未宣称向量查询通过 |

`lsof` 得到后端两个实际 PostgreSQL TCP client ports **58675 / 58678**，与 `pg_stat_activity` 对照均为 `datname=yxdp2_b2_accept, usename=yxdp2_b2_accept`。不是只读配置文件推断。

所有路径和连接配置由脚本组装；没有复制主仓整份 `.env`。只读取业务连接和 provider 加密所必需的字段。业务读取连接从连接建立起即强制只读，查询显式 READ ONLY、最终 rollback；管理 DDL 连接 `postgres` 维护库。

运行环境指纹：`6514444503b1df9828f7fd0c2e1e565bcfd8bbe6023399a4ea8f2cc54b873318`。已修正、待重启的环境指纹：`c2c46f743e2841c084f939e3c43f59cf625b6461cdd0ecb258907a6caa7482f0`。完整运行记录在 `~/.yxdp2/b2-accept/runtime-identity.json`；新版启动器会同时冻结源文件与依赖 hash。当前进程早于该源码清单功能，不追补伪造启动身份。

## 种子与真实权限

业务库只读精确提取 **两份来源、352 条 data 原行**，没有复制 encounter/version 旧快照，而是在隔离库走成员真实 HTTP HIS 导入 → snapshot-only worker → 确定性解析/目录 → 真实候选身份确认 → 创建新 encounter/version。两份 snapshot 均 succeeded、目录 complete；原始文件和 manifest 经生产读取 owner 校验。

| 样本 | 来源原行 | 用药原行 | PPI / 其他用药 | 检验原行 | 含参考范围 | 跨测次重复检验名称 |
|---|---:|---:|---:|---:|---:|---:|
| MC01674 | 198 | 56 | 7 / 49 | 69 | 65 | 0 |
| MC03463 | 154 | 20 | 1 / 19 | 91 | 88 | 3 |

这些是输入覆盖计数，不是临床结论或模型正确率。MC03463 可用于逐测次核对；原行身份、日期、值、单位和参考范围均保留。

新建独立 admin 和普通 member；密码随机生成。`.private/accounts.json` 权限 0600、父目录 0700，`git check-ignore` 已确认忽略。没有复制真实用户口令/token/会话。两份病历均由普通 member 实际持有，成员 GET version/documents 成功；成员访问 admin users API 返回 403。私有来源、快照版本与账号映射见 `.private/seed-receipts.json`。

## 精确依据资料

仅复制已存在的 PPI 指导原则文档一个精确 active 版本：PDF 9 页、137 blocks、9 tables / 240 cells、19 structure nodes、449 coverage units、181 个 KB/FTS 分块；文档 ID `d11fb7ad-f11f-446b-a295-f939817dfc5d`。PDF SHA-256 `fab9244578f6537ba9a63847dcd6bf7b5f9e3798af6e697ae11ba9f5a08702d5`。

PDF/IR/结构/投影文件复制后 hash 一致，生产 `load_document_ir` 校验通过；普通 member 的精确文档可读权限通过。只改环境路径和私库 owner，不复制业务技能/全部索引、历史入库任务和图谱；历史任务指针清空，原始来源行保存在私有回执。检验样本本身携带参考范围；其他依据需求留待两份真实 B1 稿明确选定后核对。没有证明语义向量搜索或完整临床资料覆盖。

## 模型注册与后续配置脚本

仅从业务库只读复制 `qwen3.6-35b-a3b` 思考版及其 provider，密钥保持原密文，cipher hash 校验一致；没有解密导出或打印密钥。隔离库当前 **仅一个模型，model_capacity=NULL，task routes=0，config_version=4**。

首次完整应用启动曾自动新增 DeepSeek 候选和一条创建助手路由；已仅在私库撤销，并递增配置版本/更新快照。新版启动器禁用这两个仅用于启动补齐的函数；产品运行时 resolver、路由守恒和资格门未被替换。不能将该环境抑制启动补齐当作 sol A 产品修复的验收。

交付 [apply_model_config.py](apply_model_config.py)：默认只 GET/inspect。Claude 等 sol A 修复并审核重启/路由守恒回执后，才以 `--apply --route-fix-receipt ...` 执行。顺序为 GET config_version → 带 If-Match PATCH final JSON → GET 校验容量/版本 → 带新 If-Match PUT `patient_record_skill_run/chat` → GET 精确读回校验。失败停下，不盲重发。

本轮 **没有执行 apply**。使用的 final JSON 是旧工作区原件的逐字节副本，SHA-256 `2a103d5a475c7d8055cf37eefc25978dcb8a2c281422fce24092e67a9f7194be`；不是旧 27B 草案。默认模型仅为私库启动所需的唯一 35B，没有把其他入口路由或全站单模型切换算进本轮。

## 验证口径与交付

脱敏机械回执：[evidence.json](evidence.json)。当前除“完整 bridge 路由已注册”外的环境检查通过；脚本因此输出 E1_BLOCKED / exit 2。修正环境的应用导入预检只证明路由可注册，未冒充运行服务通过。已进行真实 HTTP 登录/ACL和文件读取验证，未做浏览器 J2 操作、模型评测、全量单测或发布验证。

脚本语法检查 7 文件通过；管理员 final PATCH schema/capacity 本地校验通过，真实管理员 GET inspect 成功；没有执行模型、provider test、probe、PATCH 或路由 PUT。凭据值扫描未在本轮进程日志发现密码、JWT 密钥或加密密钥。

交付脚本：`common.py`、`manage.py`、`runtime.py`、`seed.py`、`copy_reference.py`、`apply_model_config.py`、`verify.py`；另含 final JSON、`.gitignore`、[RUNBOOK.md](RUNBOOK.md)、本报告与脱敏证据。患者数据均在忽略的私有目录/隔离 storage。

- **Now**：保留可检查的隔离现场、种子、账号、文件、证据和完整生命周期脚本；宿主停止后重启并重跑 verify，闭合唯一环境阻点。
- **Later**：sol A 最终代码重启身份/路由守恒，Claude 管理员 API 配置、在累计 300 万范围内初始取证/独立代审和普通 member 两类真实闭环。
- **Not needed**：整库复制、第二套 PostgreSQL/模型、正式服务切换、无关 worker、全量 benchmark、发布/提交或修改产品代码来绕开当前限制。

verdict: E1_BLOCKED
