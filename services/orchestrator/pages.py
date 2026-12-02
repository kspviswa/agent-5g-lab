"""Operator pages. The browser is the human approver."""

import json
from html import escape
from typing import Any
from urllib.parse import quote

from fastapi.responses import JSONResponse, RedirectResponse

from services.assurance.service import decide
from services.orchestrator import workflow
from services.orchestrator.html import page
from shared.lab5g.http import request_json, service_urls

DEFAULT_INTENT = "Create a 5G lab with 1 AMF, 1 SMF, 1 UPF, 1 gNB, and 5 UEs."


def _error_text(result: Any) -> str | None:
    if not isinstance(result, JSONResponse):
        return None
    try:
        body = json.loads(result.body)
    except ValueError:
        return "The lab request failed."
    detail = body.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("cause") or "The lab request failed.")
    if detail:
        return str(detail)
    return "The lab request failed."


def _redirect_lab(lab_id: str, error: str | None = None) -> RedirectResponse:
    url = f"/ui/labs/{lab_id}"
    if error:
        url += "?error=" + quote(error)
    return RedirectResponse(url, status_code=303)


def _redirect_home(error: str) -> RedirectResponse:
    return RedirectResponse("/?error=" + quote(error), status_code=303)


def health_rows() -> list[tuple[str, str, str]]:
    rows = []
    for name, base in service_urls().items():
        result = request_json("GET", f"{base}/health", timeout=1.5)
        state = "up" if result.ok else "down"
        rows.append((name, base, state))
    return rows


def home_page(notice: str = "", error: str = "") -> str:
    labs = workflow.store().list_labs()
    lab_rows = []
    for lab in labs:
        lab_rows.append(
            "<tr>"
            f"<td><a href='/ui/labs/{escape(lab['lab_id'])}'>{escape(lab['lab_id'])}</a></td>"
            f"<td class='phase'>{escape(lab['phase'])}</td>"
            f"<td>{escape(lab['intent'][:80])}</td>"
            "</tr>"
        )
    if not lab_rows:
        lab_rows.append("<tr><td colspan='3'>No labs yet.</td></tr>")
    health = "".join(
        f"<li>{escape(name)} <code>{escape(url)}</code> {escape(state)}</li>"
        for name, url, state in health_rows()
    )
    error_html = f"<p class='error'>{escape(error)}</p>" if error else ""
    body = f"""
    {error_html}
    <div class="card">
      <h2>Run a scenario</h2>
      <form method="post" action="/ui/scenarios/happy"><button type="submit">Happy path</button></form>
      <form method="post" action="/ui/scenarios/overload"><button type="submit">AMF overload</button></form>
      <form method="post" action="/ui/scenarios/upf"><button type="submit">UPF failure</button></form>
      <p>Overload stops for approval. Open the lab and approve the proposal.</p>
    </div>
    <form method="post" action="/ui/labs">
      <label for="intent">Intent</label>
      <textarea id="intent" name="intent" rows="3" required>{escape(DEFAULT_INTENT)}</textarea>
      <label for="amf_capacity">AMF capacity (optional)</label>
      <input id="amf_capacity" name="amf_capacity" inputmode="numeric" placeholder="100">
      <button type="submit">Create and deploy</button>
    </form>
    <h2>Labs</h2>
    <table>
      <tr><th>Lab</th><th>Phase</th><th>Intent</th></tr>
      {''.join(lab_rows)}
    </table>
    <h2>Listeners</h2>
    <ul>{health}</ul>
    """
    return page("Operator", body, notice)


def settings_page(notice: str = "") -> str:
    settings = workflow.current_settings()
    key_state = "An API key is saved." if settings.api_key else "No API key saved yet."
    body = f"""
    <p>Every agent uses this one OpenAI-compatible endpoint. Leave the API key blank to keep the saved key.</p>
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
    <p>Model id sent to Agent Mesh: <code>{escape(workflow.sam_model_name(settings.model) or "(unset)")}</code></p>
    """
    return page("Shared model", body, notice)


