"""版本管理页的契约：页签条怎么排、间距梯怎么走，脱离 Flet 会话也能核对。

页签条与页面骨架都是纯装配函数，因此这三件事可以当场断言而不是靠截图：
1. 页签条与 ``VersionTab`` 一一对应（条数 / 文案 / 下标），改一处漏一处会立刻红；
2. 页签条自己只带一条发丝分隔线，且从标题的左边界起排；
3. 竖向节奏是一条递降的梯（页签 12 < 模块 20 < 页边距 24），骨架真的听 ``spacing``。
"""

from __future__ import annotations

import ui

from cs_pm.view import design as T
from cs_pm.view import widgets
from cs_pm.view.version import _SUB_TABS, _index_of, _tab_bar
from cs_pm.viewmodel.app_vm import VersionTab


def test_tabs_cover_enum_in_order() -> None:
    """子页签与 ``VersionTab`` 一一对应：顺序、下标、文案都对得上。

    「拉取」排在「提交」左侧，顺序本身就是一条约定（见 ``VersionTab`` 的说明）。
    """
    assert [key for key, _ in _SUB_TABS] == list(VersionTab)
    assert [_index_of(tab) for tab in VersionTab] == [0, 1, 2]
    assert [label for _, label in _SUB_TABS] == ["拉取", "提交", "统计"]


def test_tab_bar_hugs_content_edge_with_single_divider() -> None:
    """标签栏左对齐到标题、页签之间留白、与正文之间只有一条发丝线。"""
    bar = _tab_bar()

    assert [tab.label for tab in bar.tabs] == [label for _, label in _SUB_TABS]
    assert bar.tab_alignment is ui.TabAlignment.START
    assert bar.label_padding.left == 0  # 第一个页签与标题同一条竖线
    assert bar.label_padding.right > 0  # 两个页签之间仍有呼吸
    assert bar.indicator_size is ui.TabBarIndicatorSize.LABEL  # 指示条只跟文字等宽
    assert (bar.divider_height, bar.divider_color) == (1, T.BORDER_COLOR)


def test_vertical_rhythm_loosens_outwards() -> None:
    """外层比内层松：页签 < 模块 < 页面边距，三者都是 4px 网格上的刻度。"""
    assert T.TAB_STRIP_GAP < T.SECTION_GAP < T.PAGE_PADDING
    assert {T.TAB_STRIP_GAP, T.SECTION_GAP, T.PAGE_PADDING} <= {step * 4 for step in range(13)}


def test_page_shell_listens_to_spacing() -> None:
    """没传参时用模块间距；传入时按传入值排（版本管理页靠它收紧页头与页签）。"""
    default = widgets.page_shell(header=ui.Text("h"), body=ui.Text("b"))
    tight = widgets.page_shell(header=ui.Text("h"), body=ui.Text("b"), spacing=T.TAB_STRIP_GAP)

    assert default.content.spacing == T.SECTION_GAP
    assert tight.content.spacing == T.TAB_STRIP_GAP
