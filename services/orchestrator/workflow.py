"""Lab workflow. Skills stay ordered; the model is not asked to invent steps."""

import json
import re
from html import escape
from typing import Any

from shared.lab5g.db import LockedConnection
from shared.lab5g.events import list_events, publish
from shared.lab5g.http import INTERNAL_HEADERS, request_json, service_urls
from shared.lab5g.ids import new_id
from shared.lab5g.settings_store import LlmSettings, load_llm_settings, sam_model_name, save_llm_settings
from shared.lab5g.timeutil import utc_now
from shared.lab5g.web import fail

_store: "LabStore | None" = None
MAX_UES = 20


class LabStore:
    def __init__(self) -> None:
        self.db = LockedConnection("orchestrator.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS labs (
                lab_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                intent TEXT NOT NULL,
                topology_json TEXT NOT NULL,
                phase TEXT NOT NULL,
                idempotency_key TEXT UNIQUE,
                validation_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                lab_id TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL,
                detail_json TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS artifacts (
                artifact_id TEXT PRIMARY KEY,
                lab_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                body_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )

    def close(self) -> None:
        self.db.close()

    def get_by_key(self, key: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM labs WHERE idempotency_key = ?", (key,)).fetchone()
        return _lab(row) if row else None

    def get(self, lab_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM labs WHERE lab_id = ?", (lab_id,)).fetchone()
        return _lab(row) if row else None

    def insert(self, lab: dict[str, Any]) -> dict[str, Any]:
        self.db.execute(
            """
            INSERT INTO labs (
                lab_id, session_id, intent, topology_json, phase, idempotency_key,
                validation_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lab["lab_id"],
                lab["session_id"],
                lab["intent"],
                json.dumps(lab["topology"]),
                lab["phase"],
                lab.get("idempotency_key"),
                None,
                lab["created_at"],
                lab["updated_at"],
            ),
        )
        saved = self.get(lab["lab_id"])
        assert saved is not None
        return saved

    def save_phase(self, lab_id: str, phase: str, validation: dict[str, Any] | None = None) -> dict[str, Any]:
        lab = self.get(lab_id)
        assert lab is not None
        self.db.execute(
            """
            UPDATE labs SET phase = ?, validation_json = ?, updated_at = ? WHERE lab_id = ?
            """,
            (
                phase,
                json.dumps(validation) if validation is not None else (
                    json.dumps(lab["validation"]) if lab.get("validation") is not None else None
                ),
                utc_now(),
                lab_id,
            ),
        )
        saved = self.get(lab_id)
        assert saved is not None
        return saved

    def add_task(self, lab_id: str, name: str, status: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
        task = {
            "task_id": new_id("task"),
            "lab_id": lab_id,
            "name": name,
            "status": status,
            "detail": detail or {},
            "updated_at": utc_now(),
        }
        self.db.execute(
            """
            INSERT INTO tasks(task_id, lab_id, name, status, detail_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task["task_id"], lab_id, name, status, json.dumps(task["detail"]), task["updated_at"]),
        )
        publish(
            agent_id="orchestrator",
            event_type="task-updated",
            topic=f"lab/{lab_id}/task-updated",
            status=status,
            lab_id=lab_id,
            task_id=task["task_id"],
            payload={"name": name, "detail": task["detail"]},
        )
        return task

    def add_artifact(self, lab_id: str, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        artifact = {
            "artifact_id": new_id("artifact"),
            "lab_id": lab_id,
            "kind": kind,
            "body": body,
            "created_at": utc_now(),
        }
        self.db.execute(
            """
            INSERT INTO artifacts(artifact_id, lab_id, kind, body_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (artifact["artifact_id"], lab_id, kind, json.dumps(body), artifact["created_at"]),
        )
        publish(
            agent_id="orchestrator",
            event_type="artifact-created",
            topic=f"lab/{lab_id}/artifact-created",
            status="CREATED",
            lab_id=lab_id,
            payload={"artifact_id": artifact["artifact_id"], "kind": kind},
        )
        return artifact

    def artifacts(self, lab_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM artifacts WHERE lab_id = ? ORDER BY created_at", (lab_id,)
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["body"] = json.loads(item.pop("body_json"))
            items.append(item)
        return items

    def list_labs(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM labs ORDER BY created_at DESC").fetchall()
        return [_lab(row) for row in rows]

    def tasks(self, lab_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE lab_id = ? ORDER BY updated_at", (lab_id,)
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["detail"] = json.loads(item.pop("detail_json"))
            items.append(item)
        return items


def _lab(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["topology"] = json.loads(item.pop("topology_json"))
    raw = item.pop("validation_json")
    item["validation"] = json.loads(raw) if raw else None
    return item


def store() -> LabStore:
    global _store
    if _store is None:
        _store = LabStore()
    return _store


def reset_for_tests() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


def parse_intent(intent: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    text = intent or ""

    def grab(patterns: list[str], default: int) -> int:
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return int(match.group(1))
        return default

    topology = {
        "amf": grab([r"(\d+)\s*AMFs?"], 1),
        "smf": grab([r"(\d+)\s*SMFs?"], 1),
        "upf": grab([r"(\d+)\s*UPFs?"], 1),
        "gnb": grab([r"(\d+)\s*gNBs?"], 1),
        "ues": grab([r"(\d+)\s*UEs?"], 1),
        "dnn": "internet",
        "slice": "1-000001",
        "tai": "001-01-000001",
        "amf_capacity": 100,
    }
    if overrides:
        for key, value in overrides.items():
            if value is not None and key in topology:
                topology[key] = value
    return topology


def _set_phase(lab_id: str, phase: str, session_id: str, validation: dict[str, Any] | None = None) -> dict[str, Any]:
    lab = store().save_phase(lab_id, phase, validation)
    publish(
        agent_id="orchestrator",
        event_type="phase-changed",
        topic=f"lab/{lab_id}/phase-changed",
        status=phase,
        lab_id=lab_id,
        session_id=session_id,
        payload={"phase": phase},
    )
    return lab


def create_lab(
    intent: str,
    *,
    amf_capacity: int | None = None,
    idempotency_key: str | None = None,
    topology_overrides: dict[str, Any] | None = None,
) -> Any:
    if idempotency_key:
        existing = store().get_by_key(idempotency_key)
        if existing:
            return existing
    overrides = dict(topology_overrides or {})
    if amf_capacity is not None:
        overrides["amf_capacity"] = amf_capacity
    topology = parse_intent(intent, overrides)
    if any(topology[name] != 1 for name in ("amf", "smf", "upf", "gnb")):
        return fail(400, "UNSUPPORTED_TOPOLOGY", "This host runs one AMF, one SMF, one UPF, and one gNB")
    if not 1 <= int(topology["ues"]) <= MAX_UES:
        return fail(400, "INVALID_REQUEST", f"UE count must be 1..{MAX_UES}")
    now = utc_now()
    lab = store().insert(
        {
            "lab_id": new_id("lab"),
            "session_id": new_id("session"),
            "intent": intent,
            "topology": topology,
            "phase": "CREATED",
            "idempotency_key": idempotency_key,
            "created_at": now,
            "updated_at": now,
        }
    )
    publish(
        agent_id="orchestrator",
        event_type="lab-created",
        topic=f"lab/{lab['lab_id']}/created",
        status="CREATED",
        lab_id=lab["lab_id"],
        session_id=lab["session_id"],
        payload={"intent": intent, "topology": topology},
    )
    store().add_artifact(lab["lab_id"], "topology", topology)
    return lab


def _call(method: str, url: str, **kwargs: Any):
    headers = dict(INTERNAL_HEADERS)
    extra = kwargs.pop("headers", None)
    if extra:
        headers.update(extra)
    return request_json(method, url, headers=headers, **kwargs)


def deploy_lab(lab_id: str) -> Any:
    lab = store().get(lab_id)
    if lab is None:
        return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
    if lab["phase"] in {"READY", "TERMINATED"}:
        return lab
    topology = lab["topology"]
    session_id = lab["session_id"]
    urls = service_urls()
    _set_phase(lab_id, "DEPLOYING", session_id)
    store().add_task(lab_id, "set-amf-capacity", "RUNNING")
    capacity = _call(
        "POST",
        f"{urls['amf']}/amf/admin/set-capacity",
        json_body={"lab_id": lab_id, "capacity": topology["amf_capacity"]},
    )
    if not capacity.ok:
        return _fail_lab(lab, "AMF_UNAVAILABLE", capacity.message())

    for nf_type, key, instance_id in (
        ("AMF", "amf", "amf-1"),
        ("SMF", "smf", "smf-1"),
        ("UPF", "upf", "upf-1"),
    ):
        registered = _call(
            "POST",
            f"{urls['nrf']}/nnrf-nfm/v1/nf-instances",
            json_body={
                "nf_instance_id": instance_id,
                "nf_type": nf_type,
                "endpoint": urls[key],
                "status": "REGISTERED",
                "health": "HEALTHY",
                "capacity": topology["amf_capacity"] if nf_type == "AMF" else None,
                "lab_id": lab_id,
            },
        )
        if not registered.ok:
            return _fail_lab(lab, "NRF_REGISTER_FAILED", registered.message())

    _set_phase(lab_id, "REGISTERING", session_id)
    gnb = _call(
        "POST",
        f"{urls['ran']}/gnb",
        json_body={"lab_id": lab_id, "gnb_id": "gnb-1", "tai": topology["tai"], "session_id": session_id},
    )
    if not gnb.ok:
        return _fail_lab(lab, "GNB_CREATE_FAILED", gnb.message())
    started = _call(
        "POST",
        f"{urls['ran']}/gnb/gnb-1/start",
        json_body={"lab_id": lab_id, "session_id": session_id},
    )
    if not started.ok:
        return _fail_lab(lab, "GNB_START_FAILED", started.message())
    created = _call(
        "POST",
        f"{urls['ran']}/ues",
        json_body={
            "lab_id": lab_id,
            "gnb_id": "gnb-1",
            "count": topology["ues"],
            "dnn": topology["dnn"],
            "slice": topology["slice"],
            "session_id": session_id,
        },
    )
    if not created.ok:
        return _fail_lab(lab, "UE_CREATE_FAILED", created.message())
    attached = _call(
        "POST",
        f"{urls['ran']}/ues/attach-all",
        json_body={"lab_id": lab_id, "session_id": session_id},
    )
    if not attached.ok:
        return _fail_lab(lab, "ATTACH_FAILED", attached.message())
    results = attached.body.get("results") or []
    failures = [item for item in results if not item.get("ok")]
    congestion = [item for item in failures if item.get("cause") == "CONGESTION"]
    if congestion and len(congestion) == len(failures):
        _call("POST", f"{urls['assurance']}/assurance/observe", json_body={"lab_id": lab_id})
        lab = _set_phase(lab_id, "AWAITING_APPROVAL", session_id)
        store().add_task(lab_id, "await-capacity-approval", "WAITING", {"failures": congestion})
        return lab
    if failures:
        return _fail_lab(lab, failures[0].get("cause") or "REGISTRATION_FAILED", "UE registration failed")

    return _finish_sessions(lab_id)


def _finish_sessions(lab_id: str) -> Any:
    lab = store().get(lab_id)
    assert lab is not None
    urls = service_urls()
    session_id = lab["session_id"]
    _set_phase(lab_id, "SESSIONS", session_id)
    sessions = _call(
        "POST",
        f"{urls['ran']}/ues/pdu-sessions",
        json_body={"lab_id": lab_id, "session_id": session_id},
    )
    if not sessions.ok:
        return _fail_lab(lab, "SESSION_FAILED", sessions.message())
    session_results = sessions.body.get("results") or []
    session_failures = [item for item in session_results if not item.get("ok")]
    if session_failures:
        causes = {item.get("cause") for item in session_failures}
        if causes == {"NO_HEALTHY_UPF"}:
            _call("POST", f"{urls['assurance']}/assurance/observe", json_body={"lab_id": lab_id})
            lab = _set_phase(lab_id, "AWAITING_APPROVAL", session_id)
            store().add_task(lab_id, "await-upf-approval", "WAITING", {"failures": session_failures})
            return lab
        return _fail_lab(lab, session_failures[0].get("cause") or "SESSION_FAILED", "PDU session failed")
    traffic = _call(
        "POST",
        f"{urls['ran']}/ues/generate-traffic",
        json_body={"lab_id": lab_id, "session_id": session_id},
    )
    if not traffic.ok or any(not item.get("ok") for item in traffic.body.get("results") or []):
        return _fail_lab(lab, "TEST_PACKET_FAILED", "A test packet failed")
    return _validate(lab_id)


def _validate(lab_id: str) -> Any:
    lab = store().get(lab_id)
    assert lab is not None
    report = validate_lab(lab_id)
    phase = "READY" if report["ok"] else "DEGRADED"
    lab = _set_phase(lab_id, "VALIDATING", lab["session_id"], report)
    lab = _set_phase(lab_id, phase, lab["session_id"], report)
    store().add_artifact(lab_id, "validation_report", report)
    topic = f"lab/{lab_id}/ready" if report["ok"] else f"lab/{lab_id}/failed"
    publish(
        agent_id="orchestrator",
        event_type="validation-completed",
        topic=topic,
        status=phase,
        lab_id=lab_id,
        session_id=lab["session_id"],
        payload=report,
    )
    if report["ok"]:
        _snapshot(lab_id)
    return store().get(lab_id)


def validate_lab(lab_id: str) -> dict[str, Any]:
    lab = store().get(lab_id)
    if lab is None:
        return {"ok": False, "checks": [{"name": "lab", "ok": False, "detail": "missing"}]}
    urls = service_urls()
    topology = lab["topology"]
    checks = []
    nrf = _call("GET", f"{urls['nrf']}/nnrf-nfm/v1/nf-instances")
    items = nrf.body.get("items") or [] if nrf.ok else []
    for nf_type in ("AMF", "SMF", "UPF"):
        match = [
            item
            for item in items
            if item.get("nf_type") == nf_type
            and item.get("status") == "REGISTERED"
            and item.get("health") == "HEALTHY"
        ]
        checks.append({"name": f"nrf-{nf_type.lower()}", "ok": bool(match)})
    ran = _call("GET", f"{urls['ran']}/ues", params={"lab_id": lab_id})
    ues = ran.body.get("items") or [] if ran.ok else []
    active = [ue for ue in ues if ue.get("state") == "SESSION_ACTIVE"]
    checks.append({"name": "ue-count", "ok": len(ues) >= topology["ues"]})
    checks.append({"name": "sessions", "ok": len(active) >= topology["ues"]})
    kpis = _call("GET", f"{urls['ran']}/kpis", params={"lab_id": lab_id})
    checks.append({"name": "gnb-active", "ok": kpis.ok and kpis.body.get("gnb_state") == "ACTIVE"})
    smf = _call("GET", f"{urls['smf']}/nsmf-pdusession/v1/pdu-sessions", params={"lab_id": lab_id})
    smf_active = [
        item for item in (smf.body.get("items") or []) if item.get("state") == "ACTIVE"
    ] if smf.ok else []
    checks.append({"name": "smf-sessions", "ok": len(smf_active) >= topology["ues"]})
    upf = _call("GET", f"{urls['upf']}/upf/sessions", params={"lab_id": lab_id})
    upf_items = upf.body.get("items") or [] if upf.ok else []
    upf_ok = [
        item
        for item in upf_items
        if item.get("state") == "ACTIVE" and item.get("uplink_packets", 0) >= 1
    ]
    checks.append({"name": "upf-packets", "ok": len(upf_ok) >= topology["ues"]})
    return {"ok": all(check["ok"] for check in checks), "checks": checks}


def _snapshot(lab_id: str) -> None:
    urls = service_urls()
    ues = _call("GET", f"{urls['ran']}/ues", params={"lab_id": lab_id})
    sessions = _call("GET", f"{urls['smf']}/nsmf-pdusession/v1/pdu-sessions", params={"lab_id": lab_id})
    incidents = _call("GET", f"{urls['assurance']}/assurance/incidents", params={"lab_id": lab_id})
    store().add_artifact(lab_id, "ue_list", ues.body if ues.ok else {"error": ues.message()})
    store().add_artifact(lab_id, "session_list", sessions.body if sessions.ok else {"error": sessions.message()})
    store().add_artifact(lab_id, "incident_report", incidents.body if incidents.ok else {"error": incidents.message()})


def _fail_lab(lab: dict[str, Any], cause: str, message: str) -> Any:
    _set_phase(lab["lab_id"], "FAILED", lab["session_id"], {"ok": False, "cause": cause, "message": message})
    publish(
        agent_id="orchestrator",
        event_type="lab-failed",
        topic=f"lab/{lab['lab_id']}/failed",
        status="FAILED",
        lab_id=lab["lab_id"],
        session_id=lab["session_id"],
        payload={"cause": cause, "message": message},
    )
    return fail(409, cause, message)


def terminate_lab(lab_id: str) -> Any:
    lab = store().get(lab_id)
    if lab is None:
        return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
    urls = service_urls()
    _call(
        "POST",
        f"{urls['ran']}/gnb/gnb-1/stop",
        json_body={"lab_id": lab_id, "session_id": lab["session_id"]},
    )
    lab = _set_phase(lab_id, "TERMINATED", lab["session_id"])
    publish(
        agent_id="orchestrator",
        event_type="lab-terminated",
        topic=f"lab/{lab_id}/terminated",
        status="TERMINATED",
        lab_id=lab_id,
        session_id=lab["session_id"],
        payload={"phase": "TERMINATED"},
    )
    return lab


def apply_remediation(lab_id: str, incident_id: str) -> Any:
    lab = store().get(lab_id)
    if lab is None:
        return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
    urls = service_urls()
    applied = _call("POST", f"{urls['assurance']}/assurance/incidents/{incident_id}/apply")
    if not applied.ok:
        return fail(applied.status, applied.cause() or "APPLY_FAILED", applied.message())
    retried = _call(
        "POST",
        f"{urls['ran']}/ues/attach-all",
        json_body={"lab_id": lab_id, "session_id": lab["session_id"]},
    )
    if not retried.ok:
        return fail(retried.status, retried.cause() or "RETRY_FAILED", retried.message())
    finished = _finish_sessions(lab_id)
    if not isinstance(finished, dict):
        return finished
    recovered = finished.get("phase") == "READY"
    _call(
        "POST",
        f"{urls['assurance']}/assurance/incidents/{incident_id}/verify",
        json_body={"recovered": recovered, "detail": finished.get("validation")},
    )
    store().add_artifact(
        lab_id,
        "remediation_decision",
        {"incident_id": incident_id, "recovered": recovered},
    )
    return store().get(lab_id)


def exercise_upf_failure(lab_id: str) -> Any:
    lab = store().get(lab_id)
    if lab is None:
        return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
    urls = service_urls()
    fault = _call(
        "POST",
        f"{urls['upf']}/upf/admin/inject-fault",
        json_body={"fault": "unhealthy", "lab_id": lab_id},
    )
    if not fault.ok:
        return fail(fault.status, fault.cause() or "FAULT_FAILED", fault.message())
    extra = _call(
        "POST",
        f"{urls['ran']}/ues",
        json_body={"lab_id": lab_id, "gnb_id": "gnb-1", "count": 1, "session_id": lab["session_id"]},
    )
    if not extra.ok:
        return fail(extra.status, extra.cause() or "UE_CREATE_FAILED", extra.message())
    ue_id = extra.body["items"][0]["ue_id"]
    attached = _call(
        "POST",
        f"{urls['ran']}/ues/{ue_id}/attach",
        json_body={"lab_id": lab_id, "session_id": lab["session_id"]},
    )
    if not isinstance(attached.body, dict) or not attached.ok:
        return fail(attached.status, attached.cause() or "ATTACH_FAILED", attached.message())
    session = _call(
        "POST",
        f"{urls['ran']}/ues/{ue_id}/pdu-session",
        json_body={"lab_id": lab_id, "session_id": lab["session_id"]},
    )
    _call("POST", f"{urls['assurance']}/assurance/observe", json_body={"lab_id": lab_id})
    # The new UE is outside the original topology count. Validation still
    # requires the original UEs. Raise the expected count so recovery includes it.
    topology = dict(lab["topology"])
    topology["ues"] = topology["ues"] + 1
    store().db.execute(
        "UPDATE labs SET topology_json = ? WHERE lab_id = ?",
        (json.dumps(topology), lab_id),
    )
    lab = _set_phase(lab_id, "AWAITING_APPROVAL", lab["session_id"])
    return {
        "lab": lab,
        "attempt": {
            "ue_id": ue_id,
            "ok": session.ok,
            "cause": session.cause(),
        },
    }


def inject_amf_overload(lab_id: str) -> Any:
    """Drop capacity to 3 and attempt two more registrations on an existing lab."""
    lab = store().get(lab_id)
    if lab is None:
        return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
    urls = service_urls()
    _call(
        "POST",
        f"{urls['amf']}/amf/admin/set-capacity",
        json_body={"lab_id": lab_id, "capacity": 3},
    )
    extra = _call(
        "POST",
        f"{urls['ran']}/ues",
        json_body={"lab_id": lab_id, "count": 2, "gnb_id": "gnb-1", "session_id": lab["session_id"]},
    )
    attached = _call(
        "POST",
        f"{urls['ran']}/ues/attach-all",
        json_body={"lab_id": lab_id, "session_id": lab["session_id"]},
    )
    _call("POST", f"{urls['assurance']}/assurance/observe", json_body={"lab_id": lab_id})
    lab = _set_phase(lab_id, "AWAITING_APPROVAL", lab["session_id"])
    return {"lab": lab, "created": extra.body, "attach": attached.body}


def degrade_gnb(lab_id: str) -> Any:
    lab = store().get(lab_id)
    if lab is None:
        return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
    urls = service_urls()
    result = _call(
        "POST",
        f"{urls['ran']}/faults",
        json_body={"lab_id": lab_id, "gnb_id": "gnb-1", "target": "gnb", "fault": "degrade"},
    )
    _call("POST", f"{urls['assurance']}/assurance/observe", json_body={"lab_id": lab_id})
    lab = _set_phase(lab_id, "AWAITING_APPROVAL", lab["session_id"])
    return {"lab": lab, "gnb": result.body if result.ok else {"cause": result.cause()}}


def build_report(lab_id: str) -> dict[str, Any] | None:
    lab = store().get(lab_id)
    if lab is None:
        return None
    urls = service_urls()
    ues = _call("GET", f"{urls['ran']}/ues", params={"lab_id": lab_id})
    sessions = _call("GET", f"{urls['smf']}/nsmf-pdusession/v1/pdu-sessions", params={"lab_id": lab_id})
    incidents = _call("GET", f"{urls['assurance']}/assurance/incidents", params={"lab_id": lab_id})
    return {
        "lab_id": lab_id,
        "session_id": lab["session_id"],
        "phase": lab["phase"],
        "intent": lab["intent"],
        "topology": lab["topology"],
        "validation": lab.get("validation"),
        "timeline": list_events(lab_id=lab_id, limit=1000),
        "tasks": store().tasks(lab_id),
        "artifacts": store().artifacts(lab_id),
        "ues": ues.body.get("items") if ues.ok else [],
        "sessions": sessions.body.get("items") if sessions.ok else [],
        "incidents": incidents.body.get("items") if incidents.ok else [],
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# Lab report {report['lab_id']}",
        "",
        f"- Phase: `{report['phase']}`",
        f"- Session: `{report['session_id']}`",
        f"- Intent: {report['intent']}",
        "",
        "## Topology",
        "",
        "```json",
        json.dumps(report["topology"], indent=2),
        "```",
        "",
        "## Validation",
        "",
        "```json",
        json.dumps(report.get("validation"), indent=2),
        "```",
        "",
        "## UEs",
        "",
        "| UE | State | Session | IP | Last error |",
        "| --- | --- | --- | --- | --- |",
    ]
    for ue in report.get("ues") or []:
        lines.append(
            f"| {ue.get('ue_id')} | {ue.get('state')} | {ue.get('session_id') or ''} | {ue.get('ue_ip') or ''} | {ue.get('last_error') or ''} |"
        )
    lines.extend(["", "## Sessions", "", "| Session | UE | IP | State | UPF |", "| --- | --- | --- | --- | --- |"])
    for session in report.get("sessions") or []:
        lines.append(
            f"| {session.get('session_id')} | {session.get('ue_id')} | {session.get('ue_ip')} | {session.get('state')} | {session.get('upf_instance_id')} |"
        )
    lines.extend(["", "## Incidents", ""])
    incidents = report.get("incidents") or []
    if not incidents:
        lines.append("None.")
    for incident in incidents:
        proposal = incident.get("proposal") or {}
        lines.append(
            f"- `{incident.get('incident_id')}` {incident.get('status')}: {incident.get('diagnosis')} Proposal: {proposal.get('description')}"
        )
    lines.extend(["", "## Timeline", "", "| Time | Agent | Topic | Status |", "| --- | --- | --- | --- |"])
    for event in report.get("timeline") or []:
        lines.append(
            f"| {event.get('timestamp')} | {event.get('agent_id')} | {event.get('topic')} | {event.get('status')} |"
        )
    lines.append("")
    return "\n".join(lines)


def settings_page(settings: LlmSettings, notice: str = "") -> str:
    key_state = "An API key is saved." if settings.api_key else "No API key saved yet."
    notice_html = f"<p class='notice'>{escape(notice)}</p>" if notice else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>5G lab model settings</title>
  <style>
    body {{ font-family: sans-serif; margin: 2rem auto; max-width: 40rem; line-height: 1.4; }}
    label {{ display: block; margin-top: 1rem; font-weight: 600; }}
    input {{ width: 100%; padding: 0.5rem; box-sizing: border-box; }}
    button {{ margin-top: 1rem; padding: 0.5rem 1rem; }}
    .notice {{ background: #eef6ee; padding: 0.5rem 0.75rem; }}
  </style>
</head>
<body>
  <h1>Shared model</h1>
  <p>Every lab agent uses this one OpenAI-compatible endpoint. Leave the API key blank to keep the saved key.</p>
  {notice_html}
  <form method="post" action="/settings">
    <label for="base_url">API base URL</label>
    <input id="base_url" name="base_url" value="{escape(settings.base_url)}" placeholder="https://api.openai.com/v1" required>
    <label for="model">Model</label>
    <input id="model" name="model" value="{escape(settings.model)}" placeholder="gpt-4o-mini" required>
    <label for="api_key">API key</label>
    <input id="api_key" name="api_key" type="password" placeholder="leave blank to keep the current key" autocomplete="off">
    <button type="submit">Save</button>
  </form>
  <p>{escape(key_state)}</p>
  <p>SAM model name that will be applied: <code>{escape(sam_model_name(settings.model) or "(unset)")}</code></p>
</body>
</html>
"""


def save_settings(base_url: str, model: str, api_key: str | None) -> LlmSettings:
    return save_llm_settings(base_url=base_url, model=model, api_key=api_key)


def current_settings() -> LlmSettings:
    return load_llm_settings()
