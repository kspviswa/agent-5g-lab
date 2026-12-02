import json
from typing import Any

from shared.lab5g.db import LockedConnection
from shared.lab5g.logging import get_logger
from shared.lab5g.timeutil import utc_now

_log = get_logger("events")
_db: LockedConnection | None = None


def _conn() -> LockedConnection:
    global _db
    if _db is None:
        _db = LockedConnection("events.sqlite")
        _db.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lab_id TEXT,
                session_id TEXT,
                task_id TEXT,
                agent_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                topic TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_lab ON events(lab_id, id);
            CREATE INDEX IF NOT EXISTS idx_events_topic ON events(topic, id);
            """
        )
    return _db


def reset_for_tests() -> None:
    global _db
    if _db is not None:
        _db.close()
        _db = None


def publish(
    *,
    agent_id: str,
    event_type: str,
    topic: str,
    status: str,
    lab_id: str | None = None,
    session_id: str | None = None,
    task_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body = payload or {}
    timestamp = utc_now()
    cur = _conn().execute(
        """
        INSERT INTO events (
            lab_id, session_id, task_id, agent_id, event_type, topic,
            timestamp, status, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            lab_id,
            session_id,
            task_id,
            agent_id,
            event_type,
            topic,
            timestamp,
            status,
            json.dumps(body),
        ),
    )
    event = {
        "id": cur.lastrowid,
        "lab_id": lab_id,
        "session_id": session_id,
        "task_id": task_id,
        "agent_id": agent_id,
        "event_type": event_type,
        "topic": topic,
        "timestamp": timestamp,
        "status": status,
        "payload": body,
    }
    _log.info(
        "event published",
        extra={"extra_fields": {"topic": topic, "lab_id": lab_id, "status": status}},
    )
    return event


def list_events(
    *,
    lab_id: str | None = None,
    after_id: int = 0,
    topic_prefix: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM events WHERE id > ?"
    params: list[Any] = [after_id]
    if lab_id is not None:
        sql += " AND lab_id = ?"
        params.append(lab_id)
    if topic_prefix is not None:
        sql += " AND topic LIKE ?"
        params.append(topic_prefix + "%")
    sql += " ORDER BY id ASC LIMIT ?"
    params.append(limit)
    rows = _conn().execute(sql, params).fetchall()
    events = []
    for row in rows:
        item = dict(row)
        item["payload"] = json.loads(item.pop("payload_json"))
        events.append(item)
    return events
