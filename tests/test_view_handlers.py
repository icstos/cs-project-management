"""视图回调契约：交给 ``page.run_task`` 的必须真的是协程函数。

flet 的 ``Page.run_task`` 会在事件里做类型检查，传进普通方法就直接抛
``TypeError: handler must be a coroutine function`` —— 界面表现是"点了没反应"，而
纯函数测试根本走不到视图，所以只能用源码扫描把这条约束钉住：扫出每个视图里
``run_task(vm.xxx, …)`` 的 xxx，再到该文件标注的视图模型类上确认它是协程。

两口子分工：异步 **effect**（进入视图 / 依赖变化时自动跑）直接用 async setup
交给 flet 托管（依赖一变或卸载就会取消上一条），不要包一层 ``run_task``；
``run_task`` 只留给事件回调（``on_click`` / ``on_submit`` / ``on_save`` 等）。
"""

from __future__ import annotations

import importlib
import inspect
import re
from pathlib import Path

import pytest

VIEW_DIR = Path(__file__).resolve().parents[1] / "src" / "cs_pm" / "view"

_RUN_TASK_VM = re.compile(r"run_task\(\s*vm\.(\w+)")
_VM_ANNOTATION = re.compile(r"vm:\s*(\w+)")

_VIEW_FILES = sorted(VIEW_DIR.glob("*.py"))


def _vm_classes(module_name: str, source: str) -> list[type]:
    module = importlib.import_module(module_name)
    names = set(_VM_ANNOTATION.findall(source))
    return [cls for name in sorted(names) if (cls := getattr(module, name, None))]


@pytest.mark.parametrize(
    "path",
    [path for path in _VIEW_FILES if _RUN_TASK_VM.search(path.read_text(encoding="utf-8"))],
    ids=lambda path: path.stem,
)
def test_run_task_handlers_are_coroutine_functions(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    classes = _vm_classes(f"cs_pm.view.{path.stem}", source)

    checked = 0
    for name in sorted(set(_RUN_TASK_VM.findall(source))):
        handlers = [cls for cls in classes if inspect.iscoroutinefunction(getattr(cls, name, None))]
        assert handlers, (
            f"{path.name} 把 vm.{name} 交给了 page.run_task，但 "
            f"{'/'.join(cls.__name__ for cls in classes) or '未标注的视图模型'} 上的 "
            f"{name} 不是 async def —— flet 会抛 TypeError"
        )
        checked += 1
    assert checked > 0
