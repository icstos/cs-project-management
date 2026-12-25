"""控制台日志级别的解析顺序：显式传入 > 环境变量 > 默认值。"""

from __future__ import annotations

import logging

from cs_pm.infra.logs import _resolve_level
from cs_pm.models.settings import LogSettings


def test_explicit_level_wins_over_env(monkeypatch) -> None:
    monkeypatch.setenv("CSPM_LOG_LEVEL", "WARNING")

    assert _resolve_level("DEBUG", LogSettings()) == logging.DEBUG


def test_env_level_overrides_default(monkeypatch) -> None:
    monkeypatch.setenv("CSPM_LOG_LEVEL", "warning")

    assert _resolve_level(None, LogSettings()) == logging.WARNING


def test_default_level_when_env_missing(monkeypatch) -> None:
    monkeypatch.delenv("CSPM_LOG_LEVEL", raising=False)

    assert _resolve_level(None, LogSettings()) == logging.INFO