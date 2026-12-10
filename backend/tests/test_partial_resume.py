import sqlite3
from contextlib import closing

import pytest

from app.infra.state.sqlite import BudgetExceeded, Store


def _finish_partial(store: Store, budget: dict | None = None) -> dict:
    run = store.enqueue(
        "Compare agent architectures",
        "demo",
        {"max_steps": 10, "max_model_calls": 10, "max_tool_calls": 10, "wall_seconds": 60}
        | (budget or {}),
    )
    lease = store.claim("worker-a")
    assert lease is not None
    action = store.stage(lease, "decide", {}, charge_decision=True)
    store.begin(lease, action["id"], "model")
    store.commit(
        lease,
        action["id"],
        {
            "findings": [{"id": "finding-a", "value": "Persist this evidence"}],
            "plan": {"version": 2},
            "reason": "Evidence gap",
            "repair": "Previous repair",
            "stalled": 8,
        },
        {"type": "run.partial"},
        status="partial",
        report="# Original partial report",
    )
    partial = store.get(run["id"])
    assert partial is not None
    return partial


def test_continued_run_preserves_checkpoint_and_replaces_visible_report(tmp_path):
    store = Store(tmp_path / "research.sqlite3")
    before = _finish_partial(store)
    run_id = before["id"]
    assert store.report(run_id) == "# Original partial report"
    guidance = {"prefer": "Find evidence for the uncovered criterion"}

    resumed = store.requeue_partial(run_id, guidance)

    assert resumed is not None
    for field in ("id", "task", "profile_id", "usage", "budget", "created_at", "deadline_at"):
        assert resumed[field] == before[field]
    assert resumed["status"] == "queued"
    assert resumed["checkpoint"] == {
        "findings": before["checkpoint"]["findings"],
        "plan": before["checkpoint"]["plan"],
        "stalled": 0,
        "recovery_guidance": guidance,
    }
    assert not resumed["report_available"]
    assert store.report(run_id) is None
    with closing(sqlite3.connect(store.path)) as db:
        body = db.execute(
            "SELECT body FROM research_reports WHERE run_id = ?", (run_id,)
        ).fetchone()
    assert body == ("# Original partial report",)
    event = store.events(run_id)[-1]
    assert event["type"] == "run.continued"
    assert event["previous_reason"] == "Evidence gap"
    assert event["guidance"] == guidance

    lease = store.claim("worker-b")
    assert lease is not None and lease.run_id == run_id and lease.epoch == 2
    store.finish(
        lease, "succeeded", resumed["checkpoint"], {"type": "run.succeeded"}, "# Updated report"
    )
    assert store.report(run_id) == "# Updated report"


@pytest.mark.parametrize("limit", ["max_steps", "max_model_calls"])
def test_continuation_does_not_reset_exhausted_budgets(tmp_path, limit):
    store = Store(tmp_path / "research.sqlite3")
    partial = _finish_partial(store, {limit: 1})

    with pytest.raises(BudgetExceeded, match=limit):
        store.requeue_partial(partial["id"], {})

    assert store.get(partial["id"]) == partial
    assert store.report(partial["id"]) == "# Original partial report"


def test_continuation_requires_partial_with_remaining_time(tmp_path, monkeypatch):
    store = Store(tmp_path / "research.sqlite3")
    partial = _finish_partial(store)
    assert store.requeue_partial("missing", {}) is None

    monkeypatch.setattr("app.infra.state.sqlite.time.time", lambda: partial["deadline_at"])
    with pytest.raises(BudgetExceeded, match="wall_timeout"):
        store.requeue_partial(partial["id"], {})

    queued = store.enqueue("Another task", "demo", partial["budget"])
    with pytest.raises(ValueError, match="partial"):
        store.requeue_partial(queued["id"], {})
