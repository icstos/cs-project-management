"""按钮文字字体与状态色契约：字体族由 cs-ui 的 ``Button`` 统一补齐。

Flet 把 ``TextStyle`` 下发给 Flutter 是整体替换而非合并：按钮若自带 ``text_style``
却漏了字体族，就会清掉主题字体；若写了颜色，又会盖掉按状态变化的前景色。
cs-ui 1.2 的 ``Button`` 会自动补回字体族，所以 cs_pm 的四个构造器只选款式与语义色，
这里守住两件事：字体真的落在按钮上，颜色仍由按钮状态决定。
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