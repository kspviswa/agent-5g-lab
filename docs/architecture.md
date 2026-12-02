# Architecture

```mermaid
flowchart LR
  operator[Operator browser on :8100 or CLI]
  orch[Orchestrator :8100]
  nrf[NRF :8101]
  amf[AMF :8102]
  smf[SMF :8103]
  upf[UPF :8104]
  ran[RAN and UE :8105]
  asr[Assurance :8106]
  bus[(data/events.sqlite)]
  sam[Agent Mesh Desktop :8800 when WebKit is installed]

  operator --> orch
  orch --> nrf
  orch --> ran
  orch --> asr
  ran --> amf
  ran --> smf
  smf --> amf
  smf --> nrf
  smf --> upf
  upf --> nrf
  nrf --> bus
  amf --> bus
  smf --> bus
  upf --> bus
  ran --> bus
  asr --> bus
  orch --> bus
  sam -. same agent definitions .-> orch
```

One OS process hosts the seven listeners so the demo stays small on a 4 GiB machine. Each agent still owns its module, its skill functions, and its SQLite file. The orchestrator binds `0.0.0.0:8100` so a browser on another machine can open the operator page. The other six listeners bind `127.0.0.1`.

Deploy order:

1. Set the lab AMF capacity.
2. Register AMF, SMF, and UPF in the NRF.
3. Create the gNB and move it to ACTIVE.
4. Create the UEs and register them through the AMF.
5. If every registration succeeds, establish PDU sessions, send one uplink test packet each, and validate.
6. If the only failures are `CONGESTION` or `NO_HEALTHY_UPF`, stop in `AWAITING_APPROVAL` and let assurance propose a change.
7. Apply runs only when the incident is `approved`. Then the failed steps are retried and the lab is validated again.

The model is optional. It never chooses the next skill step.
