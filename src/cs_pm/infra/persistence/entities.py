"""SQLModel 表定义，只描述"存什么"，不含业务规则。

时间列一律标注 :data:`~pydantic.NaiveDatetime`：全工程的时间语义是本地朴素时间，
而 sqlmodel 会把裸 ``datetime`` 映射成要求时区的 UTC 列，写入朴素值会直接抛错。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import NaiveDatetime
from sqlmodel import Field, SQLModel

from cs_pm.models.enums import Permission


class ProjectEntity(SQLModel, table=True):
    __tablename__ = "project"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    local_path: str = Field(unique=True, index=True)
    permission: str = Field(default=Permission.PRIVATE.value)

    has_remote: bool = Field(default=False)
    has_local_changes: bool = Field(default=False)
    has_gitignore: bool = Field(default=False)
    branch: str = Field(default="")
    changed_files: int = Field(default=0)
    ahead: int = Field(default=0)
    behind: int = Field(default=0)
    last_error: str = Field(default="")

    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    updated_at: NaiveDatetime = Field(default_factory=datetime.now)


class CommitEntity(SQLModel, table=True):
    __tablename__ = "commitrecord"

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    commit_hash: str = Field(index=True)
    author: str = Field(default="")
    message: str = Field(default="")
    committed_at: NaiveDatetime = Field(index=True)
    insertions: int = Field(default=0)
    deletions: int = Field(default=0)
    files_changed: int = Field(default=0)


class SettingEntity(SQLModel, table=True):
    """一条应用设置（键值对）。

    键是稳定的字符串标识（与 :mod:`cs_pm.models.build_options` 里的 ``key`` 一致），
    值是**文本**：布尔存 ``"1"/"0"``。把所有参数拆成键值对而不是给每个参数
    建一列 —— 新增一个参数就不必再来一次迁移。
    """

    __tablename__ = "setting"

    key: str = Field(primary_key=True)
    value: str = Field(default="")
    updated_at: NaiveDatetime = Field(default_factory=datetime.now)


__all__ = ["CommitEntity", "ProjectEntity", "SettingEntity"]
