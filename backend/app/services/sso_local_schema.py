"""LOCAL（非上游）—— 单点登录模块的本地数据表。

本文件属于本项目增量，**不来自上游 yxdp2**：
- 上游同步（`git merge origin/main`）时不要把它并进上游文件；
- 这里只做「不改上游表结构」的本地增量，语句一律幂等（`IF NOT EXISTS`），
  由启动钩子调用一次（见 `app/main.py`）。

为什么另建一张表而不是改 `users`：
- `users` 是上游表，往里加列会让我们每次同步上游时都撞同一个高频改动区；
- 绑定关系天然是「一个 SSO 用户 ↔ 一个本地账号」，用 `(provider, subject)` 做主键
  正好满足「sub 唯一、并发首次登录不会建出两条」。
"""
from __future__ import annotations

import logging
from typing import Any

from app.core.database import get_conn

logger = logging.getLogger(__name__)

# 本地表：统一登录身份 → 本系统用户 的绑定关系。
# JIT 影子用户写在既有 `users` 表里（口令是随机生成的 bcrypt 哈希，无人知晓，
# 因此本地密码登录对它永远失败），不新增列、不加约束。
# 注意：`last_id_token` 存的是该身份最近一次登录拿到的 **id_token**，只在登出时
# 作为 `id_token_hint` 回给统一登录；它不是本系统的会话凭证（本系统用自己的 JWT），
# 也不参与任何鉴权判断。
_LOCAL_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS sso_identities (
        provider TEXT NOT NULL,
        subject TEXT NOT NULL,
        user_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_login_at TEXT,
        PRIMARY KEY (provider, subject)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sso_identities_user ON sso_identities(user_id)",
    # 登出要带 `id_token_hint`（对接文档 §6）：不带 Keycloak 会先弹「您确定要注销吗？」
    # 确认页、SSO 会话不结束，用户点退出后又被免密送回来（上游实测踩过）。
    # id_token 在回调换票那一步就拿到了，存一份即可 —— 只用于登出，不参与鉴权。
    "ALTER TABLE sso_identities ADD COLUMN IF NOT EXISTS last_id_token TEXT",
)


def ensure_local_sso_schema(conn: Any | None = None) -> None:
    """幂等建表。启动时调用一次；重复调用无副作用。"""
    if conn is not None:
        _apply(conn)
        return
    with get_conn() as managed:
        _apply(managed)


def _apply(conn: Any) -> None:
    for statement in _LOCAL_SCHEMA_STATEMENTS:
        conn.execute(statement)
    logger.info("local sso schema ensured")
