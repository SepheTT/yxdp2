# 离线交付证据

基线分支/HEAD 已核对：`feat/patient-record-center-phase1` / `ce0964d0ad42f7e12d7a7292346466e672d4c127`。先写 DESIGN，再写隔离测试并记录红灯，之后修改生产文件。未 commit、未切分支。已有 `frontend/tsconfig.json`、prompt/log 未改动。

| 检查 | 结果 | 证据 |
|---|---|---|
| 实现前隔离测试 | 5 项，预期失败 5 项（适配模块/精确 patient scope 尚不存在） | isolation-before.log |
| 试验专用离线测试 | 31 项通过 | trial-tests.log |
| 既有 Source QA / gateway / 六步问答回归 | 204 项中 202 通过、2 跳过 | regression-tests.log |
| 病历答案前端旧格式与试验格式 | 通过 | frontend-tests.log |
| 全量 TypeScript 类型检查 | `tsc --noEmit --incremental false`，exit 0 | typecheck.log（成功无输出） |
| run-dev6 JavaScript 语法 | `node --check`，exit 0 | 本次执行记录 |
| 新增生产 Python 文件语法 | 5 文件通过 AST parse | 本次执行记录 |
| diff 空白检查 | `git diff --check`，exit 0 | 本次执行记录 |

合计 Python **233 项通过、2 项跳过**。子场景用 subTest，不另计测试数。所有 Python 检查通过 offline_tests.py 禁止网络/DB/子进程/敏感文件访问；数据库、向量服务与模型均为合成夹具，不能证明真实环境可运行或效果更好。

两项跳过：私有历史 Source QA prompt 样本不在仓库；真实 PostgreSQL 慢查询测试的连接被离线入口禁止。最初用普通 unittest 入口时，仓库 bootstrap 尝试绑定测试 Redis 端口，被沙箱拒绝，随后改用专用离线入口。没有成功启动服务。

主要新增覆盖：独立 scope、无范围拒绝、SQL/Qdrant 精确过滤；真实病历权限函数的上传者/profile/active 检查、跨用户/会话/版本/合并；来源重读与 hash、部分索引失败不发布 ready、placeholder 拒绝；否定/疑似/计划及对象不迁移、未找到只作缺口、引号逐字、扫描/手写提示；缺省旧链路、冻结引擎、固定模型与无 routing 写入；共用实际双层检索与 Source QA 循环；正文和引用同事务写入；评分不能由宽引用膨胀。

待 Claude：五版本真实索引、live-isolation 探针、浏览器历史/原页/取消交互、既有 KB 真实小型回归、固定 30×2 与同口径评分。见 RUN.md。**READY for isolated trial；真实效果与发布 NOT READY。**
