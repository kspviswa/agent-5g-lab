"""SMF PDU-session skill. Talks to AMF, NRF, and UPF over HTTP."""

from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field

from shared.lab5g.db import LockedConnection
from shared.lab5g.events import publish
from shared.lab5g.http import INTERNAL_HEADERS, request_json, service_urls
from shared.lab5g.ids import new_id
from shared.lab5g.rbac import require
from shared.lab5g.timeutil import utc_now
from shared.lab5g.web import fail, instrument

_store: "SmfStore | None" = None
ALLOWED_DNN = "internet"
ALLOWED_SLICE = "1-000001"
POOL_START = 2
POOL_END = 254


class SmfStore:
    def __init__(self) -> None:
        self.db = LockedConnection("smf.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                lab_id TEXT NOT NULL,
                ue_id TEXT NOT NULL,
                dnn TEXT NOT NULL,
                slice TEXT NOT NULL,
                upf_instance_id TEXT,
                ue_ip TEXT,
                state TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ips (
                ip TEXT PRIMARY KEY,
                session_id TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS counters (
                lab_id TEXT PRIMARY KEY,
                attempts INTEGER NOT NULL DEFAULT 0,
                successes INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS faults (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                fault TEXT NOT NULL
            );
            """
        )

    def close(self) -> None:
        self.db.close()

    def fault(self) -> str:
        row = self.db.execute("SELECT fault FROM faults WHERE id = 1").fetchone()
        return str(row["fault"]) if row else "none"

    def set_fault(self, fault: str) -> None:
        self.db.execute(
            "INSERT INTO faults(id, fault) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET fault = excluded.fault",
            (fault,),
        )

    def bump(self, lab_id: str, *, success: bool) -> None:
        self.db.execute(
            "INSERT INTO counters(lab_id) VALUES (?) ON CONFLICT(lab_id) DO NOTHING", (lab_id,)
        )
        column = "successes" if success else "failures"
        self.db.execute(
            f"UPDATE counters SET attempts = attempts + 1, {column} = {column} + 1 WHERE lab_id = ?",
            (lab_id,),
        )

    def active_for_ue(self, lab_id: str, ue_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            """
            SELECT * FROM sessions
            WHERE lab_id = ? AND ue_id = ? AND state = 'ACTIVE'
            ORDER BY created_at DESC LIMIT 1
            """,
            (lab_id, ue_id),
        ).fetchone()
        return dict(row) if row else None

    def get(self, session_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def list_sessions(self, lab_id: str | None) -> list[dict[str, Any]]:
        if lab_id:
            rows = self.db.execute(
                "SELECT * FROM sessions WHERE lab_id = ? ORDER BY created_at", (lab_id,)
            )
        else:
            rows = self.db.execute("SELECT * FROM sessions ORDER BY created_at")
        return [dict(row) for row in rows.fetchall()]

    def allocate_ip(self, session_id: str) -> str | None:
        used = {
            row["ip"]
            for row in self.db.execute("SELECT ip FROM ips").fetchall()
        }
        for host in range(POOL_START, POOL_END + 1):
            ip = f"10.45.0.{host}"
            if ip not in used:
                self.db.execute("INSERT INTO ips(ip, session_id) VALUES (?, ?)", (ip, session_id))
                return ip
        return None

    def release_ip(self, session_id: str) -> None:
        self.db.execute("DELETE FROM ips WHERE session_id = ?", (session_id,))

    def save(self, session: dict[str, Any]) -> dict[str, Any]:
        self.db.execute(
            """
            INSERT INTO sessions (
                session_id, lab_id, ue_id, dnn, slice, upf_instance_id, ue_ip, state, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                state=excluded.state,
                upf_instance_id=excluded.upf_instance_id,
                ue_ip=excluded.ue_ip
            """,
            (
                session["session_id"],
                session["lab_id"],
                session["ue_id"],
                session["dnn"],
                session["slice"],
                session.get("upf_instance_id"),
                session.get("ue_ip"),
                session["state"],
                session["created_at"],
            ),
        )
        saved = self.get(session["session_id"])
        assert saved is not None
        return saved

    def kpis(self, lab_id: str) -> dict[str, Any]:
        self.db.execute(
            "INSERT INTO counters(lab_id) VALUES (?) ON CONFLICT(lab_id) DO NOTHING", (lab_id,)
        )
        row = self.db.execute("SELECT * FROM counters WHERE lab_id = ?", (lab_id,)).fetchone()
        active = self.db.execute(
            "SELECT COUNT(*) AS n FROM sessions WHERE lab_id = ? AND state = 'ACTIVE'", (lab_id,)
        ).fetchone()
        return {
            "lab_id": lab_id,
            "session_attempts": int(row["attempts"]),
            "session_successes": int(row["successes"]),
            "session_failures": int(row["failures"]),
            "active_sessions": int(active["n"]),
            "health": "DEGRADED" if self.fault() != "none" else "HEALTHY",
            "fault": self.fault(),
        }


def store() -> SmfStore:
    global _store
    if _store is None:
        _store = SmfStore()
    return _store


def reset_for_tests() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


class EstablishPdu(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    ue_id: str = Field(alias="ueId")
    lab_id: str = Field(alias="labId")
    dnn: str = ALLOWED_DNN
    slice: str = ALLOWED_SLICE
    session_id: str | None = Field(default=None, alias="sessionId")
    task_id: str | None = Field(default=None, alias="taskId")


class FaultBody(BaseModel):
    fault: str


def validate_dnn_and_slice(dnn: str, slice_name: str) -> str | None:
    if store().fault() == "dnn_reject":
        return "DNN_NOT_ALLOWED"
    if dnn != ALLOWED_DNN or slice_name != ALLOWED_SLICE:
        return "DNN_NOT_ALLOWED"
    return None


def select_upf(lab_id: str | None) -> dict[str, Any] | None:
    del lab_id
    urls = service_urls()
    result = request_json(
        "GET",
        f"{urls['nrf']}/nnrf-disc/v1/nf-instances",
        params={"nf-type": "UPF", "health": "HEALTHY"},
        headers=INTERNAL_HEADERS,
    )
    if not result.ok:
        return None
    items = result.body.get("items") or []
    healthy = [
        item
        for item in items
        if item.get("health") == "HEALTHY" and item.get("status") == "REGISTERED"
    ]
    return healthy[0] if healthy else None


def establish_pdu_session(body: EstablishPdu) -> Any:
    db = store()
    if not body.ue_id or not body.lab_id or not body.dnn or not body.slice:
        return _fail_session(body, "INVALID_REQUEST", "ue_id, lab_id, dnn, and slice are required", 400)

    existing = db.active_for_ue(body.lab_id, body.ue_id)
    if existing:
        return existing

    urls = service_urls()
    ue = request_json(
        "GET",
        f"{urls['amf']}/namf-comm/v1/ue-contexts/{body.ue_id}",
        params={"lab_id": body.lab_id},
        headers=INTERNAL_HEADERS,
    )
    if not ue.ok or ue.body.get("state") != "REGISTERED":
        return _fail_session(body, "UE_NOT_REGISTERED", "UE is not registered", 409)

    dnn_cause = validate_dnn_and_slice(body.dnn, body.slice)
    if dnn_cause:
        return _fail_session(body, dnn_cause, "DNN or slice is not allowed", 403)

    upf = select_upf(body.lab_id)
    if upf is None:
        return _fail_session(body, "NO_HEALTHY_UPF", "No healthy UPF is available", 503)

    session_id = new_id("pdu")
    ip = db.allocate_ip(session_id)
    if ip is None:
        return _fail_session(body, "IP_POOL_EXHAUSTED", "UE IP pool is exhausted", 503)

    created = request_json(
        "POST",
        f"{urls['upf']}/upf/sessions",
        json_body={
            "session_id": session_id,
            "lab_id": body.lab_id,
            "ue_id": body.ue_id,
            "ue_ip": ip,
            "dnn": body.dnn,
            "session_id_corr": body.session_id,
            "task_id": body.task_id,
        },
        headers=INTERNAL_HEADERS,
    )
    if not created.ok:
        db.release_ip(session_id)
        cause = created.cause() or "UPF_REJECTED"
        return _fail_session(body, cause, created.message() or "UPF rejected the session", created.status)

    request_json(
        "POST",
        f"{urls['amf']}/namf-comm/v1/ue-contexts/{body.ue_id}/pdu-sessions",
        json_body={"lab_id": body.lab_id, "session_id": session_id},
        headers=INTERNAL_HEADERS,
    )
    saved = db.save(
        {
            "session_id": session_id,
            "lab_id": body.lab_id,
            "ue_id": body.ue_id,
            "dnn": body.dnn,
            "slice": body.slice,
            "upf_instance_id": upf.get("nf_instance_id"),
            "ue_ip": ip,
            "state": "ACTIVE",
            "created_at": utc_now(),
        }
    )
    db.bump(body.lab_id, success=True)
    publish(
        agent_id="smf",
        event_type="pdu-session-established",
        topic="smf/pdu-session-established",
        status="ACTIVE",
        lab_id=body.lab_id,
        session_id=body.session_id,
        task_id=body.task_id,
        payload=saved,
    )
    return saved


def _fail_session(body: EstablishPdu, cause: str, message: str, status: int) -> Any:
    store().bump(body.lab_id, success=False)
    publish(
        agent_id="smf",
        event_type="pdu-session-failed",
        topic="smf/pdu-session-failed",
        status="FAILED",
        lab_id=body.lab_id,
        session_id=body.session_id,
        task_id=body.task_id,
        payload={"ue_id": body.ue_id, "cause": cause, "message": message},
    )
    return fail(status, cause, message)


def release_pdu_session(session_id: str) -> Any:
    db = store()
    current = db.get(session_id)
    if current is None:
        return fail(404, "SESSION_NOT_FOUND", f"No session {session_id}")
    urls = service_urls()
    request_json(
        "DELETE",
        f"{urls['upf']}/upf/sessions/{session_id}",
        headers=INTERNAL_HEADERS,
    )
    db.release_ip(session_id)
    current["state"] = "RELEASED"
    saved = db.save(current)
    publish(
        agent_id="smf",
        event_type="pdu-session-released",
        topic="smf/pdu-session-released",
        status="RELEASED",
        lab_id=current["lab_id"],
        payload=saved,
    )
    return saved


def create_app() -> FastAPI:
    app = FastAPI(title="SMF Agent", version="0.1.0")
    instrument(app, "smf")

    @app.post("/nsmf-pdusession/v1/pdu-sessions")
    def post_session(body: EstablishPdu, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return establish_pdu_session(body)

    @app.get("/nsmf-pdusession/v1/pdu-sessions/{session_id}")
    def get_session(session_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        row = store().get(session_id)
        if row is None:
            return fail(404, "SESSION_NOT_FOUND", f"No session {session_id}")
        return row

    @app.get("/nsmf-pdusession/v1/pdu-sessions")
    def list_sessions(lab_id: str | None = None, identity: str = Depends(require("read"))) -> Any:
        del identity
        items = store().list_sessions(lab_id)
        return {"items": items, "count": len(items)}

    @app.delete("/nsmf-pdusession/v1/pdu-sessions/{session_id}")
    def delete_session(session_id: str, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return release_pdu_session(session_id)

    @app.get("/smf/kpis")
    def kpis(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        return store().kpis(lab_id)

    @app.post("/smf/admin/inject-fault")
    def inject(body: FaultBody, identity: str = Depends(require("inject"))) -> Any:
        del identity
        allowed = {"none", "dnn_reject"}
        if body.fault not in allowed:
            return fail(400, "INVALID_REQUEST", f"fault must be one of {sorted(allowed)}")
        store().set_fault(body.fault)
        health = "HEALTHY" if body.fault == "none" else "DEGRADED"
        publish(
            agent_id="smf",
            event_type="health-changed",
            topic="smf/health-changed",
            status=health,
            payload={"fault": body.fault, "health": health},
        )
        return {"fault": body.fault, "health": health}

    return app
