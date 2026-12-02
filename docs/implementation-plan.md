# Implementation plan

This plan was written from Solace's current Agent Mesh documentation and from this machine, before application code. It includes the constraints you set: no Docker, no Ollama, one shared OpenAI-compatible model configured on a settings page, and file-backed SQLite only.

## Environment audit

| Item | Fact |
| --- | --- |
| Host | Ubuntu 22.04.5 LTS, aarch64, no `DISPLAY` |
| Python | 3.12.12 (requirement is 3.11+) |
| Docker / Ollama | Not installed, and not used |
| sudo | Password required, so a system `.deb` install cannot be done from this session |
| WebKitGTK | Not installed. Apt has both `libwebkit2gtk-4.1-0` and `libwebkit2gtk-4.0-37` |
| SAM before this work | `sam` was not on `PATH` |

Solace documents Linux desktop support as experimental, including aarch64. The official installer is:

```sh
curl -fsSL https://raw.githubusercontent.com/SolaceProducts/solace-agent-mesh/main/install/install.sh | sh
```

That script installs a native application. It does not use Docker. On this machine the session cannot enter a sudo password, so installation uses the same script with `--format tarball --webkit 4.1`, which lands in `~/.local/share/solace-agent-mesh` and links `~/.local/bin/solace-agent-mesh`. WebKitGTK 4.1 matches what the script would pick for apt on this Ubuntu, because the 4.1 package is available. The desktop window still needs the WebKitGTK system library, which is a manual sudo step recorded below.

Desktop is free for local build and test. Production Kubernetes or Agent Mesh Cloud needs a commercial license. This project stays on the desktop bundle and does not call either.

The free desktop build collects product analytics unless disabled with `sam analytics disable` or **User Account > Privacy**. The lab does not depend on that network call.

## 1. Installation and initialization

1. Run the official installer (tarball path on this host).
2. `alias sam='solace-agent-mesh'` and put `~/.local/bin` on `PATH`.
3. Launch `solace-agent-mesh`. First launch opens the model setup dialog.
4. Skip that dialog. Model settings for this lab are entered on the lab settings page and then applied to the `general` and `planning` aliases so every agent shares one model.
5. `sam analytics disable` on the free build.
6. `sam --help` and `sam config schema list` confirm the installed CLI. Exact version is recorded after the binary is on disk. Do not guess it here.

## 2. Portal URL and port

Documented default for the Agent Mesh UI is `http://127.0.0.1:8800/`.

The Web UI entrypoint sets that port. CLI target resolution order is `--url`, `--target`, `--manifest`, `SAM_WEBUI_URL`, a cached login, then `http://localhost:8800`. `sam config pull --target desktop` follows the running desktop app even if the port moved.

The desktop bundle renders that UI in its own window. A server deployment serves the same UI in a browser at port 8800. Whether this headless host binds 8800 is checked after launch and written into the README. It is not assumed beyond the documented default.

## 3. `sam` lifecycle

| Action | Command |
| --- | --- |
| Open the app | `solace-agent-mesh` or `sam` with no arguments (opens the app) |
| Help | `sam --help` |
| Offline docs | `sam docs` (default port 8585) |
| Connectivity report | `sam doctor` |
| Preview config | `sam config plan -m infra/solace/manifest.yaml` |
| Apply config | `sam config apply -m infra/solace/manifest.yaml` |
| Export running config | `sam config pull -o ./pulled --target desktop --manifest-name manifest.yaml` |
| Field reference | `sam config schema show agent` (also `model`, `toolset`, `skill`) |
| Stop | Quit the desktop process. The in-memory broker stops with it |

State lives in `~/.config/sam` on Linux (config, local database, diagnostics). Optional overrides go in `~/.config/sam/.env`. The bundle uses an in-memory event broker unless `SOLACE_DEV_MODE=false` and Solace broker variables are set. This lab leaves the in-memory broker on. No Solace Cloud account is required.

`sam config` and `sam ai-assistance` are documented as early access. Flags can change between releases. After install, the repo's manifest is checked with `sam config plan` before it is treated as applied.

## 4. How custom agents are registered and observed

