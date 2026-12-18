"""领域枚举与固定中文表述。

``Tone`` 只描述表达意图，色值由视图层令牌翻译，因此视图模型可持有它而不碰颜色常量。
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["ChangeKind", "CommitSide", "Permission", "Tone"]


class Permission(StrEnum):
    """项目可见性。"""

    PUBLIC = "public"
    PRIVATE = "private"

    @property
    def label(self) -> str:
        match self:
            case Permission.PUBLIC:
                return "公开"
            case _:
                return "私有"

    @classmethod
    def parse(cls, value: str | None) -> Permission:
        """宽松解析：脏数据一律回退为私有。"""
        try:
            return cls(value) if value else cls.PRIVATE
        except ValueError:
            return cls.PRIVATE


class ChangeKind(StrEnum):
    """工作区变更类型。"""

    MODIFIED = "modified"
    ADDED = "added"
    DELETED = "deleted"
    RENAMED = "renamed"
    UNTRACKED = "untracked"
    CONFLICT = "conflict"
    TYPE_CHANGED = "type_changed"

    @property
    def label(self) -> str:
        match self:
            case ChangeKind.ADDED:
                return "新增"
            case ChangeKind.DELETED:
                return "删除"
            case ChangeKind.RENAMED:
                return "重命名"
            case ChangeKind.UNTRACKED:
                return "未跟踪"
            case ChangeKind.CONFLICT:
                return "冲突"
            case ChangeKind.TYPE_CHANGED:
                return "类型变更"
            case _:
                return "已修改"

    @property
    def badge(self) -> str:
        """单字符标记，对齐 git porcelain 的写法。"""
        match self:
            case ChangeKind.ADDED:
                return "A"
            case ChangeKind.DELETED:
                return "D"
            case ChangeKind.RENAMED:
                return "R"
            case ChangeKind.UNTRACKED:
                return "?"
            case ChangeKind.CONFLICT:
                return "U"
            case ChangeKind.TYPE_CHANGED:
                return "T"
            case _:
                return "M"


class CommitSide(StrEnum):
    """一条提交相对「本地 ⟷ 远程」的位置。

    只描述事实（这条提交在哪一侧存在），不带任何颜色或排序倾向：
    视图据此决定要不要标"仅本地 / 仅远程"，视图模型据此判断能否快进。
    """

    LOCAL = "local"
    REMOTE = "remote"
    BOTH = "both"

    @property
    def label(self) -> str:
        match self:
            case CommitSide.LOCAL:
                return "仅本地"
            case CommitSide.REMOTE:
                return "仅远程"
            case _:
                return "共有"


class Tone(StrEnum):
    """语义色角色。界面只描述意图，具体颜色由视图层决定。"""

    PRIMARY = "primary"
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    DANGER = "danger"
    NEUTRAL = "neutral"
