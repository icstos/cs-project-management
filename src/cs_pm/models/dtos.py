"""业务数据契约：界面与视图模型只认识这里的冻结 DTO，不接触 ORM 实体或会话。

可安全跨线程传递；只描述数据形状与派生读数，流程编排属于 service / viewmodel。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from cs_pm.models.enums import ChangeKind, CommitSide, Permission
from cs_pm.models.settings import ARCHIVE_STAMP_FORMAT, ARCHIVE_SUFFIX_PREFIX, HISTORY_DIR_NAME

__all__ = [
    "ArchiveReport",
    "Blocker",
    "BuildOutcome",
    "BuildPlan",
    "Change",
    "CommandResult",
    "Commit",
    "CommitOutcome",
    "CommitRow",
    "GitStatus",
    "Project",
    "PullOutcome",
    "PullSnapshot",
    "Readiness",
    "Remote",
    "RemoteComparison",
    "RemoveReport",
    "Report",
    "SyncOutcome",
    "Totals",
    "TreeStats",
    "TrendPoint",
    "as_local_naive",
    "format_argv",
]


def as_local_naive(value: datetime) -> datetime:
    """统一成本地时间的朴素 datetime，避免带时区与不带时区混存。"""
    if value.tzinfo is None:
        return value
    return value.astimezone().replace(tzinfo=None)


def format_argv(argv: Sequence[str]) -> str:
    """拼成可直接复制的命令行；含空格的参数补引号。日志与界面预览共用。"""
    return " ".join(f'"{arg}"' if " " in arg else arg for arg in argv)


# --------------------------------------------------------------------------- Git
@dataclass(frozen=True, slots=True)
class Change:
    """一条工作区变更。``code`` 为 git porcelain 的原始状态码。"""

    code: str
    path: str

    @property
    def kind(self) -> ChangeKind:
        if self.code == "??":
            return ChangeKind.UNTRACKED
        code = self.code.replace(" ", "")
        if "U" in code or code in {"AA", "DD"}:
            return ChangeKind.CONFLICT
        if "R" in code:
            return ChangeKind.RENAMED
        if "A" in code:
            return ChangeKind.ADDED
        if "D" in code:
            return ChangeKind.DELETED
        if "T" in code:
            return ChangeKind.TYPE_CHANGED
        return ChangeKind.MODIFIED


@dataclass(frozen=True, slots=True)
class GitStatus:
    """一次仓库探测的结果快照。"""

    has_remote: bool = False
    has_local_changes: bool = False
    has_gitignore: bool = False
    branch: str = ""
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    changes: tuple[Change, ...] = ()
    error: str = ""

    @property
    def change_count(self) -> int:
        return len(self.changes)


# --------------------------------------------------------------------------- 项目
@dataclass(frozen=True, slots=True)
class Project:
    id: int
    name: str
    local_path: str
    created_at: datetime
    updated_at: datetime
    permission: Permission = Permission.PRIVATE
    has_remote: bool = False
    has_local_changes: bool = False
    has_gitignore: bool = False
    branch: str = ""
    changed_files: int = 0
    ahead: int = 0
    behind: int = 0
    last_error: str = ""

    @property
    def is_clean(self) -> bool:
        return not self.has_local_changes

    @property
    def warnings(self) -> tuple[str, ...]:
        """需要用户关注的问题，用于卡片上的黄色提示。"""
        issues: list[str] = []
        if self.last_error:
            issues.append(f"仓库探测异常：{self.last_error}")
        if not self.has_remote:
            issues.append("未配置远程仓库")
        if not self.has_gitignore:
            issues.append("缺少 .gitignore")
        return tuple(issues)


# --------------------------------------------------------------------------- 提交
@dataclass(frozen=True, slots=True)
class Commit:
    commit_hash: str
    message: str
    committed_at: datetime
    project_id: int = 0
    author: str = ""
    insertions: int = 0
    deletions: int = 0
    files_changed: int = 0

    @property
    def short_hash(self) -> str:
        return self.commit_hash[:8]

    @property
    def net(self) -> int:
        return self.insertions - self.deletions


@dataclass(frozen=True, slots=True)
class CommitRow:
    """报表里的一行：提交记录 + 所属项目名。"""

    commit: Commit
    project_name: str


@dataclass(frozen=True, slots=True)
class Totals:
    commits: int = 0
    insertions: int = 0
    deletions: int = 0
    files_changed: int = 0
    active_projects: int = 0

    @property
    def net(self) -> int:
        return self.insertions - self.deletions


@dataclass(frozen=True, slots=True)
class TrendPoint:
    day: date
    commits: int = 0
    insertions: int = 0
    deletions: int = 0


@dataclass(frozen=True, slots=True)
class Report:
    """统计页所需的全部数据，一次查询就绪。"""

    totals: Totals = Totals()
    trend: tuple[TrendPoint, ...] = ()
    rows: tuple[CommitRow, ...] = ()
    row_count: int = 0
    truncated: bool = False


# --------------------------------------------------------------------------- 操作结果
@dataclass(frozen=True, slots=True)
class Remote:
    """一条远程仓库配置。``push_url`` 只在推送地址与抓取地址不同的时候才有值。"""

    name: str
    url: str = ""
    push_url: str = ""

    @property
    def pushes_elsewhere(self) -> bool:
        """推送地址与抓取地址不同（镜像或 fork 场景），界面需要把两个都摆出来。"""
        return bool(self.push_url) and self.push_url != self.url


@dataclass(frozen=True, slots=True)
class RemoteComparison:
    """本地分支与某个远程分支的对照结果。

    ``ahead`` / ``behind`` 取自 ``git rev-list --left-right --count``，语义固定：
    ahead = 本地独有（待推送），behind = 远程独有（可拉取）。两边各带最近若干条
    提交，``local_only`` / ``remote_only`` 只用于给这些提交打标签。

    ``remote_exists`` 单独一个字段而不是"error 为空"：远程上没有同名分支是**正常
    状态**（不是错误），界面据此把拉取按钮标成"该远程没有这个分支"。
    """

    branch: str = ""
    remote: str = ""
    remote_ref: str = ""
    remote_exists: bool = False
    ahead: int = 0
    behind: int = 0
    local_commits: tuple[Commit, ...] = ()
    remote_commits: tuple[Commit, ...] = ()
    local_only: frozenset[str] = frozenset()
    remote_only: frozenset[str] = frozenset()
    checked_at: datetime | None = None
    error: str = ""

    @property
    def in_sync(self) -> bool:
        return self.remote_exists and not self.ahead and not self.behind

    @property
    def can_fast_forward(self) -> bool:
        """只有远程在前面时才可能快进；两边都有新提交属于分叉，合并会产生新提交。"""
        return self.remote_exists and self.behind > 0 and self.ahead == 0

    @property
    def diverged(self) -> bool:
        return bool(self.ahead and self.behind)

    def side_of(self, commit_hash: str) -> CommitSide:
        """这条提交属于哪一侧。两边都没有（理论上不会出现）也按共有处理。"""
        if commit_hash in self.local_only:
            return CommitSide.LOCAL
        if commit_hash in self.remote_only:
            return CommitSide.REMOTE
        return CommitSide.BOTH


@dataclass(frozen=True, slots=True)
class PullSnapshot:
    """拉取页一次探测的全貌：仓库状态 + 远程清单 + 选中的那条对照。

    ``warning`` 是"数据可能过期"的说明（抓取失败时仍然给出上次抓到的对照，
    比空白页有用，但必须说清它不是最新的）。
    """

    status: GitStatus = GitStatus()
    remotes: tuple[Remote, ...] = ()
    remote: str = ""
    comparison: RemoteComparison | None = None
    warning: str = ""


@dataclass(frozen=True, slots=True)
class CommitOutcome:
    committed: bool
    pushed: bool
    detail: str
    status: GitStatus | None = None


@dataclass(frozen=True, slots=True)
class PullOutcome:
    """一次拉取的结果。``status`` 是拉取后重新探测的快照（失败时为 ``None``）。"""

    ok: bool
    detail: str
    status: GitStatus | None = None


@dataclass(frozen=True, slots=True)
class SyncOutcome:
    """历史采集结果。"""

    projects: int = 0
    created: int = 0
    updated: int = 0
    failures: tuple[str, ...] = ()

    @property
    def headline(self) -> str:
        if not self.projects:
            return "没有可采集的项目"
        summary = f"已采集 {self.projects} 个项目：新增 {self.created} 条，更新 {self.updated} 条"
        if self.failures:
            summary += f"，{len(self.failures)} 个失败"
        return summary


# --------------------------------------------------------------------------- 外部命令
@dataclass(frozen=True, slots=True)
class CommandResult:
    """一次外部命令执行的结果。``stdout`` / ``stderr`` 已解码并去掉了行尾换行。"""

    argv: tuple[str, ...]
    cwd: str | None
    returncode: int
    stdout: str
    stderr: str
    seconds: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def command(self) -> str:
        """可读的命令行，用于日志与错误文案。"""
        return format_argv(self.argv)

    @property
    def message(self) -> str:
        """给人看的失败原因：优先 stderr，其次 stdout，都没有才用退出码兜底。"""
        return (
            self.stderr.strip()
            or self.stdout.strip()
            or f"{self.command} 执行失败（退出码 {self.returncode}，无输出）"
        )


# --------------------------------------------------------------------------- 文件系统
@dataclass(frozen=True, slots=True)
class TreeStats:
    """一个目录的占用概况。"""

    exists: bool = False
    files: int = 0
    bytes: int = 0

    @property
    def empty(self) -> bool:
        """目录不存在、或存在但里面没有任何文件（空目录不影响打包）。"""
        return not self.exists or self.files == 0


@dataclass(frozen=True, slots=True)
class Blocker:
    """一个删不掉的条目。"""

    path: str
    reason: str
    locked: bool = False


@dataclass(frozen=True, slots=True)
class RemoveReport:
    """一次递归删除的结果。``removed`` 是**已删掉**的文件数，失败时也可能大于 0。"""

    ok: bool
    removed: int = 0
    total: int = 0
    blockers: tuple[Blocker, ...] = ()

    @property
    def first_blocker(self) -> Blocker | None:
        return self.blockers[0] if self.blockers else None


@dataclass(frozen=True, slots=True)
class ArchiveReport:
    """一次"把已有产物整体移入历史版本"的结果。

    ``target`` 是**实际**落到的路径：同一秒内重复打包时目标名会追加 ``-2``，
    所以别拿调用方自己拼的名字当结果，一切以这里为准（日志与控制台都照它写）。
    """

    ok: bool
    source: str = ""
    target: str = ""
    files: int = 0
    #: 失败原因，可直接展示给用户
    reason: str = ""


# --------------------------------------------------------------------------- 打包
@dataclass(frozen=True, slots=True)
class BuildPlan:
    """一次打包的完整参数。

    所有配置都在这里固化，命令构造因此是纯函数 —— 界面展示的命令行与实际
    执行的命令行必然一致，不会出现"看到的和跑的不是一条"。
    """

    project_id: int
    project_name: str
    source: str
    output: str
    template: str
    company: str
    copyright: str
    python_version: str
    target: str = "windows"
    executable: str = "flet"
    cleanup_globs: tuple[str, ...] = ("build",)
    #: 应用元信息（空串表示不传该参数，交给 flet 用默认值）
    org: str = ""
    description: str = ""
    build_version: str = ""
    build_number: str = ""
    module_name: str = ""
    #: 构建行为
    cleanup_app: bool = True
    cleanup_packages: bool = True
    compile_app: bool = True
    compile_packages: bool = True
    assume_yes: bool = True
    skip_flutter_doctor: bool = False
    verbose: int = 0
    exclude_globs: tuple[str, ...] = ()
    include_globs: tuple[str, ...] = ()
    #: 打包前是否清理源目录下的 ``build``（内置删除）。
    #: 由**打包页**的开关控制，不属于设置页那套持久化参数：它是一次构建的选择，
    #: 关掉就变成"基于上一次 build 目录的增量构建"，默认开（从零构建更可预期）。
    clean_build: bool = True

    @property
    def output_name(self) -> str:
        """产物目录名（取源目录名，便于和项目文件夹一一对应）。"""
        return Path(self.output).name

    @property
    def history_dir(self) -> Path:
        """旧版本的存档目录：产物目录**同级**的「历史版本」文件夹。

        同级意味着同一个卷，移动只是一次改名，不产生拷贝开销。
        """
        return Path(self.output).parent / HISTORY_DIR_NAME

    def archive_target(self, moment: datetime | None = None) -> Path:
        """这次旧版本该落到的路径：``<历史版本>/<原名>-before-2026-09-05_10-30-22``。

        只算名字不动文件系统 —— 界面预览与真正执行因此能指向同一个规则，
        实际落到哪以 :class:`ArchiveReport` 为准（重名时会补序号）。
        """
        stamp = (moment or datetime.now()).strftime(ARCHIVE_STAMP_FORMAT)
        return self.history_dir / f"{self.output_name}{ARCHIVE_SUFFIX_PREFIX}{stamp}"

    @property
    def build_dir(self) -> Path:
        """flet 在源目录下的构建目录（打包前由程序内置删除）。"""
        return Path(self.source) / (self.cleanup_globs[0] if self.cleanup_globs else "build")


@dataclass(frozen=True, slots=True)
class Readiness:
    """打包前的体检结论。``issue`` 非空就不该让用户点开始。"""

    issue: str | None = None
    warnings: tuple[str, ...] = ()
    #: Flutter bootstrap 模板目录是否就绪（界面上的一个状态角标）
    template_ok: bool = False

    @property
    def ready(self) -> bool:
        return self.issue is None


@dataclass(frozen=True, slots=True)
class BuildOutcome:
    """一次打包的结果。"""

    ok: bool
    detail: str
    output: str = ""
