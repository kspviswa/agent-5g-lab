# Agent skills

Each skill is implemented in Python. The matching Agent Mesh card is in `infra/solace/agents/`. The model may explain a result. It does not skip a step or invent a cause.

## Orchestrator

`services/orchestrator/workflow.py`

- `create_lab` parses counts of AMF, SMF, UPF, gNB, and UEs from the intent.
- `deploy_lab` runs the ordered workflow and stops on congestion instead of marking the lab failed.
- `apply_approved_remediation` calls assurance apply, retries attach and PDU setup, then verifies.

## NRF

`services/nrf/service.py`

- Register, get, patch, delete, list, and discover.
- Discover filters `nf-type` and `health`.
- Events: `nrf/nf-registered`, `nrf/nf-deregistered`, `nrf/nf-health-changed`.

## AMF

`services/amf/service.py`

Registration order:

1. Reject a request missing `ue_id`, `gnb_id`, `tai`, or `lab_id` with `INVALID_REQUEST`.
2. AUSF tool fails with `AUTH_SERVICE_UNAVAILABLE` when the lab fault is `ausf_unavailable`.
3. UDM tool fails with `SUBSCRIBER_UNKNOWN` when the fault is `subscriber_unknown` or the SUPI starts with `imsi-unknown`.
4. Reject with `CONGESTION` when registered UEs already equal capacity.
5. Otherwise store `REGISTERED`.

Allowed profile in this demo: DNN `internet`, slice `1-000001`.

## SMF

`services/smf/service.py`

1. Return the existing active session if this UE already has one.
2. `UE_NOT_REGISTERED` when the AMF context is missing.
3. `DNN_NOT_ALLOWED` for any DNN or slice other than `internet` / `1-000001`, or when the SMF fault is `dnn_reject`.
4. `NO_HEALTHY_UPF` when NRF discovery returns no healthy registered UPF.
5. Allocate `10.45.0.2` through `10.45.0.254`, create the UPF session, then mark the SMF session `ACTIVE`.

## UPF

`services/upf/service.py`

- Create fails with `UPF_UNHEALTHY` unless health is `HEALTHY`.
- Test packet fails unless the session is `ACTIVE` and the UPF is `HEALTHY`.
- `inject-fault` of `unhealthy` or `down` patches the NRF profile.

## RAN and UE simulator

`services/ran_ue_simulator/service.py`

gNB states: `DOWN`, `INITIALIZING`, `ACTIVE`, `DEGRADED`.

UE states: `IDLE`, `REGISTERING`, `REGISTERED`, `SESSION_REQUESTED`, `SESSION_ACTIVE`. A failed registration returns the UE to `IDLE` and stores `last_error`. A failed PDU session returns it to `REGISTERED`.

Attach is refused with `GNB_UNAVAILABLE` unless the gNB is `ACTIVE`.

## Assurance

`services/assurance/service.py`

| Signal | Diagnosis | Proposal |
| --- | --- | --- |
| AMF `CONGESTION` | AMF capacity exhaustion. | Increase AMF capacity from {current} to 10. |
| SMF `NO_HEALTHY_UPF` | No healthy UPF available. | Restart or restore the UPF. |
| `ran/gnb-degraded` | gNB is degraded. | Restore the gNB to ACTIVE. |

`apply_change` returns `NOT_APPROVED` until an approver calls decide. Verify runs after the orchestrator has retried the failed work.
