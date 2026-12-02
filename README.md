# Agent-Operated 5G Lab-as-a-Service

A local demo in which seven narrow agents deploy a simulated 5G lab, inject a fault, and recover only after a human approves the change.

This host has 3.8 GiB of RAM. The lab is one Python process and a handful of SQLite files. It does not use Docker, Postgres, Redis, or a local model server.

## What is simulated

- NRF, AMF, SMF, and UPF behavior as small JSON APIs and SQLite state
- One gNB and up to 20 UEs
- Registration, PDU session setup, and test-packet counters
- Synthetic KPIs and an append-only event log

No NAS, NGAP, SCTP, GTP-U, N1/N2/N3/N4, authentication vectors, or packet forwarding.

## What is real

- Separate agent modules, each with its own SQLite file and skill code
- Ordered workflow, idempotent lab create, retries on connection failure, and local RBAC
- Human approval before remediation
- [Solace Agent Mesh](https://docs.solace.com/Agent-Mesh/agent-mesh.htm) Desktop **2.617.0** installed as a native Linux process from the official installer

## What Agent Mesh contributes

Agent Mesh Desktop is the operator portal and agent runtime: one process with an in-memory event broker and the Agent Mesh UI. Documented UI default is `http://127.0.0.1:8800/`. Declarative agents in `infra/solace/` all reference the `general` model alias.

The desktop binary is installed at `~/.local/share/solace-agent-mesh`. On this machine it does not start yet:

```text
libwebkit2gtk-4.1.so.0: cannot open shared object file
```

`make setup` and `make install` install those libraries with sudo (`libwebkit2gtk-4.1-0`, `libgtk-3-0`, `libssl3`), then create the Python virtualenv. Launch the app after that:

```sh
export PATH="$HOME/.local/bin:$PATH"
alias sam='solace-agent-mesh'
solace-agent-mesh
sam analytics disable
```

`make run` does not start the desktop app. The lab demos call the agents' HTTP skills directly, which is what fits this machine and what works before WebKit is installed.

The lab event log is `data/events.sqlite`. The desktop in-memory broker is not a client bus for these topics unless you point the app at a separate Solace broker, which this demo does not do. `shared/lab5g/events.py` is the adapter. A Solace publisher can replace the SQLite backend later without changing the workflow.

Portal approval of a tool call is a Solace feature (`sam` task streaming `--hil-approve` / `--hil-deny`, and the built-in human-in-the-loop tools). Lab remediation uses a local approver role. That gate is not Solace RBAC.

## Shared model

Open `http://127.0.0.1:8100/settings` after `make run`. Enter one OpenAI-compatible base URL, model name, and API key. Every agent uses that one model. The key is stored in `data/settings.sqlite` (mode 0600) and is not printed back.

Scripted demos do not call the model. Skills are deterministic. If a key is set, assurance may attach a short explanation. If the call fails, the diagnosis still stands.

When the desktop app is running:

```sh
make sam-sync-model
```

That rewrites `infra/solace/models/general.yaml` and `planning.yaml` from the settings page (adding an `openai/` prefix when the model name has none) and runs `sam config apply`. The API key is passed as `${LLM_API_KEY}` and is not written into the YAML.

## Layout

| Listener | Port | SQLite file |
| --- | --- | --- |
| Orchestrator and settings | 8100 | `data/orchestrator.sqlite`, `data/settings.sqlite` |
| NRF | 8101 | `data/nrf.sqlite` |
| AMF | 8102 | `data/amf.sqlite` |
| SMF | 8103 | `data/smf.sqlite` |
| UPF | 8104 | `data/upf.sqlite` |
| RAN and UE simulator | 8105 | `data/ran.sqlite` |
| Assurance | 8106 | `data/assurance.sqlite` |

Events for every agent: `data/events.sqlite`.

## Run

```sh
make setup
make run
make demo-happy-path
make demo-amf-overload
make demo-upf-failure
make stop
```

`make test` runs the unit and end-to-end tests. They passed locally: 13 tests.

Other targets: `status`, `logs`, `events`, `report`, `approve-remediation`, `reject-remediation`, `inject-amf-overload`, `inject-upf-failure`, `degrade-gnb`. `LAB_ID` and `INCIDENT_ID` are Makefile variables.

Local RBAC is the `X-Lab-Role` header: `observer`, `operator`, or `approver`. Approve and reject require `approver`. The CLI sends that role for those commands.

## Demos

Happy path. Intent: "Create a 5G lab with 1 AMF, 1 SMF, 1 UPF, 1 gNB, and 5 UEs." Five UEs register, five PDU sessions come up, each gets a test packet, phase is `READY`, and a JSON plus Markdown report is written under `reports/`.

AMF overload. The same lab with AMF capacity 3. Three registrations succeed, two fail with `CONGESTION`. Assurance proposes `Increase AMF capacity from 3 to 10.` The demo approves that proposal, retries, and reaches `READY`.

UPF failure. A healthy lab marks the UPF unhealthy. The next PDU session fails with `No healthy UPF available.` Approval restores the UPF and the lab returns to `READY`.

Reject leaves the incident unapplied. Apply before approval returns `NOT_APPROVED`.

## Limits

- One AMF, one SMF, one UPF, and one gNB. A larger NF count is rejected.
- At most 20 UEs.
- Linux desktop Agent Mesh is experimental. This copy cannot open until WebKitGTK 4.1 is installed.
- The manifest was not applied with `sam config apply`, because the CLI cannot start without that library.
- Desktop is for local build and test. Production Kubernetes or Agent Mesh Cloud needs a Solace license. This demo uses neither.

More detail: `docs/architecture.md`, `docs/agent-skills.md`, `docs/event-topics.md`, `docs/demo-scenarios.md`, `docs/implementation-plan.md`.
