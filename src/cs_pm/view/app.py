"""应用外壳：把 :class:`~cs_pm.viewmodel.app_vm.AppState` 翻译成侧栏、状态栏与快捷键。

侧栏是与 cstos 通讯录列同构的单列导航（顶部仅一行标识，无 logo / 副标题 / 搜索）；
每行是独立组件，悬停只重绘该行，内容由纯函数 :func:`_menu_items` 生成，可脱离 Flet
会话断言。明暗由 ``use_theme()`` 订阅、整棵树重渲染。剪贴板和对话框是页面级服务，
用 ``use_ref`` 各建一份后交给 :class:`FletPlatform` 分派。
"""

from __future__ import annotations

from dataclasses import dataclass

import ui
from ui import (
    SPACE,
    Border,
    BorderSide,
    Colors,
    Column,
    Container,
    CrossAxisAlignment,
    Divider,
    FontWeight,
    Icon,
    Icons,
    Padding,
    ProgressBar,
    Row,
    SafeArea,
    TextOverflow,
)
from ui.core.events import truthy

from cs_pm.models.enums import Tone
from cs_pm.models.settings import APP_VERSION, SIDE_TITLE
from cs_pm.view import design as T
from cs_pm.view import widgets
from cs_pm.view.build import BuildView
from cs_pm.view.guard import guarded
from cs_pm.view.projects import ProjectsView
from cs_pm.view.settings import SettingsView
from cs_pm.view.version import VersionView
from cs_pm.view.view_platform import FletPlatform, use_notices, use_shortcuts
from cs_pm.viewmodel.app_vm import AppState, AppViewModel, Tab
from cs_pm.viewmodel.formatting import format_relative

#: 导航项与页签一一对应：图标、选中态图标、标签。
_NAV_ITEMS: tuple[tuple[Tab, str, str, str], ...] = (
    (Tab.PROJECTS, Icons.HOME_OUTLINED, Icons.HOME, "项目一览"),
    (Tab.VERSION, Icons.HISTORY_OUTLINED, Icons.HISTORY, "版本管理"),
    (Tab.BUILD, Icons.ROCKET_LAUNCH_OUTLINED, Icons.ROCKET_LAUNCH, "打包"),
    (Tab.SETTINGS, Icons.SETTINGS_OUTLINED, Icons.SETTINGS, "设置"),
)

_SHORTCUT_HINT = "Ctrl+1~4 切换 · Ctrl+N 新建 · F5 刷新"


@dataclass(frozen=True, slots=True)
class _NavItem:
    """侧栏一行的纯数据：键、文字、图标、可选徽标。脱离 Flet 会话可断言。"""

    key: str
    text: str
    icon: str
    badge: str | None = None


def _menu_items(state: AppState) -> list[_NavItem]:
    """把页签定义翻译成侧栏行数据。

    抽成纯函数有两个好处：视图只负责装配，侧栏内容可脱离 Flet 会话直接测试；
    选中图标与待提交数徽标都只在这里决定，"侧栏显示什么"有单一出处。

    徽标只给「版本管理」一项：它是唯一会随仓库状态增减的数字（待提交变更数，
    提示用户该去哪里提交），其余页签给空徽标只会让侧栏看起来像仪表盘，
    反而淹没真正需要关注的那个数。
    """
    items: list[_NavItem] = []
    for tab, icon, selected_icon, label in _NAV_ITEMS:
        badge = (
            str(state.dirty_files) if tab is Tab.VERSION and state.dirty_files else None
        )
        items.append(
            _NavItem(
                key=tab.value,
                text=label,
                icon=selected_icon if state.tab is tab else icon,
                badge=badge,
            )
        )
    return items


@guarded
def AppShell(*, vm: AppViewModel, platform: FletPlatform) -> ui.Control:
    page = ui.context.page
    state = vm.state

    # 订阅主题：模式一变本组件重渲染，整棵树的取色随之更新。
    theme = ui.use_theme()

    # 钩子的数量与顺序必须在每次渲染中保持一致，因此全部集中在顶部无条件调用。
    use_notices(page, vm)
    use_shortcuts(page, vm)
    ui.on_mounted(vm.bootstrap)

    match state.tab:
        case Tab.VERSION:
            current: ui.Control = VersionView(vm=vm, platform=platform)
        case Tab.BUILD:
            current = BuildView(vm=vm.build_vm, platform=platform)
        case Tab.SETTINGS:
            current = SettingsView(vm=vm.settings_vm, platform=platform)
        case _:
            current = ProjectsView(
                vm=vm.projects_vm,
                platform=platform,
                on_refresh=vm.request_refresh,
            )

    return Row(
        spacing=0,
        expand=True,
        # 默认 CENTER 会让侧栏按内容高度垂直居中，底部工具条被挤出可视区；
        # 拉伸到全高后，栏内的 Container(expand=True) 才能把工具条顶到栏底。
        vertical_alignment=ui.CrossAxisAlignment.STRETCH,
        controls=[
            _sidebar(state=state, vm=vm, theme=theme),
            Column(
                expand=True,
                spacing=0,
                controls=[
                    Container(expand=True, content=current),
                    _status_bar(state, vm),
                ],
            ),
        ],
    )


