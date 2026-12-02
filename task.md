You are a senior full-stack AI/telecom engineer. Build a complete, runnable, fully local demo called:

**Agent-Operated 5G Lab-as-a-Service using Solace Agent Mesh**

Build a minimal, agent-native 5G control-plane simulator. The purpose is to demonstrate that specialized AI agents can perform narrowly scoped network-function skills, own their state and tools, communicate through Solace Agent Mesh, and support intent-based deployment, validation, fault injection, diagnosis, and approval-gated remediation.

This is a research/demo prototype, not a 3GPP-conformant 5G core.

Do NOT implement real NAS, NGAP, SCTP, GTP-U, N1/N2/N3/N4 interfaces, authentication vectors, or real packet forwarding. Use simplified REST/JSON APIs, local state storage, synthetic events, and synthetic KPIs.

## Critical delivery constraints

1. Everything must run locally and offline after initial dependency installation.
2. Use Solace Agent Mesh Desktop and its `sam` CLI as the local runtime and primary operator interface.
3. Install Agent Mesh using the official installer:

   curl -fsSL https://raw.githubusercontent.com/SolaceProducts/solace-agent-mesh/main/install/install.sh | sh

4. Do not require a Solace Cloud account, commercial license, external LLM API, or internet-dependent runtime service.
5. Agent Mesh Desktop is free for building and testing locally. If the installed version requires a license or cloud account for any required feature, stop and clearly report the exact requirement instead of proceeding.
6. Use a local LLM backend if an LLM is required. Prefer Ollama with a small local model. Make LLM usage configurable and optional where possible.
7. Use Docker Compose for local services where appropriate. All images must be locally buildable or pre-pulled.
8. Use SQLite or in-memory storage for MVP state. Make persistence replaceable.
9. Do not build a custom web frontend in Phase 1.
10. Use the built-in Solace Agent Mesh web portal as the primary UI for agent interaction, task/session inspection, artifacts, logs, traces, and observability.
11. Use CLI commands and local REST APIs for 5G-lab-specific actions such as lab creation, fault injection, remediation approval, status inspection, and report export.
12. Before writing implementation code, inspect the installed Solace Agent Mesh version and official documentation. Do not invent CLI commands, configuration formats, APIs, ports, or credential requirements.

## Before implementation: produce a plan

Before writing any code, produce a concise implementation plan that includes:

1. The exact Solace Agent Mesh Desktop installation and initialization method.
2. The exact local portal URL and port.
3. How to start, stop, configure, and inspect the local Agent Mesh environment using `sam`.
4. How custom agents are registered, configured, deployed, invoked, and observed.
5. Which task, session, artifact, trace, event, and agent details are visible in the built-in portal.
6. Whether the built-in portal supports human approval actions.
7. Whether local LLM integration is required and which local model backends are supported.
8. The exact environment variables and credentials required.
9. Any manual steps that cannot be automated.
10. A fallback plan if a required Agent Mesh capability is unavailable locally.

Do not proceed with implementation until this plan is complete.

## Product goal

A user submits an intent such as:

“Create a 5G lab with 1 AMF, 1 SMF, 1 UPF, 1 gNB, and 5 UEs.”

The system must:

1. Create a lab session.
2. Deploy/start required mock NF agents in dependency order.
3. Register NFs with the NRF.
4. Start a mock gNB.
5. Register 5 UEs with the AMF Agent.
6. Establish one PDU session per UE through the SMF and UPF Agents.
7. Validate the resulting lab state.
8. Display a live deployment timeline and final evidence bundle through the available Solace Agent Mesh portal and CLI.
9. Support fault injection, diagnosis, remediation proposal, human approval, remediation application, and recovery verification.

The demo must clearly demonstrate this separation:

- Agents own skills, reasoning, policy decisions, and their own datastore.
- Tools perform deterministic actions.
- Solace Agent Mesh provides intent intake, task routing, agent coordination, event distribution, session/artifact correlation, observability, and policy boundaries.
- The system does not need a real 5G core to demonstrate agent-native network-function orchestration.

