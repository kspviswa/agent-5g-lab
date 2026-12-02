import json

from fastapi.responses import JSONResponse

from services.amf.service import RegisterUe, register_ue, store as amf_store
from services.assurance.service import propose_from_events
from services.orchestrator.workflow import parse_intent
from services.smf.service import validate_dnn_and_slice
from services.upf.service import CreateSession, PacketRequest, create_session, send_test_packet, store as upf_store
from shared.lab5g.rbac import require_permission
from fastapi import HTTPException


def _body(response):
    if isinstance(response, JSONResponse):
        return response.status_code, json.loads(response.body)
    return 200, response


def test_intent_parser_reads_the_demo_sentence():
    topology = parse_intent("Create a 5G lab with 1 AMF, 1 SMF, 1 UPF, 1 gNB, and 5 UEs.")
    assert topology["amf"] == 1
    assert topology["smf"] == 1
    assert topology["upf"] == 1
    assert topology["gnb"] == 1
    assert topology["ues"] == 5


def test_amf_capacity_allows_three_and_rejects_the_rest():
    amf_store().set_capacity("lab-1", 3)
    outcomes = []
    for index in range(5):
        outcomes.append(
            register_ue(
                RegisterUe(
                    ue_id=f"imsi-00101{index:010d}",
                    gnb_id="gnb-1",
                    tai="001-01-000001",
                    lab_id="lab-1",
                )
            )
        )
    codes = [_body(item)[0] for item in outcomes]
    assert codes == [200, 200, 200, 429, 429]
    assert _body(outcomes[3])[1]["detail"]["cause"] == "CONGESTION"
    kpis = amf_store().kpis("lab-1")
    assert kpis["registration_successes"] == 3
    assert kpis["registration_failures"] == 2
    assert kpis["active_ues"] == 3


def test_amf_ausf_and_unknown_subscriber():
    amf_store().set_fault("lab-1", "ausf_unavailable")
    status, body = _body(
        register_ue(RegisterUe(ue_id="imsi-001010000000001", gnb_id="gnb-1", tai="t", lab_id="lab-1"))
    )
    assert status == 503
    assert body["detail"]["cause"] == "AUTH_SERVICE_UNAVAILABLE"
    amf_store().set_fault("lab-1", "subscriber_unknown")
    status, body = _body(
        register_ue(RegisterUe(ue_id="imsi-001010000000002", gnb_id="gnb-1", tai="t", lab_id="lab-1"))
    )
    assert status == 403
    assert body["detail"]["cause"] == "SUBSCRIBER_UNKNOWN"


def test_amf_rejects_missing_fields():
    status, body = _body(register_ue(RegisterUe(ue_id="", gnb_id="gnb-1", tai="t", lab_id="lab-1")))
    assert status == 400
    assert body["detail"]["cause"] == "INVALID_REQUEST"


def test_upf_test_packet_requires_active_session():
    created = create_session(
        CreateSession(session_id="pdu-1", lab_id="lab-1", ue_id="imsi-1", ue_ip="10.45.0.2", dnn="internet")
    )
    assert created["state"] == "ACTIVE"
    upf_store().set_health("UNHEALTHY")
    status, body = _body(send_test_packet("pdu-1", PacketRequest()))
    assert status == 503
    assert body["detail"]["cause"] == "UPF_UNHEALTHY"
    upf_store().set_health("HEALTHY")
    accepted = send_test_packet("pdu-1", PacketRequest(direction="uplink", count=1))
    assert accepted["accepted"] is True
    assert accepted["uplink_packets"] == 1


def test_dnn_rule():
    assert validate_dnn_and_slice("internet", "1-000001") is None
    assert validate_dnn_and_slice("ims", "1-000001") == "DNN_NOT_ALLOWED"


def test_assurance_proposals_are_deterministic():
    events = [
        {"topic": "amf/ue-registration-failed", "payload": {"cause": "CONGESTION"}},
        {"topic": "smf/pdu-session-failed", "payload": {"cause": "NO_HEALTHY_UPF"}},
        {"topic": "ran/gnb-degraded", "payload": {}},
    ]
    proposals = propose_from_events("lab-1", events, capacity=3)
    by_type = {item["incident_type"]: item for item in proposals}
    assert by_type["AMF_CAPACITY"]["proposal"]["description"] == "Increase AMF capacity from 3 to 10."
    assert by_type["UPF_UNAVAILABLE"]["diagnosis"] == "No healthy UPF available."
    assert by_type["GNB_DEGRADED"]["proposal"]["type"] == "restore_gnb"


def test_observer_cannot_approve():
    try:
        require_permission("approve", "observer", "pat")
    except HTTPException as exc:
        assert exc.status_code == 403
    else:
        raise AssertionError("observer was allowed to approve")
    assert require_permission("approve", "approver", "pat") == "pat"