# --------------------------------------------------------------------------- 侧栏
@ui.component
def _sidebar_row(
    *,
    item: _NavItem,
    selected: bool,
    on_select,
) -> ui.Control:
    """通讯录式菜单行：图标 + 单行文字 + 可选徽标，选中淡底 + 左侧强调竖条。

    悬停状态挂在每行自己的组件里 —— 划过一行只重绘这一行，不重建整列
    （与 cstos ``_list_row`` 同一策略）。竖条在未选中时留一条透明等宽边，
    切换选中时文字不左右跳动。
    """
    hovered, set_hovered = ui.use_state(False)

    if selected:
        bgcolor = T.tone_style(Tone.PRIMARY).container
    elif hovered:
        bgcolor = ui.overlay(0.05)
    else:
        bgcolor = None

    bar_color = T.tone_style(Tone.PRIMARY).accent if selected else Colors.TRANSPARENT
    label_color = Colors.PRIMARY if selected else T.MUTED_TEXT

    content_row: list[ui.Control] = [
        Icon(
            item.icon,
            size=T.ICON_MD,
            color=T.tone_style(Tone.PRIMARY).accent if selected else T.MUTED_TEXT,
        ),
        T.text(
            item.text,
            level=T.TextLevel.BODY,
            weight=FontWeight.W_600 if selected else FontWeight.W_500,
            color=label_color,
            max_lines=1,
            overflow=TextOverflow.ELLIPSIS,
            expand=True,
        ),
    ]
    if item.badge is not None:
        content_row.append(
            Container(
                padding=Padding.symmetric(horizontal=SPACE["1"] + 2, vertical=1),
                border_radius=T.RADIUS_PILL,
                bgcolor=ui.overlay(0.08),
                content=T.text(
                    item.badge,
                    level=T.TextLevel.CAPTION,
                    color=label_color,
                    weight=FontWeight.W_600,
                ),
            )
        )

    left, right, top, bottom = T.SIDEBAR_ROW_PADDING
    return Container(
        bgcolor=bgcolor,
        border=Border.only(left=BorderSide(T.SIDEBAR_SELECTED_BAR, bar_color)),
        padding=Padding.only(
            left=left - T.SIDEBAR_SELECTED_BAR, right=right, top=top, bottom=bottom
        ),
        animate=T.animate(duration=T.DURATION_FAST),
        on_click=lambda _: on_select(),
        on_hover=lambda e: set_hovered(truthy(e.data)),
        content=Row(
            spacing=SPACE["2"],
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=content_row,
        ),
    )


@ui.component
def _sidebar(*, state: AppState, vm: AppViewModel, theme) -> ui.Control:
    """侧栏：单行标识 + 一行式菜单 + 底部工具条。

    ``Container(expand=True)`` 把工具条顶到栏底，依赖外层 Row 的 STRETCH 全高。
    颜色全部走语义角色，主题重渲染即生效。
    """
    left, right, top, bottom = T.SIDEBAR_HEADER_PADDING
    rows = [
        _sidebar_row(
            item=item,
            selected=item.key == state.tab.value,
            on_select=lambda key=item.key: vm.select_tab(Tab(key)),
        )
        for item in _menu_items(state)
    ]
    return Container(
        width=T.SIDEBAR_WIDTH,
        bgcolor=T.SHELL_COLOR,
        border=Border.only(right=BorderSide(1, T.BORDER_COLOR)),
        content=Column(
            expand=True,
            spacing=0,
            controls=[
                Container(
                    padding=Padding.only(
                        left=left, right=right, top=top, bottom=bottom
                    ),
                    content=T.text(
                        SIDE_TITLE,
                        level=T.TextLevel.BODY,
                        size=T.SIDEBAR_TITLE_SIZE,
                        weight=FontWeight.W_700,
                        max_lines=1,
                        overflow=TextOverflow.ELLIPSIS,
                    ),
                ),
                *rows,
                Container(expand=True),
                _sidebar_footer(theme=theme),
            ],
        ),
    )


