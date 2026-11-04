# 服务端批次入口

本次未导入、代核或应用任何库。脚本默认只检查参数；以下实际执行命令仅供后续授权运维使用。

1. 已登录的所有者管理员使用 `/api/v1/library/text-supplements/import` 导入 `items:[{doc_id,draft}]`。`draft` 与编辑器保存 schema 相同；不接受 status、approved、confirmer_type 或 confirmation_receipt。跨机器必须重新按本地文档和页内单元定位，不能复制源机 parse/block ID。
2. 同一管理员通过已有认证会话 `POST /api/v1/library/text-supplements/proxy-authorizations`，body 为 `purpose:"claude_proxy",items:[{doc_id,draft_id,revision,payload_hash}]`。授权冻结这些修订，24 小时有效。未执行代理确认的授权可以通过对应 `/revoke` 接口撤销。
3. 受信部署账号在服务器运行：`backend/.venv/bin/python scripts/text_supplement_batch.py --execute review-package --authorization-id AUTH --output /运维目录/复核包`。需要运维环境显式提供 PG_DSN；不接受 user-id，不把 authorization_id 当作免登录凭证。复核包含平台生成的整页 PNG、图像和文件身份、原文选区、定位和最终文字。先看这些 PNG 再逐项判断。
4. 复核人生成 `decisions.json`，顶层 `items`；每项固定 `draft_id,revision,payload_hash,page_image_sha256,page_no,comparison_regions,decision`。comparison_regions 必须与复核包一致；decision 只能为 confirm / confirm_revert / pending / reject，拒绝另带 reason。输出独立复核报告，无法核实的条目留 pending 或 reject。
5. 同一运维身份运行：`backend/.venv/bin/python scripts/text_supplement_batch.py --execute confirm-proxy --authorization-id AUTH --review-run-id RUN --decisions decisions.json --review-report report.md`。服务器重验授权、角色、所有权、修订、活动版本、原文件和图像。脚本不会调用任何模型，不会应用正文。
6. 按文档应用已确认项：`backend/.venv/bin/python scripts/text_supplement_batch.py --execute apply --authorization-id AUTH`。使用同一 canonical 修复队列，每份独立提交；待确认条目不带入。返回 applying 表示排队，不能当作已经生效。已经生成的确认凭据不因授权后来到期而被追溯撤销；应用仍重验当前所有权和版本。

也可使用 `--execute import --base-url http://服务器:8000/api/v1 --manifest manifest.json --token-stdin`。已有会话凭据只从标准输入读取，不能在命令行或清单中放令牌；脚本不会自动登录、读取令牌文件或输入浏览器密码。

review-package 输出目录须不存在。复核报告与 PNG 应按受控资料保存；包哈希证明绑定对象，不能证明复核人认真看图。目标机必须重新导入 pending、重新授权并对照该机服务器 PNG；普通内容发布仍被阻止。