## Required architecture

Implement seven agents/services:

```text
User / CLI / Solace Agent Mesh Portal
                |
                v
1. Lab Orchestrator Agent
                |
     +----------+----------+----------+----------+
     |          |          |          |          |
     v          v          v          v          v
2. NRF     3. AMF      4. SMF      5. UPF     6. RAN/UE
   Agent      Agent       Agent       Agent      Simulator Agent
                                      |
                                      v
                          7. Assurance / Remediation Agent
```

### 1. Lab Orchestrator Agent

Purpose:
- Accept user intent.
- Create and track a lab.
- Decompose intent into tasks.
- Coordinate agent workflow.
- Validate final state.
- Provide a live timeline and final report.

Minimum skills:
- create_lab
- deploy_lab
- validate_lab
- get_lab_status
- terminate_lab
- diagnose_lab_issue
- request_remediation_approval
- apply_approved_remediation

Minimum state:
- lab_id
- requested topology
- current phase
- task list and statuses
- agent registry snapshot
- validation results
- event timeline
- artifacts/reports

Minimum tools:
- create_lab_record
- update_lab_phase
- get_lab_record
- list_lab_events
- validate_lab_state
- publish_lab_event
- request_human_approval
- record_approval_decision

Expected event topics:
- lab/{lab_id}/created
- lab/{lab_id}/phase-changed
- lab/{lab_id}/task-updated
- lab/{lab_id}/validation/completed
- lab/{lab_id}/ready
- lab/{lab_id}/failed
- lab/{lab_id}/terminated

### 2. NRF Agent

Purpose:
- Provide a minimal NF registry and discovery function.

Minimum skills:
- register_nf
- deregister_nf
- discover_nf
- update_nf_status
- list_nf_instances

Minimum state:
- NF instances
- NF type
- instance ID
- endpoint
- status
- capacity
- priority
- health
- last heartbeat

Minimum tools:
- register_nf_instance
- deregister_nf_instance
- discover_nf_instances
- update_nf_health
- list_nf_instances

Expected API:
- POST /nnrf-nfm/v1/nf-instances
- GET /nnrf-disc/v1/nf-instances?nf-type=AMF
- GET /nf-instances/{id}
- PATCH /nf-instances/{id}
- DELETE /nf-instances/{id}

Expected event topics:
- nrf/nf-registered
- nrf/nf-deregistered
- nrf/nf-health-changed

### 3. AMF Agent

Purpose:
- Implement a minimal AMF-like registration and UE-context management function.

The AMF logic must be implemented as a structured agent skill/workflow, not as a wrapper around Open5GS, free5GC, or another real AMF.

Minimum skills:
- register_ue
- deregister_ue
- get_ue_context
- list_registered_ues
- check_capacity
- handle_registration_failure
- diagnose_registration_issue
- propose_capacity_remediation

Minimum state:
- UE contexts
- UE ID / SUPI
- registration state
- serving gNB
- TAI
- registration timestamp
- PDU-session references
- capacity counters
- pending registrations
- failure counters

Minimum tools:
- authenticate_ue
- get_subscription_profile
- reserve_capacity
- release_capacity
- create_ue_context
- update_ue_context
- get_ue_context
- list_ue_contexts
- publish_amf_event
- get_amf_kpis

Mock dependencies:
- AUSF tool: succeeds unless explicitly configured to fail.
- UDM tool: returns a synthetic subscriber profile and allowed DNN/slice.
- NRF tool: discovers required NFs.

Registration rules:
- Reject if mandatory fields are missing.
- Reject if AMF capacity is full, with cause CONGESTION.
- Reject if AUSF is unavailable, with cause AUTH_SERVICE_UNAVAILABLE.
- Reject if subscriber is unknown, with cause SUBSCRIBER_UNKNOWN.
- On success, create UE context with state REGISTERED.
- Publish amf/ue-registered.
- Maintain KPIs: registration attempts, successes, failures, active UEs, capacity utilization.

