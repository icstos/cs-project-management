"""外部命令执行 + 日志：命令、退出码与完整输出可回放，输出按行实时回流。

找不到可执行文件、超时等"没跑起来"的情况转成专门异常；退出码非零不算异常，
是否失败由调用方判断。
"""

from __future__ import annotations

import asyncio
import codecs
import logging
import os
import re
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from cs_pm.infra import logs
from cs_pm.infra.ports import LineSink
from cs_pm.models.dtos import CommandResult

logger = logging.getLogger(__name__)

#: 单行上限。命令输出偶有超长行，默认 64KB 会让 readline 直接报错。
_STREAM_LIMIT = 1 << 20

#: 除制表符外的 C0 控制字符：git log 用 \x1e / \x1f 做分隔符，直接写进日志
#: 会变成看不见的乱码，读日志时只会觉得"这行怎么黏在一起"。
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CONTROL_PLACEHOLDER = "·"


class CommandError(RuntimeError):
    """命令没能跑起来（找不到可执行文件 / 启动失败 / 超时）。"""


class CommandNotFound(CommandError):
    def __init__(self, executable: str) -> None:
        super().__init__(f"未找到可执行文件：{executable}")
        self.executable = executable


class CommandTimeout(CommandError):
    def __init__(self, command: str, timeout: float) -> None:
        super().__init__(f"{command} 执行超时（>{timeout:.0f}s，已终止）")
        self.command = command
        self.timeout = timeout


def utf8_env() -> dict[str, str]:
    """强制子进程用 UTF-8 输出。

    Windows 上 flet CLI 的 rich 图标 ``✅`` 在 GBK 中没有对应字节，构建会以
    ``UnicodeEncodeError`` 崩掉。``PYTHONUTF8=1`` 与 ``PYTHONIOENCODING`` 两者都设
    才稳；对 git 等非 Python 程序无副作用。
    """
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class SubprocessRunner:
    """基于 ``asyncio`` 子进程的命令执行器（:class:`~cs_pm.infra.ports.CommandRunner` 实现）。"""

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
        on_line: LineSink | None = None,
    ) -> CommandResult:
        args = [str(item) for item in argv]
        label = _label(args, cwd)
        logger.debug("执行 %s", label)

        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                cwd=cwd,
                env=None if env is None else dict(env),
                # 必须给 stdin 一个明确的去处：本应用是窗口程序，没有可交互的控制台，
                # 继承来的 stdin 要么无效、要么是个永不关闭的管道。命令一旦弹交互确认
                # （flet build 在 Flutter 校验失败时会问 "Proceed? [y/n]"），
                # 读 stdin 就会永久阻塞 —— 界面看起来只是"卡住了"，日志也停在半截。
                # 接 /dev/null 后这类提示会立刻读到 EOF 并失败退出，至少是可见的失败。
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT,
            )
        except FileNotFoundError as exc:
            logger.error("未找到可执行文件：%s", args[0])
            raise CommandNotFound(args[0]) from exc
        except OSError as exc:
            logger.error("无法启动 %s：%s", args[0], exc)
            raise CommandError(f"无法启动 {args[0]}：{exc}") from exc

        started = time.perf_counter()
        out: list[str] = []
        err: list[str] = []
        pumps = [
            asyncio.ensure_future(_pump(process.stdout, out, "out", on_line)),  # type: ignore[arg-type]
            asyncio.ensure_future(_pump(process.stderr, err, "err", on_line)),  # type: ignore[arg-type]
        ]

        timed_out = False
        try:
            # asyncio.timeout(None) 等价于不设限，省掉一条分支
            async with asyncio.timeout(timeout):
                await asyncio.gather(*pumps)
                await process.wait()
        except TimeoutError:
            timed_out = True
            await _terminate(process, pumps)
        except BaseException:
            # 被取消等情况：同步收尾，避免再被一次取消打断
            _abort(process, pumps)
            raise

        result = CommandResult(
            argv=tuple(args),
            cwd=cwd,
            returncode=process.returncode if process.returncode is not None else -1,
            stdout="\n".join(out),
            stderr="\n".join(err),
            seconds=time.perf_counter() - started,
            timed_out=timed_out,
        )
        _log_result(label, result)

        if timed_out:
            raise CommandTimeout(result.command, timeout or 0.0)
        return result


