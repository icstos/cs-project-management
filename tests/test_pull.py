"""拉取页的契约：git 输出的解析、远程名校验、视图模型的取舍，以及底部提示。

这些都不需要 Flet 会话，也不需要真仓库：解析与校验是纯函数，视图模型只依赖
:class:`~cs_pm.service.pull_service.PullService` 的接口形状，用一个假实现就能走完
"换项目 → 探测 → 拉取"全流程。
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from cs_pm.infra.git_cli import _parse_counts, _parse_remote_v, _pull_summary
from cs_pm.models.dtos import (
    Change,
    CommandResult,
    Commit,
    GitStatus,
    Project,
    PullOutcome,
    PullSnapshot,
    Remote,
    RemoteComparison,
)
from cs_pm.models.enums import CommitSide, Tone
from cs_pm.service.pull_service import remote_name_issue, remote_url_issue
from cs_pm.view.pull import _compare_rows, _pull_hint
from cs_pm.viewmodel.pull_vm import PullState, PullViewModel


def project(project_id: int = 1, *, behind: int = 0, has_remote: bool = True) -> Project:
    now = datetime.now()
    return Project(
        id=project_id,
        name=f"demo-{project_id}",
        local_path=f"/tmp/demo-{project_id}",
        created_at=now,
        updated_at=now,
        has_remote=has_remote,
        branch="main",
        behind=behind,
    )


def commit(tag: str, *, minute: int = 0) -> Commit:
    """提交时间逐条递增：对照表按时间排序，同一条提交才有确定的先后关系。"""
    return Commit(
        commit_hash=tag * 8,
        message=f"提交 {tag}",
        committed_at=datetime(2026, 12, 1, 10, minute),
    )


def comparison(**overrides: object) -> RemoteComparison:
    base: dict[str, object] = {
        "branch": "main",
        "remote": "origin",
        "remote_ref": "origin/main",
        "remote_exists": True,
        "ahead": 1,
        "behind": 2,
        "local_commits": (commit("b", minute=2), commit("a")),
        "remote_commits": (commit("c", minute=4), commit("b", minute=2)),
        "local_only": frozenset({"a" * 8}),
        "remote_only": frozenset({"c" * 8}),
    }
    base.update(overrides)
    return RemoteComparison(**base)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- git 解析
def test_parse_remote_v_merges_fetch_and_push_lines() -> None:
    remotes = _parse_remote_v(
        "origin\thttps://example.com/a.git (fetch)\n"
        "origin\thttps://example.com/a.git (push)\n"
        "mirror\thttps://example.com/b.git (fetch)\n"
        "mirror\tgit@example.com:b.git (push)\n"
    )

    assert [remote.name for remote in remotes] == ["origin", "mirror"]
    assert remotes[0].pushes_elsewhere is False
    assert remotes[1].push_url == "git@example.com:b.git"
    assert remotes[1].pushes_elsewhere is True


def test_parse_remote_v_keeps_urls_with_spaces() -> None:
    """本地路径形式的远程地址带空格，不能按空白切分。"""
    remotes = _parse_remote_v("local\tD:/My Repos/a (fetch)\nlocal\tD:/My Repos/a (push)\n")

    assert remotes == [Remote(name="local", url="D:/My Repos/a")]


def test_parse_counts_reads_left_right() -> None:
    assert _parse_counts("3\t7") == (3, 7)
    assert _parse_counts("") == (0, 0)
    assert _parse_counts("不是数字") == (0, 0)


def result(*, ok: bool, stdout: str = "", stderr: str = "") -> CommandResult:
    return CommandResult(
        argv=("git", "pull"),
        cwd=None,
        returncode=0 if ok else 1,
        stdout=stdout,
        stderr=stderr,
        seconds=0.1,
    )


def test_pull_summary_translates_git_output() -> None:
    ok, detail = _pull_summary(
        result(ok=True, stdout="Already up to date."), ref="origin/main", branch="main"
    )
    assert ok is True and "已是最新" in detail

    ok, detail = _pull_summary(
        result(ok=True, stdout="Updating a..b\nFast-forward"), ref="origin/main", branch="main"
    )
    assert ok is True and "快进" in detail

    ok, detail = _pull_summary(
        result(ok=False, stderr="error: Your local changes would be overwritten"),
        ref="origin/main",
        branch="main",
    )
    assert ok is False and "未提交" in detail

    ok, detail = _pull_summary(
        result(ok=False, stdout="CONFLICT (content): Merge conflict in main.py"),
        ref="origin/main",
        branch="main",
    )
    assert ok is False and "冲突" in detail

    ok, detail = _pull_summary(
        result(ok=False, stderr="fatal: couldn't find remote ref main"),
        ref="origin/main",
        branch="main",
    )
    assert ok is False and "不存在" in detail


# --------------------------------------------------------------------------- 校验
def test_remote_name_and_url_rules() -> None:
    assert remote_name_issue("origin") is None
    assert remote_name_issue("up-stream_2") is None
    assert remote_name_issue("") is not None
    assert remote_name_issue("bad name") is not None
    assert remote_name_issue("-flag") is not None

    assert remote_url_issue("https://example.com/a.git") is None
    assert remote_url_issue("D:/Repos/a") is None
    assert remote_url_issue("") is not None
    assert remote_url_issue("https://example.com/a b.git") is not None


# --------------------------------------------------------------------------- 派生读数
def test_comparison_sides_and_flags() -> None:
    item = comparison()

    assert item.side_of("a" * 8) is CommitSide.LOCAL
    assert item.side_of("c" * 8) is CommitSide.REMOTE
    assert item.side_of("b" * 8) is CommitSide.BOTH
    assert item.diverged is True
    assert item.can_fast_forward is False
    assert item.in_sync is False
    assert comparison(ahead=0, behind=3).can_fast_forward is True
    assert comparison(ahead=0, behind=0, local_only=frozenset()).in_sync is True


def test_compare_rows_aligns_shared_commits_on_the_same_row() -> None:
    """同一条提交必须落在左右两栏的同一行；差异提交占半行，对面留空。"""
    pairs = [
        (row.left.commit_hash if row.left else None, row.right.commit_hash if row.right else None)
        for row in _compare_rows(comparison())
    ]

    assert pairs == [(None, "c" * 8), ("b" * 8, "b" * 8), ("a" * 8, None)]


def test_compare_rows_without_remote_lists_local_only() -> None:
    rows = _compare_rows(comparison(remote_exists=False, remote_commits=()))

    assert [row.right for row in rows] == [None, None]
    assert [row.left.commit_hash for row in rows if row.left] == ["b" * 8, "a" * 8]


# --------------------------------------------------------------------------- 视图模型
class FakePullService:
    """足够让"探测 → 拉取 → 加远程"走完的假服务。"""

    def __init__(self) -> None:
        self.remotes = (Remote(name="origin", url="https://example.com/a.git"),)
        self.pulled: list[tuple[str, str]] = []
        self.added: list[tuple[str, str]] = []

    async def inspect(self, project_id: int, *, remote: str = "") -> PullSnapshot:
        return PullSnapshot(
            status=GitStatus(branch="main", upstream="origin/main", behind=2),
            remotes=self.remotes,
            remote="origin",
            comparison=comparison(),
        )

    async def pull(self, project_id: int, *, remote: str, branch: str) -> PullOutcome:
        self.pulled.append((remote, branch))
        return PullOutcome(ok=True, detail="已从 origin/main 快进拉取到 main")

    async def add_remote(self, project_id: int, *, name: str, url: str) -> None:
        self.added.append((name, url))


async def _count(bucket: list[int]) -> None:
    bucket.append(1)


def test_vm_probes_and_pulls() -> None:
    service = FakePullService()
    changes: list[int] = []
    vm = PullViewModel(service, on_changed=lambda: _count(changes))  # type: ignore[arg-type]
    vm.sync(projects=(project(),))

    assert vm.state.selected_id == 1
    asyncio.run(vm.load())
    assert vm.state.can_pull is True
    assert vm.state.remote_name == "origin"
    assert vm.state.remote_ref == "origin/main"
    assert vm.state.behind == 2

    asyncio.run(vm.pull())
    assert service.pulled == [("origin", "main")]
    assert vm.state.result is not None and vm.state.result.tone is Tone.SUCCESS
    assert changes == [1]  # 拉取成功后通知外壳重读台账


def test_vm_prefers_the_project_that_has_remote_updates() -> None:
    vm = PullViewModel(FakePullService())
    vm.sync(projects=(project(1), project(2, behind=3)))

    assert vm.state.selected_id == 2


def test_vm_behind_of_uses_live_value_only_for_selection() -> None:
    vm = PullViewModel(FakePullService())
    vm.sync(projects=(project(1), project(2, behind=5)))
    asyncio.run(vm.load())

    assert vm.state.behind_of(project(2, behind=5)) == 2  # 选中且已探测 → 实时值
    assert vm.state.behind_of(project(1, behind=7)) == 7  # 未探测 → 台账缓存


def test_vm_selecting_remote_clears_stale_comparison() -> None:
    vm = PullViewModel(FakePullService())
    vm.sync(projects=(project(),))
    asyncio.run(vm.load())

    vm.select_remote("mirror")

    assert vm.state.selected_remote == "mirror"
    assert vm.state.comparison is None
    assert vm.state.can_pull is False


def test_vm_adds_remote_through_draft() -> None:
    service = FakePullService()
    vm = PullViewModel(service)
    vm.sync(projects=(project(),))

    vm.start_add()
    draft = vm.state.draft
    assert draft is not None and draft.can_save is False
    vm.change_remote_name("origin")
    vm.change_remote_url("https://example.com/a.git")
    draft = vm.state.draft
    assert draft is not None and draft.can_save is True
    asyncio.run(vm.save_remote())

    assert service.added == [("origin", "https://example.com/a.git")]
    assert vm.state.draft is None


# --------------------------------------------------------------------------- 底部提示
def test_pull_hint_explains_every_brake() -> None:
    """每一种"不能拉 / 拉了会怎样"都要有具体说法，而不是只灭掉按钮。"""
    remotes = (Remote(name="origin", url="https://example.com/a.git"),)

    hint, tone = _pull_hint(PullState())
    assert tone is Tone.WARNING and "还没有配置远程仓库" in hint

    hint, tone = _pull_hint(PullState(remotes=remotes, comparison=comparison(ahead=0, behind=2)))
    assert tone is Tone.INFO and "2 条新提交" in hint

    hint, tone = _pull_hint(PullState(remotes=remotes, comparison=comparison(ahead=2, behind=3)))
    assert tone is Tone.WARNING and "合并提交" in hint

    hint, tone = _pull_hint(
        PullState(
            status=GitStatus(changes=(Change("M ", "main.py"),)),
            remotes=remotes,
            comparison=comparison(ahead=0, behind=1),
        )
    )
    assert tone is Tone.WARNING and "未提交" in hint

    hint, tone = _pull_hint(
        PullState(
            remotes=remotes,
            comparison=comparison(ahead=0, behind=0, local_only=frozenset()),
        )
    )
    assert tone is Tone.SUCCESS and "已经一致" in hint

    # 已经一致时，工作区脏不脏都不影响结论：别让"未提交改动"抢了"无需拉取"的话
    hint, tone = _pull_hint(
        PullState(
            status=GitStatus(changes=(Change("M ", "main.py"),)),
            remotes=remotes,
            comparison=comparison(ahead=0, behind=0, local_only=frozenset()),
        )
    )
    assert tone is Tone.SUCCESS and "已经一致" in hint

    hint, tone = _pull_hint(
        PullState(remotes=remotes, comparison=comparison(remote_exists=False, ahead=0, behind=0))
    )
    assert tone is Tone.WARNING and "没有 main 分支" in hint


def test_pull_hint_keeps_the_last_result_visible() -> None:
    """浮层只活 3 秒：拉取结论必须留在底部那一行，失败原因更得留住。"""
    from cs_pm.viewmodel.pull_vm import PullResult

    hint, tone = _pull_hint(
        PullState(
            remotes=(Remote(name="origin", url="u"),),
            result=PullResult("拉取失败：冲突", Tone.DANGER),
        )
    )

    assert hint == "拉取失败：冲突"
    assert tone is Tone.DANGER
