"""应用外壳视图模型：当前页签、全局项目列表、加载态与快捷键。

全局状态只在这里维护一份（项目列表、加载态、git 可用性），再由
:meth:`AppViewModel._publish` 下发给各页的视图模型；各页只上报意图，
项目一览不各自去读一遍台账 —— 这样项目一览的改动能立刻反映到版本管理页与打包页。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from cs_pm.models.dtos import Project
from cs_pm.models.enums import Tone
from cs_pm.service.build_service import BuildService
from cs_pm.service.commit_service import CommitService
from cs_pm.service.project_service import ProjectService
from cs_pm.service.pull_service import PullService
from cs_pm.service.report_service import ReportService
from cs_pm.service.settings_service import SettingsService
from cs_pm.viewmodel.base import Shortcut, ViewModel
from cs_pm.viewmodel.build_vm import BuildViewModel
from cs_pm.viewmodel.commit_vm import CommitViewModel
from cs_pm.viewmodel.projects_vm import ProjectsViewModel
from cs_pm.viewmodel.pull_vm import PullViewModel
from cs_pm.viewmodel.reports_vm import ReportsViewModel
from cs_pm.viewmodel.settings_vm import SettingsViewModel

logger = logging.getLogger(__name__)

__all__ = ["AppState", "AppViewModel", "Tab", "VersionTab"]


class Tab(StrEnum):
    """左侧导航的四个页面。

    提交与统计同为「版本管理」页里的两个页签：它们看的都是同一批仓库的版本历史，
    分开做成两级导航会让侧栏出现两条只差一次点击的入口。
    """

    PROJECTS = "projects"
    VERSION = "version"
    BUILD = "build"
    SETTINGS = "settings"

    @property
    def label(self) -> str:
        match self:
            case Tab.VERSION:
                return "版本管理"
            case Tab.BUILD:
                return "打包"
            case Tab.SETTINGS:
                return "设置"
            case _:
                return "项目一览"


class VersionTab(StrEnum):
    """版本管理页内的子页签，顺序即标签栏顺序。

    拉取排在提交左侧：这三件事在时间上是"先拿别人的 → 再交自己的 → 最后看总数"，
    标签栏的顺序与用户手上的顺序一致。
    """

    PULL = "pull"
    COMMIT = "commit"
    REPORTS = "reports"

    @property
    def label(self) -> str:
        match self:
            case VersionTab.PULL:
                return "拉取"
            case VersionTab.COMMIT:
                return "提交"
            case _:
                return "统计"


@dataclass(frozen=True, slots=True)
class AppState:
    """应用外壳的全部状态。"""

    tab: Tab = Tab.PROJECTS
    version_tab: VersionTab = VersionTab.COMMIT
    projects: tuple[Project, ...] = ()
    loading: bool = True
    progress: str = ""
    git_ready: bool = True
    refreshed_at: datetime | None = None

    # ------------------------------------------------------------------ 派生
    @property
    def dirty_files(self) -> int:
        return sum(project.changed_files for project in self.projects)

    @property
    def attention(self) -> int:
        return sum(1 for project in self.projects if project.warnings)


class AppViewModel(ViewModel[AppState]):
    """外壳状态与全局数据加载。"""

    def __init__(
        self,
        *,
        projects: ProjectService,
        commits: CommitService,
        pulls: PullService,
        reports: ReportService,
        build: BuildService,
        settings: SettingsService,
    ) -> None:
        super().__init__(AppState())
        self._service = projects
        self.projects_vm = ProjectsViewModel(projects, on_changed=self.refresh)
        self.pull_vm = PullViewModel(pulls, on_changed=self.refresh)
        self.commit_vm = CommitViewModel(commits, on_changed=self.refresh)
        self.reports_vm = ReportsViewModel(reports)
        self.build_vm = BuildViewModel(build)
        # 设置改完，打包页的计划与命令预览都得按新参数重算一遍
        self.settings_vm = SettingsViewModel(settings, build, on_saved=self.build_vm.refresh_plan)
        self._refresh_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ 启动
    async def bootstrap(self) -> None:
        """首次进入界面：先确认 git 可用，再深探测一遍所有仓库。"""
        available = await self._service.git_available()
        self.update(git_ready=available)
        if not available:
            self.notify("未检测到 git 命令，仓库状态将无法刷新", Tone.WARNING)
        await self.refresh(deep=True)

    # ------------------------------------------------------------------ 数据
    async def refresh(self, deep: bool = False) -> None:
        """``deep=True`` 会真正调用 git 探测每个仓库，否则只读台账。"""
        logger.debug("刷新项目列表（deep=%s）", deep)
        self.update(loading=True, progress="正在探测仓库状态…" if deep else "")
        try:
            data = (
                await self._service.refresh_all(on_progress=self._report_progress)
                if deep
                else await self._service.list_projects()
            )
        except Exception as exc:  # 读库或探测整体失败：给出提示但保持界面可用
            logger.exception("刷新项目列表失败（deep=%s）", deep)
            self.update(loading=False, progress="")
            self.notify(f"刷新失败：{exc}", Tone.DANGER)
            return

        self.update(
            projects=tuple(data),
            loading=False,
            progress="",
            refreshed_at=datetime.now(),
        )
        self._publish()

    def request_refresh(self, *, deep: bool = True) -> None:
        """请后台刷新一次（快捷键与状态栏按钮共用）。"""
        self._refresh_task = asyncio.create_task(self.refresh(deep=deep))

    def _report_progress(self, done: int, total: int) -> None:
        self.update(progress=f"已探测 {done}/{total} 个仓库")

    def _publish(self) -> None:
        """把全局数据分发给各页的视图模型。"""
        state = self.state
        self.projects_vm.sync(projects=state.projects, busy=state.loading)
        self.pull_vm.sync(projects=state.projects)
        self.commit_vm.sync(projects=state.projects)
        self.reports_vm.sync(projects=state.projects)
        self.build_vm.sync(projects=state.projects, busy=state.loading)
        self.settings_vm.sync(projects=state.projects)

    # ------------------------------------------------------------------ 导航
    def select_tab(self, tab: Tab) -> None:
        if tab is not self.state.tab:
            logger.debug("切换到页签：%s", tab.label)
            self.update(tab=tab)

    def select_version_tab(self, tab: VersionTab) -> None:
        """版本管理页内的子页签。两个子视图同时挂载，这里只换看哪一个。"""
        if tab is not self.state.version_tab:
            self.update(version_tab=tab)

    def open_new_project(self) -> None:
        """Ctrl+N：回到项目一览并打开新建表单。"""
        self.update(tab=Tab.PROJECTS)
        self.projects_vm.start_create()

    def on_shortcut(self, shortcut: Shortcut) -> None:
        """处理归一化后的键盘手势。未认识的手势直接忽略。

        键名取 flet 1.2 ``KeyboardEvent.key`` 的字符串值（``KeyboardKey`` 枚举成员）
        ：主键盘数字是 ``"1"``…，小键盘是 ``"Numpad 1"``…，字母已是全大写。
        """
        key = shortcut.key.upper()
        if shortcut.ctrl:
            match key:
                case "1" | "NUMPAD 1":
                    self.select_tab(Tab.PROJECTS)
                case "2" | "NUMPAD 2":
                    self.select_tab(Tab.VERSION)
                case "3" | "NUMPAD 3":
                    self.select_tab(Tab.BUILD)
                case "4" | "NUMPAD 4":
                    self.select_tab(Tab.SETTINGS)
                case "N":
                    self.open_new_project()
                case "R":
                    self.request_refresh()
            return
        if key == "F5":
            self.request_refresh()
