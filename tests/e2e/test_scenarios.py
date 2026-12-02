import socket

import httpx
import pytest

from services.runtime import start_listeners, stop_listeners


def _port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def stack(monkeypatch):
    ports = {
        "ORCHESTRATOR_PORT": _port(),
        "NRF_PORT": _port(),
        "AMF_PORT": _port(),
        "SMF_PORT": _port(),
        "UPF_PORT": _port(),
        "RAN_PORT": _port(),
        "ASSURANCE_PORT": _port(),
    }
    names = {
        "ORCHESTRATOR_PORT": "ORCHESTRATOR_URL",
        "NRF_PORT": "NRF_URL",
        "AMF_PORT": "AMF_URL",
        "SMF_PORT": "SMF_URL",
        "UPF_PORT": "UPF_URL",
        "RAN_PORT": "RAN_URL",
        "ASSURANCE_PORT": "ASSURANCE_URL",
    }
    for env_name, port in ports.items():
        monkeypatch.setenv(env_name, str(port))
        monkeypatch.setenv(names[env_name], f"http://127.0.0.1:{port}")
    servers, threads = start_listeners()
    yield {key.replace("_PORT", "").lower(): port for key, port in ports.items()}
    stop_listeners(servers, threads)


def _headers(role: str = "operator") -> dict[str, str]:
    return {"X-Lab-Role": role, "X-Lab-Identity": "test"}


def _json(method: str, url: str, role: str = "operator", **kwargs):
    response = httpx.request(method, url, headers=_headers(role), timeout=20, **kwargs)
    assert response.status_code < 400, response.text
    if response.headers.get("content-type", "").startswith("text/plain"):
        return response.text
    return response.json()


INTENT = "Create a 5G lab with 1 AMF, 1 SMF, 1 UPF, 1 gNB, and 5 UEs."


def test_happy_path(stack):
    base = f"http://127.0.0.1:{stack['orchestrator']}"
    lab = _json("POST", f"{base}/labs", json={"intent": INTENT})
    lab = _json("POST", f"{base}/labs/{lab['lab_id']}/deploy")
    assert lab["phase"] == "READY"
    report = _json("GET", f"{base}/labs/{lab['lab_id']}/report", role="observer")
    assert len(report["ues"]) == 5
    assert all(ue["state"] == "SESSION_ACTIVE" for ue in report["ues"])
    assert len(report["sessions"]) == 5
    assert report["validation"]["ok"] is True
    markdown = _json("GET", f"{base}/labs/{lab['lab_id']}/report.md", role="observer")
    assert "READY" in markdown


def test_amf_overload_then_approved_recovery(stack):
    base = f"http://127.0.0.1:{stack['orchestrator']}"
    ran = f"http://127.0.0.1:{stack['ran']}"
    lab = _json("POST", f"{base}/labs", json={"intent": INTENT, "amf_capacity": 3})
    lab = _json("POST", f"{base}/labs/{lab['lab_id']}/deploy")
    assert lab["phase"] == "AWAITING_APPROVAL"
    ues = _json("GET", f"{ran}/ues", role="observer", params={"lab_id": lab["lab_id"]})["items"]
    assert sum(ue["state"] == "REGISTERED" for ue in ues) == 3
    assert sum(ue.get("last_error") == "CONGESTION" for ue in ues) == 2
    incidents = _json("GET", f"{base}/labs/{lab['lab_id']}/incidents", role="observer")["items"]
    incident = incidents[-1]
    assert incident["proposal"]["description"] == "Increase AMF capacity from 3 to 10."
    _json(
        "POST",
        f"{base}/labs/{lab['lab_id']}/remediation/approve",
        role="approver",
        json={"incident_id": incident["incident_id"]},
    )
    lab = _json(
        "POST",
        f"{base}/labs/{lab['lab_id']}/remediation/apply",
        json={"incident_id": incident["incident_id"]},
    )
    assert lab["phase"] == "READY"
    ues = _json("GET", f"{ran}/ues", role="observer", params={"lab_id": lab["lab_id"]})["items"]
    assert all(ue["state"] == "SESSION_ACTIVE" for ue in ues)