Expected API:
- POST /namf-comm/v1/ue-contexts
- GET /namf-comm/v1/ue-contexts/{ue_id}
- DELETE /namf-comm/v1/ue-contexts/{ue_id}
- GET /amf/kpis
- POST /amf/admin/set-capacity
- POST /amf/admin/inject-fault

Expected event topics:
- amf/ue-registered
- amf/ue-registration-failed
- amf/ue-deregistered
- amf/capacity-changed
- amf/health-changed

### 4. SMF Agent

Purpose:
- Implement a minimal SMF-like PDU-session establishment and release function.

Minimum skills:
- establish_pdu_session
- release_pdu_session
- get_pdu_session
- list_pdu_sessions
- validate_dnn_and_slice
- select_upf
- diagnose_session_issue

Minimum state:
- PDU sessions
- session ID
- UE ID
- DNN
- slice
- selected UPF
- allocated UE IP
- session state
- creation timestamp

Minimum tools:
- verify_ue_registration
- allocate_ue_ip
- select_upf
- create_upf_session
- release_upf_session
- create_pdu_session_record
- update_pdu_session_record
- publish_smf_event
- get_smf_kpis

Rules:
- Reject if UE is not registered.
- Reject if DNN is not allowed.
- Reject if no healthy UPF is available.
- Allocate an IP from a configurable private pool, e.g. 10.45.0.0/24.
- On success, create a PDU session with state ACTIVE.
- Publish smf/pdu-session-established.
- Maintain KPIs: session attempts, successes, failures, active sessions.

Expected API:
- POST /nsmf-pdusession/v1/pdu-sessions
- GET /nsmf-pdusession/v1/pdu-sessions/{session_id}
- DELETE /nsmf-pdusession/v1/pdu-sessions/{session_id}
- GET /smf/kpis
- POST /smf/admin/inject-fault

Expected event topics:
- smf/pdu-session-established
- smf/pdu-session-failed
- smf/pdu-session-released
- smf/health-changed

### 5. UPF Agent

Purpose:
- Implement a minimal UPF-like session/context and counter function.

This is not a real data-plane UPF. It maintains synthetic session state and packet counters.

Minimum skills:
- create_session
- release_session
- get_session
- list_sessions
- send_test_packet
- get_kpis
- inject_fault

Minimum state:
- Active sessions
- session ID
- UE IP
- DNN
- packet counters
- session state
- forwarding-rule status

Minimum tools:
- create_forwarding_context
- release_forwarding_context
- increment_packet_counters
- get_session
- list_sessions
- get_upf_kpis
- publish_upf_event

Rules:
- Create a session only if the request is valid.
- A test packet should succeed only if the session is ACTIVE.
- Maintain uplink/downlink packet counters.
- Publish upf/session-active and upf/session-released.

Expected API:
- POST /upf/sessions
- GET /upf/sessions/{session_id}
- DELETE /upf/sessions/{session_id}
- POST /upf/sessions/{session_id}/test-packet
- GET /upf/kpis
- POST /upf/admin/inject-fault

Expected event topics:
- upf/session-active
- upf/session-failed
- upf/session-released
- upf/health-changed

### 6. RAN/UE Simulator Agent

Purpose:
- Simulate one or more gNBs and a pool of UEs.
- Initiate registration and PDU-session establishment through the AMF and SMF Agents.
- Generate synthetic KPIs and faults.

Do not use UERANSIM in Phase 1.

Minimum skills:
- start_gnb
- stop_gnb
- degrade_gnb
- create_ues
- attach_ue
- attach_all_ues
- establish_pdu_session
- establish_pdu_sessions_for_all_ues
- generate_traffic
- inject_fault
- get_ran_kpis

Minimum state:
- gNB records
- UE records
- cell state
- UE lifecycle state
- KPI counters
- fault history

