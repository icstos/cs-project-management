"""快捷键契约：flet ``KeyboardEvent.key`` 的字符串标签归一后交给视图模型。

flet 1.2 的键名是 ``KeyboardKey`` 枚举成员（主键盘数字是 ``"1"``，小键盘是
``"Numpad 1"``）；这里锁住归一后的匹配：主/小键盘数字都能切页签，``Ctrl+N`` 新建。
"""

from __future__ import annotations

from unittest.mock import MagicMock

from cs_pm.viewmodel.app_vm import AppViewModel, Tab
from cs_pm.viewmodel.base import Shortcut


def _vm() -> AppViewModel:
    service = MagicMock()
    return AppViewModel(
        projects=service,
        commits=service,
        pulls=service,
        reports=service,
        build=service,
        settings=service,
    )


def test_ctrl_number_switches_tabs() -> None:
    vm = _vm()
    for key, expected in (
        ("2", Tab.VERSION),
        ("3", Tab.BUILD),
        ("4", Tab.SETTINGS),
        ("Numpad 1", Tab.PROJECTS),
    ):
        vm.on_shortcut(Shortcut(key=key, ctrl=True))
        assert vm.state.tab is expected


def test_ctrl_n_opens_new_project_form() -> None:
    vm = _vm()
    vm.select_tab(Tab.SETTINGS)

    vm.on_shortcut(Shortcut(key="N", ctrl=True))

    assert vm.state.tab is Tab.PROJECTS
    assert vm.projects_vm.state.draft is not None


def test_unknown_key_is_ignored() -> None:
    vm = _vm()
    vm.select_tab(Tab.BUILD)

    vm.on_shortcut(Shortcut(key="Q"))

    assert vm.state.tab is Tab.BUILD