def test_upf_failure_then_approved_recovery(stack):
    base = f"http://127.0.0.1:{stack['orchestrator']}"
    lab = _json("POST", f"{base}/labs", json={"intent": INTENT})
    lab = _json("POST", f"{base}/labs/{lab['lab_id']}/deploy")
    assert lab["phase"] == "READY"
    failure = _json("POST", f"{base}/labs/{lab['lab_id']}/faults/upf")
    assert failure["attempt"]["cause"] == "NO_HEALTHY_UPF"
    incident = _json("GET", f"{base}/labs/{lab['lab_id']}/incidents", role="observer")["items"][-1]
    assert incident["diagnosis"] == "No healthy UPF available."
    _json(
        "POST",
        f"{base}/labs/{lab['lab_id']}/remediation/approve",
        role="approver",
        json={"incident_id": incident["incident_id"]},
    )
    lab = _json(
        "POST",
        f"{base}/labs/{lab['lab_id']}/remediation/apply",
        json={"incident_id": incident["incident_id"]},
    )
    assert lab["phase"] == "READY"


def test_reject_blocks_apply(stack):
    base = f"http://127.0.0.1:{stack['orchestrator']}"
    lab = _json("POST", f"{base}/labs", json={"intent": INTENT, "amf_capacity": 3})
    lab = _json("POST", f"{base}/labs/{lab['lab_id']}/deploy")
    incident = _json("GET", f"{base}/labs/{lab['lab_id']}/incidents", role="observer")["items"][-1]
    _json(
        "POST",
        f"{base}/labs/{lab['lab_id']}/remediation/reject",
        role="approver",
        json={"incident_id": incident["incident_id"]},
    )
    response = httpx.post(
        f"{base}/labs/{lab['lab_id']}/remediation/apply",
        headers=_headers(),
        json={"incident_id": incident["incident_id"]},
        timeout=20,
    )
    assert response.status_code == 409
    assert response.json()["detail"]["cause"] == "NOT_APPROVED"


def test_operator_ui_overload_approval(stack):
    base = f"http://127.0.0.1:{stack['orchestrator']}"
    home = httpx.get(f"{base}/", timeout=5)
    assert home.status_code == 200
    assert "Happy path" in home.text
    assert "AMF overload" in home.text
    started = httpx.post(f"{base}/ui/scenarios/overload", timeout=30, follow_redirects=True)
    assert started.status_code == 200
    assert "AWAITING_APPROVAL" in started.text
    assert "Increase AMF capacity from 3 to 10." in started.text
    incident_id = started.text.split("name='incident_id' value='", 1)[1].split("'", 1)[0]
    lab_id = started.url.path.rstrip("/").split("/")[-1]
    approved = httpx.post(
        f"{base}/ui/labs/{lab_id}/approve",
        data={"incident_id": incident_id},
        timeout=20,
        follow_redirects=True,
    )
    assert "Apply" in approved.text
    applied = httpx.post(
        f"{base}/ui/labs/{lab_id}/apply",
        data={"incident_id": incident_id},
        timeout=30,
        follow_redirects=True,
    )
    assert applied.status_code == 200
    assert "READY" in applied.text


def test_settings_page_saves_one_model(stack):
    base = f"http://127.0.0.1:{stack['orchestrator']}"
    page = httpx.get(f"{base}/settings", timeout=5)
    assert page.status_code == 200
    assert "Shared model" in page.text
    saved = httpx.post(
        f"{base}/settings",
        data={"base_url": "https://example.invalid/v1", "model": "demo-model", "api_key": "secret"},
        timeout=5,
    )
    assert saved.status_code == 200
    public = httpx.get(f"{base}/api/settings", timeout=5).json()
    assert public["base_url"] == "https://example.invalid/v1"
    assert public["model"] == "demo-model"
    assert public["api_key_set"] is True
    assert "secret" not in saved.text