Minimum tools:
- create_gnb
- start_gnb
- stop_gnb
- degrade_gnb
- create_ue
- call_amf_registration
- call_smf_pdu_session
- update_ue_state
- generate_kpis
- inject_fault
- publish_ran_event

UE lifecycle:
IDLE -> REGISTERING -> REGISTERED -> SESSION_REQUESTED -> SESSION_ACTIVE -> RELEASED

gNB lifecycle:
DOWN -> INITIALIZING -> ACTIVE -> DEGRADED -> DOWN

Expected API:
- POST /gnb
- POST /gnb/{id}/start
- POST /gnb/{id}/stop
- POST /gnb/{id}/degrade
- POST /ues
- POST /ues/{id}/attach
- POST /ues/{id}/pdu-session
- POST /ues/generate-traffic
- POST /faults
- GET /kpis

Expected event topics:
- ran/gnb-created
- ran/gnb-ready
- ran/gnb-degraded
- ran/gnb-down
- ue/created
- ue/registered
- ue/registration-failed
- ue/session-active
- ue/session-failed
- ue/traffic-generated

### 7. Assurance / Remediation Agent

Purpose:
- Observe lab events and KPIs.
- Detect degraded conditions.
- Diagnose likely root causes.
- Propose remediation.
- Require human approval for changes.
- Apply approved changes.
- Verify recovery.

Minimum skills:
- observe_lab
- detect_anomalies
- diagnose_issue
- propose_remediation
- request_approval
- apply_approved_change
- verify_recovery

Minimum state:
- Active incidents
- detected anomalies
- diagnosis evidence
- proposed actions
- approval status
- remediation result

Minimum tools:
- get_lab_state
- get_agent_kpis
- get_event_history
- create_incident
- update_incident
- propose_action
- request_human_approval
- apply_change
- verify_recovery

Expected event topics:
- assurance/anomaly-detected
- assurance/incident-created
- assurance/diagnosis-completed
- assurance/remediation-proposed
- assurance/remediation-approved
- assurance/remediation-rejected
- assurance/remediation-applied
- assurance/recovery-verified

## Agent skill design

Each NF agent must have:

1. A structured skill or workflow definition.
2. Its own persistent or replaceable state store.
3. Its own tools.
4. Its own health endpoint.
5. Its own KPIs.
6. Its own event publication.
7. Clear input/output schemas.
8. Deterministic failure handlers.

Do not allow the LLM to freely invent 3GPP procedures. The LLM may:
- Interpret intent.
- Select the appropriate skill.
- Explain decisions.
- Handle exceptions.
- Produce diagnosis and remediation recommendations.

But the skill must define:
- Allowed steps.
- Preconditions.
- Inputs.
- Outputs.
- Failure paths.
- Retry behavior.
- State transitions.

Example AMF skill:

```yaml
skill: amf.register_ue
trigger: UE registration request
preconditions:
  - NRF has an available AUSF
  - AMF capacity is available
steps:
  - validate_request
  - authenticate_with_ausf
  - fetch_subscription_from_udm
  - reserve_capacity
  - create_ue_context
  - publish_registration_event
failure_handlers:
  AUTH_SERVICE_UNAVAILABLE: retry_or_reject
  CONGESTION: queue_or_reject
  INVALID_REQUEST: reject
```

## Agent Mesh integration

Use Solace Agent Mesh as the coordination and event layer wherever practical.

Implement:

1. **Agent registration / capability advertisement**
   - Each agent exposes a stable local HTTP endpoint and/or Agent Mesh-compatible interface.
   - Register a capability descriptor including:
     - Agent name
     - Version
     - Owner
     - Capabilities
     - Input/output schema
     - Health endpoint
     - Event subscriptions

2. **Intent routing**
   - User intent enters through the Solace Agent Mesh portal, CLI, or local API.
   - The Orchestrator Agent receives the intent.
   - The Orchestrator decomposes it into tasks.
   - Tasks are routed to appropriate agents.

