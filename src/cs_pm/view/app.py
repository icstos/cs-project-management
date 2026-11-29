"""应用外壳：侧边导航、全局状态栏与快捷键。

外壳只做一件事：**把状态翻译成布局**。当前页签、全局进度、状态栏统计全部来自
:class:`~cs_pm.viewmodel.app_vm.AppState`；任何点击都只调用视图模型的方法，视图本身
不保存业务数据，也不判断业务规则。

三个刻意的选择
--------------
1. **侧栏是"通讯录列"的一列，不是 ``NavigationRail``，也不是通用 ``Menu``。**
   顶部只有一行"项目管理"标识（无 logo、无副标题、无搜索），每行一项单行文字，
   选中是"淡主色底 + 左侧 3px 强调竖条" —— 与 cstos 的通讯录列表列同一套视觉
   语言，两端并排时看不出是两个应用。几何量全部取自 :mod:`cs_pm.view.design`
   里与 cstos 对齐的常量，不在视图里写魔法数字。
2. **明暗由 cs-ui 的主题运行时管。** 外壳用 ``use_theme()`` 订阅主题，点击时调
   ``toggle_mode()`` —— 它永远切到与**当前可见**相反的那一档。整棵树重渲染，
   于是 :func:`cs_pm.view.design.card_color` 这类 Python 侧取色也跟着换。
3. **状态栏用 ``ui.StatusBar``。** 它只有 30px 高、只在左侧放状态点，不与内容抢
   注意力；进度条单独挂在它上面 2px，加载结束就消失。

每个菜单行是独立组件：悬停状态挂在行自己身上，划过一行只重绘那一行，不整列重建
（与 cstos ``_list_row`` 同一策略）。菜单内容由纯函数 :func:`_menu_items` 生成，
可脱离 Flet 会话直接断言。

平台能力（剪贴板、文件选择器）是**页面级服务**，构造即注册到 page，重复构造会
注册多份，所以在这里用 ``use_ref`` 各创建一次，交给 :class:`FletPlatform` 分派。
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

from cs_pm.models.enums import Tone
from cs_pm.models.settings import APP_VERSION, SIDE_TITLE
from cs_pm.view import design as T
from cs_pm.view import widgets
from cs_pm.view.build import BuildView
from cs_pm.view.commit import CommitView
from cs_pm.view.guard import guarded
from cs_pm.view.projects import ProjectsView
from cs_pm.view.reports import ReportsView
from cs_pm.view.settings import SettingsView
from cs_pm.view.view_platform import FletPlatform, use_notices, use_shortcuts
from cs_pm.viewmodel.app_vm import AppState, AppViewModel, Tab
from cs_pm.viewmodel.formatting import format_relative

#: 导航项与页签一一对应：图标、选中态图标、标签。
_NAV_ITEMS: tuple[tuple[Tab, str, str, str], ...] = (
    (Tab.PROJECTS, Icons.FOLDER_OUTLINED, Icons.FOLDER, "项目"),
    (Tab.COMMIT, Icons.COMMIT_OUTLINED, Icons.COMMIT, "提交"),
    (Tab.REPORTS, Icons.ANALYTICS_OUTLINED, Icons.ANALYTICS, "统计"),
    (Tab.BUILD, Icons.ROCKET_LAUNCH_OUTLINED, Icons.ROCKET_LAUNCH, "打包"),
    (Tab.SETTINGS, Icons.SETTINGS_OUTLINED, Icons.SETTINGS, "设置"),
)

_SHORTCUT_HINT = "Ctrl+1~5 切换 · Ctrl+N 新建 · F5 刷新"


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

    徽标只给「提交」一项：它是唯一会随仓库状态增减的数字，其余页签给空徽标
    只会让侧栏看起来像仪表盘，反而淹没真正需要关注的那个数。
    """
    items: list[_NavItem] = []
    for tab, icon, selected_icon, label in _NAV_ITEMS:
        badge = (
            str(state.dirty_files)
            if tab is Tab.COMMIT and state.dirty_files
            else None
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
    ui.use_effect(lambda: page.run_task(vm.bootstrap), [])

    match state.tab:
        case Tab.COMMIT:
            current: ui.Control = CommitView(vm=vm.commit_vm, platform=platform)
        case Tab.REPORTS:
            current = ReportsView(vm=vm.reports_vm, platform=platform)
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
        on_hover=lambda e: set_hovered(str(e.data).lower() == "true"),
        content=Row(
            spacing=SPACE["2"],
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=content_row,
        ),
    )


@ui.component
def _sidebar(*, state: AppState, vm: AppViewModel, theme) -> ui.Control:
    """侧栏：与 cstos 通讯录列同构的单列导航。

    顶部只有一行"项目管理"标识（纯文字，无 logo / 副标题 / 搜索），下方是
    :func:`_sidebar_row` 组成的一行式列表，选中态为淡主色底 + 左侧强调竖条。
    几何量全部取自 design 层与 cstos 对齐的常量。底部工具条用
    ``Container(expand=True)`` 顶到栏底 —— 外层 Row 已设 STRETCH 保证全高。

    明暗切换仍由 ``use_theme()`` 驱动：颜色全部走语义角色 / 函数，重渲染即生效。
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
                    padding=Padding.only(left=left, right=right, top=top, bottom=bottom),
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
                _sidebar_footer(state=state, vm=vm, theme=theme),
            ],
        ),
    )


def _toggle_theme(theme) -> None:
    """明暗互切：先改主题状态，再把新的一档下发到页面。

    两步都要做 —— ``toggle_mode()`` 只改状态并通知订阅者（组件会重渲染），
    但 ``page.theme_mode`` 得靠 ``apply_theme`` 才落到 Flutter 侧；少了后者，
    Python 侧已经按深色取色、画面却还停在浅色，是最难查的一种"半生效"。
    """
    theme.toggle_mode()
    ui.apply_theme(ui.context.page, theme)


def _sidebar_footer(*, state: AppState, vm: AppViewModel, theme) -> Container:
    return Container(
        padding=Padding.only(bottom=SPACE["3"], top=SPACE["2"], left=SPACE["2"], right=SPACE["2"]),
        content=Column(
            spacing=SPACE["1"],
            tight=True,
            controls=[
                Row(
                    spacing=0,
                    tight=True,
                    controls=[
                        widgets.icon_action(
                            Icons.SYNC,
                            "刷新全部仓库状态（F5）",
                            lambda _: vm.request_refresh(),
                            disabled=state.loading,
                        ),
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
                        widgets.key_hint(_SHORTCUT_HINT),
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
