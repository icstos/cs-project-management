"""版本管理页：一组页签把「提交」与「统计」两件围绕版本历史的事粘在同一处。

两个子视图都挂在 ``TabBarView`` 里、一直存在，页签只决定看哪一栏：来回切换不会
重新探测仓库、也不会重算一次报表，选中项因此只有「显示 / 隐藏」一种变化。

竖向关系是这一页的全部难点：页签属于页头（它只换页头下面那一块），所以标题 →
页签 → 内容都用 ``design.TAB_STRIP_GAP``，页签条与正文之间只隔一条发丝线。用
``SECTION_GAP`` 会把标题和自己的页签拉成两个互不相干的块，那正是之前看起来"空"的原因。

标签栏刻意贴着页面标题左对齐（``TabAlignment.START`` + 去掉左内边距）：M3 默认的
52px 起始偏移会让两个页签凭空缩进半格，跟上面的标题错开，看起来像缩进事故。
"""

from __future__ import annotations

import ui
from ui import SPACE, Column, Padding, TabAlignment

from cs_pm.view import design as T
from cs_pm.view import widgets
from cs_pm.view.commit import CommitView
from cs_pm.view.guard import guarded
from cs_pm.view.pull import PullView
from cs_pm.view.reports import ReportsView
from cs_pm.view.view_platform import FletPlatform
from cs_pm.viewmodel.app_vm import AppViewModel, VersionTab

#: 子页签：顺序即标签栏顺序，也是 ``VersionTab`` 的下标依据。
_SUB_TABS: tuple[tuple[VersionTab, str], ...] = (
    (VersionTab.PULL, VersionTab.PULL.label),
    (VersionTab.COMMIT, VersionTab.COMMIT.label),
    (VersionTab.REPORTS, VersionTab.REPORTS.label),
)


def _index_of(tab: VersionTab) -> int:
    """``VersionTab`` → 标签栏下标。顺序只由 :data:`_SUB_TABS` 决定。"""
    return next(position for position, (key, _) in enumerate(_SUB_TABS) if key is tab)


def _tab_bar() -> ui.TabBar:
    """标签栏：纯装配，不碰会话，可脱离 Flet 断言（条数、文案、指示条几何）。"""
    return ui.TabBar(
        tabs=[ui.Tab(text=label) for _, label in _SUB_TABS],
        scrollable=True,
        tab_alignment=TabAlignment.START,
        # 右侧留出页签之间的间距、左侧不留：第一个页签与标题同一条竖线
        label_padding=Padding.only(right=SPACE["6"]),
        # 指示条跟着文字宽度走：默认按整个页签盒（含右内边距）算，末位页签会拖一条尾巴
        indicator_size=ui.TabBarIndicatorSize.LABEL,
        divider_color=T.BORDER_COLOR,
        divider_height=1,
    )


@guarded
def VersionView(*, vm: AppViewModel, platform: FletPlatform) -> ui.Control:
    state = vm.state

    def select(event) -> None:
        vm.select_version_tab(_SUB_TABS[int(event.data)][0])

    return widgets.page_shell(
        header=widgets.page_header(
            "版本管理",
            "提交推送仓库变更，汇总提交量与每日代码增减",
        ),
        # 页签是页头的一部分，所以这一页把页头与正文的间距收到 TAB_STRIP_GAP
        spacing=T.TAB_STRIP_GAP,
        body=ui.Tabs(
            expand=True,
            length=len(_SUB_TABS),
            selected_index=_index_of(state.version_tab),
            on_change=select,
            content=Column(
                expand=True,
                spacing=T.TAB_STRIP_GAP,
                controls=[
                    _tab_bar(),
                    ui.TabBarView(
                        expand=True,
                        controls=[
                            # active 让「拉取」只在它真的被打开时联网探测
                            PullView(
                                vm=vm.pull_vm,
                                active=state.version_tab is VersionTab.PULL,
                            ),
                            CommitView(vm=vm.commit_vm, platform=platform),
                            ReportsView(vm=vm.reports_vm, platform=platform),
                        ],
                    ),
                ],
            ),
        ),
    )
