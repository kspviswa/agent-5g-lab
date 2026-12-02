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

This machine is a headless server. It has no display, so the Agent Mesh desktop window cannot run here, and `make setup` does not install WebKit or GTK.

The `sam` CLI can still run subcommands such as `sam --help` and `sam config` without opening a window. Starting `solace-agent-mesh` with no arguments tries to open that window, which fails with no `DISPLAY`. The portal at `http://127.0.0.1:8800/` is served by that desktop process, so it is not available on this host.

`make run` starts the lab listeners. The operator UI is the page on port 8100. The demos use the same listeners.

The lab event log is `data/events.sqlite`. The desktop in-memory broker is not a client bus for these topics unless you point the app at a separate Solace broker, which this demo does not do. `shared/lab5g/events.py` is the adapter. A Solace publisher can replace the SQLite backend later without changing the workflow.

Portal approval of a tool call is a Solace feature (`sam` task streaming `--hil-approve` / `--hil-deny`, and the built-in human-in-the-loop tools). Lab remediation uses a local approver role. That gate is not Solace RBAC.

## Operator UI

After `make run`, open `http://<this-server-ip>:8100/` from another machine. The startup log prints the address it detected. The page runs the three scenarios, shows each lab, and approves or rejects a proposal. There is no login. Anyone who can reach port 8100 can operate the lab, so limit that port to people who should have that access.

The orchestrator listens on `0.0.0.0` (`LAB_BIND_HOST` overrides it). NRF, AMF, SMF, UPF, RAN, and assurance stay on `127.0.0.1`. The browser talks only to port 8100. Those other ports are for the lab process itself.

## Shared model

Open `http://<this-server-ip>:8100/settings`. Enter one OpenAI-compatible base URL, model name, and API key. Every agent uses that one model. The key is stored in `data/settings.sqlite` (mode 0600) and is not printed back. Leave the key blank on a later save to keep the current key.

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

`make test` runs the unit and end-to-end tests.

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
- This host has no display. The Agent Mesh desktop window and its port-8800 portal are not used. Use the operator page on port 8100, or the `make demo-*` commands on the server.
- The manifest was not applied with `sam config apply`, because the CLI cannot start without that library.
- Desktop is for local build and test. Production Kubernetes or Agent Mesh Cloud needs a Solace license. This demo uses neither.

More detail: `docs/architecture.md`, `docs/agent-skills.md`, `docs/event-topics.md`, `docs/demo-scenarios.md`, `docs/implementation-plan.md`.