Declarative config is a directory of YAML resources applied with `sam config apply`.

- `kind: model`, directory `models/`, alias in `name`. Agents point at it with `spec.modelProvider: [general]`.
- `kind: agent`, directory `agents/`. Required `description` (10–1000 chars) and `spec.systemPrompt` (up to 32000 chars). Skills are agent-card entries (`id`, `name`, `description`).
- `kind: toolset` and `kind: skill` exist. Exact toolset fields come from `sam config schema show toolset` on the installed CLI, not from memory.
- Peer delegation, when enabled, is `spec.additionalConfigurations.interAgentCommunication.allowList`.

The seven lab agents all use the `general` alias. `planning` is updated to the same provider, base URL, and model so the seeded aliases do not drift.

Runtime NF behavior is not left to the model. Each agent has a Python skill module with allowed steps, preconditions, and failure paths. SAM routes intent and shows the run. The skill code performs the 5G state changes.

## 5. What the portal shows

Documented UI activities:

- Chat with an agent, including the built-in Orchestrator
- Agent catalog and skill cards
- Projects, saved prompts, scheduled tasks
- Live task views: steps, timeline, and raw event stream
- Artifacts produced by agents
- Models page
- Deployed agents under **Builder > Agents**

Sessions, artifacts, and per-agent traces are portal features of the installed build. Lab-specific topology, UE lists, and remediation reports are also written as lab artifacts and printed by the CLI, because those objects belong to the 5G lab.

## 6. Human approval

Two layers:

- **Solace:** CLI task streaming supports `--hil-approve`, `--hil-deny`, and `--hil-respond`. Built-in tool groups include human-in-the-loop tools. That is Solace-native approval for tool calls inside an agent turn.
- **This lab:** remediation that changes capacity or restores a UPF is stored as an incident and does not run until `make approve-remediation` (or the matching REST call) records an approver decision. `make reject-remediation` records rejection. This gate is local RBAC, not Solace-native RBAC. Desktop does not ship production authentication.

The three demo commands reach the documented end state by performing that approval step in the open and then applying the change. The same approve and reject targets work on their own.

## 7. LLM

No local model server. No Ollama.

One OpenAI-compatible configuration is shared by every agent:

- API base URL
- Model name
- API key

You set these on the lab settings page served by the orchestrator at `http://127.0.0.1:8100/settings`. Values are stored in `data/settings.sqlite` (mode 0600). Saving also writes a SAM model manifest that references `${LLM_API_KEY}` and does not embed the key. `make sam-sync-model` applies that manifest to the running desktop app when `sam` is available.

Agent Mesh's own **Models** page can edit the same aliases. The lab page is the source of truth so you only enter the triple once.

LLM use is optional for the scripted demos. Skills are deterministic. If a key is present, assurance may attach a short explanation from that model. If the call fails or the key is empty, the deterministic diagnosis still stands.

For `provider: custom`, Agent Mesh expects an OpenAI-style prefix on the model id (`openai/<model>`). The sync step adds `openai/` when the saved model name has no slash.

## 8. Environment variables and credentials

Lab (see `.env.example`):

- `LAB_DATA_DIR` (default `./data`)
- `ORCHESTRATOR_URL` `NRF_URL` `AMF_URL` `SMF_URL` `UPF_URL` `RAN_URL` `ASSURANCE_URL`
- Matching `*_PORT` values, default `8100`–`8106`
- `LLM_BASE_URL` `LLM_MODEL` `LLM_API_KEY` as optional bootstrap until the settings page is saved
- `LAB_DEFAULT_ROLE` for the CLI (`operator`; approve/reject commands send `approver`)

SAM, only if you override the desktop defaults in `~/.config/sam/.env`:

- `SAM_WEBUI_URL` (clients default to `http://localhost:8800`)
- `SOLACE_DEV_MODE`, `SOLACE_BROKER_URL`, `SOLACE_BROKER_VPN`, `SOLACE_BROKER_USERNAME`, `SOLACE_BROKER_PASSWORD` — leave unset so the in-memory broker stays on
- Feature flags `SAM_FEATURE_<NAME>`

No Solace Cloud token, license key, or broker password is required.

