# Event topics

Every event is a JSON object in `data/events.sqlite`:

| Field | Meaning |
| --- | --- |
| `lab_id` | Lab that owns the event. Empty for a few NRF-wide updates. |
| `session_id` | Orchestrator session, when the call carried one. |
| `task_id` | Task id, when the call carried one. |
| `agent_id` | `orchestrator`, `nrf`, `amf`, `smf`, `upf`, `ran`, or `assurance`. |
| `event_type` | Short name, such as `ue-registered`. |
| `topic` | Topic below. |
| `timestamp` | UTC ISO-8601. |
| `status` | Outcome, such as `REGISTERED` or `FAILED`. |
| `payload` | Skill-specific JSON. |

Topics:

- `lab/{lab_id}/created`
- `lab/{lab_id}/phase-changed`
- `lab/{lab_id}/task-updated`
- `lab/{lab_id}/artifact-created`
- `lab/{lab_id}/ready`
- `lab/{lab_id}/failed`
- `nrf/nf-registered`
- `nrf/nf-deregistered`
- `nrf/nf-health-changed`
- `amf/ue-registered`
- `amf/ue-registration-failed`
- `amf/ue-deregistered`
- `amf/capacity-changed`
- `amf/health-changed`
- `smf/pdu-session-established`
- `smf/pdu-session-failed`
- `smf/pdu-session-released`
- `smf/health-changed`
- `upf/session-active`
- `upf/session-failed`
- `upf/session-released`
- `upf/health-changed`
- `ran/gnb-created`
- `ran/gnb-ready`
- `ran/gnb-degraded`
- `ran/gnb-down`
- `ue/created`
- `ue/registered`
- `ue/registration-failed`
- `ue/session-active`
- `ue/session-failed`
- `ue/traffic-generated`
- `assurance/incident-created`
- `assurance/remediation-proposed`
- `assurance/approval-decision`
- `assurance/recovered`

Read them with `make events LAB_ID=lab-...` or `GET /labs/{lab_id}/events`.