def _toggle_theme(theme) -> None:
    """改主题状态后必须再 ``apply_theme`` 下发；少一步会出现 Python 侧已变、画面没变的半生效。"""
    theme.toggle_mode()
    ui.apply_theme(ui.context.page, theme)


def _sidebar_footer(*, theme) -> Container:
    return Container(
        padding=Padding.only(
            bottom=SPACE["3"], top=SPACE["2"], left=SPACE["2"], right=SPACE["2"]
        ),
        content=Column(
            spacing=SPACE["1"],
            tight=True,
            controls=[
                Row(
                    spacing=0,
                    tight=True,
                    controls=[
                        widgets.icon_action(
                            Icons.LIGHT_MODE_OUTLINED
                            if theme.is_dark
                            else Icons.DARK_MODE_OUTLINED,
                            "切换到浅色模式" if theme.is_dark else "切换到深色模式",
                            lambda _: _toggle_theme(theme),
                        ),
                        Container(expand=True),
                        widgets.muted(f"v{APP_VERSION}", size=10),
                    ],
                ),
            ],
        ),
    )


# --------------------------------------------------------------------------- 状态栏
def _status_item(icon: str, text: str, *, tone: Tone = Tone.NEUTRAL) -> Row:
    return Row(
        spacing=SPACE["1"],
        tight=True,
        vertical_alignment=CrossAxisAlignment.CENTER,
        controls=[
            Icon(icon, size=T.ICON_SM, color=T.tone_style(tone).accent),
            T.text(text, level=T.TextLevel.CAPTION, color=T.MUTED_TEXT),
        ],
    )


def _status_bar(state: AppState, vm: AppViewModel) -> Container:
    left = Row(
        spacing=SPACE["4"],
        vertical_alignment=CrossAxisAlignment.CENTER,
        controls=[
            _status_item(
                Icons.CHECK_CIRCLE_OUTLINE if state.git_ready else Icons.ERROR_OUTLINE,
                "git 就绪" if state.git_ready else "未检测到 git",
                tone=Tone.SUCCESS if state.git_ready else Tone.DANGER,
            ),
            _status_item(Icons.FOLDER_OUTLINED, f"{len(state.projects)} 个项目"),
            *(
                [
                    _status_item(
                        Icons.FILE_PRESENT_OUTLINED,
                        f"{state.dirty_files} 个待提交文件",
                    )
                ]
                if state.dirty_files
                else []
            ),
            *(
                [
                    _status_item(
                        Icons.WARNING_AMBER_ROUNDED,
                        f"{state.attention} 项需关注",
                        tone=Tone.WARNING,
                    )
                ]
                if state.attention
                else []
            ),
        ],
    )

    status = state.progress or (
        f"更新于 {format_relative(state.refreshed_at)}" if state.refreshed_at else ""
    )

    return Container(
        bgcolor=T.SHELL_COLOR,
        content=Column(
            spacing=0,
            tight=True,
            controls=[
                # 进度条只在真正加载时出现，占满整条宽度，不挤压其他信息
                ProgressBar(visible=state.loading, height=2, border_radius=0),
                Divider(height=1, thickness=1, color=T.BORDER_COLOR),
                ui.StatusBar(
                    summary=left,
                    status=status,
                    show_dot=False,
                    divider=False,
                    actions=[
                        # 与左侧“更新于 …”拉开一档：纯文字提示不再自带键帽的框体留白
                        Container(
                            padding=Padding.only(left=SPACE["3"]),
                            content=widgets.muted(_SHORTCUT_HINT, size=11),
                        ),
                        widgets.icon_action(
                            Icons.REFRESH,
                            "刷新全部",
                            lambda _: vm.request_refresh(),
                            disabled=state.loading,
                        ),
                    ],
                ),
            ],
        ),
    )


# --------------------------------------------------------------------------- 根组件
@ui.component
def App(*, vm: AppViewModel) -> ui.Control:
    """根组件：装配页面级平台服务，再交给外壳渲染。"""
    page = ui.context.page
    clipboard = ui.use_ref(ui.Clipboard).current
    # 命令式系统对话框：渲染期构造即注册到当前页，一个会话只建一份
    dialog = ui.use_ref(ui.FileDialog).current
    platform = ui.use_ref(lambda: FletPlatform(page, clipboard, dialog)).current

    return SafeArea(expand=True, content=AppShell(vm=vm, platform=platform))
