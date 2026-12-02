import pytest

from services.amf.service import reset_for_tests as reset_amf
from services.assurance.service import reset_for_tests as reset_assurance
from services.nrf.service import reset_for_tests as reset_nrf
from services.orchestrator.workflow import reset_for_tests as reset_orchestrator
from services.ran_ue_simulator.service import reset_for_tests as reset_ran
from services.smf.service import reset_for_tests as reset_smf
from services.upf.service import reset_for_tests as reset_upf
from shared.lab5g.events import reset_for_tests as reset_events
from shared.lab5g.settings_store import reset_for_tests as reset_settings


def reset_all() -> None:
    for reset in (
        reset_events,
        reset_settings,
        reset_nrf,
        reset_amf,
        reset_smf,
        reset_upf,
        reset_ran,
        reset_assurance,
        reset_orchestrator,
    ):
        reset()


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LAB_RETRY_ATTEMPTS", "1")
    reset_all()
    yield
    reset_all()
