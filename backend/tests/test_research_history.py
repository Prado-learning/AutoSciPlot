import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.infra.state.sqlite import Store
from app.main import create_app
from app.models.research import Budget


@pytest.fixture
def history(tmp_path, monkeypatch):
    db_path = tmp_path / "history.sqlite3"
    monkeypatch.setattr(settings, "research_db_path", db_path)
    with TestClient(create_app()) as client:
        yield Store(db_path), client


def enqueue(store, task):
    return store.enqueue(task, "stepfun", Budget().model_dump(), {"plan": None})


def history_url(run):
    return f"/api/research/runs/{run['id']}/history"


def test_augments_legacy_db_without_changing_existing_runs(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    store = Store(path)
    run = enqueue(store, "从旧数据库恢复的研究任务")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TABLE research_run_history")

    with ThreadPoolExecutor(max_workers=2) as pool:
        readers = list(pool.map(Store, [path, path]))
        pending = pool.submit(readers[0].update_history, run["id"], {"title": "已有任务"})
        pin = pool.submit(readers[1].update_history, run["id"], {"pinned": True})
        pending.result()
        pin.result()

    upgraded = readers[0].get(run["id"])
    assert upgraded == {**run, "title": "已有任务", "pinned": True}


def test_history_renames_and_orders_pins_before_applying_limit(history):
    store, client = history
    first = enqueue(store, "第一条完整研究任务原文")
    second = enqueue(store, "第二条完整研究任务原文")
    newest = enqueue(store, "第三条完整研究任务原文")
    with closing(sqlite3.connect(store.path)) as db, db:
        db.executemany(
            "UPDATE research_runs SET created_at = ? WHERE id = ?",
            [(index, run["id"]) for index, run in enumerate([first, second, newest], start=1)],
        )

    path = "/api/research/runs"
    defaults = client.get(path).json()
    assert [item["id"] for item in defaults] == [newest["id"], second["id"], first["id"]]
    assert all(item["title"] is None and not item["pinned"] for item in defaults)

    edited = client.patch(history_url(first), json={"title": "  重点研究  "}).json()
    assert edited["title"] == "重点研究"
    assert edited["task"] == first["task"]
    assert edited["updated_at"] == first["updated_at"]
    assert client.patch(history_url(first), json={"pinned": True}).json()["title"] == "重点研究"
    assert client.patch(history_url(second), json={"pinned": True}).json()["pinned"] is True
    pinned = client.get(path, params={"limit": 2}).json()
    assert [item["id"] for item in pinned] == [second["id"], first["id"]]

    reset = client.patch(history_url(first), json={"title": None, "pinned": False}).json()
    assert reset["title"] is None and reset["pinned"] is False
    assert [item["id"] for item in client.get(path).json()] == [
        second["id"], newest["id"], first["id"]
    ]


@pytest.mark.parametrize("patch", [{}, {"title": "  "}, {"title": "字" * 121}, {"pinned": 1}])
def test_history_patch_rejects_invalid_metadata(history, patch):
    store, client = history
    run = enqueue(store, "验证修改历史任务时的字段")
    assert client.patch(history_url(run), json=patch).status_code == 422
    assert store.get(run["id"]) == run


def test_history_delete_hides_entry_while_retaining_worker_and_report(history):
    store, client = history
    run = enqueue(store, "删除历史条目后继续执行")
    path = history_url(run)
    assert client.patch(path, json={"pinned": True}).status_code == 200
    deleted = client.delete(path)
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.delete(path).status_code == 204
    assert client.delete("/api/research/runs/missing/history").status_code == 404
    assert client.patch(path, json={"title": "不可修改的隐藏项"}).status_code == 404
    assert client.get("/api/research/runs").json() == []
    assert store.get(run["id"])["updated_at"] == run["updated_at"]

    lease = store.claim("test-worker")
    assert lease is not None and lease.run_id == run["id"]
    store.finish(lease, "succeeded", {}, {}, report="## 结论\n保存的研究成果。")
    detail = f"/api/research/runs/{run['id']}"
    assert client.get(detail).json()["status"] == "succeeded"
    assert "保存的研究成果" in client.get(f"{detail}/report").text
    assert client.get("/api/research/runs").json() == []