3. **Event-driven coordination**
   - Use Solace topics for lifecycle events.
   - Agents publish events after meaningful state changes.
   - Agents subscribe only to relevant topics.
   - The Orchestrator correlates events into a single lab workflow.

4. **Session and artifact correlation**
   - Every lab has a session ID.
   - Every task has a task ID.
   - Every event includes:
     - lab_id
     - session_id
     - task_id
     - agent_id
     - event_type
     - timestamp
     - status
     - payload
   - Store artifacts:
     - Topology
     - UE list
     - Session list
     - Validation report
     - Incident report
     - Remediation decision

5. **Policy / authorization**
   - Implement at minimum:
     - User/service identity
     - Role-based access control
     - Allowed operations per role
     - Approval requirement for remediation
   - Use a simple local RBAC model if Solace-native RBAC is not directly available in the local deployment.
   - Clearly document which controls are Solace-native versus locally implemented for the demo.

6. **Observability**
   - Emit structured JSON logs.
   - Expose Prometheus-compatible metrics if practical.
   - Record:
     - Task start/end
     - Agent handoffs
     - Tool calls
     - Failures
     - Retries
     - Latency
     - Event counts
   - Make the deployment timeline reconstructable from events.

7. **Failure handling**
   - Implement retries with exponential backoff for transient tool failures.
   - Do not automatically execute high-risk remediation.
   - Mark failed tasks clearly.
   - Preserve enough state to diagnose failures.

## Required CLI and demo experience

Do not build a custom web frontend in Phase 1.

Use:
- The built-in Solace Agent Mesh portal for agent interaction, inspection, traces, artifacts, and observability.
- The `sam` CLI for Agent Mesh setup/configuration/deployment.
- Project CLI commands and REST APIs for 5G-lab-specific operations.

Provide a `Makefile` or `justfile` with these commands:

```bash
make setup
make run
make stop
make logs
make test
make demo-happy-path
make demo-amf-overload
make demo-upf-failure
make status LAB_ID=lab-42
make events LAB_ID=lab-42
make inject-amf-overload LAB_ID=lab-42
make inject-upf-failure LAB_ID=lab-42
make degrade-gnb LAB_ID=lab-42
make approve-remediation INCIDENT_ID=incident-1
make reject-remediation INCIDENT_ID=incident-1
make report LAB_ID=lab-42
make clean
```

The CLI must support:

1. Creating a lab from an intent.
2. Viewing lab status.
3. Streaming or tailing events.
4. Injecting faults.
5. Viewing incidents.
6. Approving or rejecting remediation.
7. Exporting a final report as JSON and Markdown.

## Required demo scenarios

### Scenario A: Happy path

Command:

```bash
make demo-happy-path
```

Intent:

“Create a 5G lab with 1 AMF, 1 SMF, 1 UPF, 1 gNB, and 5 UEs.”

Expected result:
- NRF starts.
- AMF, SMF, and UPF register with NRF.
- gNB starts.
- 5 UEs are created.
- All 5 UEs register successfully.
- 5 PDU sessions are established.
- UPF has 5 active session contexts.
- A test packet succeeds for each UE.
- Lab status becomes READY.
- A complete timeline and final report are available.

### Scenario B: AMF overload

Command:

```bash
make demo-amf-overload
```

Expected result:
1. Create a lab with AMF capacity set to 3.
2. Attempt to register 5 UEs.
3. Exactly 3 succeed.
4. Two fail with CONGESTION.
5. Assurance Agent detects the anomaly.
6. It diagnoses AMF capacity exhaustion.
7. It proposes: “Increase AMF capacity from 3 to 10.”
8. Human approves via CLI.
9. AMF capacity changes.
10. The two failed UEs are retried.
11. All 5 UEs register.
12. PDU sessions establish.
13. Lab becomes READY.

### Scenario C: UPF failure

Command:

```bash
make demo-upf-failure
```

