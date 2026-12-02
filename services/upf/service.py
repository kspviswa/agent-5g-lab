"""UPF session and counter skill. No packet forwarding."""

from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field

from shared.lab5g.db import LockedConnection
from shared.lab5g.events import publish
from shared.lab5g.http import INTERNAL_HEADERS, request_json, service_urls
from shared.lab5g.rbac import require
from shared.lab5g.web import fail, instrument

_store: "UpfStore | None" = None
INSTANCE_ID = "upf-1"


class UpfStore:
    def __init__(self) -> None:
        self.db = LockedConnection("upf.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                lab_id TEXT NOT NULL,
                ue_id TEXT NOT NULL,
                ue_ip TEXT NOT NULL,
                dnn TEXT NOT NULL,
                state TEXT NOT NULL,
                forwarding TEXT NOT NULL,
                uplink_packets INTEGER NOT NULL DEFAULT 0,
                downlink_packets INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS health (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                health TEXT NOT NULL
            );
            INSERT OR IGNORE INTO health(id, health) VALUES (1, 'HEALTHY');
            """
        )

    def close(self) -> None:
        self.db.close()

    def health(self) -> str:
        row = self.db.execute("SELECT health FROM health WHERE id = 1").fetchone()
        return str(row["health"])

    def set_health(self, health: str) -> str:
        self.db.execute("UPDATE health SET health = ? WHERE id = 1", (health,))
        return health

    def get(self, session_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def list_sessions(self, lab_id: str | None) -> list[dict[str, Any]]:
        if lab_id:
            rows = self.db.execute(
                "SELECT * FROM sessions WHERE lab_id = ? ORDER BY session_id", (lab_id,)
            )
        else:
            rows = self.db.execute("SELECT * FROM sessions ORDER BY session_id")
        return [dict(row) for row in rows.fetchall()]

    def save(self, session: dict[str, Any]) -> dict[str, Any]:
        self.db.execute(
            """
            INSERT INTO sessions (
                session_id, lab_id, ue_id, ue_ip, dnn, state, forwarding,
                uplink_packets, downlink_packets
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                state=excluded.state,
                forwarding=excluded.forwarding,
                uplink_packets=excluded.uplink_packets,
                downlink_packets=excluded.downlink_packets
            """,
            (
                session["session_id"],
                session["lab_id"],
                session["ue_id"],
                session["ue_ip"],
                session["dnn"],
                session["state"],
                session["forwarding"],
                session.get("uplink_packets", 0),
                session.get("downlink_packets", 0),
            ),
        )
        saved = self.get(session["session_id"])
        assert saved is not None
        return saved

    def delete(self, session_id: str) -> dict[str, Any] | None:
        current = self.get(session_id)
        if current is None:
            return None
        self.db.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
        return current


def store() -> UpfStore:
    global _store
    if _store is None:
        _store = UpfStore()
    return _store


def reset_for_tests() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


class CreateSession(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    session_id: str = Field(alias="sessionId")
    lab_id: str = Field(alias="labId")
    ue_id: str = Field(alias="ueId")
    ue_ip: str = Field(alias="ueIp")
    dnn: str
    task_id: str | None = Field(default=None, alias="taskId")


class PacketRequest(BaseModel):
    direction: str = "uplink"
    count: int = 1


class FaultBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    fault: str
    lab_id: str | None = Field(default=None, alias="labId")


def _sync_nrf(health: str, lab_id: str | None) -> None:
    urls = service_urls()
    status = "REGISTERED" if health == "HEALTHY" else "SUSPENDED"
    request_json(
        "PATCH",
        f"{urls['nrf']}/nf-instances/{INSTANCE_ID}",
        json_body={"health": health, "status": status, "lab_id": lab_id},
        headers=INTERNAL_HEADERS,
    )


def create_session(body: CreateSession) -> Any:
    db = store()
    if not body.session_id or not body.ue_id or not body.ue_ip or not body.dnn or not body.lab_id:
        publish(
            agent_id="upf",
            event_type="session-failed",
            topic="upf/session-failed",
            status="FAILED",
            lab_id=body.lab_id,
            payload={"cause": "INVALID_REQUEST"},
        )
        return fail(400, "INVALID_REQUEST", "session_id, lab_id, ue_id, ue_ip, and dnn are required")
    existing = db.get(body.session_id)
    if existing and existing["state"] == "ACTIVE":
        return existing
    health = db.health()
    if health != "HEALTHY":
        publish(
            agent_id="upf",
            event_type="session-failed",
            topic="upf/session-failed",
            status="FAILED",
            lab_id=body.lab_id,
            task_id=body.task_id,
            payload={"session_id": body.session_id, "cause": "UPF_UNHEALTHY"},
        )
        return fail(503, "UPF_UNHEALTHY", "UPF is not healthy")
    saved = db.save(
        {
            "session_id": body.session_id,
            "lab_id": body.lab_id,
            "ue_id": body.ue_id,
            "ue_ip": body.ue_ip,
            "dnn": body.dnn,
            "state": "ACTIVE",
            "forwarding": "INSTALLED",
            "uplink_packets": 0,
            "downlink_packets": 0,
        }
    )
    publish(
        agent_id="upf",
        event_type="session-active",
        topic="upf/session-active",
        status="ACTIVE",
        lab_id=body.lab_id,
        task_id=body.task_id,
        payload=saved,
    )
    return saved


def send_test_packet(session_id: str, body: PacketRequest) -> Any:
    db = store()
    session = db.get(session_id)
    if session is None:
        return fail(404, "SESSION_NOT_FOUND", f"No session {session_id}")
    if session["state"] != "ACTIVE":
        return fail(409, "SESSION_INACTIVE", "Test packet requires an ACTIVE session")
    if db.health() != "HEALTHY":
        return fail(503, "UPF_UNHEALTHY", "UPF is not healthy")
    if body.direction not in {"uplink", "downlink"} or body.count < 1:
        return fail(400, "INVALID_REQUEST", "direction must be uplink or downlink and count >= 1")
    if body.direction == "uplink":
        session["uplink_packets"] += body.count
    else:
        session["downlink_packets"] += body.count
    saved = db.save(session)
    return {"accepted": True, **saved}


def create_app() -> FastAPI:
    app = FastAPI(title="UPF Agent", version="0.1.0")
    instrument(app, "upf")

    @app.post("/upf/sessions")
    def post_session(body: CreateSession, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return create_session(body)

    @app.get("/upf/sessions/{session_id}")
    def get_session(session_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        row = store().get(session_id)
        if row is None:
            return fail(404, "SESSION_NOT_FOUND", f"No session {session_id}")
        return row

    @app.get("/upf/sessions")
    def list_sessions(lab_id: str | None = None, identity: str = Depends(require("read"))) -> Any:
        del identity
        items = store().list_sessions(lab_id)
        return {"items": items, "count": len(items)}

    @app.delete("/upf/sessions/{session_id}")
    def delete_session(session_id: str, identity: str = Depends(require("operate"))) -> Any:
        del identity
        row = store().delete(session_id)
        if row is None:
            return fail(404, "SESSION_NOT_FOUND", f"No session {session_id}")
        publish(
            agent_id="upf",
            event_type="session-released",
            topic="upf/session-released",
            status="RELEASED",
            lab_id=row["lab_id"],
            payload=row,
        )
        return {"deleted": session_id}

    @app.post("/upf/sessions/{session_id}/test-packet")
    def test_packet(
        session_id: str, body: PacketRequest, identity: str = Depends(require("operate"))
    ) -> Any:
        del identity
        return send_test_packet(session_id, body)

    @app.get("/upf/kpis")
    def kpis(lab_id: str | None = None, identity: str = Depends(require("read"))) -> Any:
        del identity
        items = store().list_sessions(lab_id)
        active = [item for item in items if item["state"] == "ACTIVE"]
        return {
            "health": store().health(),
            "active_sessions": len(active),
            "uplink_packets": sum(item["uplink_packets"] for item in items),
            "downlink_packets": sum(item["downlink_packets"] for item in items),
        }

    @app.post("/upf/admin/inject-fault")
    def inject(body: FaultBody, identity: str = Depends(require("inject"))) -> Any:
        del identity
        mapping = {"none": "HEALTHY", "unhealthy": "UNHEALTHY", "down": "DOWN"}
        if body.fault not in mapping:
            return fail(400, "INVALID_REQUEST", "fault must be none, unhealthy, or down")
        health = mapping[body.fault]
        store().set_health(health)
        _sync_nrf(health, body.lab_id)
        publish(
            agent_id="upf",
            event_type="health-changed",
            topic="upf/health-changed",
            status=health,
            lab_id=body.lab_id,
            payload={"fault": body.fault, "health": health},
        )
        return {"fault": body.fault, "health": health}

    return app
