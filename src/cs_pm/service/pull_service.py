"""拉取与远程配置的业务编排：看清远程有什么，再把选中的远程拉进本地。

一次探测的顺序是固定的，理由写在 :meth:`PullService.inspect` 里：先认分支，
再决定跟哪个远程比，然后才抓取 —— 抓取失败也不丢已有数据，只用 ``warning``
说清"这份对照可能过期"。

远程名与地址的校验是纯函数（:func:`remote_name_issue` / :func:`remote_url_issue`），
界面与测试用同一套规则，不存在"对话框放行、后端报错"的两套标准。
"""

from __future__ import annotations

import logging
import re

from cs_pm.infra.concurrency import offload
from cs_pm.infra.ports import GitPort, ProjectRepository, SystemShellPort
from cs_pm.models.dtos import Project, PullOutcome, PullSnapshot, Remote

logger = logging.getLogger(__name__)

__all__ = ["PullService", "remote_name_issue", "remote_url_issue"]

#: git 接受的远程名：不以符号开头的字母数字，可带 ``._-``（不允许空白，否则命令拼不出来）
_NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def remote_name_issue(name: str) -> str | None:
    """远程名是否可用。返回给用户看的原因，可用时返回 ``None``。"""
    text = name.strip()
    if not text:
        return "请填写远程名称（习惯上用 origin）"
    if not _NAME_OK.match(text):
        return "名称只能用字母、数字、点、下划线与连字符，且不能以符号开头"
    return None


def remote_url_issue(url: str) -> str | None:
    """远程地址是否可用。地址形态很多（https / ssh / 本地路径），只挡明确的错。"""
    text = url.strip()
    if not text:
        return "请填写远程地址"
    if any(char.isspace() for char in text):
        return "地址里不能有空格"
    return None


def _check(name: str, url: str) -> None:
    issue = remote_name_issue(name) or remote_url_issue(url)
    if issue is not None:
        raise ValueError(issue)


def _tracked_remote(upstream: str) -> str:
    """``origin/main`` → ``origin``；没设上游时返回空串。"""
    return upstream.partition("/")[0] if "/" in upstream else ""


def _preferred(remotes: tuple[Remote, ...]) -> str:
    """默认跟哪个远程比：``origin`` 优先，否则取第一个。

    ``git remote -v`` 是字母序，直接取第一个可能挑中 ``backup`` 之类的镜像，
    用户点开页面看到的就不是他以为的那个远程。
    """
    return next((remote.name for remote in remotes if remote.name == "origin"), remotes[0].name)


class PullService:
    """远程清单、抓取对照、远程增删改与拉取。"""

    def __init__(
        self,
        *,
        projects: ProjectRepository,
        git: GitPort,
        shell: SystemShellPort,
    ) -> None:
        self._projects = projects
        self._git = git
        self._shell = shell

    async def _require(self, project_id: int) -> Project:
        project = await offload(self._projects.get, project_id)
        if project is None:
            raise ValueError("项目不存在或已被删除")
        return project

    # ------------------------------------------------------------------ 探测
    async def inspect(self, project_id: int, *, remote: str = "") -> PullSnapshot:
        """一次完整探测：本地状态 → 远程清单 →（联网）抓取 → 与本地的对照。

        顺序不能换：分支名决定跟哪个远程分支比，所以必须先在本地问出分支与上游。
        ``remote`` 优先；没指定就跟上游所用的远程，再退回 ``origin``。
        抓取失败时仍然返回上次抓到的对照 —— 空白页比"过期的数据 + 一句说明"更没用。
        """
        project = await self._require(project_id)
        path = project.local_path

        status = await self._git.probe(path)
        remotes = tuple(await self._git.remotes_detail(path))
        if not remotes:
            return PullSnapshot(status=status)

        known = {item.name for item in remotes}
        target = (
            remote if remote in known else _tracked_remote(status.upstream) or _preferred(remotes)
        )

        fetched = await self._git.fetch(path, target)
        warning = "" if fetched.ok else f"无法连接远程 {target}：{fetched.message}"
        if not fetched.ok:
            logger.warning("抓取 %s 的 %s 失败：%s", path, target, fetched.message)
        else:
            # 抓取之后重新问一次本地状态：领先/落后是相对上游算的，抓完才准。
            status = await self._git.probe(path)
            await offload(self._projects.save_status, project_id, status)

        comparison = await self._git.compare(path, branch=status.branch, remote=target)
        return PullSnapshot(
            status=status,
            remotes=remotes,
            remote=target,
            comparison=comparison,
            warning=warning,
        )

    # ------------------------------------------------------------------ 拉取
    async def pull(self, project_id: int, *, remote: str, branch: str) -> PullOutcome:
        project = await self._require(project_id)
        outcome = await self._git.pull(project.local_path, remote=remote, branch=branch)
        if outcome.status is not None:
            await offload(self._projects.save_status, project_id, outcome.status)
            # 拉取会改写工作区文件，资源管理器与 Git 客户端的角标必须重新读一次
            await offload(self._shell.notify_changed, project.local_path)
        level = logging.INFO if outcome.ok else logging.WARNING
        logger.log(level, "项目「%s」拉取结果：%s", project.name, outcome.detail)
        return outcome

    # ------------------------------------------------------------------ 远程维护
    async def add_remote(self, project_id: int, *, name: str, url: str) -> None:
        _check(name, url)
        project = await self._require(project_id)
        await self._git.remote_add(project.local_path, name=name.strip(), url=url.strip())
        logger.info("项目「%s」新增远程：%s → %s", project.name, name.strip(), url.strip())

    async def update_remote(self, project_id: int, *, original: str, name: str, url: str) -> None:
        _check(name, url)
        project = await self._require(project_id)
        await self._git.remote_update(
            project.local_path,
            original=original.strip(),
            name=name.strip(),
            url=url.strip(),
        )
        logger.info(
            "项目「%s」更新远程：%s → %s（%s）",
            project.name,
            original.strip(),
            name.strip(),
            url.strip(),
        )

    async def remove_remote(self, project_id: int, *, name: str) -> None:
        project = await self._require(project_id)
        await self._git.remote_remove(project.local_path, name=name.strip())
        logger.info("项目「%s」删除远程：%s", project.name, name.strip())