# --------------------------------------------------------------------------- 内部
def _label(args: Sequence[str], cwd: str | None) -> str:
    """日志里的命令标识：``[git] push origin main @ D:\\repo``。"""
    tag = Path(args[0]).stem or args[0]
    text = f"[{tag}] {' '.join(args[1:])}".rstrip()
    return f"{text} @ {cwd}" if cwd is not None else text


def _sanitize(text: str) -> str:
    """只用于**展示**：不可见控制字符换成占位符。

    注意不能改写 ``CommandResult`` 里的原始输出 —— 那里可能靠 \\x1e / \\x1f
    这种分隔符来解析（见 ``git log --pretty``）。
    """
    return _CONTROL.sub(_CONTROL_PLACEHOLDER, text)


async def _pump(
    stream: asyncio.StreamReader,
    sink: list[str],
    name: str,
    on_line: LineSink | None,
) -> None:
    """把一条管道按行读出来：进日志、进汇总、有回调就实时透出。

    用增量解码器而不是 ``decode()``，多字节字符被切在两个 chunk 之间时不会变成乱码。
    """
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    while chunk := await stream.readline():
        line = decoder.decode(chunk).rstrip("\r\n")
        if line:
            _emit(sink, name, line, on_line)
    tail = decoder.decode(b"", final=True).strip()
    if tail:
        _emit(sink, name, tail, on_line)


def _emit(sink: list[str], name: str, line: str, on_line: LineSink | None) -> None:
    sink.append(line)
    logger.debug("  %s> %s", name, _sanitize(line))
    if on_line is not None:
        on_line(name, line)


async def _terminate(process: asyncio.subprocess.Process, pumps: list[asyncio.Task[None]]) -> None:
    """收尾：杀掉进程、等它退出、把读管道的任务停掉。"""
    _abort(process, pumps)
    await asyncio.gather(*pumps, return_exceptions=True)


def _abort(process: asyncio.subprocess.Process, pumps: list[asyncio.Task[None]]) -> None:
    """不做任何等待的收尾，用在会被二次取消的路径上。"""
    if process.returncode is None:
        process.kill()
    for pump in pumps:
        pump.cancel()


def _log_result(label: str, result: CommandResult) -> None:
    if result.timed_out:
        logger.error("超时 %s（已终止）\n%s", label, _output_block(result))
    elif result.ok:
        # 成功的输出已经在上面按行记过，这里不再重复整块，日志体积减半
        logger.debug("完成 %s → 退出码 0，%.2fs", label, result.seconds)
    else:
        # 失败一律 WARNING：控制台级别调到 INFO 也照样看得见，
        # 且把输出原文附在同一条记录里，不必再去翻上面的 DEBUG 行
        logger.warning(
            "失败 %s → 退出码 %d，%.2fs\n%s",
            label,
            result.returncode,
            result.seconds,
            _output_block(result),
        )


def _output_block(result: CommandResult) -> str:
    """命令输出缩进成块，附在日志记录后面。两个流分别标注，便于区分。"""
    parts: list[str] = []
    for name, text in (("stderr", result.stderr), ("stdout", result.stdout)):
        if text.strip():
            parts.append(f"{logs.INDENT}{name}:")
            parts.append(logs.INDENT + logs.block(_sanitize(text)))
    return "\n".join(parts) if parts else f"{logs.INDENT}（无输出）"


__all__ = [
    "CommandError",
    "CommandNotFound",
    "CommandTimeout",
    "SubprocessRunner",
    "utf8_env",
]
