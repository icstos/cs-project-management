"""目录统计、递归删除与整目录存档。

Windows 上删除失败通常是只读位或文件被占用；这里先去只读位重试，仍失败则记下
具体路径与原因。:func:`archive_tree` 是"不删只搬"的腾空方式：同卷改名，瞬间完成。
三者都可能涉及上万文件，调用方负责丢进线程池。
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import shutil
import stat
from pathlib import Path

from cs_pm.models.dtos import ArchiveReport, Blocker, RemoveReport, TreeStats

logger = logging.getLogger(__name__)

#: Windows 上表示"文件正被占用/没有权限"的错误码：拒绝访问、共享冲突、区域被锁
_LOCKED_WINERROR = frozenset({5, 32, 33})


class LocalFileSystem:
    """本机文件系统实现（:class:`~cs_pm.infra.ports.FileSystemPort`）。"""

    def tree_stats(self, root: str) -> TreeStats:
        return tree_stats(root)

    def archive_tree(self, source: str, target: str) -> ArchiveReport:
        return archive_tree(source, target)


def tree_stats(root: str | Path) -> TreeStats:
    """统计 ``root`` 下的文件数与总字节数；读不到的条目跳过，不让预览整体失败。"""
    target = Path(root)
    if not target.is_dir():
        return TreeStats(exists=target.exists())

    files = total = 0

    def on_error(exc: OSError) -> None:
        logger.debug("统计目录时跳过 %s：%s", exc.filename, exc)

    for entry in os.scandir(target):
        if entry.is_dir(follow_symlinks=False):
            for walk_root, _, file_names in os.walk(entry.path, onerror=on_error):
                files += len(file_names)
                for name in file_names:
                    with contextlib.suppress(OSError):
                        total += os.stat(os.path.join(walk_root, name)).st_size
        elif entry.is_file(follow_symlinks=False):
            files += 1
            with contextlib.suppress(OSError):
                total += entry.stat().st_size

    return TreeStats(exists=True, files=files, bytes=total)


def remove_tree(root: str | Path) -> RemoveReport:
    """递归删除 ``root``，尽量删干净，并把删不掉的原因说清楚。

    返回 ``ok=False`` 时 ``blockers`` 里至少有一条具体路径 —— 这正是界面需要
    告诉用户"先关掉哪个程序"的依据。
    """
    target = Path(root)
    if not target.exists():
        return RemoveReport(ok=True)

    before = tree_stats(target).files
    blockers: list[Blocker] = []
    seen: set[str] = set()

    def record(exc: BaseException, path: str) -> None:
        if path in seen:  # 一个目录失败会连带上报多次，去重
            return
        seen.add(path)
        blockers.append(Blocker(path=path, reason=_reason(exc), locked=_is_locked(exc)))
        logger.debug("删除失败 %s：%s", path, exc)

    def on_error(func, path: str, exc: BaseException) -> None:
        # 只读位是最常见的失败原因，去掉后原地重试一次；仍失败才记下来
        if _make_writable(path):
            try:
                func(path)
                return
            except OSError as retry_exc:
                record(retry_exc, path)
                return
        record(exc, path)

    logger.info("删除目录 %s（约 %d 个文件）", target, before)
    try:
        # onexc 是 3.12 起推荐的签名，onerror 已废弃
        shutil.rmtree(target, onexc=on_error)
    except OSError as exc:  # rmtree 自身抛错（例如根目录被占用）
        record(exc, str(target))

    remaining = tree_stats(target).files if target.exists() else 0
    ok = not target.exists()
    removed = max(0, before - remaining)

    if ok:
        logger.info("目录已删除 %s（%d 个文件）", target, removed)
    else:
        logger.warning(
            "目录未删净 %s：剩余 %d 个文件，%d 处被阻塞（首个：%s）",
            target,
            remaining,
            len(blockers),
            blockers[0].path if blockers else "未知",
        )
    return RemoveReport(ok=ok, removed=removed, total=before, blockers=tuple(blockers))


def archive_tree(source: str | Path, target: str | Path) -> ArchiveReport:
    """把 ``source`` 整个搬到 ``target``；目标重名时追加 ``-2`` / ``-3``。

    优先 ``os.rename``（同卷改名，原子且不占空间），仅跨卷 ``EXDEV`` 才退回
    ``shutil.move``；其他 ``OSError`` 不能乱退，否则目标已存在时会被塞成 ``dst/src``。
    失败返回可直接展示的 ``reason``，原目录保持原样。
    """
    src, requested = Path(source), Path(target)
    if not src.exists():
        return ArchiveReport(ok=True, source=str(src), target=str(requested))

    files = tree_stats(src).files
    dst = _unique_target(requested)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(src, dst)
        except OSError as exc:
            if not _is_cross_device(exc):
                raise
            shutil.move(str(src), str(dst))
    except (OSError, shutil.Error) as exc:
        logger.warning("移入历史版本失败 %s → %s：%s", src, dst, exc)
        return ArchiveReport(
            ok=False,
            source=str(src),
            target=str(dst),
            files=files,
            reason=_move_reason(exc, dst),
        )

    logger.info("已移入历史版本：%s → %s（%d 个文件）", src, dst, files)
    return ArchiveReport(ok=True, source=str(src), target=str(dst), files=files)


# --------------------------------------------------------------------------- 内部
def _make_writable(path: str) -> bool:
    """给文件补上写权限，返回是否真的改动成功。"""
    try:
        mode = os.stat(path, follow_symlinks=False).st_mode
        if mode & stat.S_IWRITE:
            return True  # 本来就是可写的，说明失败另有原因，别再试
        os.chmod(path, mode | stat.S_IWRITE)
        return True
    except OSError:
        return False


def _is_locked(exc: BaseException) -> bool:
    """是否属于"文件被占用"（而不是单纯的权限不足）。"""
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in _LOCKED_WINERROR
    return isinstance(exc, PermissionError)


def _unique_target(target: Path) -> Path:
    """目标已存在时在名字后补 ``-2`` / ``-3``……，避免覆盖既有存档。"""
    if not target.exists():
        return target
    index = 1
    while True:
        index += 1
        candidate = target.with_name(f"{target.name}-{index}")
        if not candidate.exists():
            return candidate


def _is_cross_device(exc: OSError) -> bool:
    """改名失败是不是"跨卷"造成的（只有这种情况才值得退回复制 + 删除）。"""
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17


def _move_reason(exc: BaseException, target: Path) -> str:
    """把移动失败翻译成一句能直接照做的提示。"""
    match exc:
        case FileExistsError():
            if target.exists():
                return "历史版本里已经有同名目录，且无法追加序号"
            return f"没法创建存档目录：{target.parent} 不可用（可能被同名文件占住了）"
        case NotADirectoryError():
            return f"存档路径不可用：{target.parent} 不是一个文件夹"
        case PermissionError():
            winerror = getattr(exc, "winerror", None)
            if winerror == 32:
                return "目录正被其他程序占用：先关掉里面的程序再重试"
            return "没有移动权限（目录可能被占用，或存档目录不可写）"
        case OSError():
            return f"移动失败：{exc.strerror or exc}"
        case _:
            return str(exc)


def _reason(exc: BaseException) -> str:
    match exc:
        case FileNotFoundError():
            return "文件已经不在了"
        case PermissionError():
            winerror = getattr(exc, "winerror", None)
            if winerror == 32:
                return "文件正被其他程序占用"
            return "没有删除权限（可能被占用或受保护）"
        case OSError():
            return f"删除失败：{exc.strerror or exc}"
        case _:
            return str(exc)


__all__ = ["LocalFileSystem", "archive_tree", "remove_tree", "tree_stats"]
