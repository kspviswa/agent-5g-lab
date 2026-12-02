"""Orchestrator HTTP API, including the shared model settings page."""

from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from services.orchestrator import pages, workflow
from shared.lab5g.events import list_events
from shared.lab5g.http import request_json, service_urls
from shared.lab5g.rbac import require
from shared.lab5g.web import fail, instrument


class CreateLab(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    intent: str
    amf_capacity: int | None = Field(default=None, alias="amfCapacity")
    idempotency_key: str | None = Field(default=None, alias="idempotencyKey")


class IncidentBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    incident_id: str = Field(alias="incidentId")


def create_app() -> FastAPI:
    app = FastAPI(title="Lab Orchestrator", version="0.1.0")
    instrument(app, "orchestrator")

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        return HTMLResponse(pages.home_page(error=request.query_params.get("error", "")))

    @app.get("/ui/labs/{lab_id}", response_class=HTMLResponse)
    def ui_lab(lab_id: str, request: Request) -> HTMLResponse:
        body = pages.lab_page(lab_id, error=request.query_params.get("error", ""))
        if body is None:
            return HTMLResponse(pages.home_page(error=f"No lab {lab_id}"), status_code=404)
        return HTMLResponse(body)

    @app.post("/ui/labs")
    async def ui_create(request: Request) -> RedirectResponse:
        form = await _form(request)
        raw_capacity = form.get("amf_capacity", "").strip()
        capacity = None
        if raw_capacity:
            try:
                capacity = int(raw_capacity)
            except ValueError:
                return pages._redirect_home("AMF capacity must be a whole number.")
        return pages.create_and_deploy(form.get("intent", "").strip(), capacity)

    @app.post("/ui/scenarios/{kind}")
    def ui_scenario(kind: str) -> RedirectResponse:
        if kind not in {"happy", "overload", "upf"}:
            return pages._redirect_home("Unknown scenario.")
        return pages.run_scenario(kind)

    @app.post("/ui/labs/{lab_id}/approve")
    async def ui_approve(lab_id: str, request: Request) -> RedirectResponse:
        form = await _form(request)
        return pages.decide_incident(lab_id, form.get("incident_id", ""), "approved")

    @app.post("/ui/labs/{lab_id}/reject")
    async def ui_reject(lab_id: str, request: Request) -> RedirectResponse:
        form = await _form(request)
        return pages.decide_incident(lab_id, form.get("incident_id", ""), "rejected")

    @app.post("/ui/labs/{lab_id}/apply")
    async def ui_apply(lab_id: str, request: Request) -> RedirectResponse:
        form = await _form(request)
        return pages.apply_incident(lab_id, form.get("incident_id", ""))

    @app.post("/ui/labs/{lab_id}/deploy")
    def ui_deploy(lab_id: str) -> RedirectResponse:
        return pages.redeploy(lab_id)

    @app.post("/ui/labs/{lab_id}/upf")
    def ui_upf(lab_id: str) -> RedirectResponse:
        return pages.inject_fault(lab_id, "upf")

    @app.post("/ui/labs/{lab_id}/overload")
    def ui_overload(lab_id: str) -> RedirectResponse:
        return pages.inject_fault(lab_id, "overload")

    @app.post("/ui/labs/{lab_id}/gnb")
    def ui_gnb(lab_id: str) -> RedirectResponse:
        return pages.inject_fault(lab_id, "gnb")

    @app.get("/settings", response_class=HTMLResponse)
    def get_settings() -> HTMLResponse:
        return HTMLResponse(pages.settings_page())

    @app.post("/settings", response_class=HTMLResponse)
    async def post_settings(request: Request) -> HTMLResponse:
        form = await _form(request)
        workflow.save_settings(
            form.get("base_url", ""),
            form.get("model", ""),
            form.get("api_key") or None,
        )
        return HTMLResponse(pages.settings_page("Saved. All seven agents use this model."))

    @app.get("/api/settings")
    def get_api_settings() -> dict[str, Any]:
        return workflow.current_settings().public()

    @app.post("/labs")
    def post_lab(body: CreateLab, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return workflow.create_lab(
            body.intent,
            amf_capacity=body.amf_capacity,
            idempotency_key=body.idempotency_key,
        )

    @app.post("/labs/{lab_id}/terminate")
    def post_terminate(lab_id: str, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return workflow.terminate_lab(lab_id)

    @app.post("/labs/{lab_id}/deploy")
    def post_deploy(lab_id: str, identity: str = Depends(require("operate"))) -> Any:
        del identity
        return workflow.deploy_lab(lab_id)

    @app.get("/labs/{lab_id}")
    def get_lab(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        lab = workflow.store().get(lab_id)
        if lab is None:
            return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
        return lab

    @app.get("/labs/{lab_id}/events")
    def get_events(
        lab_id: str, after: int = 0, identity: str = Depends(require("read"))
    ) -> Any:
        del identity
        events = list_events(lab_id=lab_id, after_id=after)
        return {"items": events, "count": len(events)}

    @app.get("/labs/{lab_id}/incidents")
    def get_incidents(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        urls = service_urls()
        result = request_json(
            "GET",
            f"{urls['assurance']}/assurance/incidents",
            params={"lab_id": lab_id},
            headers={"X-Lab-Role": "observer", "X-Lab-Identity": identity},
        )
        if not result.ok:
            return fail(result.status, result.cause() or "ASSURANCE_UNAVAILABLE", result.message())
        return result.body

    @app.post("/labs/{lab_id}/remediation/approve")
    def approve(
        lab_id: str, body: IncidentBody, identity: str = Depends(require("approve"))
    ) -> Any:
        return _decide(lab_id, body.incident_id, "approved", identity)

    @app.post("/labs/{lab_id}/remediation/reject")
    def reject(
        lab_id: str, body: IncidentBody, identity: str = Depends(require("approve"))
    ) -> Any:
        return _decide(lab_id, body.incident_id, "rejected", identity)

    @app.post("/labs/{lab_id}/remediation/apply")
    def apply(
        lab_id: str, body: IncidentBody, identity: str = Depends(require("operate"))
    ) -> Any:
        del identity
        return workflow.apply_remediation(lab_id, body.incident_id)

    @app.post("/labs/{lab_id}/faults/amf-overload")
    def amf_overload(lab_id: str, identity: str = Depends(require("inject"))) -> Any:
        del identity
        return workflow.inject_amf_overload(lab_id)

    @app.post("/labs/{lab_id}/faults/upf")
    def upf_fault(lab_id: str, identity: str = Depends(require("inject"))) -> Any:
        del identity
        return workflow.exercise_upf_failure(lab_id)

    @app.post("/labs/{lab_id}/faults/gnb")
    def gnb_fault(lab_id: str, identity: str = Depends(require("inject"))) -> Any:
        del identity
        return workflow.degrade_gnb(lab_id)

    @app.get("/labs/{lab_id}/report")
    def report(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        body = workflow.build_report(lab_id)
        if body is None:
            return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
        return body

    @app.get("/labs/{lab_id}/report.md", response_class=PlainTextResponse)
    def report_md(lab_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        body = workflow.build_report(lab_id)
        if body is None:
            return fail(404, "LAB_NOT_FOUND", f"No lab {lab_id}")
        return PlainTextResponse(workflow.render_markdown(body))

    return app


async def _form(request: Request) -> dict[str, str]:
    parsed = parse_qs((await request.body()).decode())
    return {key: values[0] if values else "" for key, values in parsed.items()}


def _decide(lab_id: str, incident_id: str, decision: str, identity: str) -> Any:
    del lab_id
    urls = service_urls()
    result = request_json(
        "POST",
        f"{urls['assurance']}/assurance/incidents/{incident_id}/decide",
        json_body={"decision": decision},
        headers={"X-Lab-Role": "approver", "X-Lab-Identity": identity},
    )
    if not result.ok:
        return fail(result.status, result.cause() or "DECISION_FAILED", result.message())
    return result.body
