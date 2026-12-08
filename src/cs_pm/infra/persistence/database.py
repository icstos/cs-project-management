"""SQLite 引擎与事务边界。

开启 WAL 与 busy_timeout 以配合线程池访问；会话统一提交 / 回滚 / 关闭，
仓储方法里不再写重复的 try/except 样板。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine

from cs_pm.infra.persistence import entities  # noqa: F401  导入以注册表元数据

logger = logging.getLogger(__name__)


class Database:
    """一个 SQLite 数据库文件的门面。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._engine = create_engine(
            f"sqlite:///{path}",
            echo=False,
            connect_args={"check_same_thread": False},
        )
        event.listen(self._engine, "connect", _configure_sqlite)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """事务边界：正常退出提交，异常回滚，最后一定关闭。"""
        session = Session(self._engine, expire_on_commit=False)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def initialize(self) -> None:
        """按实体定义建库建表；已有表结构保持不变。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        SQLModel.metadata.create_all(self._engine)
        logger.info("数据库就绪：%s", self.path)

    def dispose(self) -> None:
        """释放连接池；Windows 上临时库清理前需要显式调用。"""
        self._engine.dispose()


def _configure_sqlite(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


__all__ = ["Database"]