## 9. Manual steps

1. This host is headless. `make setup` and `make install` only create the Python virtualenv. They do not install WebKit or GTK, and they do not start the desktop window.
2. Start `solace-agent-mesh` from a session that has a display, or use the portal if the process binds port 8800.
3. Open `http://<this-server-ip>:8100/` for the operator UI, and `/settings` on that same host to save the base URL, model, and API key. The page has no login.
4. Run `make sam-sync-model` after the desktop app is up so portal chat uses that same model.

## 10. Fallback if a desktop capability is missing

The lab control path does not require the portal.

- Seven Python processes, started by `make run`, own skills, SQLite files, and HTTP tools.
- Events go through `shared/lab5g/events.py`. The default backend is `data/events.sqlite`. A later Solace publisher can implement the same `publish` / `list_events` interface. The in-memory desktop broker is not a general client bus for these topics unless a separate Solace broker is configured, which this demo does not do.
- `make demo-happy-path`, `make demo-amf-overload`, and `make demo-upf-failure` drive the REST workflow directly.
- Timeline, artifacts, and reports are reconstructed from SQLite and exported as JSON and Markdown.
- If `sam config apply` rejects a manifest, the lab demos still run. The README will say the manifest was not applied rather than inventing a success.

## Fit for this host

This machine has 3.8 GiB RAM and about 18 GiB free disk. The design stays inside that:

- One Python process serves all seven HTTP listeners. Separate processes would multiply interpreter overhead for no demo benefit. Each agent still has its own module, skill code, and SQLite file.
- No Docker images, no local model, no extra database server.
- `make run` does not start the Agent Mesh desktop process. The desktop bundle is about 600 MiB on disk and links WebKitGTK, which is the heavy part. Start it only when you want the portal.
- UE count for a lab is capped at 20. The demos use 5.
- Uvicorn runs one worker per listener, with access logs off. The orchestrator binds `0.0.0.0` so the operator page is reachable off-box. The other listeners bind `127.0.0.1`. Application logs are structured JSON.

Solace Agent Mesh Desktop **2.617.0** (linux arm64, WebKitGTK 4.1) is installed at `~/.local/share/solace-agent-mesh`. The binary does not start yet:

```text
libwebkit2gtk-4.1.so.0: cannot open shared object file
```

Installing that library needs sudo, which this session cannot provide. The lab demos do not wait on it.

## Runtime shape

```text
make run
  orchestrator :8100   data/orchestrator.sqlite   settings + lab workflow
  nrf          :8101   data/nrf.sqlite
  amf          :8102   data/amf.sqlite
  smf          :8103   data/smf.sqlite
  upf          :8104   data/upf.sqlite
  ran          :8105   data/ran.sqlite
  assurance    :8106   data/assurance.sqlite
shared event log       data/events.sqlite
```

No Postgres, Redis, or other database server. Each service opens its own SQLite file with WAL. The event log and settings file are shared files with a busy timeout.

Docker Compose is intentionally absent.

## Demo behavior

Happy path: NRF register AMF, SMF, UPF; start gNB; create and register 5 UEs; 5 PDU sessions; 5 UPF contexts; one test packet each; phase `READY`; JSON and Markdown report.

AMF overload: capacity 3, 5 registration attempts, 3 successes, 2 `CONGESTION`, assurance proposes "Increase AMF capacity from 3 to 10.", CLI approval, capacity change, retry, sessions, `READY`.

UPF failure: healthy lab, UPF marked unhealthy, new PDU session fails with no healthy UPF, proposal to restore the UPF, CLI approval, UPF healthy, session succeeds, `READY`.

High-risk remediation never runs without an approval record.

## Local RBAC

Roles are `observer`, `operator`, and `approver`, sent as `X-Lab-Role` and `X-Lab-Identity`. Approver is required to approve or reject. This is demo RBAC in the lab processes. Solace RBAC (`rbacRole`, `rbacGrant`) is available on a deployment that enables it and is not required for the desktop demo.

## What gets implemented next

Shared library, seven FastAPI services, skill modules, CLI, Makefile, settings page, tests for skills and the three scenarios, SAM manifest, and the README set.
