"""gNB and UE simulator. Registration and PDU setup go through AMF and SMF."""

from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field

from shared.lab5g.db import LockedConnection
from shared.lab5g.events import publish
from shared.lab5g.http import INTERNAL_HEADERS, request_json, service_urls
from shared.lab5g.rbac import require
from shared.lab5g.web import fail, instrument

_store: "RanStore | None" = None
MAX_UES = 20


class RanStore:
    def __init__(self) -> None:
        self.db = LockedConnection("ran.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS gnb (
                lab_id TEXT NOT NULL,
                gnb_id TEXT NOT NULL,
                state TEXT NOT NULL,
                tai TEXT NOT NULL,
                PRIMARY KEY (lab_id, gnb_id)
            );
            CREATE TABLE IF NOT EXISTS ue (
                lab_id TEXT NOT NULL,
                ue_id TEXT NOT NULL,
                gnb_id TEXT NOT NULL,
                state TEXT NOT NULL,
                dnn TEXT NOT NULL,
                slice TEXT NOT NULL,
                session_id TEXT,
                ue_ip TEXT,
                last_error TEXT,
                PRIMARY KEY (lab_id, ue_id)
            );
            CREATE TABLE IF NOT EXISTS faults (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lab_id TEXT,
                target TEXT NOT NULL,
                fault TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

    def close(self) -> None:
        self.db.close()

    def save_gnb(self, gnb: dict[str, Any]) -> dict[str, Any]:
        self.db.execute(
            """
            INSERT INTO gnb(lab_id, gnb_id, state, tai) VALUES (?, ?, ?, ?)
            ON CONFLICT(lab_id, gnb_id) DO UPDATE SET state=excluded.state, tai=excluded.tai
            """,
            (gnb["lab_id"], gnb["gnb_id"], gnb["state"], gnb["tai"]),
        )
        saved = self.get_gnb(gnb["lab_id"], gnb["gnb_id"])
        assert saved is not None
        return saved

    def get_gnb(self, lab_id: str, gnb_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM gnb WHERE lab_id = ? AND gnb_id = ?", (lab_id, gnb_id)
        ).fetchone()
        return dict(row) if row else None

    def save_ue(self, ue: dict[str, Any]) -> dict[str, Any]:
        self.db.execute(
            """
            INSERT INTO ue (
                lab_id, ue_id, gnb_id, state, dnn, slice, session_id, ue_ip, last_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(lab_id, ue_id) DO UPDATE SET
                state=excluded.state,
                session_id=excluded.session_id,
                ue_ip=excluded.ue_ip,
                last_error=excluded.last_error,
                gnb_id=excluded.gnb_id
            """,
            (
                ue["lab_id"],
                ue["ue_id"],
                ue["gnb_id"],
                ue["state"],
                ue["dnn"],
                ue["slice"],
                ue.get("session_id"),
                ue.get("ue_ip"),
                ue.get("last_error"),
            ),
        )
        saved = self.get_ue(ue["lab_id"], ue["ue_id"])
        assert saved is not None
        return saved

    def get_ue(self, lab_id: str, ue_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM ue WHERE lab_id = ? AND ue_id = ?", (lab_id, ue_id)
        ).fetchone()
        return dict(row) if row else None

    def list_ues(self, lab_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM ue WHERE lab_id = ? ORDER BY ue_id", (lab_id,)
        ).fetchall()
        return [dict(row) for row in rows]

    def next_ue_index(self, lab_id: str) -> int:
        row = self.db.execute(
            "SELECT COUNT(*) AS n FROM ue WHERE lab_id = ?", (lab_id,)
        ).fetchone()
        return int(row["n"]) + 1

    def record_fault(self, lab_id: str | None, target: str, fault: str) -> None:
        self.db.execute(
            "INSERT INTO faults(lab_id, target, fault) VALUES (?, ?, ?)",
            (lab_id, target, fault),
        )


def store() -> RanStore:
    global _store
    if _store is None:
        _store = RanStore()
    return _store


def reset_for_tests() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


class GnbBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lab_id: str = Field(alias="labId")
    gnb_id: str = Field(default="gnb-1", alias="gnbId")
    tai: str = "001-01-000001"
    session_id: str | None = Field(default=None, alias="sessionId")


class CreateUes(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lab_id: str = Field(alias="labId")
    gnb_id: str = Field(default="gnb-1", alias="gnbId")
    count: int = 1
    dnn: str = "internet"
    slice: str = "1-000001"
    session_id: str | None = Field(default=None, alias="sessionId")


class LabBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lab_id: str = Field(alias="labId")
    session_id: str | None = Field(default=None, alias="sessionId")
    task_id: str | None = Field(default=None, alias="taskId")


class FaultBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lab_id: str = Field(alias="labId")
    gnb_id: str = Field(default="gnb-1", alias="gnbId")
    target: str = "gnb"
    fault: str


def _gnb_event(topic: str, event_type: str, gnb: dict[str, Any], session_id: str | None) -> None:
    publish(
        agent_id="ran",
        event_type=event_type,
        topic=topic,
        status=gnb["state"],
        lab_id=gnb["lab_id"],
        session_id=session_id,
        payload=gnb,
    )


def create_gnb(body: GnbBody) -> dict[str, Any]:
    existing = store().get_gnb(body.lab_id, body.gnb_id)
    if existing:
        return existing
    gnb = store().save_gnb(
        {"lab_id": body.lab_id, "gnb_id": body.gnb_id, "state": "DOWN", "tai": body.tai}
    )
    _gnb_event("ran/gnb-created", "gnb-created", gnb, body.session_id)
    return gnb


def start_gnb(lab_id: str, gnb_id: str, session_id: str | None = None) -> Any:
    gnb = store().get_gnb(lab_id, gnb_id)
    if gnb is None:
        return fail(404, "GNB_NOT_FOUND", f"No gNB {gnb_id}")
    gnb["state"] = "INITIALIZING"
    store().save_gnb(gnb)
    gnb["state"] = "ACTIVE"
    saved = store().save_gnb(gnb)
    _gnb_event("ran/gnb-ready", "gnb-ready", saved, session_id)
    return saved


def stop_gnb(lab_id: str, gnb_id: str, session_id: str | None = None) -> Any:
    gnb = store().get_gnb(lab_id, gnb_id)
    if gnb is None:
        return fail(404, "GNB_NOT_FOUND", f"No gNB {gnb_id}")
    gnb["state"] = "DOWN"
    saved = store().save_gnb(gnb)
    _gnb_event("ran/gnb-down", "gnb-down", saved, session_id)
    return saved


def degrade_gnb(lab_id: str, gnb_id: str, session_id: str | None = None) -> Any:
    gnb = store().get_gnb(lab_id, gnb_id)
    if gnb is None:
        return fail(404, "GNB_NOT_FOUND", f"No gNB {gnb_id}")
    gnb["state"] = "DEGRADED"
    saved = store().save_gnb(gnb)
    store().record_fault(lab_id, "gnb", "degrade")
    _gnb_event("ran/gnb-degraded", "gnb-degraded", saved, session_id)
    return saved


def create_ues(body: CreateUes) -> Any:
    if body.count < 1 or body.count > MAX_UES:
        return fail(400, "INVALID_REQUEST", f"count must be 1..{MAX_UES}")
    gnb = store().get_gnb(body.lab_id, body.gnb_id)
    if gnb is None:
        return fail(404, "GNB_NOT_FOUND", f"No gNB {body.gnb_id}")
    created = []
    for _ in range(body.count):
        index = store().next_ue_index(body.lab_id)
        ue_id = f"imsi-00101{index:010d}"
        ue = store().save_ue(
            {
                "lab_id": body.lab_id,
                "ue_id": ue_id,
                "gnb_id": body.gnb_id,
                "state": "IDLE",
                "dnn": body.dnn,
                "slice": body.slice,
                "session_id": None,
                "ue_ip": None,
                "last_error": None,
            }
        )
        publish(
            agent_id="ran",
            event_type="ue-created",
            topic="ue/created",
            status="IDLE",
            lab_id=body.lab_id,
            session_id=body.session_id,
            payload=ue,
        )
        created.append(ue)
    return {"items": created, "count": len(created)}


def attach_ue(lab_id: str, ue_id: str, session_id: str | None = None, task_id: str | None = None) -> Any:
    db = store()
    ue = db.get_ue(lab_id, ue_id)
    if ue is None:
        return fail(404, "UE_NOT_FOUND", f"No UE {ue_id}")
    if ue["state"] in {"REGISTERED", "SESSION_REQUESTED", "SESSION_ACTIVE"}:
        return ue
    gnb = db.get_gnb(lab_id, ue["gnb_id"])
    if gnb is None or gnb["state"] != "ACTIVE":
        ue["state"] = "IDLE"
        ue["last_error"] = "GNB_UNAVAILABLE"
        saved = db.save_ue(ue)
        publish(
            agent_id="ran",
            event_type="registration-failed",
            topic="ue/registration-failed",
            status="FAILED",
            lab_id=lab_id,
            session_id=session_id,
            task_id=task_id,
            payload=saved,
        )
        return fail(409, "GNB_UNAVAILABLE", "gNB is not ACTIVE")
    ue["state"] = "REGISTERING"
    ue["last_error"] = None
    db.save_ue(ue)
    urls = service_urls()
    result = request_json(
        "POST",
        f"{urls['amf']}/namf-comm/v1/ue-contexts",
        json_body={
            "ue_id": ue_id,
            "gnb_id": ue["gnb_id"],
            "tai": gnb["tai"],
            "lab_id": lab_id,
            "dnn": ue["dnn"],
            "slice": ue["slice"],
            "session_id": session_id,
            "task_id": task_id,
        },
        headers=INTERNAL_HEADERS,
    )
    if not result.ok:
        ue["state"] = "IDLE"
        ue["last_error"] = result.cause() or "REGISTRATION_FAILED"
        saved = db.save_ue(ue)
        publish(
            agent_id="ran",
            event_type="registration-failed",
            topic="ue/registration-failed",
            status="FAILED",
            lab_id=lab_id,
            session_id=session_id,
            task_id=task_id,
            payload={"ue_id": ue_id, "cause": ue["last_error"]},
        )
        return fail(result.status, ue["last_error"], result.message() or "registration failed")
    ue["state"] = "REGISTERED"
    ue["last_error"] = None
    saved = db.save_ue(ue)
    publish(
        agent_id="ran",
        event_type="ue-registered",
        topic="ue/registered",
        status="REGISTERED",
        lab_id=lab_id,
        session_id=session_id,
        task_id=task_id,
        payload=saved,
    )
    return saved


def attach_all(lab_id: str, session_id: str | None = None) -> dict[str, Any]:
    results = []
    for ue in store().list_ues(lab_id):
        if ue["state"] in {"REGISTERED", "SESSION_REQUESTED", "SESSION_ACTIVE"}:
            results.append({"ue_id": ue["ue_id"], "ok": True, "state": ue["state"], "cause": None})
            continue
        outcome = attach_ue(lab_id, ue["ue_id"], session_id)
        if isinstance(outcome, dict):
            results.append(
                {"ue_id": ue["ue_id"], "ok": True, "state": outcome["state"], "cause": None}
            )
        else:
            current = store().get_ue(lab_id, ue["ue_id"])
            cause = current["last_error"] if current else "REGISTRATION_FAILED"
            results.append({"ue_id": ue["ue_id"], "ok": False, "state": "IDLE", "cause": cause})
    return {"results": results}


def establish_pdu(lab_id: str, ue_id: str, session_id: str | None = None, task_id: str | None = None) -> Any:
    db = store()
    ue = db.get_ue(lab_id, ue_id)
    if ue is None:
        return fail(404, "UE_NOT_FOUND", f"No UE {ue_id}")
    if ue["state"] == "SESSION_ACTIVE" and ue.get("session_id"):
        return ue
    if ue["state"] != "REGISTERED":
        return fail(409, "UE_NOT_REGISTERED", "UE must be REGISTERED before a PDU session")
    ue["state"] = "SESSION_REQUESTED"
    db.save_ue(ue)
    urls = service_urls()
    result = request_json(
        "POST",
        f"{urls['smf']}/nsmf-pdusession/v1/pdu-sessions",
        json_body={
            "ue_id": ue_id,
            "lab_id": lab_id,
            "dnn": ue["dnn"],
            "slice": ue["slice"],
            "session_id": session_id,
            "task_id": task_id,
        },
        headers=INTERNAL_HEADERS,
    )
    if not result.ok:
        ue["state"] = "REGISTERED"
        ue["last_error"] = result.cause() or "SESSION_FAILED"
        saved = db.save_ue(ue)
        publish(
            agent_id="ran",
            event_type="session-failed",
            topic="ue/session-failed",
            status="FAILED",
            lab_id=lab_id,
            session_id=session_id,
            task_id=task_id,
            payload={"ue_id": ue_id, "cause": ue["last_error"]},
        )
        return fail(result.status, ue["last_error"], result.message() or "PDU session failed")
    ue["state"] = "SESSION_ACTIVE"
    ue["session_id"] = result.body.get("session_id")
    ue["ue_ip"] = result.body.get("ue_ip")
    ue["last_error"] = None
    saved = db.save_ue(ue)
    publish(
        agent_id="ran",
        event_type="session-active",
        topic="ue/session-active",
        status="ACTIVE",
        lab_id=lab_id,
        session_id=session_id,
        task_id=task_id,
        payload=saved,
    )
    return saved


def establish_all(lab_id: str, session_id: str | None = None) -> dict[str, Any]:
    results = []
    for ue in store().list_ues(lab_id):
        if ue["state"] == "SESSION_ACTIVE":
            results.append({"ue_id": ue["ue_id"], "ok": True, "state": ue["state"], "cause": None})
            continue
        if ue["state"] != "REGISTERED":
            results.append(
                {
                    "ue_id": ue["ue_id"],
                    "ok": False,
                    "state": ue["state"],
                    "cause": ue.get("last_error") or "UE_NOT_REGISTERED",
                }
            )
            continue
        outcome = establish_pdu(lab_id, ue["ue_id"], session_id)
        if isinstance(outcome, dict):
            results.append({"ue_id": ue["ue_id"], "ok": True, "state": "SESSION_ACTIVE", "cause": None})
        else:
            current = store().get_ue(lab_id, ue["ue_id"])
            cause = current["last_error"] if current else "SESSION_FAILED"
            results.append({"ue_id": ue["ue_id"], "ok": False, "state": "REGISTERED", "cause": cause})
    return {"results": results}


def generate_traffic(lab_id: str, session_id: str | None = None) -> Any:
    urls = service_urls()
    sent = []
    for ue in store().list_ues(lab_id):
        if ue["state"] != "SESSION_ACTIVE" or not ue.get("session_id"):
            continue
        result = request_json(
            "POST",
            f"{urls['upf']}/upf/sessions/{ue['session_id']}/test-packet",
            json_body={"direction": "uplink", "count": 1},
            headers=INTERNAL_HEADERS,
        )
        sent.append({"ue_id": ue["ue_id"], "ok": result.ok, "cause": result.cause()})
        if result.ok:
            publish(
                agent_id="ran",
                event_type="traffic-generated",
                topic="ue/traffic-generated",
                status="OK",
                lab_id=lab_id,
                session_id=session_id,
                payload={"ue_id": ue["ue_id"], "session_id": ue["session_id"]},
            )
    return {"results": sent}


def kpis(lab_id: str) -> dict[str, Any]:
    ues = store().list_ues(lab_id)
    gnb = store().get_gnb(lab_id, "gnb-1")
    return {
        "lab_id": lab_id,
        "gnb_state": gnb["state"] if gnb else "ABSENT",
        "ues": len(ues),
        "registered": sum(1 for ue in ues if ue["state"] in {"REGISTERED", "SESSION_REQUESTED", "SESSION_ACTIVE"}),
        "session_active": sum(1 for ue in ues if ue["state"] == "SESSION_ACTIVE"),
        "idle": sum(1 for ue in ues if ue["state"] == "IDLE"),
    }


def create_app() -> FastAPI:
    app = FastAPI(title="RAN UE Simulator", version="0.1.0")
    instrument(app, "ran")

    @app.post("/gnb")
    def post_gnb(body: GnbBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return create_gnb(body)

    @app.post("/gnb/{gnb_id}/start")
    def post_start(gnb_id: str, body: LabBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return start_gnb(body.lab_id, gnb_id, body.session_id)

    @app.post("/gnb/{gnb_id}/stop")
    def post_stop(gnb_id: str, body: LabBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return stop_gnb(body.lab_id, gnb_id, body.session_id)

    @app.post("/gnb/{gnb_id}/degrade")
    def post_degrade(gnb_id: str, body: LabBody, identity: str = Depends(require("inject"))) -> Any:
        del identity
        return degrade_gnb(body.lab_id, gnb_id, body.session_id)

    @app.post("/ues")
    def post_ues(body: CreateUes, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return create_ues(body)

    @app.get("/ues")
    def get_ues(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        items = store().list_ues(lab_id)
        return {"items": items, "count": len(items)}

    @app.get("/ues/{ue_id}")
    def get_ue(ue_id: str, lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        ue = store().get_ue(lab_id, ue_id)
        if ue is None:
            return fail(404, "UE_NOT_FOUND", f"No UE {ue_id}")
        return ue

    @app.post("/ues/{ue_id}/attach")
    def post_attach(ue_id: str, body: LabBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return attach_ue(body.lab_id, ue_id, body.session_id, body.task_id)

    @app.post("/ues/attach-all")
    def post_attach_all(body: LabBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return attach_all(body.lab_id, body.session_id)

    @app.post("/ues/{ue_id}/pdu-session")
    def post_pdu(ue_id: str, body: LabBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return establish_pdu(body.lab_id, ue_id, body.session_id, body.task_id)

    @app.post("/ues/pdu-sessions")
    def post_pdu_all(body: LabBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return establish_all(body.lab_id, body.session_id)

    @app.post("/ues/generate-traffic")
    def post_traffic(body: LabBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return generate_traffic(body.lab_id, body.session_id)

    @app.post("/faults")
    def post_fault(body: FaultBody, identity: str = Depends(require("inject"))) -> Any:
        del identity
        if body.target == "gnb" and body.fault == "degrade":
            return degrade_gnb(body.lab_id, body.gnb_id)
        return fail(400, "INVALID_REQUEST", "supported fault is target=gnb fault=degrade")

    @app.get("/kpis")
    def get_kpis(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        return kpis(lab_id)

    return app
