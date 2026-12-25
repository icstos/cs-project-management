"""提交视图模型：选择项目、实时探测、提交并（可选）推送。

推送开关跟随最新探测结果回正；台账里的 ``has_remote`` 是缓存值，订阅它会锁死开关。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from cs_pm.models.dtos import Change, ChangeKind, GitStatus, Project
from cs_pm.models.enums import Tone
from cs_pm.service.commit_service import CommitService
from cs_pm.viewmodel.base import ViewModel

logger = logging.getLogger(__name__)

__all__ = ["ChangeSummary", "CommitResult", "CommitState", "CommitViewModel"]


@dataclass(frozen=True, slots=True)
class ChangeSummary:
    """待提交变更按类型聚合后的一行读数。"""

    kind: ChangeKind
    count: int

    @property
    def label(self) -> str:
        return f"{self.kind.label} {self.count}"


@dataclass(frozen=True, slots=True)
class CommitResult:
    """最近一次提交 / 推送的结果。

    浮层只活 3 秒，推送失败的原文可能很长，所以在面板里留一份。
    """

    detail: str
    tone: Tone


@dataclass(frozen=True, slots=True)
class CommitState:
    """提交页的全部状态。"""

    projects: tuple[Project, ...] = ()
    selected_id: int | None = None
    message: str = ""
    #: 用户是否手动拨过推送开关：没拨过就让开关跟随最新探测结果
    push: bool = True
    push_touched: bool = False
    preview: GitStatus | None = None
    preview_error: str | None = None
    loading_preview: bool = False
    committing: bool = False
    result: CommitResult | None = None

    # ------------------------------------------------------------------ 派生
    @property
    def selected(self) -> Project | None:
        return next((p for p in self.projects if p.id == self.selected_id), None)

    @property
    def has_remote(self) -> bool:
        """是否配置了远程仓库，**以实时探测为准**，缓存值可能已过期。"""
        if self.preview is not None:
            return self.preview.has_remote
        return bool(self.selected and self.selected.has_remote)

    @property
    def will_push(self) -> bool:
        return self.push and self.has_remote

    @property
    def changes(self) -> tuple[Change, ...]:
        return self.preview.changes if self.preview else ()

    @property
    def can_submit(self) -> bool:
        return bool(self.message.strip()) and not self.committing and bool(self.changes)

    @property
    def summaries(self) -> tuple[ChangeSummary, ...]:
        """按类型聚合的变更概览，数量多的排前面。"""
        counts: dict[ChangeKind, int] = {}
        for change in self.changes:
            counts[change.kind] = counts.get(change.kind, 0) + 1
        return tuple(
            ChangeSummary(kind, count)
            for kind, count in sorted(
                counts.items(), key=lambda item: item[1], reverse=True
            )
        )

    @property
    def change_count(self) -> int:
        """变更文件数：探测结果优先，其次退回台账里的缓存值。"""
        if self.preview is not None:
            return self.preview.change_count
        return self.selected.changed_files if self.selected else 0

    def changed_files_of(self, project: Project) -> int:
        """左栏某个项目当前该显示的待提交文件数。

        ``Project.changed_files`` 是**台账缓存值**，只在「刷新 / 提交」时落库，
        所以探测完工作区之后它必然是旧的。选中项目的探测结果是眼下唯一可信的读数，
        数字要跟着它走；其余项目还没探测过，只能先显示缓存值。
        """
        if self.preview is not None and project.id == self.selected_id:
            return self.preview.change_count
        return project.changed_files


class CommitViewModel(ViewModel[CommitState]):
    """提交页的状态与命令。"""

    def __init__(
        self,
        service: CommitService,
        *,
        on_changed: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(CommitState())
        self._service = service
        # 提交会改写台账里缓存的变更数，全局项目列表据此重新读取一次，
        # 否则「项目一览」与侧栏统计会一直停在提交前的数字上。
        self._on_changed = on_changed

    # ------------------------------------------------------------------ 同步
    def sync(self, *, projects: tuple[Project, ...]) -> None:
        """接收 App 下发的项目列表，并在必要时重新选中一个项目。

        系统会优先选中"有本地变更"的项目 —— 打开提交页的意图通常就是提交它。
        """
        if self.state.projects == projects:
            return
        self.update(projects=projects)

        if not projects:
            self.update(selected_id=None, preview=None)
            return
        if any(project.id == self.state.selected_id for project in projects):
            return
        preferred = next((p for p in projects if p.has_local_changes), projects[0])
        self._select(preferred.id)

    # ------------------------------------------------------------------ 选择
    def _select(self, project_id: int) -> None:
        self.update(
            selected_id=project_id,
            push_touched=False,
            push=self._has_remote_of(project_id),
            preview=None,
            preview_error=None,
            result=None,
        )

    def _has_remote_of(self, project_id: int) -> bool:
        project = next((p for p in self.state.projects if p.id == project_id), None)
        return bool(project and project.has_remote)

    def choose(self, project: Project) -> None:
        """换项目：只改选中项。探测由视图的加载 effect 接续，一处入口只探测一次。"""
        if project.id == self.state.selected_id:
            return
        self._select(project.id)

    def toggle_push(self, value: bool) -> None:
        self.update(push=value, push_touched=True)

    def set_message(self, text: str) -> None:
        self.update(message=text)

    # ------------------------------------------------------------------ 预览
    async def load_preview(self) -> None:
        project_id = self.state.selected_id
        if project_id is None:
            self.update(preview=None)
            return
        self.update(loading_preview=True)
        try:
            status = await self._service.preview(project_id)
        except (ValueError, RuntimeError) as exc:
            logger.warning("预览提交内容失败（project_id=%s）：%s", project_id, exc)
            self.update(loading_preview=False, preview=None, preview_error=str(exc))
            return
        changes: dict[str, object] = {
            "loading_preview": False,
            "preview": status,
            "preview_error": None,
        }
        if not self.state.push_touched:
            changes["push"] = status.has_remote
        self.update(**changes)

    # ------------------------------------------------------------------ 提交
    async def submit(self) -> None:
        project = self.state.selected
        if project is None:
            self.notify("请先选择要提交的项目", Tone.WARNING)
            return
        if not self.state.message.strip():
            self.notify("请填写提交说明", Tone.WARNING)
            return

        push = self.state.will_push
        self.update(committing=True, result=None)
        try:
            outcome = await self._service.commit(
                project.id, self.state.message, push=push
            )
        except (ValueError, RuntimeError) as exc:
            logger.warning(
                "提交失败（项目「%s」，push=%s）：%s", project.name, push, exc
            )
            detail = str(exc)
            self.update(committing=False, result=CommitResult(detail, Tone.DANGER))
            self.notify(detail, Tone.DANGER)
            return

        tone = Tone.SUCCESS if outcome.pushed or not push else Tone.WARNING
        self.update(
            committing=False, message="", result=CommitResult(outcome.detail, tone)
        )
        self.notify(outcome.detail, tone)
        await self.load_preview()
        if self._on_changed is not None:
            await self._on_changed()
