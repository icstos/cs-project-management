"""版本管理页：一组页签把「提交」与「统计」两件围绕版本历史的事粘在同一处。

两个子视图都挂在 ``TabBarView`` 里、一直存在，页签只决定看哪一栏：来回切换不会
重新探测仓库、也不会重算一次报表，选中项因此只有「显示 / 隐藏」一种变化。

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
from cs_pm.view.reports import ReportsView
from cs_pm.view.view_platform import FletPlatform
from cs_pm.viewmodel.app_vm import AppViewModel, VersionTab

#: 子页签：顺序即标签栏顺序，也是 ``VersionTab`` 的下标依据。
_SUB_TABS: tuple[tuple[VersionTab, str], ...] = (
    (VersionTab.COMMIT, VersionTab.COMMIT.label),
    (VersionTab.REPORTS, VersionTab.REPORTS.label),
)


def _index_of(tab: VersionTab) -> int:
    """``VersionTab`` → 标签栏下标。顺序只由 :data:`_SUB_TABS` 决定。"""
    return next(position for position, (key, _) in enumerate(_SUB_TABS) if key is tab)


@guarded
def VersionView(*, vm: AppViewModel, platform: FletPlatform) -> ui.Control:
    state = vm.state

    def select(event) -> None:
        vm.select_version_tab(_SUB_TABS[int(event.data)][0])

    return widgets.page_shell(
        header=widgets.page_header(
            "版本管理",
            "提交与推送仓库变更；按项目汇总提交量与每日代码增减",
        ),
        body=ui.Tabs(
            expand=True,
            length=len(_SUB_TABS),
            selected_index=_index_of(state.version_tab),
            on_change=select,
            content=Column(
                expand=True,
                spacing=T.GRID_GUTTER,
                controls=[
                    ui.TabBar(
                        tabs=[ui.Tab(text=label) for _, label in _SUB_TABS],
                        scrollable=True,
                        tab_alignment=TabAlignment.START,
                        # 右侧留出页签之间的间距、左侧不留：第一个页签与标题同一条竖线
                        label_padding=Padding.only(right=SPACE["6"]),
                        divider_color=T.BORDER_COLOR,
                        divider_height=1,
                    ),
                    ui.TabBarView(
                        expand=True,
                        controls=[
                            CommitView(vm=vm.commit_vm, platform=platform),
                            ReportsView(vm=vm.reports_vm, platform=platform),
                        ],
                    ),
                ],
            ),
        ),
    )
