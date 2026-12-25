"""拉取页签：先看清远程有没有比本地更新的提交，再把选中的远程拉进本地分支。

右栏自上而下四段，顺序就是操作的顺序：仓库摘要（探测入口）→ 远程清单（增删改）→
提交对照（本地 ⟷ 远程，逐行对齐）→ 拉取按钮。四段都用页面已有的构件拼，不新造
视觉语言；每件事只有一条入口（探测只在摘要卡、拉取只在底部），不出现两个按钮管
同一件事。

窗口矮的时候三张卡片放不下，所以只有下方那条拉取栏是钉住的，上面三段整体滚动 ——
宁可让用户滚一下，也不把对照压成一条缝、更不让主操作滑出视野。

网络只在"这一栏真的被打开"时才发生：页签内容常驻挂载，``active`` 由版本管理页
按当前子页签传入，切到「统计」不该付一次抓取的开销。
"""

from __future__ import annotations

from typing import NamedTuple

import ui
from ui import (
    SPACE,
    Column,
    Container,
    CrossAxisAlignment,
    FontWeight,
    Icon,
    Icons,
    ListView,
    Padding,
    Row,
    ScrollMode,
    Tag,
    Text,
    TextOverflow,
)

from cs_pm.models.dtos import Commit, Project, Remote, RemoteComparison
from cs_pm.models.enums import CommitSide, Tone
from cs_pm.view import design as T
from cs_pm.view import widgets
from cs_pm.view.dialogs import remote_delete_dialog, remote_form_dialog
from cs_pm.view.guard import guarded
from cs_pm.view.view_platform import use_notices
from cs_pm.viewmodel.formatting import format_relative
from cs_pm.viewmodel.pull_vm import PullState, PullViewModel

#: 与提交页左栏同宽：两栏页签来回切时左栏不该跳一下。
_PANE_WIDTH = 300
#: 远程行高：单行里放名字、地址与两个动作按钮，多出来的行数交给卡片内滚动。
_REMOTE_ROW_HEIGHT = 40
_MAX_REMOTE_ROWS = 3
#: 提交行高固定：左右两栏靠它逐行对齐，"对应着看"才成立。
_COMMIT_ROW_HEIGHT = 40
#: 只给差异提交上色：共有提交再标一遍，整张表会花掉。
_SIDE_TONES: dict[CommitSide, Tone] = {
    CommitSide.LOCAL: Tone.INFO,
    CommitSide.REMOTE: Tone.WARNING,
}


@guarded
def PullView(*, vm: PullViewModel, active: bool) -> ui.Control:
    page = ui.context.page
    state = vm.state
    use_notices(page, vm)

    # 依赖只放"用户能改的选择"：切项目、换远程。探测结果不回写这两项，
    # 因此不会出现"改一次状态就再抓一次"的回环。async setup 交给 flet 的 effect
    # 任务：切走页签时（``active`` 变假）在途抓取会被取消，不白跑网络。
    async def load_if_active() -> None:
        if active:
            await vm.load()

    ui.use_effect(
        load_if_active,
        [active, state.selected_id, state.selected_remote],
    )

    ui.use_dialog(
        remote_form_dialog(
            draft=state.draft,
            on_name=vm.change_remote_name,
            on_url=vm.change_remote_url,
            on_cancel=vm.close_form,
            on_save=lambda: page.run_task(vm.save_remote),
        )
        if state.draft is not None
        else None
    )
    ui.use_dialog(
        remote_delete_dialog(
            remote=state.pending_delete,
            on_confirm=lambda _: page.run_task(vm.confirm_delete),
            on_cancel=lambda _: vm.cancel_delete(),
        )
        if state.pending_delete is not None
        else None
    )

    if not state.projects:
        return widgets.empty_state(
            Icons.CLOUD_DOWNLOAD_OUTLINED,
            "还没有可拉取的项目",
            "请先在「项目一览」添加本地 Git 仓库",
        )

    return Row(
        expand=True,
        spacing=T.GRID_GUTTER,
        vertical_alignment=CrossAxisAlignment.STRETCH,
        controls=[
            Container(width=_PANE_WIDTH, content=_project_pane(state, vm)),
            Container(expand=True, content=_pull_pane(state, vm, page)),
        ],
    )


