"""``Application.prepare`` 的日志钩子边界。

独立运行时必须接管未捕获异常；嵌入宿主时必须只做数据库与设置初始化，
否则会把宿主已经配好的日志与异常钩子顶掉。
"""

from __future__ import annotations

from unittest.mock import MagicMock

from cs_pm.viewmodel.container import Application


def _application() -> tuple[Application, MagicMock, MagicMock, MagicMock]:
    log = MagicMock()
    database = MagicMock()
    services = MagicMock()
    return Application(log=log, database=database, services=services), log, database, services


def test_prepare_installs_hooks_by_default() -> None:
    """独立运行：异常钩子、数据库、设置三件事都做。"""
    app, log, database, services = _application()

    app.prepare()

    log.install_hooks.assert_called_once_with()
    database.initialize.assert_called_once_with()
    services.settings.reload.assert_called_once_with()


def test_prepare_can_skip_hooks_for_host() -> None:
    """嵌入宿主：不碰异常钩子，数据库与设置照常初始化。"""
    app, log, database, services = _application()

    app.prepare(install_log_hooks=False)

    log.install_hooks.assert_not_called()
    database.initialize.assert_called_once_with()
    services.settings.reload.assert_called_once_with()
