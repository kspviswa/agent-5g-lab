# Demo scenarios

Start the listeners with `make run`. Open `http://<this-server-ip>:8100/` and use the scenario buttons, or run one `make demo-*` command. Each demo writes `reports/<lab_id>.json` and `reports/<lab_id>.md`. On the web page, AMF overload and UPF failure stop until you approve and apply.

## Happy path

```sh
make demo-happy-path
```

Creates one AMF, one SMF, one UPF, one gNB, and five UEs on DNN `internet` and slice `1-000001`. Expected phase: `READY`. Expected validation: NRF has three healthy NFs, the gNB is `ACTIVE`, five UEs are `SESSION_ACTIVE`, five SMF sessions are `ACTIVE`, and each UPF session has at least one uplink test packet.

## AMF overload

```sh
make demo-amf-overload
```

Same topology with AMF capacity 3.

1. Deploy stops in `AWAITING_APPROVAL`.
2. Three UEs are `REGISTERED`. Two stay `IDLE` with `last_error` `CONGESTION`.
3. Assurance proposes `Increase AMF capacity from 3 to 10.`
4. The command approves as `approver` and applies the change.
5. The two UEs register, sessions come up, and the phase is `READY`.

To stop before apply, create the lab yourself and use `make reject-remediation LAB_ID=... INCIDENT_ID=...`.

## UPF failure

```sh
make demo-upf-failure
```

1. Happy path reaches `READY`.
2. The UPF is marked `UNHEALTHY` and the NRF profile is updated.
3. One more UE attaches. Its PDU session fails. Diagnosis: `No healthy UPF available.`
4. Approval restores the UPF, the session is retried, and the phase is `READY`.

## Manual fault commands

```sh
make inject-amf-overload LAB_ID=lab-...
make inject-upf-failure LAB_ID=lab-...
make degrade-gnb LAB_ID=lab-...
make approve-remediation LAB_ID=lab-... INCIDENT_ID=incident-...
make report LAB_ID=lab-...
```

`inject-amf-overload` on an already healthy lab lowers capacity to 3 and attempts two more registrations. The scripted overload demo is the one that starts from an empty lab and gets exactly three successes.
