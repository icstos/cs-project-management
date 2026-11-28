"""视图模型通知与 UI 会话生命周期的解耦。

FletApp 重连或用户关掉页签会销毁子会话，而后台任务（提交、探测仓库）可能还在跑。
此时视图模型若照常通知订阅者，失效组件在取 ``Page.session`` 时会抛异常，
打断任务的正常收尾。这里锁定"通知失败不能影响状态更新"这一条边界。
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from cs_pm.models.dtos import Change, CommitOutcome, GitStatus, Project
from cs_pm.viewmodel.base import ViewModel
from cs_pm.viewmodel.commit_vm import CommitState, CommitViewModel


def stale_subscriber(_sender, _field) -> None:
    """模拟会话已回收的组件订阅。"""
    raise RuntimeError("An attempt to fetch destroyed session.")


def test_update_survives_destroyed_session_subscriber() -> None:
    vm = ViewModel(CommitState())
    vm.subscribe(stale_subscriber)

    vm.update(message="提交说明")
    vm.notify("提交完成")

    # 通知被吞掉，但业务状态照常落地，后台任务可以继续执行。
    assert vm.state.message == "提交说明"


def test_unrelated_subscriber_error_still_propagates() -> None:
    vm = ViewModel(CommitState())

    def broken(_sender, _field) -> None:
        raise RuntimeError("订阅者自己坏了")

    vm.subscribe(broken)

    with pytest.raises(RuntimeError, match="订阅者自己坏了"):
        vm.update(message="x")


class FakeCommitService:
    """足够让 ``submit()`` 走完的提交服务。"""

    async def preview(self, project_id: int) -> GitStatus:
        return GitStatus(changes=(Change("M ", "main.py"),), has_local_changes=True)

    async def commit(
        self, project_id: int, message: str, *, push: bool = True
    ) -> CommitOutcome:
        return CommitOutcome(committed=True, pushed=False, detail="提交成功")


def test_submit_finishes_after_ui_session_is_gone() -> None:
    """复现报错栈的场景：提交完成后更新状态，会话已经不在了。"""
    now = datetime.now()
    project = Project(
        id=1, name="demo", local_path="/tmp/demo", created_at=now, updated_at=now
    )
    vm = CommitViewModel(FakeCommitService())
    vm.sync(projects=(project,))
    vm.set_message("提交说明")
    vm.subscribe(stale_subscriber)

    asyncio.run(vm.submit())

    assert vm.state.committing is False
    assert vm.state.result is not None
    assert vm.state.result.detail == "提交成功"