# --------------------------------------------------------------------------- 左栏
def _project_pane(state: PullState, vm: PullViewModel) -> ui.Control:
    """左栏：选择项目，并标出"远程是否有比本地更新的版本"。

    数字来自 :meth:`PullState.behind_of`：选中项是刚探测出的实时值，其余是台账缓存 ——
    逐个项目都抓一次远程，等于点开列表就发十几次网络请求。
    """
    rows: list[ui.Control] = []
    for project in state.projects:
        behind = state.behind_of(project)
        rows.append(
            widgets.picker_row(
                key=f"pull-project-{project.id}",
                name=project.name,
                meta=project.branch,
                active=project.id == state.selected_id,
                badges=(
                    [
                        widgets.pill(
                            f"远程 +{behind}",
                            tone=Tone.WARNING,
                            icon=Icons.DOWNLOAD,
                            dense=True,
                        )
                    ]
                    if behind
                    else []
                ),
                # ``choose`` 是同步的：它只改选中项，真正的探测由上面的加载 effect 接续，
                # 一处入口只抓一次。交给 ``run_task`` 会因为不是协程而直接报 TypeError。
                on_click=lambda _, target=project: vm.choose(target),
            )
        )
    return widgets.picker_pane(title="选择项目", count=len(state.projects), rows=rows)


# --------------------------------------------------------------------------- 右栏
def _pull_pane(state: PullState, vm: PullViewModel, page: ui.Page) -> ui.Control:
    project = state.selected
    if project is None:
        return widgets.surface(
            expand=True,
            content=widgets.empty_state(
                Icons.TOUCH_APP,
                "请选择左侧的项目",
                "选中后会自动抓取远程，并列出两边最近的提交",
            ),
        )

    return Column(
        expand=True,
        spacing=T.GRID_GUTTER,
        controls=[
            Column(
                expand=True,
                scroll=ScrollMode.AUTO,
                spacing=T.GRID_GUTTER,
                controls=[
                    _repo_panel(state, project, vm, page),
                    _remotes_card(state, vm),
                    _compare_card(state, vm),
                ],
            ),
            _pull_bar(state, vm, page),
        ],
    )


def _repo_panel(state: PullState, project: Project, vm: PullViewModel, page: ui.Page) -> ui.Control:
    """仓库摘要：与提交页共用一张脸，右端是"远程领先几条"与探测入口。"""
    pills: list[ui.Control] = []
    if state.ahead:
        pills.append(
            widgets.pill(f"领先 {state.ahead}", tone=Tone.INFO, icon=Icons.UPLOAD, dense=True)
        )

    return widgets.repo_summary(
        project,
        branch=state.branch,
        upstream=state.status.upstream,
        has_remote=state.has_remote,
        pills=pills,
        actions=[
            ui.Loading(size_name="small")
            if state.loading
            else widgets.pill(
                f"远程领先 {state.behind}" if state.behind else "已是最新",
                tone=Tone.WARNING if state.behind else Tone.SUCCESS,
                dense=True,
            ),
            widgets.outlined(
                "重新探测",
                icon=Icons.REFRESH,
                disabled=state.busy,
                tooltip="抓取远程（git fetch）并与本地对照",
                on_click=lambda _: page.run_task(vm.load),
            ),
        ],
        error=state.error or "",
    )


def _remotes_card(state: PullState, vm: PullViewModel) -> ui.Control:
    """远程清单：名称 + 地址 + 增删改。选哪个远程在对照卡里做，这里只维护配置。"""
    remotes = state.remotes
    tracked = state.status.upstream.partition("/")[0]
    rows = [_remote_row(remote, tracked=remote.name == tracked, vm=vm) for remote in remotes]

    return widgets.surface(
        padding=SPACE["3"],
        content=Column(
            spacing=SPACE["2"],
            tight=True,
            controls=[
                Row(
                    spacing=SPACE["2"],
                    vertical_alignment=CrossAxisAlignment.CENTER,
                    controls=[
                        T.text("远程仓库", level=T.TextLevel.TITLE, weight=FontWeight.W_600),
                        widgets.pill(f"{len(remotes)} 个", dense=True),
                        Container(expand=True),
                        widgets.outlined(
                            "添加远程", icon=Icons.ADD, on_click=lambda _: vm.start_add()
                        ),
                    ],
                ),
                *(
                    [
                        ListView(
                            height=_REMOTE_ROW_HEIGHT * min(len(rows), _MAX_REMOTE_ROWS),
                            spacing=SPACE["1"],
                            controls=rows,
                        )
                    ]
                    if rows
                    else [
                        widgets.hint_row(
                            Icons.CLOUD_OFF,
                            "还没有配置远程仓库：添加一个之后才能抓取、对照与拉取",
                            tone=Tone.WARNING,
                        )
                    ]
                ),
            ],
        ),
    )


