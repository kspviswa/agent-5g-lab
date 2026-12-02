"""AMF registration skill. AUSF and UDM are in-process tools, not external cores."""

import json
from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field

from shared.lab5g.db import LockedConnection
from shared.lab5g.events import publish
from shared.lab5g.rbac import require
from shared.lab5g.timeutil import utc_now
from shared.lab5g.web import fail, instrument

_store: "AmfStore | None" = None
ALLOWED_DNN = "internet"
ALLOWED_SLICE = "1-000001"


class AmfStore:
    def __init__(self) -> None:
        self.db = LockedConnection("amf.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS ue (
                lab_id TEXT NOT NULL,
                ue_id TEXT NOT NULL,
                state TEXT NOT NULL,
                gnb_id TEXT,
                tai TEXT,
                dnn TEXT,
                slice TEXT,
                registered_at TEXT,
                pdu_session_ids TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (lab_id, ue_id)
            );
            CREATE TABLE IF NOT EXISTS capacity (
                lab_id TEXT PRIMARY KEY,
                capacity INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                successes INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS faults (
                lab_id TEXT PRIMARY KEY,
                fault TEXT NOT NULL
            );
            """
        )

    def close(self) -> None:
        self.db.close()

    def ensure_capacity(self, lab_id: str, default: int = 100) -> int:
        row = self.db.execute("SELECT capacity FROM capacity WHERE lab_id = ?", (lab_id,)).fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO capacity(lab_id, capacity) VALUES (?, ?)", (lab_id, default)
            )
            return default
        return int(row["capacity"])

    def set_capacity(self, lab_id: str, capacity: int) -> int:
        self.ensure_capacity(lab_id, capacity)
        self.db.execute("UPDATE capacity SET capacity = ? WHERE lab_id = ?", (capacity, lab_id))
        return capacity

    def bump(self, lab_id: str, *, success: bool) -> None:
        self.ensure_capacity(lab_id)
        if success:
            self.db.execute(
                "UPDATE capacity SET attempts = attempts + 1, successes = successes + 1 WHERE lab_id = ?",
                (lab_id,),
            )
        else:
            self.db.execute(
                "UPDATE capacity SET attempts = attempts + 1, failures = failures + 1 WHERE lab_id = ?",
                (lab_id,),
            )

    def fault(self, lab_id: str) -> str:
        row = self.db.execute("SELECT fault FROM faults WHERE lab_id = ?", (lab_id,)).fetchone()
        return str(row["fault"]) if row else "none"

    def set_fault(self, lab_id: str, fault: str) -> str:
        self.db.execute(
            """
            INSERT INTO faults(lab_id, fault) VALUES (?, ?)
            ON CONFLICT(lab_id) DO UPDATE SET fault = excluded.fault
            """,
            (lab_id, fault),
        )
        return fault

    def get_ue(self, lab_id: str, ue_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM ue WHERE lab_id = ? AND ue_id = ?", (lab_id, ue_id)
        ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["pdu_session_ids"] = json.loads(item["pdu_session_ids"])
        return item

    def list_ues(self, lab_id: str | None) -> list[dict[str, Any]]:
        if lab_id:
            rows = self.db.execute("SELECT * FROM ue WHERE lab_id = ? ORDER BY ue_id", (lab_id,))
        else:
            rows = self.db.execute("SELECT * FROM ue ORDER BY lab_id, ue_id")
        items = []
        for row in rows.fetchall():
            item = dict(row)
            item["pdu_session_ids"] = json.loads(item["pdu_session_ids"])
            items.append(item)
        return items

    def count_registered(self, lab_id: str) -> int:
        row = self.db.execute(
            "SELECT COUNT(*) AS n FROM ue WHERE lab_id = ? AND state = 'REGISTERED'",
            (lab_id,),
        ).fetchone()
        return int(row["n"])

    def save_ue(self, ue: dict[str, Any]) -> dict[str, Any]:
        self.db.execute(
            """
            INSERT INTO ue (
                lab_id, ue_id, state, gnb_id, tai, dnn, slice, registered_at, pdu_session_ids
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(lab_id, ue_id) DO UPDATE SET
                state=excluded.state,
                gnb_id=excluded.gnb_id,
                tai=excluded.tai,
                dnn=excluded.dnn,
                slice=excluded.slice,
                registered_at=excluded.registered_at,
                pdu_session_ids=excluded.pdu_session_ids
            """,
            (
                ue["lab_id"],
                ue["ue_id"],
                ue["state"],
                ue.get("gnb_id"),
                ue.get("tai"),
                ue.get("dnn"),
                ue.get("slice"),
                ue.get("registered_at"),
                json.dumps(ue.get("pdu_session_ids", [])),
            ),
        )
        saved = self.get_ue(ue["lab_id"], ue["ue_id"])
        assert saved is not None
        return saved

    def delete_ue(self, lab_id: str, ue_id: str) -> dict[str, Any] | None:
        current = self.get_ue(lab_id, ue_id)
        if current is None:
            return None
        self.db.execute("DELETE FROM ue WHERE lab_id = ? AND ue_id = ?", (lab_id, ue_id))
        return current

    def kpis(self, lab_id: str) -> dict[str, Any]:
        cap = self.ensure_capacity(lab_id)
        row = self.db.execute("SELECT * FROM capacity WHERE lab_id = ?", (lab_id,)).fetchone()
        active = self.count_registered(lab_id)
        fault = self.fault(lab_id)
        health = "DEGRADED" if fault == "ausf_unavailable" else "HEALTHY"
        return {
            "lab_id": lab_id,
            "registration_attempts": int(row["attempts"]),
            "registration_successes": int(row["successes"]),
            "registration_failures": int(row["failures"]),
            "active_ues": active,
            "capacity": cap,
            "capacity_utilization": (active / cap) if cap else 1.0,
            "health": health,
            "fault": fault,
        }


def store() -> AmfStore:
    global _store
    if _store is None:
        _store = AmfStore()
    return _store


def reset_for_tests() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


class RegisterUe(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    ue_id: str = Field(alias="ueId")
    gnb_id: str = Field(alias="gnbId")
    tai: str
    lab_id: str = Field(alias="labId")
    dnn: str = ALLOWED_DNN
    slice: str = ALLOWED_SLICE
    session_id: str | None = Field(default=None, alias="sessionId")
    task_id: str | None = Field(default=None, alias="taskId")


class CapacityBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lab_id: str = Field(alias="labId")
    capacity: int


class FaultBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lab_id: str = Field(alias="labId")
    fault: str


class PduRef(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lab_id: str = Field(alias="labId")
    session_id: str = Field(alias="sessionId")


def authenticate_ue(lab_id: str) -> str | None:
    """AUSF tool. Succeeds unless the lab fault says otherwise."""
    if store().fault(lab_id) == "ausf_unavailable":
        return "AUTH_SERVICE_UNAVAILABLE"
    return None


def get_subscription_profile(lab_id: str, ue_id: str) -> dict[str, Any] | str:
    """UDM tool. Returns a synthetic profile or SUBSCRIBER_UNKNOWN."""
    fault = store().fault(lab_id)
    if fault == "subscriber_unknown" or ue_id.startswith("imsi-unknown"):
        return "SUBSCRIBER_UNKNOWN"
    return {"ue_id": ue_id, "dnn": ALLOWED_DNN, "slice": ALLOWED_SLICE}


def register_ue(body: RegisterUe) -> Any:
    db = store()
    if not body.ue_id or not body.gnb_id or not body.tai or not body.lab_id:
        return _reject(body, "INVALID_REQUEST", "ue_id, gnb_id, tai, and lab_id are required", 400)

    existing = db.get_ue(body.lab_id, body.ue_id)
    if existing and existing["state"] == "REGISTERED":
        return existing

    auth_cause = authenticate_ue(body.lab_id)
    if auth_cause:
        return _reject(body, auth_cause, "AUSF is unavailable", 503)

    profile = get_subscription_profile(body.lab_id, body.ue_id)
    if profile == "SUBSCRIBER_UNKNOWN":
        return _reject(body, "SUBSCRIBER_UNKNOWN", "Subscriber is unknown", 403)

    capacity = db.ensure_capacity(body.lab_id)
    if db.count_registered(body.lab_id) >= capacity:
        return _reject(body, "CONGESTION", "AMF capacity is full", 429)

    ue = db.save_ue(
        {
            "lab_id": body.lab_id,
            "ue_id": body.ue_id,
            "state": "REGISTERED",
            "gnb_id": body.gnb_id,
            "tai": body.tai,
            "dnn": body.dnn,
            "slice": body.slice,
            "registered_at": utc_now(),
            "pdu_session_ids": [],
        }
    )
    db.bump(body.lab_id, success=True)
    publish(
        agent_id="amf",
        event_type="ue-registered",
        topic="amf/ue-registered",
        status="REGISTERED",
        lab_id=body.lab_id,
        session_id=body.session_id,
        task_id=body.task_id,
        payload=ue,
    )
    return ue


def _reject(body: RegisterUe, cause: str, message: str, status: int) -> Any:
    store().bump(body.lab_id, success=False)
    publish(
        agent_id="amf",
        event_type="ue-registration-failed",
        topic="amf/ue-registration-failed",
        status="FAILED",
        lab_id=body.lab_id,
        session_id=body.session_id,
        task_id=body.task_id,
        payload={"ue_id": body.ue_id, "cause": cause, "message": message},
    )
    return fail(status, cause, message)


def create_app() -> FastAPI:
    app = FastAPI(title="AMF Agent", version="0.1.0")
    instrument(app, "amf")

    @app.post("/namf-comm/v1/ue-contexts")
    def post_ue(body: RegisterUe, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return register_ue(body)

    @app.get("/namf-comm/v1/ue-contexts/{ue_id}")
    def get_ue(
        ue_id: str, lab_id: str, identity: str = Depends(require("read"))
    ) -> Any:
        del identity
        ue = store().get_ue(lab_id, ue_id)
        if ue is None:
            return fail(404, "UE_NOT_FOUND", f"No UE {ue_id}")
        return ue

    @app.get("/namf-comm/v1/ue-contexts")
    def list_ues(lab_id: str | None = None, identity: str = Depends(require("read"))) -> Any:
        del identity
        items = store().list_ues(lab_id)
        return {"items": items, "count": len(items)}

    @app.delete("/namf-comm/v1/ue-contexts/{ue_id}")
    def delete_ue(
        ue_id: str, lab_id: str, identity: str = Depends(require("operate"))
    ) -> Any:
        del identity
        ue = store().delete_ue(lab_id, ue_id)
        if ue is None:
            return fail(404, "UE_NOT_FOUND", f"No UE {ue_id}")
        publish(
            agent_id="amf",
            event_type="ue-deregistered",
            topic="amf/ue-deregistered",
            status="RELEASED",
            lab_id=lab_id,
            payload=ue,
        )
        return {"deleted": ue_id, "lab_id": lab_id}

    @app.get("/amf/kpis")
    def kpis(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        return store().kpis(lab_id)

    @app.post("/amf/admin/set-capacity")
    def set_capacity(body: CapacityBody, identity: str = Depends(require("inject"))) -> Any:
        del identity
        if body.capacity < 0:
            return fail(400, "INVALID_REQUEST", "capacity must be >= 0")
        before = store().ensure_capacity(body.lab_id)
        store().set_capacity(body.lab_id, body.capacity)
        publish(
            agent_id="amf",
            event_type="capacity-changed",
            topic="amf/capacity-changed",
            status="UPDATED",
            lab_id=body.lab_id,
            payload={"from": before, "to": body.capacity},
        )
        return store().kpis(body.lab_id)

    @app.post("/amf/admin/inject-fault")
    def inject(body: FaultBody, identity: str = Depends(require("inject"))) -> Any:
        del identity
        allowed = {"none", "ausf_unavailable", "subscriber_unknown"}
        if body.fault not in allowed:
            return fail(400, "INVALID_REQUEST", f"fault must be one of {sorted(allowed)}")
        store().set_fault(body.lab_id, body.fault)
        health = "DEGRADED" if body.fault == "ausf_unavailable" else "HEALTHY"
        publish(
            agent_id="amf",
            event_type="health-changed",
            topic="amf/health-changed",
            status=health,
            lab_id=body.lab_id,
            payload={"fault": body.fault, "health": health},
        )
        return {"lab_id": body.lab_id, "fault": body.fault, "health": health}

    @app.post("/namf-comm/v1/ue-contexts/{ue_id}/pdu-sessions")
    def add_pdu(
        ue_id: str, body: PduRef, identity: str = Depends(require("operate"))
    ) -> Any:
        del identity
        ue = store().get_ue(body.lab_id, ue_id)
        if ue is None or ue["state"] != "REGISTERED":
            return fail(404, "UE_NOT_FOUND", f"UE {ue_id} is not registered")
        refs = list(ue["pdu_session_ids"])
        if body.session_id not in refs:
            refs.append(body.session_id)
        ue["pdu_session_ids"] = refs
        return store().save_ue(ue)

    return app