def lab_page(lab_id: str, error: str = "") -> str | None:
    report = workflow.build_report(lab_id)
    if report is None:
        return None
    error_html = f"<p class='error'>{escape(error)}</p>" if error else ""
    ue_rows = []
    for ue in report.get("ues") or []:
        ue_rows.append(
            "<tr>"
            f"<td>{escape(str(ue.get('ue_id')))}</td>"
            f"<td>{escape(str(ue.get('state')))}</td>"
            f"<td>{escape(str(ue.get('ue_ip') or ''))}</td>"
            f"<td>{escape(str(ue.get('last_error') or ''))}</td>"
            "</tr>"
        )
    if not ue_rows:
        ue_rows.append("<tr><td colspan='4'>No UEs.</td></tr>")
    incident_blocks = []
    for incident in report.get("incidents") or []:
        proposal = incident.get("proposal") or {}
        incident_id = str(incident.get("incident_id"))
        actions = ""
        if incident.get("status") == "PROPOSED":
            actions = (
                f"<form method='post' action='/ui/labs/{escape(lab_id)}/approve'>"
                f"<input type='hidden' name='incident_id' value='{escape(incident_id)}'>"
                "<button type='submit'>Approve</button></form>"
                f"<form method='post' action='/ui/labs/{escape(lab_id)}/reject'>"
                f"<input type='hidden' name='incident_id' value='{escape(incident_id)}'>"
                "<button type='submit'>Reject</button></form>"
            )
        elif incident.get("approval_status") == "approved" and incident.get("status") == "APPROVED":
            actions = (
                f"<form method='post' action='/ui/labs/{escape(lab_id)}/apply'>"
                f"<input type='hidden' name='incident_id' value='{escape(incident_id)}'>"
                "<button type='submit'>Apply</button></form>"
            )
        incident_blocks.append(
            "<div class='card'>"
            f"<p><strong>{escape(incident_id)}</strong> {escape(str(incident.get('status')))}</p>"
            f"<p>{escape(str(incident.get('diagnosis') or ''))}</p>"
            f"<p>{escape(str(proposal.get('description') or ''))}</p>"
            f"{actions}</div>"
        )
    if not incident_blocks:
        incident_blocks.append("<p>No incidents.</p>")
    events = (report.get("timeline") or [])[-25:]
    event_rows = []
    for event in events:
        event_rows.append(
            "<tr>"
            f"<td>{escape(str(event.get('timestamp', ''))[:19])}</td>"
            f"<td>{escape(str(event.get('agent_id')))}</td>"
            f"<td>{escape(str(event.get('topic')))}</td>"
            f"<td>{escape(str(event.get('status')))}</td>"
            "</tr>"
        )
    if not event_rows:
        event_rows.append("<tr><td colspan='4'>No events.</td></tr>")
    validation = report.get("validation")
    validation_text = json.dumps(validation, indent=2) if validation else "Not validated yet."
    body = f"""
    {error_html}
    <p>Phase <span class="phase">{escape(str(report.get('phase')))}</span></p>
    <p>{escape(str(report.get('intent')))}</p>
    <p><a href="/labs/{escape(lab_id)}/report.md">Markdown report</a></p>
    <div class="card">
      <form method="post" action="/ui/labs/{escape(lab_id)}/deploy"><button type="submit">Deploy again</button></form>
      <form method="post" action="/ui/labs/{escape(lab_id)}/upf"><button type="submit">Inject UPF failure</button></form>
      <form method="post" action="/ui/labs/{escape(lab_id)}/overload"><button type="submit">Inject AMF overload</button></form>
      <form method="post" action="/ui/labs/{escape(lab_id)}/gnb"><button type="submit">Degrade gNB</button></form>
    </div>
    <h2>Incidents</h2>
    {''.join(incident_blocks)}
    <h2>UEs</h2>
    <table>
      <tr><th>UE</th><th>State</th><th>IP</th><th>Last error</th></tr>
      {''.join(ue_rows)}
    </table>
    <h2>Validation</h2>
    <pre>{escape(validation_text)}</pre>
    <h2>Recent events</h2>
    <table>
      <tr><th>Time</th><th>Agent</th><th>Topic</th><th>Status</th></tr>
      {''.join(event_rows)}
    </table>
    """
    return page(lab_id, body)


def create_and_deploy(intent: str, amf_capacity: int | None) -> RedirectResponse:
    created = workflow.create_lab(intent, amf_capacity=amf_capacity)
    error = _error_text(created)
    if error or not isinstance(created, dict):
        return _redirect_home(error or "Could not create the lab.")
    deployed = workflow.deploy_lab(created["lab_id"])
    return _redirect_lab(created["lab_id"], _error_text(deployed))


def run_scenario(kind: str) -> RedirectResponse:
    capacity = 3 if kind == "overload" else None
    created = workflow.create_lab(DEFAULT_INTENT, amf_capacity=capacity)
    error = _error_text(created)
    if error or not isinstance(created, dict):
        return _redirect_home(error or "Could not create the lab.")
    lab_id = created["lab_id"]
    deployed = workflow.deploy_lab(lab_id)
    error = _error_text(deployed)
    if error:
        return _redirect_lab(lab_id, error)
    if kind == "upf":
        failed = workflow.exercise_upf_failure(lab_id)
        error = _error_text(failed)
    return _redirect_lab(lab_id, error)


def decide_incident(lab_id: str, incident_id: str, decision: str) -> RedirectResponse:
    result = decide(incident_id, decision, "web-ui")
    return _redirect_lab(lab_id, _error_text(result))


def apply_incident(lab_id: str, incident_id: str) -> RedirectResponse:
    result = workflow.apply_remediation(lab_id, incident_id)
    return _redirect_lab(lab_id, _error_text(result))


def redeploy(lab_id: str) -> RedirectResponse:
    return _redirect_lab(lab_id, _error_text(workflow.deploy_lab(lab_id)))


def inject_fault(lab_id: str, kind: str) -> RedirectResponse:
    actions = {
        "upf": workflow.exercise_upf_failure,
        "overload": workflow.inject_amf_overload,
        "gnb": workflow.degrade_gnb,
    }
    action = actions.get(kind)
    if action is None:
        return _redirect_lab(lab_id, "Unknown fault.")
    return _redirect_lab(lab_id, _error_text(action(lab_id)))