def _remote_row(remote: Remote, *, tracked: bool, vm: PullViewModel) -> ui.Control:
    """一条远程配置：名字、当前上游标记、地址、编辑与删除，压在一行里。

    ``tracked`` 是当前分支的上游所用的那个远程。地址按剩余宽度截断、完整值放悬停
    提示里 —— 一行排得开，才谈得上"一眼看清配了几条远程"。
    """
    return Container(
        height=_REMOTE_ROW_HEIGHT,
        padding=Padding.symmetric(horizontal=SPACE["2"]),
        border_radius=T.RADIUS_SM,
        # 推送地址与抓取地址不同时（镜像 / fork）把两者都摆出来，否则只给抓取地址
        tooltip=(
            f"{remote.name}\n抓取：{remote.url}\n推送：{remote.push_url}"
            if remote.pushes_elsewhere
            else f"{remote.name}\n{remote.url}"
        ),
        content=Row(
            spacing=T.FIELD_GAP,
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[
                Icon(
                    Icons.CLOUD_OUTLINED,
                    size=T.ICON_SM,
                    color=T.tone_style(Tone.PRIMARY if tracked else Tone.NEUTRAL).accent,
                ),
                T.text(
                    remote.name,
                    level=T.TextLevel.BODY,
                    weight=FontWeight.W_600,
                    max_lines=1,
                    overflow=TextOverflow.ELLIPSIS,
                ),
                *([widgets.pill("当前上游", tone=Tone.INFO, dense=True)] if tracked else []),
                widgets.muted(remote.url, size=11, expand=True),
                widgets.icon_action(
                    Icons.EDIT_OUTLINED, "编辑远程", lambda _: vm.start_edit(remote)
                ),
                widgets.icon_action(
                    Icons.DELETE_OUTLINE,
                    "删除远程",
                    lambda _: vm.ask_delete(remote),
                    tone=Tone.DANGER,
                ),
            ],
        ),
    )


def _compare_card(state: PullState, vm: PullViewModel) -> ui.Control:
    """提交对照：左本地、右远程，两边同样的行高逐行对齐。"""
    comparison = state.comparison
    if comparison is None:
        if state.loading:
            return widgets.surface(content=widgets.busy_block("正在抓取并对照远程提交…"))
        # 没有远程时给一行说明就够：一大块空态会把真正该做的事（先配远程）盖住
        if not state.remotes:
            return widgets.surface(
                content=widgets.hint_row(
                    Icons.INFO_OUTLINE,
                    "配置远程之后，这里会左右并排列出远端与本地最近的提交",
                    tone=Tone.NEUTRAL,
                )
            )
        return widgets.surface(
            content=widgets.empty_state(
                Icons.COMPARE_ARROWS,
                "还没有对照数据",
                "选中左侧项目，或点「重新探测」再试一次",
            )
        )
    if comparison.error:
        return widgets.surface(
            content=widgets.hint_row(Icons.ERROR_OUTLINE, comparison.error, tone=Tone.WARNING)
        )

    rows = _compare_rows(comparison)

    return widgets.surface(
        content=Column(
            spacing=T.FIELD_GAP,
            tight=True,
            controls=[
                Row(
                    spacing=SPACE["2"],
                    vertical_alignment=CrossAxisAlignment.CENTER,
                    controls=[
                        T.text("提交对照", level=T.TextLevel.TITLE, weight=FontWeight.W_600),
                        *_summary_pills(comparison),
                        Container(expand=True),
                        widgets.muted("两侧按时间对齐，只标注差异提交", size=11),
                    ],
                ),
                Row(
                    spacing=T.GRID_GUTTER,
                    vertical_alignment=CrossAxisAlignment.START,
                    controls=[
                        Container(expand=True, content=_local_column(comparison, rows)),
                        widgets.divider(vertical=True),
                        Container(
                            expand=True,
                            content=_remote_column(state, vm, comparison, rows),
                        ),
                    ],
                ),
            ],
        )
    )


