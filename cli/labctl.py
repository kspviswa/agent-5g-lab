"""Operator commands. Scripted demos do not need the model to be configured."""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from shared.lab5g.settings_store import load_llm_settings, sam_model_name

INTENT = "Create a 5G lab with 1 AMF, 1 SMF, 1 UPF, 1 gNB, and 5 UEs."
SERVICES = ("orchestrator", "nrf", "amf", "smf", "upf", "ran", "assurance")


def urls() -> dict[str, str]:
    return {
        "orchestrator": os.environ.get("ORCHESTRATOR_URL", "http://127.0.0.1:8100"),
        "nrf": os.environ.get("NRF_URL", "http://127.0.0.1:8101"),
        "amf": os.environ.get("AMF_URL", "http://127.0.0.1:8102"),
        "smf": os.environ.get("SMF_URL", "http://127.0.0.1:8103"),
        "upf": os.environ.get("UPF_URL", "http://127.0.0.1:8104"),
        "ran": os.environ.get("RAN_URL", "http://127.0.0.1:8105"),
        "assurance": os.environ.get("ASSURANCE_URL", "http://127.0.0.1:8106"),
    }


def headers(role: str | None = None) -> dict[str, str]:
    return {
        "X-Lab-Role": role or os.environ.get("LAB_DEFAULT_ROLE", "operator"),
        "X-Lab-Identity": os.environ.get("LAB_DEFAULT_IDENTITY", "lab-operator"),
    }


def request(method: str, url: str, *, role: str | None = None, **kwargs: Any) -> httpx.Response:
    response = httpx.request(method, url, headers=headers(role), timeout=30, **kwargs)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {url} -> {response.status_code} {response.text}")
    return response


def wait_healthy(timeout: float = 15) -> None:
    deadline = time.time() + timeout
    pending = set(SERVICES)
    while pending and time.time() < deadline:
        for name in list(pending):
            try:
                response = httpx.get(f"{urls()[name]}/health", timeout=1)
                if response.status_code == 200:
                    pending.discard(name)
            except httpx.HTTPError:
                pass
        if pending:
            time.sleep(0.2)
    if pending:
        raise SystemExit(f"services not healthy: {', '.join(sorted(pending))}. Run make run first.")
    print("healthy: " + ", ".join(SERVICES))


def _orch() -> str:
    return urls()["orchestrator"]


def create_lab(intent: str, amf_capacity: int | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"intent": intent}
    if amf_capacity is not None:
        payload["amf_capacity"] = amf_capacity
    return request("POST", f"{_orch()}/labs", json=payload).json()


def deploy(lab_id: str) -> dict[str, Any]:
    return request("POST", f"{_orch()}/labs/{lab_id}/deploy").json()


def status(lab_id: str) -> dict[str, Any]:
    return request("GET", f"{_orch()}/labs/{lab_id}", role="observer").json()


def incidents(lab_id: str) -> list[dict[str, Any]]:
    body = request("GET", f"{_orch()}/labs/{lab_id}/incidents", role="observer").json()
    return list(body.get("items") or [])


def approve(lab_id: str, incident_id: str) -> dict[str, Any]:
    return request(
        "POST",
        f"{_orch()}/labs/{lab_id}/remediation/approve",
        role="approver",
        json={"incident_id": incident_id},
    ).json()


def reject(lab_id: str, incident_id: str) -> dict[str, Any]:
    return request(
        "POST",
        f"{_orch()}/labs/{lab_id}/remediation/reject",
        role="approver",
        json={"incident_id": incident_id},
    ).json()


def apply_change(lab_id: str, incident_id: str) -> dict[str, Any]:
    return request(
        "POST",
        f"{_orch()}/labs/{lab_id}/remediation/apply",
        json={"incident_id": incident_id},
    ).json()


def write_report(lab_id: str) -> tuple[Path, Path]:
    directory = Path("reports")
    directory.mkdir(parents=True, exist_ok=True)
    body = request("GET", f"{_orch()}/labs/{lab_id}/report", role="observer").json()
    markdown = request("GET", f"{_orch()}/labs/{lab_id}/report.md", role="observer").text
    json_path = directory / f"{lab_id}.json"
    md_path = directory / f"{lab_id}.md"
    json_path.write_text(json.dumps(body, indent=2) + "\n")
    md_path.write_text(markdown)
    print(f"report {json_path}")
    print(f"report {md_path}")
    return json_path, md_path


