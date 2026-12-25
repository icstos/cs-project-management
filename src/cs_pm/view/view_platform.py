"""视图层平台适配：执行 :class:`~cs_pm.viewmodel.base.PlatformRequest`，并把键盘事件
归一化成 :class:`~cs_pm.viewmodel.base.Shortcut` 后交给视图模型。"""

from __future__ import annotations

import logging
from collections.abc import Callable

import ui
from ui import Page

from cs_pm.models.enums import Tone
from cs_pm.view import widgets
from cs_pm.viewmodel.app_vm import AppViewModel
from cs_pm.viewmodel.base import PlatformAction, PlatformRequest, Shortcut, ViewModel

logger = logging.getLogger(__name__)

__all__ = [
    "FletPlatform",
    "chain_keyboard_handlers",
    "use_notices",
    "use_platform_requests",
    "use_shortcuts",
]


def chain_keyboard_handlers(
    previous: Callable[[ui.KeyboardEvent], None] | None,
    handler: Callable[[ui.KeyboardEvent], None],
) -> Callable[[ui.KeyboardEvent], None]:
    """把新处理器接在旧处理器之前，返回组合后的单一回调。

    嵌入宿主时 ``page.on_keyboard_event`` 已被外壳占用（全局搜索等）。直接覆盖
    会让双方互相抢线；这里串成一条链，先给新处理器再给旧处理器，用 ``try/finally``
    保证新处理器失败时旧处理器仍收到事件。``previous`` 为空时直接返回 ``handler``，
    独立运行的行为不变。
    """
    if previous is None:
        return handler

    def chained(event: ui.KeyboardEvent) -> None:
        try:
            handler(event)
        finally:
            previous(event)

    return chained


class FletPlatform:
    """一次会话一份：剪贴板与对话框服务都是页面级的，不能重复注册。

    ``dialog`` 是 cs-ui 的命令式对话框（:class:`ui.FileDialog`）：``await`` 一次
    拿到一个 ``Path``，用户取消返回 ``None``，失败抛 ``FileDialogError`` ——
    视图模型因此不必认识任何控件，还能把「用户反悔」与「对话框没弹出来」分开。
    这里**不碰 flet**：``ui`` 已经把系统对话框包好了。
    """

    def __init__(self, page: Page, clipboard: ui.Clipboard, dialog: ui.FileDialog) -> None:
        self.page = page
        self._clipboard = clipboard
        self._dialog = dialog

    async def perform(self, request: PlatformRequest, vm: ViewModel) -> None:
        """执行一条平台请求，并把结果回报给发起它的视图模型。"""
        match request.action:
            case PlatformAction.READ_CLIPBOARD_PATH:
                await self._read_clipboard(vm)
            case PlatformAction.COPY_TEXT:
                await self._copy_text(request.text, vm)
            case PlatformAction.PICK_DIRECTORY:
                await self._pick_directory(request.text, vm)
            case PlatformAction.SAVE_FILE:
                await self._save_file(request, vm)

    # ------------------------------------------------------------------ 剪贴板
    async def _read_clipboard(self, vm: ViewModel) -> None:
        """读取剪贴板的候选路径。

        在资源管理器里复制文件夹时，剪贴板里放的是「文件对象」而不是文本，
        输入框里直接 Ctrl+V 未必粘得出来，所以先按文件列表取、再退回纯文本。
        """
        candidates: list[str] = []
        try:
            candidates.extend(await self._clipboard.get_files() or [])
        except Exception:  # 平台不支持，或剪贴板里放的本来就不是文件
            logger.debug("剪贴板里没有文件对象")
        try:
            text = await self._clipboard.get()
        except Exception as exc:
            logger.warning("读取剪贴板失败：%s", exc)
            vm.notify(f"读取剪贴板失败：{exc}", Tone.DANGER)
            return
        if text:
            candidates.append(text)
        vm.accept_clipboard(candidates)

    async def _copy_text(self, text: str, vm: ViewModel) -> None:
        try:
            await self._clipboard.set(text)
        except Exception as exc:
            vm.clipboard_written(str(exc))
            return
        vm.clipboard_written(None)

    # ------------------------------------------------------------------ 对话框
    async def _pick_directory(self, title: str, vm: ViewModel) -> None:
        try:
            folder = await self._dialog.pick_directory(title=title)
        except ui.FileDialogError as exc:
            logger.warning("打开目录选择框失败：%s", exc)
            vm.notify(f"打开目录选择框失败：{exc}", Tone.DANGER)
            return
        # 取消与失败是两件事：取消只是空串，界面保持原值不动
        vm.accept_directory(str(folder) if folder else "")

    async def _save_file(self, request: PlatformRequest, vm: ViewModel) -> None:
        try:
            saved = await self._dialog.save_file(
                title="导出提交明细",
                file_name=request.text,
                extensions=["csv"],
                data=request.data,
            )
        except ui.FileDialogError as exc:
            logger.warning("保存文件失败：%s", exc)
            vm.export_finished(None, str(exc))
            return
        vm.export_finished(str(saved) if saved else None)


# --------------------------------------------------------------------------- 钩子
def use_platform_requests(platform: FletPlatform, vm: ViewModel) -> None:
    """``vm.request`` 只作依赖比较，真正要执行的那条经 ``claim_request`` 一次性取走。

    effect 每次挂载都会跑，直接判断非空会把上次请求重做一遍（切页签回来目录框自弹）。
    async setup 交给 flet 的 effect 任务：新请求到来或组件卸载时，在途的系统对话框
    任务会被取消。
    """
    request = vm.request

    async def setup() -> None:
        claimed = vm.claim_request()
        if claimed is not None:
            await platform.perform(claimed, vm)

    ui.use_effect(setup, [request])


def use_notices(page: Page, vm: ViewModel) -> None:
    """播报视图模型的一次性提示。

    播没播过由 :meth:`~cs_pm.viewmodel.base.ViewModel.claim_notice` 判定（视图模型的
    生命期跟业务状态走，不随组件卸载归零），因此重新挂载不会重播旧提示。
    """
    notice = vm.notice

    def setup() -> None:
        claimed = vm.claim_notice()
        if claimed is not None:
            widgets.toast(page, claimed.message, tone=claimed.tone)

    ui.use_effect(setup, [notice])


def use_shortcuts(page: Page, vm: AppViewModel) -> None:
    """把键盘事件归一化后交给视图模型，卸载时解除绑定。

    页面若已有处理器（宿主外壳的全局搜索），会串成链而不是覆盖；带 Shift 的
    组合留给宿主与系统，避免 Ctrl+Shift+F 同时打开全局搜索又切到项目页签。
    """

    def setup():
        previous = getattr(page, "on_keyboard_event", None)

        def handler(event: ui.KeyboardEvent) -> None:
            if getattr(event, "shift", False):
                return
            vm.on_shortcut(Shortcut(key=str(event.key), ctrl=bool(event.ctrl)))

        chained = chain_keyboard_handlers(previous, handler)
        page.on_keyboard_event = chained

        def cleanup() -> None:
            # 只有仍由本钩子持有才恢复，后来者接管时不反向覆盖。
            if getattr(page, "on_keyboard_event", None) is chained:
                page.on_keyboard_event = previous

        return cleanup

    ui.use_effect(setup, [])
