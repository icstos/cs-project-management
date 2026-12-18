"""Git 命令行封装：只调用 git 并把输出解析成 DTO，不碰数据库与界面。

命令细节由注入的 ``CommandRunner`` 记录；这里在业务动作边界补一条人话日志。
``status --porcelain -b`` 一条命令拿全分支/上游/领先落后/变更；``git log`` 用
``%x1e`` / ``%x1f`` 分隔，提交说明含 ``|`` 也不会错乱。

需要联网的两条命令（``fetch`` / ``pull``）单独走 :func:`_network_env`：关掉 git 的
交互式密码提示。窗口程序没有可输入的终端，凭据缺失时必须**立刻失败**，由上层提示
"先在终端里手动跑一次"，而不是让界面停在等待输入上。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path

from cs_pm.infra.localpaths import is_git_repo
from cs_pm.infra.ports import CommandRunner
from cs_pm.infra.process import CommandError, CommandNotFound, CommandTimeout
from cs_pm.models.dtos import (
    Change,
    CommandResult,
    Commit,
    CommitOutcome,
    GitStatus,
    PullOutcome,
    Remote,
    RemoteComparison,
    as_local_naive,
)
from cs_pm.models.settings import GitSettings

logger = logging.getLogger(__name__)

_LOG_FORMAT = "%x1e%H%x1f%an%x1f%aI%x1f%s"
_AHEAD = re.compile(r"ahead (\d+)")
_BEHIND = re.compile(r"behind (\d+)")
_NO_UPSTREAM_REASON = "尚未设置上游分支，已自动关联"
_NON_FAST_FORWARD_REASON = "远程有更新的提交，请先拉取合并再推送"
_AUTH_REASON = "认证失败，请检查远程仓库的凭据"
_UNREACHABLE_REASON = "无法访问远程仓库（地址错误或无权限）"
_MISMATCH_REASON = "上游分支名与本地分支名不一致，已按同名分支推送"
_GIT_MISSING = "未找到 git 命令，请安装 Git 并确认已加入 PATH"
_HISTORY_EMPTY = ("does not have any commits", "unknown revision")
_MESSAGE_WIDTH = 60
#: 对照卡里两侧各摆多少条提交。列表不再套滚动条，条数直接决定卡片高度 —— 6 条
#: 既能看出历史是否对齐，又不会把拉取按钮挤出窗口。
_COMPARE_LIMIT = 6
#: 判定"这条提交只在某一侧"时最多扫多少个哈希：扫描量因此与仓库规模无关，
#: 又保证最近这些提交一定能被正确归类。
_ONLY_SCAN_LIMIT = 500
_REMOTE_LINE = re.compile(r"^(?P<name>\S+)\s+(?P<url>.*?)\s+\((?P<kind>fetch|push)\)$")


class GitError(RuntimeError):
    """git 不可用、目录不是仓库或命令执行失败。"""


class GitCli:
    """本地 Git 仓库读写。"""

    def __init__(self, runner: CommandRunner, settings: GitSettings) -> None:
        self._runner = runner
        self._settings = settings

    # ------------------------------------------------------------------ 基础
    @staticmethod
    def is_repo(path: str) -> bool:
        return is_git_repo(path)

    async def run(
        self,
        cwd: str | None,
        *args: str,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        """执行 git 子命令；超时或找不到可执行文件时抛出 :class:`GitError`。

        命令本身的日志（argv、退出码、耗时、stdout/stderr）由 ``CommandRunner``
        负责，这里只把"跑不起来"的异常翻译成业务层认得的 :class:`GitError`。
        ``timeout`` / ``env`` 只给联网命令用（见 :func:`_network_env`）。
        """
        try:
            return await self._runner.run(
                (self._settings.executable, *args),
                cwd=cwd,
                timeout=timeout if timeout is not None else self._settings.timeout,
                env=env,
            )
        except CommandNotFound as exc:
            raise GitError(_GIT_MISSING) from exc
        except CommandTimeout as exc:
            raise GitError(str(exc)) from exc
        except CommandError as exc:
            raise GitError(str(exc)) from exc

    async def require(self, cwd: str, *args: str) -> str:
        result = await self.run(cwd, *args)
        if not result.ok:
            raise GitError(result.message)
        return result.stdout

    async def available(self) -> bool:
        try:
            available = (await self.run(None, "--version")).ok
        except GitError as exc:
            logger.warning("检测 git 可用性失败：%s", exc)
            return False
        logger.debug("git 可用性：%s", "可用" if available else "不可用")
        return available

    # ------------------------------------------------------------------ 探测
    async def snapshot(self, repo_path: str) -> GitStatus:
        """一次探测：远程配置 + 工作区状态。两条命令并行执行。"""
        has_gitignore = (Path(repo_path) / ".gitignore").is_file()
        if not self.is_repo(repo_path):
            logger.debug("探测 %s：不是 Git 仓库", repo_path)
            return GitStatus(has_gitignore=has_gitignore)

        remote_result, status_result = await asyncio.gather(
            self.run(repo_path, "remote"),
            self.run(repo_path, "status", "--porcelain", "-b"),
        )
        if not status_result.ok:
            logger.warning("探测 %s 失败：%s", repo_path, status_result.message)
            return GitStatus(has_gitignore=has_gitignore, error=status_result.message)

        branch, upstream, ahead, behind, changes = _parse_status(status_result.stdout)
        logger.debug(
            "探测 %s：分支=%s 上游=%s 领先=%d 落后=%d 变更=%d",
            repo_path,
            branch or "-",
            upstream or "-",
            ahead,
            behind,
            len(changes),
        )
        return GitStatus(
            has_remote=bool(remote_result.stdout.strip()),
            has_local_changes=bool(changes),
            has_gitignore=has_gitignore,
            branch=branch,
            upstream=upstream,
            ahead=ahead,
            behind=behind,
            changes=changes,
        )

    async def probe(self, repo_path: str) -> GitStatus:
        """探测包装：任何 git 异常都转成带 error 描述的状态，不中断批量刷新。"""
        try:
            return await self.snapshot(repo_path)
        except GitError as exc:
            logger.warning("探测 %s 异常：%s", repo_path, exc)
            return GitStatus(
                has_gitignore=(Path(repo_path) / ".gitignore").is_file(),
                error=str(exc),
            )

    # ------------------------------------------------------------------ 历史
    async def history(self, repo_path: str, *, limit: int) -> list[Commit]:
        result = await self.run(
            repo_path,
            "log",
            f"--pretty=format:{_LOG_FORMAT}",
            "--numstat",
            "--no-color",
            "-n",
            str(limit),
        )
        if not result.ok:
            if _is_empty_history(result):
                logger.debug("采集 %s 历史：空仓库，暂无提交", repo_path)
                return []
            logger.warning("采集 %s 历史失败：%s", repo_path, result.message)
            raise GitError(result.message)

        commits = list(_parse_log(result.stdout))
        logger.debug("采集 %s 历史：解析出 %d 条提交（上限 %d）", repo_path, len(commits), limit)
        return commits

    # ------------------------------------------------------------------ 远程
    async def remotes(self, repo_path: str) -> list[str]:
        """已配置的远程名（``git remote`` 按字母序返回，不是配置顺序）。"""
        result = await self.run(repo_path, "remote")
        return result.stdout.split() if result.ok else []

    # ------------------------------------------------------------------ 远程详情
    async def remotes_detail(self, repo_path: str) -> list[Remote]:
        """已配置的远程及其地址（``git remote -v`` 同时给出拉取与推送地址）。"""
        result = await self.run(repo_path, "remote", "-v")
        return _parse_remote_v(result.stdout) if result.ok else []

    async def fetch(self, repo_path: str, remote: str) -> CommandResult:
        """抓取远程引用。只更新 ``refs/remotes/*``，不碰工作区与本地分支。"""
        logger.info("抓取 %s 的远程 %s", repo_path, remote)
        return await self.run(
            repo_path,
            "fetch",
            "--prune",
            remote,
            timeout=self._settings.network_timeout,
            env=_network_env(),
        )

    async def compare(self, repo_path: str, *, branch: str, remote: str) -> RemoteComparison:
        """本地分支 ⟷ ``remote/branch``：领先/落后 + 两侧最近若干条提交。

        假定调用方已经 :meth:`fetch` 过，所以 ``origin/main`` 是最新的；没有抓取也能跑，
        结论只是"以本地缓存的远程引用为准"。
        """
        ref = f"{remote}/{branch}"
        if not branch:
            return RemoteComparison(remote=remote, error="当前处于游离 HEAD，没有可对照的分支")

        exists = await self.run(
            repo_path, "rev-parse", "--verify", "--quiet", f"refs/remotes/{ref}"
        )
        if not exists.ok or not exists.stdout.strip():
            logger.debug("对照 %s：远程没有 %s 分支", repo_path, ref)
            return RemoteComparison(branch=branch, remote=remote, remote_ref=ref)

        counts, local_log, remote_log, local_only, remote_only = await asyncio.gather(
            self.run(repo_path, "rev-list", "--left-right", "--count", f"{branch}...{ref}"),
            self.run(
                repo_path,
                "log",
                "-n",
                str(_COMPARE_LIMIT),
                f"--pretty=format:{_LOG_FORMAT}",
                "--no-color",
                branch,
            ),
            self.run(
                repo_path,
                "log",
                "-n",
                str(_COMPARE_LIMIT),
                f"--pretty=format:{_LOG_FORMAT}",
                "--no-color",
                ref,
            ),
            self.run(repo_path, "rev-list", f"--max-count={_ONLY_SCAN_LIMIT}", f"{ref}..{branch}"),
            self.run(repo_path, "rev-list", f"--max-count={_ONLY_SCAN_LIMIT}", f"{branch}..{ref}"),
        )
        ahead, behind = _parse_counts(counts.stdout)
        logger.debug(
            "对照 %s：%s ⟷ %s，本地独有=%d 远程独有=%d",
            repo_path,
            branch,
            ref,
            ahead,
            behind,
        )
        return RemoteComparison(
            branch=branch,
            remote=remote,
            remote_ref=ref,
            remote_exists=True,
            ahead=ahead,
            behind=behind,
            local_commits=tuple(_parse_log(local_log.stdout)) if local_log.ok else (),
            remote_commits=tuple(_parse_log(remote_log.stdout)) if remote_log.ok else (),
            local_only=frozenset(local_only.stdout.split()),
            remote_only=frozenset(remote_only.stdout.split()),
            checked_at=datetime.now(),
        )

    # ------------------------------------------------------------------ 远程维护
    async def remote_add(self, repo_path: str, *, name: str, url: str) -> None:
        await self.require(repo_path, "remote", "add", name, url)
        logger.info("新增远程 %s → %s（%s）", name, url, repo_path)

    async def remote_update(self, repo_path: str, *, original: str, name: str, url: str) -> None:
        """改名 + 改址。改名走 ``git remote rename`` —— 它会连上游跟踪配置一起改。"""
        if name != original:
            await self.require(repo_path, "remote", "rename", original, name)
        await self.require(repo_path, "remote", "set-url", name, url)
        logger.info("更新远程 %s → %s（原名 %s，%s）", name, url, original, repo_path)

    async def remote_remove(self, repo_path: str, *, name: str) -> None:
        await self.require(repo_path, "remote", "remove", name)
        logger.info("删除远程 %s（%s）", name, repo_path)

    # ------------------------------------------------------------------ 拉取
    async def pull(self, repo_path: str, *, remote: str, branch: str) -> PullOutcome:
        """把 ``remote/branch`` 拉进本地同名分支。

        ``--no-rebase``：保持 git 的默认语义（能快进就快进、分叉则合并），不替用户
        决定变基 —— 改写过历史的分支比一次合并提交更难解释。
        """
        if not branch:
            raise GitError("当前处于游离 HEAD，没有可拉取的目标分支")

        ref = f"{remote}/{branch}"
        logger.info("拉取 %s：%s → %s", repo_path, ref, branch)
        result = await self.run(
            repo_path,
            "pull",
            "--no-rebase",
            "--no-edit",
            remote,
            branch,
            timeout=self._settings.network_timeout,
            env=_network_env(),
        )
        ok, detail = _pull_summary(result, ref=ref, branch=branch)
        level = logging.INFO if ok else logging.WARNING
        logger.log(level, "拉取 %s → %s", repo_path, detail)
        return PullOutcome(
            ok=ok,
            detail=detail,
            status=await self.snapshot(repo_path) if ok else None,
        )

    # ------------------------------------------------------------------ 提交
    async def commit(self, repo_path: str, message: str, *, push: bool = True) -> CommitOutcome:
        """暂存全部变更 -> 提交 ->（可选）推送。

        ``pushed`` 的含义是"**所有**远程都推成功"，只推成功一部分时为 False。
        """
        text = message.strip()
        if not text:
            raise GitError("提交说明不能为空")
        if not self.is_repo(repo_path):
            raise GitError("目标目录不是 Git 仓库")

        status = await self.snapshot(repo_path)
        if not status.changes:
            raise GitError("没有需要提交的变更")

        logger.info(
            "提交 %s：%d 个文件，说明「%s」%s",
            repo_path,
            len(status.changes),
            _one_line(text),
            "（不推送）" if not push else "",
        )

        await self.require(repo_path, "add", "--all")
        await self.require(repo_path, "commit", "-m", text)

        pushed = False
        detail = "已提交（未推送）"
        if push:
            pushed, detail = await self._push(repo_path, status)

        logger.info("提交 %s → %s", repo_path, detail)
        return CommitOutcome(
            committed=True,
            pushed=pushed,
            detail=detail,
            status=await self.snapshot(repo_path),
        )

    async def _push(self, repo_path: str, status: GitStatus) -> tuple[bool, str]:
        """逐个远程显式推送，``git push`` 只认一个上游，裸推会漏掉其余远程。

        用 ``<远程> <本地分支>:<目标分支>`` 绕开 ``push.default`` 对上游名的挑剔；
        单个远程失败不影响其余远程。
        """
        remotes = await self.remotes(repo_path)
        if not remotes:
            logger.warning("推送 %s 被跳过：未配置任何远程", repo_path)
            return (
                False,
                "已提交，但该仓库未配置任何远程仓库，无法推送"
                "（先在仓库目录执行 git remote add origin <地址>，再「重新探测」）",
            )

        branch = status.branch
        if not branch:
            logger.warning("推送 %s 被跳过：游离 HEAD，没有分支", repo_path)
            return (False, "已提交，但当前处于游离 HEAD 状态，没有分支可推送")

        upstream = await self._upstream_of(repo_path, branch)
        tracked_remote, _, tracked_branch = upstream.partition("/")
        logger.info(
            "推送 %s：分支=%s，目标远程=%s，上游=%s",
            repo_path,
            branch,
            "、".join(remotes),
            upstream or "（未设置）",
        )

        succeeded: list[str] = []
        failed: list[str] = []
        linked = ""

        for remote in _preferred_first(remotes):
            target = tracked_branch if remote == tracked_remote and tracked_branch else branch
            args = ["push"]
            # 只在还没有上游时建立一次跟踪关系，否则 git status 永远显示不出领先/落后
            if not upstream and not linked:
                args.append("--set-upstream")
            args.append(remote)
            args.append(f"{branch}:{target}" if target != branch else branch)

            try:
                result = await self.run(repo_path, *args)
            except GitError as exc:  # 超时 / git 不可用：不该拖累其余远程
                logger.warning("推送 %s → %s 失败：%s", repo_path, remote, exc)
                failed.append(f"{remote}（{exc}）")
                continue

            if result.ok:
                succeeded.append(remote)
                if not upstream and not linked:
                    linked = f"{remote}/{target}"
                logger.info("推送 %s → %s 成功（%s:%s）", repo_path, remote, branch, target)
            else:
                reason = _push_reason(result)
                logger.warning("推送 %s → %s 失败：%s", repo_path, remote, reason)
                failed.append(f"{remote}（{reason}）")

        return (not failed, _push_summary(branch, succeeded, failed, linked))

    async def _upstream_of(self, repo_path: str, branch: str) -> str:
        """当前分支的上游，形如 ``origin/main``；未配置时返回空串。"""
        result = await self.run(
            repo_path,
            "rev-parse",
            "--abbrev-ref",
            "--symbolic-full-name",
            f"{branch}@{{upstream}}",
        )
        return result.stdout.strip() if result.ok else ""


# --------------------------------------------------------------------------- 解析
def _one_line(text: str, *, width: int = _MESSAGE_WIDTH) -> str:
    """提交说明进日志前压成一行，过长截断。"""
    flat = " ".join(text.split())
    return flat if len(flat) <= width else f"{flat[:width]}…"


def _network_env() -> dict[str, str]:
    """联网 git 命令的环境：关掉交互式凭据提示，其余照搬父进程。

    ``GIT_TERMINAL_PROMPT=0`` 让 git 在需要输入密码时直接失败。配合已经接空的 stdin，
    凭据缺失会变成一条可以展示的错误，而不是一个永不返回的子进程。
    """
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


def _parse_remote_v(output: str) -> list[Remote]:
    """解析 ``git remote -v``。同一远程的 fetch / push 两行合并成一条。

    地址里可能有空格（本地路径），所以不能按空白切分：先去掉行尾的
    ``(fetch)`` / ``(push)``，剩下的从第一个空白处分名字与地址。
    """
    order: list[str] = []
    urls: dict[str, dict[str, str]] = {}
    for line in output.splitlines():
        match = _REMOTE_LINE.match(line.strip())
        if match is None:
            continue
        name = match.group("name")
        if name not in urls:
            urls[name] = {}
            order.append(name)
        urls[name][match.group("kind")] = match.group("url")

    remotes: list[Remote] = []
    for name in order:
        fetch_url = urls[name].get("fetch", "")
        push_url = urls[name].get("push", "")
        remotes.append(
            Remote(
                name=name,
                url=fetch_url,
                push_url="" if push_url == fetch_url else push_url,
            )
        )
    return remotes


def _parse_counts(output: str) -> tuple[int, int]:
    """``git rev-list --left-right --count`` 的输出是 "本地独有\\t远程独有"。"""
    fields = output.split()
    if len(fields) < 2:
        return (0, 0)
    try:
        return (int(fields[0]), int(fields[1]))
    except ValueError:
        return (0, 0)


def _pull_summary(result: CommandResult, *, ref: str, branch: str) -> tuple[bool, str]:
    """把 ``git pull`` 的输出压成一句结论：拉到了什么、没拉到是因为什么。"""
    if result.ok:
        low = result.stdout.lower()
        if "already up to date" in low:
            return (True, f"{branch} 已是最新，没有需要拉取的内容")
        if "fast-forward" in low:
            return (True, f"已从 {ref} 快进拉取到 {branch}")
        return (True, f"已从 {ref} 拉取并合并进 {branch}")

    text = f"{result.stderr}\n{result.stdout}"
    low = text.lower()
    if "conflict" in low:
        return (False, "拉取后产生冲突，请在仓库里解决冲突后再提交")
    if "would be overwritten" in low or "commit or stash" in low or "local changes" in low:
        return (False, "工作区还有未提交的改动，先提交（或暂存）再拉取")
    if "couldn't find remote ref" in low or "not found" in low:
        return (False, f"{ref} 不存在，先「重新探测」确认分支名")
    if (
        "authentication failed" in low
        or "could not read username" in low
        or "permission denied" in low
        or "invalid credentials" in low
    ):
        return (False, _AUTH_REASON)
    if "could not read from remote repository" in low or "not appear to be a git repo" in low:
        return (False, _UNREACHABLE_REASON)
    return (False, _tail_line(result))


def _tail_line(result: CommandResult) -> str:
    """认不出来的失败：退回输出的最后一行原文，总比“未知错误”有用。"""
    tail = [line.strip() for line in result.message.splitlines() if line.strip()]
    return tail[-1] if tail else "未知错误"


def _is_empty_history(result: CommandResult) -> bool:
    """空仓库（还没有任何提交）不是错误。"""
    text = f"{result.stderr}\n{result.stdout}"
    return any(token in text for token in _HISTORY_EMPTY)


def _preferred_first(remotes: list[str]) -> list[str]:
    """把 ``origin`` 提到最前。

    ``git remote`` 是字母序，直接用它选上游会挑中 ``backup`` 之类的名字；
    排在最前会让 ``--set-upstream`` 优先落在约定俗成的 ``origin`` 上，
    推送到多个远程的顺序则不受影响。
    """
    if "origin" in remotes:
        return ["origin", *(remote for remote in remotes if remote != "origin")]
    return remotes


def _push_reason(result: CommandResult) -> str:
    """把 git 推送失败的输出压成一句人话，认不出来就退回最后一行原文。"""
    text = f"{result.stderr}\n{result.stdout}"
    low = text.lower()
    reason = ""
    if "non-fast-forward" in low or "[rejected]" in low:
        reason = _NON_FAST_FORWARD_REASON
    elif "no upstream branch" in low:
        reason = _NO_UPSTREAM_REASON
    elif "upstream branch of your current" in low:
        reason = _MISMATCH_REASON
    elif (
        "authentication failed" in low
        or "could not read username" in low
        or "permission denied" in low
        or "invalid credentials" in low
    ):
        reason = _AUTH_REASON
    elif "could not read from remote repository" in low or "not appear to be a git repo" in low:
        reason = _UNREACHABLE_REASON

    if reason:
        return reason
    return _tail_line(result)


def _push_summary(
    branch: str,
    succeeded: list[str],
    failed: list[str],
    linked: str,
) -> str:
    """推送汇总：成功几个、失败几个、失败分别是什么原因。"""
    if not succeeded:
        return "已提交，但推送失败：" + "；".join(failed)

    names = "、".join(succeeded)
    detail = (
        f"已提交，并已推送到 {names}"
        if len(succeeded) == 1
        else f"已提交，并已推送到 {len(succeeded)} 个远程（{names}）"
    )
    if linked:
        detail += f"，{branch} 已关联 {linked}"
    if failed:
        detail += f"；另 {len(failed)} 个失败：{'；'.join(failed)}"
    return detail


def _parse_status(output: str) -> tuple[str, str, int, int, tuple[Change, ...]]:
    """解析 ``git status --porcelain -b``。"""
    branch = upstream = ""
    ahead = behind = 0
    changes: list[Change] = []

    for line in output.splitlines():
        if line.startswith("## "):
            head = line[3:]
            head, _, tracking = head.partition(" [")
            branch, _, upstream = head.partition("...")
            branch = branch.strip()
            if branch.startswith("No commits yet"):
                branch = branch.rsplit(" ", 1)[-1]
            if tracking:
                ahead = int(match.group(1)) if (match := _AHEAD.search(tracking)) else 0
                behind = int(match.group(1)) if (match := _BEHIND.search(tracking)) else 0
            continue

        if len(line) > 3:
            path = line[3:]
            if " -> " in path:  # 重命名：R  old -> new
                path = path.split(" -> ", 1)[1]
            changes.append(Change(code=line[:2], path=path.strip().strip('"')))

    return (branch, upstream.strip(), ahead, behind, tuple(changes))


def _parse_log(output: str) -> Iterator[Commit]:
    """解析 ``--pretty=format:%x1e...`` + ``--numstat`` 的组合输出。"""
    for record in output.split("\x1e"):
        if not record.strip():
            continue
        header, _, body = record.partition("\n")
        fields = header.split("\x1f")
        if len(fields) < 4:
            continue

        insertions = deletions = files_changed = 0
        for line in body.splitlines():
            columns = line.split("\t")
            if len(columns) < 3:
                continue
            added, removed = columns[0].strip(), columns[1].strip()
            if added.isdigit() and removed.isdigit():
                insertions += int(added)
                deletions += int(removed)
                files_changed += 1

        yield Commit(
            commit_hash=fields[0].strip(),
            message="\x1f".join(fields[3:]).strip(),
            committed_at=_parse_datetime(fields[2]),
            author=fields[1].strip(),
            insertions=insertions,
            deletions=deletions,
            files_changed=files_changed,
        )


def _parse_datetime(value: str) -> datetime:
    try:
        return as_local_naive(datetime.fromisoformat(value.strip()))
    except ValueError:
        return datetime.now()


__all__ = ["GitCli", "GitError"]
