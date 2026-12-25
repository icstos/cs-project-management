"""提交视图模型契约：换项目只改选中项，探测由视图 effect 接续（一处入口只探测一次）。"""

from __future__ import annotations

import asyncio
import inspect
from datetime import datetime

from cs_pm.models.dtos import Change, GitStatus, Project
from cs_pm.viewmodel.commit_vm import CommitViewModel


class FakeCommitService:
    """只记录 ``preview`` 调用次数：choose 自己不该触发探测。"""

    def __init__(self) -> None:
        self.previewed: list[int] = []

    async def preview(self, project_id: int) -> GitStatus:
        self.previewed.append(project_id)
        return GitStatus(changes=(Change("M ", "main.py"),), has_local_changes=True)


def project(project_id: int) -> Project:
    now = datetime.now()
    return Project(
        id=project_id,
        name=f"demo-{project_id}",
        local_path=f"/tmp/demo-{project_id}",
        created_at=now,
        updated_at=now,
        branch="main",
    )


def test_choose_is_sync_and_only_changes_selection() -> None:
    service = FakeCommitService()
    vm = CommitViewModel(service)  # type: ignore[arg-type]
    vm.sync(projects=(project(1), project(2)))

    assert not inspect.iscoroutinefunction(CommitViewModel.choose)

    vm.choose(project(2))

    assert vm.state.selected_id == 2
    assert vm.state.preview is None
    assert service.previewed == []


def test_load_preview_probes_selected_project() -> None:
    service = FakeCommitService()
    vm = CommitViewModel(service)  # type: ignore[arg-type]
    vm.sync(projects=(project(1),))
    asyncio.run(vm.load_preview())

    assert service.previewed == [1]
    assert vm.state.loading_preview is False
    assert vm.state.change_count == 1