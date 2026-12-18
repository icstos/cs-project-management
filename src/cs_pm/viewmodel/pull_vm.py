"""拉取视图模型：选项目、选远程、探测对照、拉取，以及远程的增删改。

状态全部是冻结数据，派生读数（``can_pull`` / ``diverged`` / ``remote_name``）都是
纯计算 —— 界面只负责画，测试不用起 Flet 也能断言"这一刻该不该让用户按拉取"。

一处刻意的不对称：:meth:`PullViewModel.load` **不**回写 ``selected_remote``。
远程名由服务端兜底（上游 → origin），如果这里回写，视图的加载 effect 会看到依赖
变化再跑一遍，白白多抓一次网络。界面读 ``remote_name`` 派生值即可。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from cs_pm.models.dtos import GitStatus, Project, Remote, RemoteComparison
from cs_pm.models.enums import Tone
from cs_pm.service.pull_service import PullService, remote_name_issue, remote_url_issue
from cs_pm.viewmodel.base import ViewModel

logger = logging.getLogger(__name__)

__all__ = ["PullResult", "PullState", "PullViewModel", "RemoteDraft"]

#: 还没探测过的仓库状态。GitStatus 是冻结对象，可以安全共享一份空实例。
_NO_STATUS = GitStatus()


@dataclass(frozen=True, slots=True)
class PullResult:
    """最近一次拉取的结果。浮层只活 3 秒，结论得在界面上留一份。"""

    detail: str
    tone: Tone


@dataclass(frozen=True, slots=True)
class RemoteDraft:
    """新增 / 编辑远程的表单草稿。校验是纯函数，输入过程中就能给出结论。"""

    #: 编辑时的原名字；空串表示新增
    original: str = ""
    name: str = ""
    url: str = ""
    error: str | None = None
    saving: bool = False

    @property
    def is_edit(self) -> bool:
        return bool(self.original)

    @property
    def name_issue(self) -> str | None:
        return remote_name_issue(self.name)

    @property
    def url_issue(self) -> str | None:
        return remote_url_issue(self.url)

    @property
    def can_save(self) -> bool:
        return not self.name_issue and not self.url_issue and not self.saving

    def with_fields(self, **changes: object) -> RemoteDraft:
        return replace(self, **changes)


@dataclass(frozen=True, slots=True)
class PullState:
    """拉取页签的全部状态。"""

    projects: tuple[Project, ...] = ()
    selected_id: int | None = None
    remotes: tuple[Remote, ...] = ()
    #: 用户显式选过的远程名；空串交给服务端按上游 / origin 兜底
    selected_remote: str = ""
    status: GitStatus = _NO_STATUS
    comparison: RemoteComparison | None = None
    #: "对照可能过期"的说明（抓取失败时才有）
    warning: str = ""
    loading: bool = False
    pulling: bool = False
    error: str | None = None
    result: PullResult | None = None
    draft: RemoteDraft | None = None
    pending_delete: Remote | None = None

    # ------------------------------------------------------------------ 派生
    @property
    def selected(self) -> Project | None:
        return next((p for p in self.projects if p.id == self.selected_id), None)

    @property
    def has_remote(self) -> bool:
        return bool(self.remotes)

    @property
    def branch(self) -> str:
        return self.status.branch or (self.comparison.branch if self.comparison else "")

    @property
    def remote_name(self) -> str:
        """当前对照用的远程名：以对照结果为准，没有结果时退回用户选择 / 台账上游。"""
        if self.comparison is not None and self.comparison.remote:
            return self.comparison.remote
        return self.selected_remote

    @property
    def remote_ref(self) -> str:
        if self.comparison is not None and self.comparison.remote_ref:
            return self.comparison.remote_ref
        return f"{self.remote_name}/{self.branch}" if self.remote_name and self.branch else ""

    @property
    def ahead(self) -> int:
        return self.comparison.ahead if self.comparison is not None else self.status.ahead

    @property
    def behind(self) -> int:
        return self.comparison.behind if self.comparison is not None else self.status.behind

    @property
    def diverged(self) -> bool:
        return bool(self.ahead and self.behind)

    @property
    def busy(self) -> bool:
        return self.loading or self.pulling

    @property
    def can_pull(self) -> bool:
        comparison = self.comparison
        return bool(
            comparison is not None
            and comparison.remote_exists
            and comparison.behind > 0
            and not self.busy
        )

    def behind_of(self, project: Project) -> int:
        """左栏某个项目该显示的"远程领先"数。

        选中项目用刚刚探测出的实时值，其余项目只能显示台账缓存值 ——
        逐个项目都去抓一次远程在列表上是灾难，也违背"点哪个才探测哪个"。
        """
        if project.id == self.selected_id and self.comparison is not None:
            return self.comparison.behind
        return project.behind


class PullViewModel(ViewModel[PullState]):
    """拉取页签的状态与命令。"""

    def __init__(
        self,
        service: PullService,
        *,
        on_changed: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(PullState())
        self._service = service
        # 拉取会改写仓库状态，台账里的分支/领先落后要重新读一遍
        self._on_changed = on_changed

    # ------------------------------------------------------------------ 同步
    def sync(self, *, projects: tuple[Project, ...]) -> None:
        """接收 App 下发的项目列表，并在必要时重新选中一个项目。

        优先落在"远程有更新"的项目上：打开拉取页的意图通常就是把它拉下来。
        """
        if self.state.projects == projects:
            return
        self.update(projects=projects)

        if not projects:
            self.update(selected_id=None, remotes=(), comparison=None, status=GitStatus())
            return
        if any(project.id == self.state.selected_id for project in projects):
            return
        preferred = next(
            (p for p in projects if p.behind),
            next((p for p in projects if p.has_remote), projects[0]),
        )
        self._reset_selection(preferred.id)

    def _reset_selection(self, project_id: int | None) -> None:
        self.update(
            selected_id=project_id,
            remotes=(),
            selected_remote="",
            comparison=None,
            status=_NO_STATUS,
            warning="",
            error=None,
            result=None,
        )

    # ------------------------------------------------------------------ 选择
    def choose(self, project: Project) -> None:
        """换项目：只改选中项，探测由视图的加载 effect 触发（一处入口，不重复抓取）。"""
        if project.id == self.state.selected_id:
            return
        self._reset_selection(project.id)

    def select_remote(self, name: str) -> None:
        if name == self.state.selected_remote:
            return
        self.update(selected_remote=name, comparison=None, warning="", error=None)

    # ------------------------------------------------------------------ 探测
    async def load(self) -> None:
        """抓取并与本地对照。网络慢，因此全程带 loading，界面不会看起来"没反应"。"""
        project = self.state.selected
        if project is None:
            self.update(loading=False, remotes=(), comparison=None)
            return

        self.update(loading=True, error=None)
        try:
            snapshot = await self._service.inspect(project.id, remote=self.state.selected_remote)
        except (ValueError, RuntimeError) as exc:
            logger.warning("探测远程失败（项目「%s」）：%s", project.name, exc)
            self.update(loading=False, error=str(exc), comparison=None)
            return

        self.update(
            loading=False,
            remotes=snapshot.remotes,
            status=snapshot.status,
            comparison=snapshot.comparison,
            warning=snapshot.warning,
        )

    # ------------------------------------------------------------------ 拉取
    async def pull(self) -> None:
        """拉取选中的远程分支。

        不在本地先拦"工作区有改动"：git 自己的判断比我们准 —— 改动与远程提交
        不相干时拉取可以正常完成。拦不住的结论（冲突、被拒）由 git 给出，
        :func:`~cs_pm.infra.git_cli._pull_summary` 已经把它压成人话。
        """
        project = self.state.selected
        comparison = self.state.comparison
        if project is None or comparison is None or not self.state.can_pull:
            return

        self.update(pulling=True, result=None)
        try:
            outcome = await self._service.pull(
                project.id, remote=comparison.remote, branch=comparison.branch
            )
        except (ValueError, RuntimeError) as exc:
            logger.warning(
                "拉取失败（项目「%s」，%s）：%s",
                project.name,
                comparison.remote_ref,
                exc,
            )
            self.update(pulling=False, result=PullResult(str(exc), Tone.DANGER))
            self.notify(str(exc), Tone.DANGER)
            return

        tone = Tone.SUCCESS if outcome.ok else Tone.DANGER
        self.update(pulling=False, result=PullResult(outcome.detail, tone))
        self.notify(outcome.detail, tone)
        await self.load()
        if outcome.ok and self._on_changed is not None:
            await self._on_changed()

    # ------------------------------------------------------------------ 远程表单
    def start_add(self) -> None:
        self.update(draft=RemoteDraft())

    def start_edit(self, remote: Remote) -> None:
        self.update(draft=RemoteDraft(original=remote.name, name=remote.name, url=remote.url))

    def close_form(self) -> None:
        self.update(draft=None)

    def _patch_draft(self, **changes: object) -> None:
        draft = self.state.draft
        if draft is None:
            return
        self.update(draft=draft.with_fields(**changes))

    def change_remote_name(self, name: str) -> None:
        self._patch_draft(name=name, error=None)

    def change_remote_url(self, url: str) -> None:
        self._patch_draft(url=url, error=None)

    async def save_remote(self) -> None:
        draft = self.state.draft
        project = self.state.selected
        if draft is None or project is None or not draft.can_save:
            return

        self._patch_draft(saving=True, error=None)
        try:
            if draft.is_edit:
                await self._service.update_remote(
                    project.id, original=draft.original, name=draft.name, url=draft.url
                )
            else:
                await self._service.add_remote(project.id, name=draft.name, url=draft.url)
        except (ValueError, RuntimeError) as exc:
            logger.warning("保存远程失败（项目「%s」，%s）：%s", project.name, draft.name, exc)
            self._patch_draft(saving=False, error=str(exc))
            return

        self.update(draft=None)
        self.notify("远程已更新" if draft.is_edit else "远程已添加")
        await self._reload()

    # ------------------------------------------------------------------ 删除远程
    def ask_delete(self, remote: Remote) -> None:
        self.update(pending_delete=remote)

    def cancel_delete(self) -> None:
        self.update(pending_delete=None)

    async def confirm_delete(self) -> None:
        remote = self.state.pending_delete
        project = self.state.selected
        if remote is None or project is None:
            return
        try:
            await self._service.remove_remote(project.id, name=remote.name)
        except (ValueError, RuntimeError) as exc:
            logger.warning("删除远程失败（项目「%s」，%s）：%s", project.name, remote.name, exc)
            self.update(pending_delete=None)
            self.notify(str(exc), Tone.DANGER)
            return

        # 删掉的正是当前对照的远程时，把选择清空，让服务端按上游重新兜底
        changes: dict[str, object] = {"pending_delete": None}
        if self.state.selected_remote == remote.name:
            changes["selected_remote"] = ""
        self.update(**changes)
        self.notify(f"已删除远程 {remote.name}")
        await self._reload()

    async def _reload(self) -> None:
        """远程清单变了：重新探测一次，并让外壳重读台账（``has_remote`` 会变）。"""
        await self.load()
        if self._on_changed is not None:
            await self._on_changed()