def _summary_pills(comparison: RemoteComparison) -> list[ui.Control]:
    """一句话说清两边差多少：完全一致 / 远程领先 / 本地领先 / 远程没有这个分支。"""
    if comparison.in_sync:
        return [widgets.pill("完全一致", tone=Tone.SUCCESS, icon=Icons.CHECK_CIRCLE, dense=True)]
    pills: list[ui.Control] = []
    if comparison.behind:
        pills.append(
            widgets.pill(
                f"远程领先 {comparison.behind}",
                tone=Tone.WARNING,
                icon=Icons.DOWNLOAD,
                dense=True,
            )
        )
    if comparison.ahead:
        pills.append(
            widgets.pill(
                f"本地领先 {comparison.ahead}", tone=Tone.INFO, icon=Icons.UPLOAD, dense=True
            )
        )
    if not pills:
        pills.append(widgets.pill("远程无此分支", tone=Tone.NEUTRAL, dense=True))
    return pills


class _CompareRow(NamedTuple):
    """对照表的一行：左右两边各自可能有、也可能没有（缺的一侧留空占行）。"""

    left: Commit | None
    right: Commit | None


def _compare_rows(comparison: RemoteComparison) -> list[_CompareRow]:
    """把两侧的提交按时间合并成一张表，同一条提交落在同一行。

    这是"左右对应"的关键：两条列表各排各的，共有提交会因为一侧多出的提交而错位，
    看着像两份不相干的记录。合并后，共有提交在左右两栏处于同一行，只有差异提交
    才占半行（对面留空）。
    """
    if not comparison.remote_exists:
        return [_CompareRow(commit, None) for commit in comparison.local_commits]

    local = {commit.commit_hash: commit for commit in comparison.local_commits}
    remote = {commit.commit_hash: commit for commit in comparison.remote_commits}
    ordered = sorted(
        {**local, **remote}.values(),
        key=lambda commit: (commit.committed_at, commit.commit_hash),
        reverse=True,
    )
    return [
        _CompareRow(local.get(commit.commit_hash), remote.get(commit.commit_hash))
        for commit in ordered
    ]


def _local_column(comparison: RemoteComparison, rows: list[_CompareRow]) -> ui.Control:
    return Column(
        spacing=SPACE["2"],
        tight=True,
        controls=[
            Row(
                spacing=SPACE["2"],
                vertical_alignment=CrossAxisAlignment.CENTER,
                controls=[
                    widgets.muted("本地", size=11),
                    Tag(
                        comparison.branch or "—",
                        role="primary",
                        icon=Icons.ALT_ROUTE,
                        dense=True,
                    ),
                    Container(expand=True),
                    widgets.muted(f"{len(comparison.local_commits)} 条", size=11),
                ],
            ),
            *[_local_cell(row, comparison) for row in rows],
        ],
    )


def _remote_column(
    state: PullState, vm: PullViewModel, comparison: RemoteComparison, rows: list[_CompareRow]
) -> ui.Control:
    if not comparison.remote_exists:
        return Column(
            spacing=SPACE["2"],
            tight=True,
            controls=[
                _remote_header(state, vm),
                widgets.empty_state(
                    Icons.CLOUD_OFF,
                    f"{comparison.remote} 上没有 {comparison.branch} 分支",
                    "换一个远程对照，或先在该远程建好同名分支",
                ),
            ],
        )
    return Column(
        spacing=SPACE["2"],
        tight=True,
        controls=[
            _remote_header(state, vm, f"{len(comparison.remote_commits)} 条"),
            *[_remote_cell(row, comparison) for row in rows],
        ],
    )


def _remote_header(state: PullState, vm: PullViewModel, note: str = "") -> ui.Control:
    """远程侧的标题行：选哪个远程在这里选，整个对照与拉取都跟着它走。"""
    if not state.remotes:
        return Row(
            spacing=SPACE["2"],
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[widgets.muted("远程", size=11), widgets.muted("未配置远程仓库", size=11)],
        )
    return Row(
        spacing=SPACE["2"],
        vertical_alignment=CrossAxisAlignment.CENTER,
        controls=[
            widgets.muted("远程", size=11),
            ui.SelectBox(
                value=state.remote_name,
                options=[
                    ui.SelectOption(key=remote.name, text=remote.name)
                    for remote in state.remotes
                ],
                editable=False,
                width=150,
                on_change=lambda e: vm.select_remote(widgets.event_value(e) or ""),
            ).ui(),
            Container(expand=True),
            *([widgets.muted(note, size=11)] if note else []),
        ],
    )


def _local_cell(row: _CompareRow, comparison: RemoteComparison) -> ui.Control:
    return _commit_row(row.left, comparison) if row.left else _spacer()