Expected result:
1. Create a healthy lab.
2. Mark the UPF unhealthy or take it down.
3. Attempt to establish a PDU session.
4. SMF fails because no healthy UPF is available.
5. Assurance Agent detects the failure.
6. It diagnoses “No healthy UPF available.”
7. It proposes restarting or restoring the UPF.
8. Human approves via CLI.
9. UPF becomes healthy.
10. PDU session succeeds.
11. Lab returns to READY.

## Technical constraints

- Use Python 3.11+.
- Use FastAPI for service APIs.
- Use Pydantic for schemas.
- Use SQLite or in-memory state for MVP.
- Use Docker Compose for local deployment.
- Use environment variables for all secrets and connection settings.
- Provide `.env.example`.
- Provide a `README.md` with:
  - Architecture diagram
  - Prerequisites
  - Setup instructions
  - Solace Agent Mesh Desktop setup instructions
  - Local portal usage
  - How to run each scenario
  - API examples
  - Event-topic reference
  - Limitations
  - Future work: replacing mocks with UERANSIM/Open5GS/free5GC

## Repository structure

Use a clean monorepo structure similar to:

```text
agent-5g-lab/
├── README.md
├── docker-compose.yml
├── .env.example
├── Makefile
├── docs/
│   ├── architecture.md
│   ├── agent-skills.md
│   ├── event-topics.md
│   └── demo-scenarios.md
├── infra/
│   └── solace/
├── services/
│   ├── orchestrator/
│   ├── nrf/
│   ├── amf/
│   ├── smf/
│   ├── upf/
│   ├── ran_ue_simulator/
│   └── assurance/
├── agents/
│   ├── orchestrator_agent/
│   ├── nrf_agent/
│   ├── amf_agent/
│   ├── smf_agent/
│   ├── upf_agent/
│   ├── ran_ue_agent/
│   └── assurance_agent/
├── shared/
│   ├── schemas/
│   ├── events/
│   ├── clients/
│   ├── logging/
│   └── solace/
├── cli/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── e2e/
```

You may adapt the structure if Solace Agent Mesh’s official scaffolding requires a different layout, but preserve clear separation between:
- Agent logic
- NF-like deterministic service logic
- Tools
- State
- Event schemas
- Solace integration
- CLI
- Tests

## Implementation quality requirements

- Write production-quality, modular Python.
- Use type hints.
- Use Pydantic models for all API/event payloads.
- Use structured JSON logging.
- Add health endpoints for every service.
- Add graceful shutdown.
- Add idempotency keys or equivalent safeguards for deployment actions.
- Add unit tests for skill logic and state transitions.
- Add integration tests for AMF registration and PDU-session establishment.
- Add end-to-end tests for all three scenarios.
- Do not use placeholder “TODO” implementations for core flows.
- Do not invent Solace APIs; use official documentation and clearly document assumptions.
- If Solace Agent Mesh cannot fully support a needed local capability, implement a clean adapter layer so the same agent workflow can run against either Solace or a local fallback event bus.

## Definition of done

The project is complete when:

1. Everything runs locally and offline after initial dependency installation.
2. Solace Agent Mesh Desktop is installed and initialized through its official local CLI workflow.
3. No cloud account, license key, external LLM API, or internet-dependent runtime service is required.
4. The seven agents run locally and communicate through Solace/Agent Mesh.
5. The built-in Solace Agent Mesh portal can be used to inspect agents, events, tasks, and workflow to the extent supported by the installed version.
6. A user can run the happy-path demo using one CLI command.
7. A user can run the AMF-overload and UPF-failure scenarios using one CLI command each.
8. Fault injection, diagnosis, remediation proposal, approval, change application, and recovery verification all work.
9. The final lab report is available as JSON and Markdown.
10. Tests cover core agent skills, event flow, and end-to-end scenarios.
11. The README clearly explains what is simulated, what is real, and what Agent Mesh contributes.

Begin by:
1. Researching the installed Solace Agent Mesh version and official documentation.
2. Producing the required implementation plan and environment audit.
3. Confirming the minimum viable local integration approach.
4. Then implementing the full repository, tests, documentation, CLI, and runnable demo.
