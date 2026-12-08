"""项目台账：一次仓库探测什么时候才算"更新"。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from cs_pm.infra.persistence.database import Database
from cs_pm.infra.persistence.entities import ProjectEntity
from cs_pm.infra.persistence.project_store import SqlProjectRepository
from cs_pm.models.dtos import Change, GitStatus
from cs_pm.models.enums import Permission

_OLD = datetime(2020, 1, 1, 9, 30)


def _repository(tmp_path: Path) -> tuple[Database, SqlProjectRepository]:
    database = Database(tmp_path / "app.db")
    database.initialize()
    return database, SqlProjectRepository(database)


def _add(database: Database, repo: SqlProjectRepository, name: str) -> int:
    """造一条带旧时间戳的记录，避免与测试的当前时间混淆。"""
    project = repo.create(name=name, local_path=f"/tmp/{name}", permission=Permission.PRIVATE)
    with database.session() as session:
        entity = session.get(ProjectEntity, project.id)
        assert entity is not None
        entity.updated_at = _OLD
        session.add(entity)
    return project.id


def test_unchanged_probe_keeps_updated_at(tmp_path: Path) -> None:
    database, repo = _repository(tmp_path)
    project_id = _add(database, repo, "demo")

    saved = repo.save_status(project_id, GitStatus())

    assert saved is not None
    assert saved.updated_at == _OLD
    assert repo.get(project_id).updated_at == _OLD


def test_changed_probe_refreshes_updated_at(tmp_path: Path) -> None:
    database, repo = _repository(tmp_path)
    project_id = _add(database, repo, "demo")

    saved = repo.save_status(
        project_id,
        GitStatus(
            has_local_changes=True,
            branch="main",
            changes=(Change(code=" M", path="app.py"),),
        ),
    )

    assert saved is not None
    assert saved.updated_at > _OLD
    assert saved.changed_files == 1
    assert saved.branch == "main"


def test_batch_probe_only_touches_changed_projects(tmp_path: Path) -> None:
    database, repo = _repository(tmp_path)
    quiet = _add(database, repo, "quiet")
    dirty = _add(database, repo, "dirty")

    saved = repo.save_statuses(
        [
            (quiet, GitStatus()),
            (dirty, GitStatus(has_local_changes=True, changes=(Change("??", "new.py"),))),
        ]
    )

    assert saved[0].updated_at == _OLD
    assert saved[1].updated_at > _OLD
    assert saved[0].changed_files == 0
    assert saved[1].changed_files == 1