def _remote_cell(row: _CompareRow, comparison: RemoteComparison) -> ui.Control:
    return _commit_row(row.right, comparison) if row.right else _spacer()


def _spacer() -> Container:
    """对面没有这条提交：留一个与提交行等高的空位，两栏才不会各自上下错动。"""
    return Container(height=_COMMIT_ROW_HEIGHT)


def _commit_row(commit: Commit, comparison: RemoteComparison) -> ui.Control:
    side = comparison.side_of(commit.commit_hash)
    return Container(
        height=_COMMIT_ROW_HEIGHT,
        padding=Padding.symmetric(horizontal=SPACE["2"]),
        border_radius=T.RADIUS_SM,
        content=Row(
            spacing=T.FIELD_GAP,
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[
                T.text(
                    commit.short_hash,
                    level=T.TextLevel.CAPTION,
                    color=T.MUTED_TEXT,
                    width=62,
                ),
                Text(
                    commit.message,
                    size=12,
                    expand=True,
                    max_lines=1,
                    overflow=TextOverflow.ELLIPSIS,
                    tooltip=commit.message,
                ),
                *(
                    [widgets.pill(side.label, tone=_SIDE_TONES[side], dense=True)]
                    if side in _SIDE_TONES
                    else []
                ),
                widgets.muted(format_relative(commit.committed_at), size=11),
            ],
        ),
    )


def _pull_bar(state: PullState, vm: PullViewModel, page: ui.Page) -> ui.Control:
    """底部：一行"现在为什么能拉 / 不能拉" + 唯一的拉取入口。钉在右栏底部。"""
    text, tone = _pull_hint(state)
    return widgets.surface(
        content=Row(
            spacing=T.GRID_GUTTER,
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[
                Container(
                    expand=True,
                    content=widgets.hint_row(T.tone_style(tone).icon, text, tone=tone),
                ),
                widgets.filled(
                    _pull_label(state),
                    icon=Icons.DOWNLOAD,
                    disabled=not state.can_pull,
                    tooltip=f"把 {state.remote_ref} 合并进本地 {state.branch}"
                    if state.remote_ref
                    else "把远程分支合并进本地同名分支",
                    on_click=lambda _: page.run_task(vm.pull),
                ),
            ],
        )
    )


def _pull_label(state: PullState) -> str:
    if state.pulling:
        return "拉取中…"
    if state.can_pull:
        return f"拉取 {state.remote_ref}"
    return "已是最新" if state.comparison and state.comparison.in_sync else "拉取"


def _pull_hint(state: PullState) -> tuple[str, Tone]:
    """底部提示：说清"这一步现在能不能做、为什么"。纯函数，可脱离界面断言。"""
    if state.pulling:
        return ("正在把远程提交合并进本地，请稍候…", Tone.INFO)
    # 刚拉完的那条结论排在最前：浮层只活 3 秒，失败原因得在界面上留一份
    if state.result is not None:
        return (state.result.detail, state.result.tone)
    if not state.remotes:
        return ("这个仓库还没有配置远程仓库，先在「远程仓库」里添加一个", Tone.WARNING)
    if state.error:
        return (state.error, Tone.DANGER)
    if state.warning:
        return (state.warning, Tone.WARNING)

    comparison = state.comparison
    if comparison is None:
        return ("选择项目后会自动抓取远程，并对照两边最新的提交", Tone.NEUTRAL)
    if comparison.error:
        return (comparison.error, Tone.WARNING)
    if not comparison.remote_exists:
        return (
            f"{comparison.remote} 上没有 {comparison.branch} 分支，没有可拉取的内容",
            Tone.WARNING,
        )
    # 先回答"要不要拉"：已经一致时，工作区脏不脏都不影响结论，
    # 把未提交改动摆在前头会让人以为拉不动是因为它。
    if not comparison.behind and not comparison.diverged:
        return (f"本地与 {comparison.remote_ref} 已经一致，无需拉取", Tone.SUCCESS)
    if state.status.changes:
        return (
            f"工作区还有 {len(state.status.changes)} 个未提交的改动，拉取可能被 git 拒绝",
            Tone.WARNING,
        )
    if comparison.diverged:
        return (
            f"本地与远程各有新提交（本地 {comparison.ahead} / 远程 {comparison.behind}），"
            "拉取会生成一次合并提交",
            Tone.WARNING,
        )
    return (
        f"远程有 {comparison.behind} 条新提交，将合并进本地 {comparison.branch}",
        Tone.INFO,
    )
