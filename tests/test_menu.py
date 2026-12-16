"""侧栏菜单的数据构造：不启动 Flet 会话也能核对"侧栏显示什么"。"""

from __future__ import annotations

from datetime import datetime

from cs_pm.models.dtos import Project
from cs_pm.view.app import _menu_items
from cs_pm.view.version import _SUB_TABS, _index_of
from cs_pm.viewmodel.app_vm import AppState, Tab, VersionTab


def project(*, changed_files: int = 0) -> Project:
    now = datetime.now()
    return Project(
        id=1,
        name="demo",
        local_path="/tmp/demo",
        created_at=now,
        updated_at=now,
        changed_files=changed_files,
    )


def test_menu_keys_follow_tab_order() -> None:
    items = _menu_items(AppState(projects=(project(),)))

    assert [item.key for item in items] == [
        "projects",
        "version",
        "build",
        "settings",
    ]
    assert [item.text for item in items] == ["项目一览", "版本管理", "打包", "设置"]


def test_only_version_shows_dirty_badge() -> None:
    """待提交数挂在「版本管理」上：提交已经收进那一页的页签里。"""
    items = _menu_items(AppState(tab=Tab.VERSION, projects=(project(changed_files=3),)))

    assert items[1].key == Tab.VERSION.value
    assert items[1].badge == "3"
    assert all(item.badge is None for index, item in enumerate(items) if index != 1)


def test_selected_tab_uses_filled_icon() -> None:
    plain = _menu_items(AppState(tab=Tab.PROJECTS, projects=(project(),)))
    selected = _menu_items(AppState(tab=Tab.VERSION, projects=(project(),)))

    assert plain[1].icon != selected[1].icon
    assert plain[0].icon != selected[0].icon


def test_version_tabs_cover_enum_in_order() -> None:
    """版本管理页的两个子页签与 ``VersionTab`` 一一对应：顺序、下标、文案都对得上。"""
    assert [key for key, _ in _SUB_TABS] == list(VersionTab)
    assert [_index_of(tab) for tab in VersionTab] == [0, 1]
    assert [label for _, label in _SUB_TABS] == ["提交", "统计"]