def _proposed(lab_id: str) -> dict[str, Any]:
    open_items = [item for item in incidents(lab_id) if item.get("status") == "PROPOSED"]
    if not open_items:
        raise SystemExit(f"no proposed remediation for {lab_id}")
    return open_items[-1]


def demo_happy() -> None:
    wait_healthy()
    lab = create_lab(INTENT)
    lab_id = lab["lab_id"]
    print(f"created {lab_id}")
    lab = deploy(lab_id)
    _require_phase(lab, "READY")
    write_report(lab_id)
    print(f"happy path READY {lab_id}")


def demo_overload() -> None:
    wait_healthy()
    lab = create_lab(INTENT, amf_capacity=3)
    lab_id = lab["lab_id"]
    lab = deploy(lab_id)
    _require_phase(lab, "AWAITING_APPROVAL")
    ues = request(
        "GET", f"{urls()['ran']}/ues", role="observer", params={"lab_id": lab_id}
    ).json()["items"]
    registered = [ue for ue in ues if ue["state"] == "REGISTERED"]
    congested = [ue for ue in ues if ue.get("last_error") == "CONGESTION"]
    if len(registered) != 3 or len(congested) != 2:
        raise SystemExit(f"expected 3 registered and 2 congested, got {len(registered)} and {len(congested)}")
    incident = _proposed(lab_id)
    description = incident["proposal"]["description"]
    print(f"proposal: {description}")
    if description != "Increase AMF capacity from 3 to 10.":
        raise SystemExit(f"unexpected proposal: {description}")
    approve(lab_id, incident["incident_id"])
    lab = apply_change(lab_id, incident["incident_id"])
    _require_phase(lab, "READY")
    write_report(lab_id)
    print(f"amf overload recovered {lab_id}")


def demo_upf() -> None:
    wait_healthy()
    lab = create_lab(INTENT)
    lab_id = lab["lab_id"]
    lab = deploy(lab_id)
    _require_phase(lab, "READY")
    failure = request("POST", f"{_orch()}/labs/{lab_id}/faults/upf").json()
    if failure["attempt"]["cause"] != "NO_HEALTHY_UPF":
        raise SystemExit(f"expected NO_HEALTHY_UPF, got {failure['attempt']}")
    incident = _proposed(lab_id)
    print(f"diagnosis: {incident['diagnosis']}")
    print(f"proposal: {incident['proposal']['description']}")
    if incident["diagnosis"] != "No healthy UPF available.":
        raise SystemExit("unexpected UPF diagnosis")
    approve(lab_id, incident["incident_id"])
    lab = apply_change(lab_id, incident["incident_id"])
    _require_phase(lab, "READY")
    write_report(lab_id)
    print(f"upf failure recovered {lab_id}")


def _require_phase(lab: dict[str, Any], phase: str) -> None:
    if lab.get("phase") != phase:
        raise SystemExit(f"lab {lab.get('lab_id')} phase is {lab.get('phase')}, expected {phase}")


def follow_events(lab_id: str) -> None:
    after = 0
    try:
        while True:
            body = request(
                "GET",
                f"{_orch()}/labs/{lab_id}/events",
                role="observer",
                params={"after": after},
            ).json()
            for event in body.get("items") or []:
                print(f"{event['timestamp']} {event['topic']} {event['status']}")
                after = max(after, int(event["id"]))
            time.sleep(0.5)
    except KeyboardInterrupt:
        return


def render_sam_models() -> Path:
    settings = load_llm_settings()
    if not settings.configured:
        raise SystemExit("Set the model on http://127.0.0.1:8100/settings before syncing.")
    model_name = sam_model_name(settings.model)
    if settings.api_key:
        auth = "type: apikey\n    api_key: ${LLM_API_KEY}\n"
    else:
        auth = "type: none\n"
    root = Path("infra/solace/models")
    root.mkdir(parents=True, exist_ok=True)
    for alias, description in (
        ("general", "Shared OpenAI-compatible model for every 5G lab agent."),
        ("planning", "Same shared model as general, used by the planning alias."),
    ):
        text = (
            f"kind: model\nname: {alias}\n"
            f"description: {description}\n"
            "spec:\n"
            "  provider: custom\n"
            f"  modelName: {model_name}\n"
            "  apiBase: ${LLM_BASE_URL}\n"
            "  authConfig:\n"
            f"    {auth}"
        )
        (root / f"{alias}.yaml").write_text(text)
    print(f"wrote {root}/general.yaml and {root}/planning.yaml")
    return root


