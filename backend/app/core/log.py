"""进程日志的公共入口。

用法::

    from app.core.log import get_logger
    logger = get_logger(__name__)
    logger.info("...")

每个进程不再手动配置：导入任何 ``app.*`` 模块时 ``app/__init__.py`` 已自动调用
``setup_logging()``；需要显式改级别时再手动调一次（幂等）。级别取自
``LOG_LEVEL`` 环境变量（默认 INFO）。进程若已由外部配好根 logger（例如 arq CLI
的 dictConfig），保留其 handler 与格式，避免重复输出。初始化后新建的命名 logger
隔离日志构造与输出的 Exception；不修改既有 logger 实例，也不吞 BaseException。
"""
from __future__ import annotations

import logging
import os
import sys

DEFAULT_LEVEL = "INFO"
DEFAULT_FORMAT = "%(asctime)s %(levelname)-7s %(name)s %(message)s"


class _SafeLogger(logging.getLoggerClass()):
    """日志构造或输出失败时丢弃该条记录，不中断调用方业务。"""

    def _log(
        self, level, msg, args, exc_info=None, extra=None, stack_info=False, stacklevel=1,
        **kwargs,
    ) -> None:
        try:
            super()._log(
                level, msg, args, exc_info=exc_info, extra=extra,
                stack_info=stack_info, stacklevel=stacklevel + 1, **kwargs,
            )
        except Exception:
            return


def resolve_level(value: str | int | None = None) -> int:
    """把 LOG_LEVEL（或显式入参）解析成 logging 级别；无法识别时回落 INFO。"""
    if isinstance(value, int):
        return value
    raw = str(value if value is not None else os.getenv("LOG_LEVEL") or DEFAULT_LEVEL)
    level = logging.getLevelName(raw.strip().upper())
    return level if isinstance(level, int) else logging.INFO


class _SkipAlreadyHandled(logging.Filter):
    """已由自己（或祖先）的 handler 输出过的记录不再经根 logger 重复输出。

    arq 给 ``arq`` logger 挂了 handler 且仍向上传播，没有这层过滤就会出现双份日志。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        root = logging.getLogger()
        logger: logging.Logger | None = logging.getLogger(record.name)
        while logger is not None and logger is not root:
            if logger.handlers:
                return False
            logger = logger.parent
        return True


class _BelowWarning(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < logging.WARNING


def setup_logging(level: str | int | None = None) -> int:
    """安装安全 Logger 与根级别；已有 handler 保留，否则创建分流 handler。"""
    if not issubclass(logging.getLoggerClass(), _SafeLogger):
        logging.setLoggerClass(_SafeLogger)
    logging.raiseExceptions = False
    root = logging.getLogger()
    resolved = resolve_level(level)
    root.setLevel(resolved)
    if root.handlers:
        return resolved
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.addFilter(_BelowWarning())
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    for handler in (stdout_handler, stderr_handler):
        handler.setFormatter(logging.Formatter(DEFAULT_FORMAT))
        handler.addFilter(_SkipAlreadyHandled())
        root.addHandler(handler)
    return resolved


def get_logger(name: str) -> logging.Logger:
    """取模块级 logger：``get_logger(__name__)``。"""
    return logging.getLogger(name)
