"""视图模型基类：冻结状态 + 一次性通知 + 平台请求通道。

状态整体替换，Observable 自动触发重渲染；``notice`` 与 ``request`` 都带序号，
由视图经 ``claim_notice`` / ``claim_request`` 一次性取走，避免重挂载时重播历史
提示或重做系统对话框。视图模型不认识任何控件，可脱离界面测试。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

import ui

from cs_pm.models.enums import Tone

logger = logging.getLogger(__name__)

_DESTROYED_SESSION = "destroyed session"
"""Flet 在会话被回收后从 ``Page.session`` 抛出的异常特征。"""

__all__ = [
    "Notice",
    "PlatformAction",
    "PlatformRequest",
    "Shortcut",
    "ViewModel",
]


@dataclass(frozen=True, slots=True)
class Notice:
    """一次性的用户提示（浮层 toast）。``seq`` 让视图识别"这是新的一条"。"""

    seq: int
    message: str
    tone: Tone = Tone.SUCCESS


class PlatformAction(StrEnum):
    """需要由视图借助 flet 控件完成的动作。"""

    READ_CLIPBOARD_PATH = "read_clipboard_path"
    COPY_TEXT = "copy_text"
    PICK_DIRECTORY = "pick_directory"
    SAVE_FILE = "save_file"


@dataclass(frozen=True, slots=True)
class PlatformRequest:
    """一次平台能力请求。视图按 ``action`` 分派，完成后回调视图模型。"""

    seq: int
    action: PlatformAction
    text: str = ""
    data: bytes | None = None


@dataclass(frozen=True, slots=True)
class Shortcut:
    """归一化后的键盘手势：视图把 ``ui.KeyboardEvent`` 翻译成它再交给视图模型。"""

    key: str
    ctrl: bool = False


class ViewModel[T](ui.Observable):
    """持有不可变状态 ``T``，并在状态变化时自动通知视图重渲染。"""

    def __init__(self, state: T) -> None:
        self._notice_seq = 0
        self._request_seq = 0
        self.notice: Notice | None = None
        self._announced_seq = 0
        #: 最近一条平台请求。它**只**用来给视图做"有新请求"的变更比较，
        #: 真正要执行的那条必须经 :meth:`claim_request` 取走。
        self.request: PlatformRequest | None = None
        self._unclaimed: PlatformRequest | None = None
        self.state = state

    # ------------------------------------------------------------------ 状态
    def update(self, **changes: object) -> None:
        """按字段替换状态。字段不存在时会抛，属于开发期错误，不该静默。"""
        self.state = replace(self.state, **changes)

    def _notify(self, field: str | None) -> None:
        """会话销毁时吞掉取 ``Page.session`` 的异常，状态照常更新、任务继续跑完。

        只匹配 "destroyed session"；订阅者自身抛出的其他错误必须照旧暴露。
        """
        try:
            super()._notify(field)
        except RuntimeError as exc:
            if _DESTROYED_SESSION not in str(exc).lower():
                raise
            logger.debug("忽略已销毁会话的 UI 通知：%s", exc)

    # ------------------------------------------------------------------ 通知
    def notify(self, message: str, tone: Tone = Tone.SUCCESS) -> None:
        self._notice_seq += 1
        self.notice = Notice(self._notice_seq, message, tone)

    def claim_notice(self) -> Notice | None:
        """取走尚未播报的提示；已经播过（或没有）返回 ``None``。

        为什么不让视图自己记"上一条播过的是哪条"：视图里的 ref 是**组件实例级**
        的，切页签回来组件是重新挂载，ref 归零 —— 上一条提示会被当成新的再弹一次。
        判定权放在视图模型（它的生命期与业务状态一致）才不会跟着界面走。
        """
        notice = self.notice
        if notice is None or notice.seq <= self._announced_seq:
            return None
        self._announced_seq = notice.seq
        return notice

    # ------------------------------------------------------------------ 平台请求
    def ask_platform(
        self,
        action: PlatformAction,
        *,
        text: str = "",
        data: bytes | None = None,
    ) -> PlatformRequest:
        self._request_seq += 1
        request = PlatformRequest(self._request_seq, action, text, data)
        # 先挂待执行的，再发布变更信号：`request` 的赋值会立刻触发重渲染，
        # 视图在那一次渲染的 effect 里就要能 claim 到东西。
        self._unclaimed = request
        self.request = request
        return request

    def claim_request(self) -> PlatformRequest | None:
        """取走待执行的平台请求；没有则返回 ``None``。

        请求是一次性事件：effect 每次挂载都会跑，只判断非空会重做历史操作。
        """
        request, self._unclaimed = self._unclaimed, None
        return request

    # ------------------------------------------------------------------ 平台回执
    # 默认什么都不做：每个视图模型只覆写自己用得到的那几个。
    def accept_clipboard(self, candidates: Sequence[str]) -> None:
        """剪贴板内容读取完成。``candidates`` 按优先级排列（文件对象在前、纯文本在后）。"""

    def clipboard_written(self, error: str | None = None) -> None:
        """写剪贴板完成；``error`` 非空表示失败。"""

    def accept_directory(self, path: str) -> None:
        """系统目录选择框返回；用户取消时 ``path`` 为空串。"""

    def export_finished(self, saved_path: str | None, error: str | None = None) -> None:
        """保存文件完成；用户取消时 ``saved_path`` 为空、``error`` 也为空。"""
