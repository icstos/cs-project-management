"""侧栏契约：与 cstos 通讯录列同一套视觉语言的约束，脱离 Flet 会话可直接断言。

锁三件事，防止日后回退到"logo + 两行品牌 + 搜索框"或偏离共享几何：
1. 顶部标识是**单行**文案：侧栏数据源里没有搜索 / 副标题字段，标题常量短且单行；
2. 菜单行是单行数据：只有键 / 文字 / 图标 / 徽标，没有第二行描述；
3. 几何令牌与 cstos ``design`` 的列表列取值一致。
"""

from __future__ import annotations

from cs_pm.models.settings import APP_TAGLINE, SIDE_TITLE
from cs_pm.view import design as T
from cs_pm.view.app import _menu_items, _NavItem
from cs_pm.viewmodel.app_vm import AppState, Tab


def test_side_title_is_single_line_label() -> None:
    """顶部只放"项目管理"：短、无换行、且不是 marketing 副标题。"""
    assert SIDE_TITLE == "项目管理"
    assert "\n" not in SIDE_TITLE
    assert SIDE_TITLE not in APP_TAGLINE


def test_nav_item_has_no_second_line() -> None:
    """一行只有键 / 文字 / 图标 / 徽标，没有通讯录那种第二行预览描述。"""
    fields = set(_NavItem.__dataclass_fields__)
    assert fields == {"key", "text", "icon", "badge"}
    assert _menu_items(AppState()) and all(
        "\n" not in item.text for item in _menu_items(AppState())
    )


def test_sidebar_geometry_matches_cstos_contacts_column() -> None:
    """与 cstos 通讯录列对齐的几何常量：改任一侧都要同步改这里。"""
    assert T.SIDEBAR_TITLE_SIZE == 20  # cstos FONT_HEADLINE
    assert T.SIDEBAR_HEADER_PADDING == (16, 16, 14, 10)  # cstos ListPanel 标题
    assert T.SIDEBAR_ROW_PADDING == (10, 14, 10, 10)  # cstos _list_row
    assert T.SIDEBAR_SELECTED_BAR == 3  # cstos 选中竖条


def test_tab_order_still_five_entries() -> None:
    """改造不破坏导航：五个页签顺序与键保持不变。"""
    assert [item.key for item in _menu_items(AppState())] == [
        tab.value for tab in Tab
    ]
