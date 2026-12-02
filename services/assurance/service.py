"""Deterministic assurance rules. A model may add an explanation; it does not decide."""

import json
from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, ConfigDict, Field

from shared.lab5g.db import LockedConnection
from shared.lab5g.events import list_events, publish
from shared.lab5g.http import INTERNAL_HEADERS, request_json, service_urls
from shared.lab5g.ids import new_id
from shared.lab5g.llm import explain
from shared.lab5g.rbac import require
from shared.lab5g.timeutil import utc_now
from shared.lab5g.web import fail, instrument

_store: "AssuranceStore | None" = None
OPEN_STATUSES = {"PROPOSED", "APPROVED", "APPLIED"}


class AssuranceStore:
    def __init__(self) -> None:
        self.db = LockedConnection("assurance.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS incidents (
                incident_id TEXT PRIMARY KEY,
                lab_id TEXT NOT NULL,
                incident_type TEXT NOT NULL,
                status TEXT NOT NULL,
                anomaly TEXT NOT NULL,
                diagnosis TEXT NOT NULL,
                proposal_json TEXT NOT NULL,
                approval_status TEXT NOT NULL,
                approver TEXT,
                result_json TEXT,
                explanation TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )

    def close(self) -> None:
        self.db.close()

    def insert(self, incident: dict[str, Any]) -> dict[str, Any]:
        self.db.execute(
            """
            INSERT INTO incidents (
                incident_id, lab_id, incident_type, status, anomaly, diagnosis,
                proposal_json, approval_status, approver, result_json, explanation,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident["incident_id"],
                incident["lab_id"],
                incident["incident_type"],
                incident["status"],
                incident["anomaly"],
                incident["diagnosis"],
                json.dumps(incident["proposal"]),
                incident["approval_status"],
                incident.get("approver"),
                json.dumps(incident.get("result")) if incident.get("result") is not None else None,
                incident.get("explanation"),
                incident["created_at"],
                incident["updated_at"],
            ),
        )
        saved = self.get(incident["incident_id"])
        assert saved is not None
        return saved

    def get(self, incident_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)
        ).fetchone()
        return _row(row) if row else None

    def list_incidents(self, lab_id: str | None) -> list[dict[str, Any]]:
        if lab_id:
            rows = self.db.execute(
                "SELECT * FROM incidents WHERE lab_id = ? ORDER BY created_at", (lab_id,)
            )
        else:
            rows = self.db.execute("SELECT * FROM incidents ORDER BY created_at")
        return [_row(row) for row in rows.fetchall()]

    def open_of_type(self, lab_id: str, incident_type: str) -> dict[str, Any] | None:
        row = self.db.execute(
            """
            SELECT * FROM incidents
            WHERE lab_id = ? AND incident_type = ? AND status IN ('PROPOSED', 'APPROVED', 'APPLIED')
            ORDER BY created_at DESC LIMIT 1
            """,
            (lab_id, incident_type),
        ).fetchone()
        return _row(row) if row else None

    def update(self, incident_id: str, **fields: Any) -> dict[str, Any] | None:
        current = self.get(incident_id)
        if current is None:
            return None
        current.update(fields)
        current["updated_at"] = utc_now()
        self.db.execute(
            """
            UPDATE incidents SET status=?, diagnosis=?, proposal_json=?, approval_status=?,
                approver=?, result_json=?, explanation=?, updated_at=?
            WHERE incident_id=?
            """,
            (
                current["status"],
                current["diagnosis"],
                json.dumps(current["proposal"]),
                current["approval_status"],
                current.get("approver"),
                json.dumps(current["result"]) if current.get("result") is not None else None,
                current.get("explanation"),
                current["updated_at"],
                incident_id,
            ),
        )
        return self.get(incident_id)


def _row(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["proposal"] = json.loads(item.pop("proposal_json"))
    raw = item.pop("result_json")
    item["result"] = json.loads(raw) if raw else None
    return item


def store() -> AssuranceStore:
    global _store
    if _store is None:
        _store = AssuranceStore()
    return _store


def reset_for_tests() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


def _amf_capacity(lab_id: str) -> int:
    urls = service_urls()
    result = request_json(
        "GET",
        f"{urls['amf']}/amf/kpis",
        params={"lab_id": lab_id},
        headers=INTERNAL_HEADERS,
    )
    if result.ok:
        return int(result.body.get("capacity", 100))
    return 100


def propose_from_events(lab_id: str, events: list[dict[str, Any]], capacity: int) -> list[dict[str, Any]]:
    """Pure diagnosis. Returns zero or more proposal dicts. Does not persist."""
    proposals = []
    congestion = [
        event
        for event in events
        if event.get("topic") == "amf/ue-registration-failed"
        and (event.get("payload") or {}).get("cause") == "CONGESTION"
    ]
    if congestion:
        target = 10 if capacity < 10 else capacity + len(congestion)
        proposals.append(
            {
                "incident_type": "AMF_CAPACITY",
                "anomaly": "AMF registration congestion",
                "diagnosis": "AMF capacity exhaustion.",
                "proposal": {
                    "type": "increase_amf_capacity",
                    "from": capacity,
                    "to": target,
                    "description": f"Increase AMF capacity from {capacity} to {target}.",
                },
            }
        )
    upf_failures = [
        event
        for event in events
        if event.get("topic") == "smf/pdu-session-failed"
        and (event.get("payload") or {}).get("cause") == "NO_HEALTHY_UPF"
    ]
    if upf_failures:
        proposals.append(
            {
                "incident_type": "UPF_UNAVAILABLE",
                "anomaly": "PDU session setup failed",
                "diagnosis": "No healthy UPF available.",
                "proposal": {
                    "type": "restore_upf",
                    "description": "Restart or restore the UPF.",
                },
            }
        )
    degraded = [event for event in events if event.get("topic") == "ran/gnb-degraded"]
    if degraded:
        proposals.append(
            {
                "incident_type": "GNB_DEGRADED",
                "anomaly": "gNB degraded",
                "diagnosis": "gNB is degraded.",
                "proposal": {
                    "type": "restore_gnb",
                    "description": "Restore the gNB to ACTIVE.",
                },
            }
        )
    return proposals


def observe(lab_id: str) -> dict[str, Any]:
    events = list_events(lab_id=lab_id, limit=1000)
    capacity = _amf_capacity(lab_id)
    created = []
    for proposal in propose_from_events(lab_id, events, capacity):
        if store().open_of_type(lab_id, proposal["incident_type"]):
            continue
        explanation = explain(
            "You explain a 5G lab incident in two sentences. Do not invent a different remedy.",
            json.dumps({"diagnosis": proposal["diagnosis"], "proposal": proposal["proposal"]}),
        )
        now = utc_now()
        incident = store().insert(
            {
                "incident_id": new_id("incident"),
                "lab_id": lab_id,
                "incident_type": proposal["incident_type"],
                "status": "PROPOSED",
                "anomaly": proposal["anomaly"],
                "diagnosis": proposal["diagnosis"],
                "proposal": proposal["proposal"],
                "approval_status": "pending",
                "approver": None,
                "result": None,
                "explanation": explanation,
                "created_at": now,
                "updated_at": now,
            }
        )
        publish(
            agent_id="assurance",
            event_type="incident-created",
            topic="assurance/incident-created",
            status="PROPOSED",
            lab_id=lab_id,
            payload={"incident_id": incident["incident_id"], "diagnosis": incident["diagnosis"]},
        )
        publish(
            agent_id="assurance",
            event_type="remediation-proposed",
            topic="assurance/remediation-proposed",
            status="PROPOSED",
            lab_id=lab_id,
            payload=incident,
        )
        created.append(incident)
    return {"created": created, "incidents": store().list_incidents(lab_id)}


def decide(incident_id: str, decision: str, identity: str) -> Any:
    incident = store().get(incident_id)
    if incident is None:
        return fail(404, "INCIDENT_NOT_FOUND", f"No incident {incident_id}")
    if incident["status"] != "PROPOSED":
        return fail(409, "INVALID_STATE", f"Incident is {incident['status']}")
    if decision not in {"approved", "rejected"}:
        return fail(400, "INVALID_REQUEST", "decision must be approved or rejected")
    status = "APPROVED" if decision == "approved" else "REJECTED"
    updated = store().update(
        incident_id,
        status=status,
        approval_status=decision,
        approver=identity,
    )
    publish(
        agent_id="assurance",
        event_type="approval-decision",
        topic="assurance/approval-decision",
        status=status,
        lab_id=incident["lab_id"],
        payload={"incident_id": incident_id, "decision": decision, "approver": identity},
    )
    return updated


def apply_change(incident_id: str) -> Any:
    incident = store().get(incident_id)
    if incident is None:
        return fail(404, "INCIDENT_NOT_FOUND", f"No incident {incident_id}")
    if incident["approval_status"] != "approved":
        return fail(409, "NOT_APPROVED", "Remediation requires an approval record")
    if incident["status"] == "APPLIED":
        return incident
    action = incident["proposal"]["type"]
    urls = service_urls()
    lab_id = incident["lab_id"]
    if action == "increase_amf_capacity":
        result = request_json(
            "POST",
            f"{urls['amf']}/amf/admin/set-capacity",
            json_body={"lab_id": lab_id, "capacity": incident["proposal"]["to"]},
            headers=INTERNAL_HEADERS,
        )
    elif action == "restore_upf":
        result = request_json(
            "POST",
            f"{urls['upf']}/upf/admin/inject-fault",
            json_body={"fault": "none", "lab_id": lab_id},
            headers=INTERNAL_HEADERS,
        )
    elif action == "restore_gnb":
        result = request_json(
            "POST",
            f"{urls['ran']}/gnb/gnb-1/start",
            json_body={"lab_id": lab_id},
            headers=INTERNAL_HEADERS,
        )
    else:
        return fail(400, "UNKNOWN_ACTION", f"Unsupported action {action}")
    if not result.ok:
        return fail(result.status, result.cause() or "APPLY_FAILED", result.message() or "apply failed")
    updated = store().update(
        incident_id,
        status="APPLIED",
        result={"action": action, "upstream": result.body},
    )
    return updated


def verify(incident_id: str, recovered: bool, detail: dict[str, Any] | None = None) -> Any:
    incident = store().get(incident_id)
    if incident is None:
        return fail(404, "INCIDENT_NOT_FOUND", f"No incident {incident_id}")
    if incident["status"] != "APPLIED":
        return fail(409, "INVALID_STATE", "Verify runs after the change is applied")
    status = "VERIFIED" if recovered else "APPLIED"
    result = dict(incident.get("result") or {})
    result["recovered"] = recovered
    result["detail"] = detail or {}
    updated = store().update(incident_id, status=status, result=result)
    if recovered:
        publish(
            agent_id="assurance",
            event_type="recovered",
            topic="assurance/recovered",
            status="VERIFIED",
            lab_id=incident["lab_id"],
            payload={"incident_id": incident_id},
        )
    return updated


class ObserveBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    lab_id: str = Field(alias="labId")


class DecisionBody(BaseModel):
    decision: str


class VerifyBody(BaseModel):
    recovered: bool
    detail: dict[str, Any] | None = None


def create_app() -> FastAPI:
    app = FastAPI(title="Assurance Agent", version="0.1.0")
    instrument(app, "assurance")

    @app.post("/assurance/observe")
    def post_observe(body: ObserveBody, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return observe(body.lab_id)

    @app.get("/assurance/incidents")
    def get_incidents(lab_id: str | None = None, identity: str = Depends(require("read"))) -> Any:
        del identity
        items = store().list_incidents(lab_id)
        return {"items": items, "count": len(items)}

    @app.get("/assurance/incidents/{incident_id}")
    def get_incident(incident_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        incident = store().get(incident_id)
        if incident is None:
            return fail(404, "INCIDENT_NOT_FOUND", f"No incident {incident_id}")
        return incident

    @app.post("/assurance/incidents/{incident_id}/decide")
    def post_decide(
        incident_id: str,
        body: DecisionBody,
        identity: str = Depends(require("approve")),
    ) -> Any:
        return decide(incident_id, body.decision, identity)

    @app.post("/assurance/incidents/{incident_id}/apply")
    def post_apply(incident_id: str, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return apply_change(incident_id)

    @app.post("/assurance/incidents/{incident_id}/verify")
    def post_verify(
        incident_id: str, body: VerifyBody, identity: str = Depends(require("operate"))
    ) -> Any:
        del identity
        return verify(incident_id, body.recovered, body.detail)

    return app
