"""按钮文字必须带 cs-ui 的字体族。

Flet 把 ``TextStyle`` 下发给 Flutter 时是整体替换而非合并：只写字号字重会清掉
主题字体，按钮于是退回系统字体，与页面其余文字不是一套。四个按钮构造器都从
``widgets`` 出，这里守住它们共同的样式出口。
"""

from __future__ import annotations

from ui.core import fonts

from cs_pm.view import widgets


def _buttons():
    return (
        widgets.filled("添加项目"),
        widgets.outlined("刷新状态"),
        widgets.text_btn("取消"),
        widgets.danger("移除"),
    )


def test_button_text_uses_ui_font() -> None:
    for button in _buttons():
        style = button.style.text_style
        assert style.font_family == fonts.active_family()
        assert style.font_family_fallback == fonts.body_font_fallback()
        assert style.font_family


def test_button_text_keeps_state_color() -> None:
    """样式里写颜色会盖掉 ButtonStyle.color，实心按钮的反白字会变黑。"""
    for button in _buttons():
        assert button.style.text_style.color is None
        assert button.style.color
