import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

Data = dict[str, Any]

_TERMINAL = {"succeeded", "partial", "failed"}
_CHANNELS = {"model": ("model_calls", "max_model_calls"), "tool": ("tool_calls", "max_tool_calls")}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_runs (
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    status TEXT NOT NULL,
    budget TEXT NOT NULL,
    steps INTEGER NOT NULL DEFAULT 0,
    model_calls INTEGER NOT NULL DEFAULT 0,
    tool_calls INTEGER NOT NULL DEFAULT 0,
    checkpoint TEXT NOT NULL DEFAULT '{}',
    pending_id TEXT,
    deadline_at REAL NOT NULL,
    retry_at REAL,
    lease_owner TEXT,
    lease_epoch INTEGER NOT NULL DEFAULT 0,
    lease_until REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    report_available INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS research_runs_queue
ON research_runs(status, retry_at, lease_until, created_at);

CREATE TABLE IF NOT EXISTS research_actions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES research_runs(id),
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    in_flight INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS research_events (
    run_id TEXT NOT NULL REFERENCES research_runs(id),
    seq INTEGER NOT NULL,
    created_at REAL NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS research_reports (
    run_id TEXT PRIMARY KEY REFERENCES research_runs(id),
    body TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_run_history (
    run_id TEXT PRIMARY KEY REFERENCES research_runs(id),
    title TEXT,
    pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    hidden_at REAL
);
"""

_SELECT_RUN = """
SELECT r.*, a.kind AS pending_kind, a.payload AS pending_payload,
       a.attempts AS pending_attempts, h.title, h.pinned
FROM research_runs AS r
LEFT JOIN research_actions AS a ON r.pending_id = a.id
LEFT JOIN research_run_history AS h ON r.id = h.run_id
"""

_SELECT_RUN_SUMMARY = """
SELECT r.id, r.task, r.profile_id, r.status, r.budget,
       r.steps, r.model_calls, r.tool_calls,
       r.deadline_at, r.retry_at, r.created_at, r.updated_at, r.report_available,
       json_extract(r.checkpoint, '$.reason') AS reason, h.title, h.pinned
FROM research_runs AS r
LEFT JOIN research_run_history AS h ON r.id = h.run_id
"""


class LeaseLost(RuntimeError):
    """Only the current worker may change a claimed run."""


class BudgetExceeded(RuntimeError):
    """An action would exceed the original run's budget."""


@dataclass(frozen=True)
class Lease:
    run_id: str
    owner: str
    epoch: int


def _json(data: Data) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False)


def _run(row: sqlite3.Row) -> Data:
    pending = None
    if row["pending_id"] is not None:
        pending = {
            "id": row["pending_id"],
            "kind": row["pending_kind"],
            "payload": json.loads(row["pending_payload"]),
            "attempts": row["pending_attempts"],
        }
    return {
        "id": row["id"],
        "task": row["task"],
        "title": row["title"],
        "pinned": bool(row["pinned"]),
        "profile_id": row["profile_id"],
        "status": row["status"],
        "budget": json.loads(row["budget"]),
        "usage": {name: row[name] for name in ("steps", "model_calls", "tool_calls")},
        "checkpoint": json.loads(row["checkpoint"]),
        "pending": pending,
        "deadline_at": row["deadline_at"],
        "retry_at": row["retry_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "report_available": bool(row["report_available"]),
    }


def _run_summary(row: sqlite3.Row) -> Data:
    return {
        "id": row["id"],
        "task": row["task"],
        "title": row["title"],
        "pinned": bool(row["pinned"]),
        "profile_id": row["profile_id"],
        "status": row["status"],
        "budget": json.loads(row["budget"]),
        "usage": {name: row[name] for name in ("steps", "model_calls", "tool_calls")},
        "deadline_at": row["deadline_at"],
        "retry_at": row["retry_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "report_available": bool(row["report_available"]),
        "reason": row["reason"],
    }


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def enqueue(
        self,
        task: str,
        profile_id: str,
        budget: Data,
        checkpoint: Data | None = None,
        *,
        initial_model_calls: int = 0,
    ) -> Data:
        run_id = uuid4().hex
        now = time.time()
        with self._write() as db:
            db.execute(
                """INSERT INTO research_runs
                   (id, task, profile_id, status, budget, deadline_at, created_at, updated_at,
                    checkpoint, model_calls)
                   VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    task,
                    profile_id,
                    _json(budget),
                    now + budget["wall_seconds"],
                    now,
                    now,
                    _json(checkpoint or {}),
                    initial_model_calls,
                ),
            )
            self._event(db, run_id, now, "queue", "run.queued", "任务已入队。")
            if checkpoint and checkpoint.get("attachments"):
                count = len(checkpoint["attachments"])
                self._event(
                    db,
                    run_id,
                    now,
                    "tool",
                    "attachments.prepared",
                    f"已读取并保存 {count} 份用户附件。",
                    attachment_count=count,
                    model_calls=initial_model_calls,
                )
            row = db.execute(_SELECT_RUN + " WHERE r.id = ?", (run_id,)).fetchone()
        return _run(row)

    def get(self, run_id: str) -> Data | None:
        with closing(self._connect()) as db:
            row = db.execute(_SELECT_RUN + " WHERE r.id = ?", (run_id,)).fetchone()
        return _run(row) if row is not None else None

    def list_runs(self, limit: int = 20) -> list[Data]:
        with closing(self._connect()) as db:
            rows = db.execute(
                _SELECT_RUN_SUMMARY
                + """ WHERE h.hidden_at IS NULL
                      ORDER BY COALESCE(h.pinned, 0) DESC, r.created_at DESC, r.id DESC LIMIT ?""",
                (min(max(1, limit), 100),),
            ).fetchall()
        return [_run_summary(row) for row in rows]

    def update_history(self, run_id: str, changes: Data) -> Data | None:
        with self._write() as db:
            current = db.execute(
                """SELECT h.title, h.pinned FROM research_runs AS r
                   LEFT JOIN research_run_history AS h ON r.id = h.run_id
                   WHERE r.id = ? AND h.hidden_at IS NULL""",
                (run_id,),
            ).fetchone()
            if current is None:
                return None
            title = changes.get("title", current["title"])
            pinned = changes.get("pinned", bool(current["pinned"]))
            db.execute(
                """INSERT INTO research_run_history (run_id, title, pinned) VALUES (?, ?, ?)
                   ON CONFLICT(run_id) DO UPDATE SET title = excluded.title,
                                                     pinned = excluded.pinned""",
                (run_id, title, pinned),
            )
            row = db.execute(_SELECT_RUN + " WHERE r.id = ?", (run_id,)).fetchone()
        return _run(row)

    def hide_from_history(self, run_id: str) -> bool:
        with self._write() as db:
            updated = db.execute(
                """INSERT INTO research_run_history (run_id, hidden_at)
                   SELECT id, ? FROM research_runs WHERE id = ?
                   ON CONFLICT(run_id) DO UPDATE SET
                       hidden_at = COALESCE(research_run_history.hidden_at, excluded.hidden_at)""",
                (time.time(), run_id),
            )
            return updated.rowcount == 1

    def events(self, run_id: str, after: int = 0, limit: int = 100) -> list[Data]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT seq, created_at, data FROM research_events
                   WHERE run_id = ? AND seq > ? ORDER BY seq LIMIT ?""",
                (run_id, after, min(max(1, limit), 500)),
            ).fetchall()
        return [
            {
                **json.loads(row["data"]),
                "seq": row["seq"],
                "run_id": run_id,
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def report(self, run_id: str) -> str | None:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT body FROM research_reports AS report
                   JOIN research_runs AS run ON run.id = report.run_id
                   WHERE run.id = ? AND run.report_available = 1""",
                (run_id,),
            )
            report = row.fetchone()
        return report["body"] if report is not None else None

    def requeue_partial(
        self, run_id: str, guidance: Data, *, synthesis_only: bool = False
    ) -> Data | None:
        with self._write() as db:
            now = time.time()
            run = db.execute("SELECT * FROM research_runs WHERE id = ?", (run_id,)).fetchone()
            if run is None:
                return None
            if run["status"] != "partial":
                raise ValueError("Only a partial run can be continued")
            self._check_deadline(run, now)
            budget = json.loads(run["budget"])
            counters = [_CHANNELS["model"]]
            if not synthesis_only:
                counters.append(("steps", "max_steps"))
            for counter, limit in counters:
                if run[counter] >= budget[limit]:
                    raise BudgetExceeded(limit)

            state = json.loads(run["checkpoint"])
            if synthesis_only and not state.get("sources"):
                raise ValueError("Standalone synthesis requires captured sources")
            previous_reason = state.pop("reason", None)
            state.pop("repair", None)
            state["stalled"] = 0
            state["recovery_guidance"] = guidance
            if synthesis_only:
                state["synthesis_requested"] = True
            else:
                state.pop("synthesis_requested", None)
            db.execute(
                """UPDATE research_runs SET status = 'queued', checkpoint = ?, pending_id = NULL,
                   retry_at = NULL, lease_owner = NULL, lease_until = NULL, report_available = 0,
                   updated_at = ? WHERE id = ?""",
                (_json(state), now, run_id),
            )
            self._event(
                db,
                run_id,
                now,
                "recovery",
                "run.continued",
                "已保留已有证据，使用剩余预算继续任务。",
                previous_reason=previous_reason,
                guidance=guidance,
                synthesis_only=synthesis_only,
            )
            row = db.execute(_SELECT_RUN + " WHERE r.id = ?", (run_id,)).fetchone()
        return _run(row)

    def claim(self, owner: str, ttl: float = 30) -> Lease | None:
        with self._write() as db:
            now = time.time()
            row = db.execute(
                """SELECT id, status, lease_epoch, pending_id FROM research_runs
                   AS candidate
                   WHERE (status = 'queued'
                      OR (status = 'retry_wait' AND (retry_at <= :now OR deadline_at <= :now))
                      OR (status = 'running' AND lease_until <= :now))
                     AND (deadline_at <= :now OR (
                       SELECT COUNT(*) FROM research_runs AS active
                       WHERE active.status = 'running' AND active.lease_until > :now
                         AND COALESCE(json_extract(active.checkpoint,'$.employee.id'), 'deep_researcher')
                             = COALESCE(json_extract(candidate.checkpoint,'$.employee.id'), 'deep_researcher')
                     ) < COALESCE(json_extract(candidate.checkpoint,'$.employee.max_concurrent_runs'), 1))
                   ORDER BY (deadline_at > :now), created_at, id LIMIT 1""",
                {"now": now},
            ).fetchone()
            if row is None:
                return None

            run_id = row["id"]
            epoch = row["lease_epoch"] + 1
            db.execute(
                """UPDATE research_runs SET status = 'running', lease_owner = ?,
                   lease_epoch = ?, lease_until = ?, retry_at = NULL, updated_at = ?
                   WHERE id = ?""",
                (owner, epoch, now + ttl, now, run_id),
            )
            if row["status"] == "queued":
                self._event(db, run_id, now, "queue", "run.claimed", "Worker 已领取任务。")
            else:
                self._event(db, run_id, now, "recovery", "run.resumed", "Worker 已恢复任务。")
                self._recover_attempt(db, run_id, row["pending_id"], now)
            return Lease(run_id=run_id, owner=owner, epoch=epoch)

    def renew(self, lease: Lease, ttl: float = 30) -> bool:
        with self._write() as db:
            now = time.time()
            row = db.execute(
                """UPDATE research_runs SET lease_until = ?
                   WHERE id = ? AND status = 'running' AND lease_owner = ?
                     AND lease_epoch = ? AND lease_until > ?""",
                (now + ttl, lease.run_id, lease.owner, lease.epoch, now),
            )
            return row.rowcount == 1

    def stage(self, lease: Lease, kind: str, payload: Data, charge_decision: bool = False) -> Data:
        with self._write() as db:
            now = time.time()
            run = self._leased(db, lease, now)
            self._check_deadline(run, now)
            if run["pending_id"] is not None:
                raise RuntimeError("Run already has a pending action")
            action = self._new_action(db, run, kind, payload, charge_decision)
            db.execute(
                "UPDATE research_runs SET pending_id = ?, updated_at = ? WHERE id = ?",
                (action["id"], now, lease.run_id),
            )
            return action

    def begin(self, lease: Lease, action_id: str, channel: str | None) -> int:
        if channel is not None and channel not in _CHANNELS:
            raise ValueError(f"Unknown budget channel: {channel}")
        with self._write() as db:
            now = time.time()
            run = self._leased(db, lease, now)
            action = self._pending(db, run, action_id)
            self._check_deadline(run, now)
            if action["in_flight"]:
                raise RuntimeError("Action attempt is already in flight")
            if channel is not None:
                counter, limit = _CHANNELS[channel]
                self._charge(db, run, counter, limit)

            attempt = action["attempts"] + 1
            db.execute(
                "UPDATE research_actions SET attempts = ?, in_flight = 1 WHERE id = ?",
                (attempt, action_id),
            )
            self._event(
                db,
                lease.run_id,
                now,
                channel or "decision",
                "action.started",
                "动作已开始。",
                action_id=action_id,
                attempt=attempt,
                kind=action["kind"],
            )
            return attempt

    def commit(
        self,
        lease: Lease,
        action_id: str,
        checkpoint: Data,
        event: Data,
        *,
        next_action: Data | None = None,
        status: str = "running",
        report: str | None = None,
        retry_at: float | None = None,
    ) -> None:
        with self._write() as db:
            now = time.time()
            run = self._leased(db, lease, now)
            action = self._pending(db, run, action_id)
            if status == "retry_wait":
                if retry_at is None or next_action is not None or report is not None:
                    raise ValueError("Retry requires a time and retains the current action")
                pending_id = action_id
                db.execute("UPDATE research_actions SET in_flight = 0 WHERE id = ?", (action_id,))
            else:
                if status != "running" and status not in _TERMINAL:
                    raise ValueError(f"Invalid status: {status}")
                if next_action is not None and status != "running":
                    raise ValueError("Only a running run may have a next action")
                db.execute(
                    "UPDATE research_actions SET status = 'done', in_flight = 0 WHERE id = ?",
                    (action_id,),
                )
                pending_id = None
                if next_action is not None:
                    pending = self._new_action(
                        db,
                        run,
                        next_action["kind"],
                        next_action["payload"],
                        next_action.get("charge_decision", False),
                    )
                    pending_id = pending["id"]

            self._outcome(
                db,
                run,
                now,
                checkpoint,
                status,
                pending_id,
                retry_at,
                report,
                {"action_id": action_id, "attempt": action["attempts"], **event},
            )

    def finish(
        self,
        lease: Lease,
        status: str,
        checkpoint: Data,
        event: Data,
        report: str | None = None,
    ) -> None:
        if status not in _TERMINAL:
            raise ValueError(f"Invalid terminal status: {status}")
        with self._write() as db:
            now = time.time()
            run = self._leased(db, lease, now)
            if run["pending_id"] is not None:
                db.execute(
                    "UPDATE research_actions SET status = 'closed', in_flight = 0 WHERE id = ?",
                    (run["pending_id"],),
                )
            self._outcome(db, run, now, checkpoint, status, None, None, report, event)

    @staticmethod
    def _leased(db: sqlite3.Connection, lease: Lease, now: float) -> sqlite3.Row:
        run = db.execute(
            """SELECT * FROM research_runs WHERE id = ? AND status = 'running'
               AND lease_owner = ? AND lease_epoch = ? AND lease_until > ?""",
            (lease.run_id, lease.owner, lease.epoch, now),
        ).fetchone()
        if run is None:
            raise LeaseLost(f"Worker no longer holds run {lease.run_id}")
        return run

    @staticmethod
    def _pending(db: sqlite3.Connection, run: sqlite3.Row, action_id: str) -> sqlite3.Row:
        if run["pending_id"] != action_id:
            raise RuntimeError("Action does not match the pending action")
        return db.execute("SELECT * FROM research_actions WHERE id = ?", (action_id,)).fetchone()

    @staticmethod
    def _check_deadline(run: sqlite3.Row, now: float) -> None:
        if now >= run["deadline_at"]:
            raise BudgetExceeded("wall_timeout")

    @staticmethod
    def _charge(db: sqlite3.Connection, run: sqlite3.Row, counter: str, limit: str) -> None:
        if run[counter] >= json.loads(run["budget"])[limit]:
            raise BudgetExceeded(limit)
        # The only column names are selected from the internal budget counters.
        db.execute(f"UPDATE research_runs SET {counter} = {counter} + 1 WHERE id = ?", (run["id"],))

    def _new_action(
        self,
        db: sqlite3.Connection,
        run: sqlite3.Row,
        kind: str,
        payload: Data,
        charge_decision: bool,
    ) -> Data:
        if charge_decision:
            self._charge(db, run, "steps", "max_steps")
        action_id = uuid4().hex
        db.execute(
            "INSERT INTO research_actions (id, run_id, kind, payload) VALUES (?, ?, ?, ?)",
            (action_id, run["id"], kind, _json(payload)),
        )
        return {"id": action_id, "kind": kind, "payload": payload, "attempts": 0}

    def _recover_attempt(
        self,
        db: sqlite3.Connection,
        run_id: str,
        action_id: str | None,
        now: float,
    ) -> None:
        row = db.execute(
            "SELECT attempts FROM research_actions WHERE id = ? AND in_flight = 1",
            (action_id,),
        ).fetchone()
        if row is not None:
            db.execute("UPDATE research_actions SET in_flight = 0 WHERE id = ?", (action_id,))
            self._event(
                db,
                run_id,
                now,
                "recovery",
                "action.unknown",
                "上次尝试已计入预算，结果未知。",
                action_id=action_id,
                attempt=row["attempts"],
            )

    def _outcome(
        self,
        db: sqlite3.Connection,
        run: sqlite3.Row,
        now: float,
        checkpoint: Data,
        status: str,
        pending_id: str | None,
        retry_at: float | None,
        report: str | None,
        event: Data,
    ) -> None:
        run_id = run["id"]
        if report is not None:
            if status not in _TERMINAL:
                raise ValueError("Only a terminal run can store a report")
            db.execute(
                """INSERT INTO research_reports (run_id, body) VALUES (?, ?)
                   ON CONFLICT(run_id) DO UPDATE SET body = excluded.body""",
                (run_id, report),
            )
        db.execute(
            """UPDATE research_runs SET status = ?, checkpoint = ?, pending_id = ?, retry_at = ?,
                updated_at = ?, report_available = ?, lease_owner = ?, lease_until = ?
                WHERE id = ?""",
            (
                status,
                _json(checkpoint),
                pending_id,
                retry_at,
                now,
                int(report is not None),
                run["lease_owner"] if status == "running" else None,
                run["lease_until"] if status == "running" else None,
                run_id,
            ),
        )
        defaults = {"stage": "decision", "type": "action.finished", "message": "动作已提交。"}
        self._append_event(db, run_id, now, {**defaults, **event})

    def _event(
        self,
        db: sqlite3.Connection,
        run_id: str,
        now: float,
        stage: str,
        event_type: str,
        message: str,
        **details: Any,
    ) -> None:
        self._append_event(
            db,
            run_id,
            now,
            {"stage": stage, "type": event_type, "message": message, **details},
        )

    @staticmethod
    def _append_event(db: sqlite3.Connection, run_id: str, now: float, event: Data) -> None:
        db.execute(
            """INSERT INTO research_events (run_id, seq, created_at, data)
               SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ? FROM research_events WHERE run_id = ?""",
            (run_id, now, _json(event), run_id),
        )