def sam_sync() -> None:
    render_sam_models()
    settings = load_llm_settings()
    binary = Path.home() / ".local/bin/solace-agent-mesh"
    if not binary.exists():
        raise SystemExit("solace-agent-mesh is not installed")
    env = os.environ.copy()
    env["LLM_BASE_URL"] = settings.base_url
    env["LLM_MODEL"] = settings.model
    env["LLM_API_KEY"] = settings.api_key
    manifest = Path("infra/solace/manifest.yaml")
    import subprocess

    probe = subprocess.run([str(binary), "--help"], capture_output=True, text=True, env=env)
    if probe.returncode != 0:
        sys.stderr.write(probe.stderr or probe.stdout)
        raise SystemExit(
            "sam --help failed. The installed build is the desktop app. "
            "This server has no display, so the window and the :8800 portal "
            "are not used. Lab demos use make run."
        )
    subprocess.run(
        [str(binary), "config", "apply", "-m", str(manifest)],
        check=True,
        env=env,
    )


def _lab_id(sub: argparse._SubParsersAction, name: str) -> argparse.ArgumentParser:
    cmd = sub.add_parser(name)
    cmd.add_argument("--lab-id", required=True)
    return cmd


def main() -> None:
    parser = argparse.ArgumentParser(description="Operate the local 5G lab")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("wait-healthy")
    sub.add_parser("demo-happy-path")
    sub.add_parser("demo-amf-overload")
    sub.add_parser("demo-upf-failure")
    create = sub.add_parser("create")
    create.add_argument("--intent", default=INTENT)
    create.add_argument("--amf-capacity", type=int)
    _lab_id(sub, "deploy")
    _lab_id(sub, "status")
    events = _lab_id(sub, "events")
    events.add_argument("--follow", action="store_true")
    _lab_id(sub, "report")
    for name in ("approve", "reject", "apply"):
        cmd = _lab_id(sub, name)
        cmd.add_argument("--incident-id", required=True)
    for name in ("inject-amf-overload", "inject-upf-failure", "degrade-gnb"):
        _lab_id(sub, name)
    sub.add_parser("sam-sync-model")
    sub.add_parser("settings")
    args = parser.parse_args()
    if args.command == "wait-healthy":
        wait_healthy()
    elif args.command == "demo-happy-path":
        demo_happy()
    elif args.command == "demo-amf-overload":
        demo_overload()
    elif args.command == "demo-upf-failure":
        demo_upf()
    elif args.command == "create":
        print(json.dumps(create_lab(args.intent, args.amf_capacity), indent=2))
    elif args.command == "deploy":
        print(json.dumps(deploy(args.lab_id), indent=2))
    elif args.command == "status":
        print(json.dumps(status(args.lab_id), indent=2))
    elif args.command == "events":
        if args.follow:
            follow_events(args.lab_id)
        else:
            body = request(
                "GET", f"{_orch()}/labs/{args.lab_id}/events", role="observer"
            ).json()
            for event in body.get("items") or []:
                print(f"{event['timestamp']} {event['topic']} {event['status']}")
    elif args.command == "report":
        write_report(args.lab_id)
    elif args.command == "approve":
        print(json.dumps(approve(args.lab_id, args.incident_id), indent=2))
    elif args.command == "reject":
        print(json.dumps(reject(args.lab_id, args.incident_id), indent=2))
    elif args.command == "apply":
        print(json.dumps(apply_change(args.lab_id, args.incident_id), indent=2))
    elif args.command == "inject-amf-overload":
        print(json.dumps(request("POST", f"{_orch()}/labs/{args.lab_id}/faults/amf-overload").json(), indent=2))
    elif args.command == "inject-upf-failure":
        print(json.dumps(request("POST", f"{_orch()}/labs/{args.lab_id}/faults/upf").json(), indent=2))
    elif args.command == "degrade-gnb":
        print(json.dumps(request("POST", f"{_orch()}/labs/{args.lab_id}/faults/gnb").json(), indent=2))
    elif args.command == "sam-sync-model":
        sam_sync()
    elif args.command == "settings":
        print(json.dumps(load_llm_settings().public(), indent=2))
    else:
        parser.error(args.command)


if __name__ == "__main__":
    main()
