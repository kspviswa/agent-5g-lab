"""One Python process, seven listeners. Sized for a 4 GiB host."""

import os
import signal
import socket
import threading
import time

import uvicorn

from services.amf.service import create_app as amf_app
from services.assurance.service import create_app as assurance_app
from services.nrf.service import create_app as nrf_app
from services.orchestrator.service import create_app as orchestrator_app
from services.ran_ue_simulator.service import create_app as ran_app
from services.smf.service import create_app as smf_app
from services.upf.service import create_app as upf_app

LISTENERS = (
    ("orchestrator", orchestrator_app, "ORCHESTRATOR_PORT", 8100),
    ("nrf", nrf_app, "NRF_PORT", 8101),
    ("amf", amf_app, "AMF_PORT", 8102),
    ("smf", smf_app, "SMF_PORT", 8103),
    ("upf", upf_app, "UPF_PORT", 8104),
    ("ran", ran_app, "RAN_PORT", 8105),
    ("assurance", assurance_app, "ASSURANCE_PORT", 8106),
)


class _Server(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        return None


def bind_host(name: str) -> str:
    """The operator UI is reachable off-box. Simulated NFs stay on localhost."""
    if name == "orchestrator":
        return os.environ.get("LAB_BIND_HOST", "0.0.0.0")
    return os.environ.get("LAB_INTERNAL_HOST", "127.0.0.1")


def advertise_host() -> str:
    configured = os.environ.get("LAB_ADVERTISE_HOST", "").strip()
    if configured:
        return configured
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        address = sock.getsockname()[0]
    except OSError:
        address = ""
    finally:
        sock.close()
    if address and not address.startswith("127."):
        return address
    return "this-server"


def start_listeners() -> tuple[list[_Server], list[threading.Thread]]:
    servers: list[_Server] = []
    threads: list[threading.Thread] = []
    for name, factory, env_name, default in LISTENERS:
        port = int(os.environ.get(env_name, str(default)))
        config = uvicorn.Config(
            factory(),
            host=bind_host(name),
            port=port,
            log_level="warning",
            access_log=False,
        )
        server = _Server(config)
        thread = threading.Thread(target=server.run, name=f"lab-{name}", daemon=True)
        thread.start()
        servers.append(server)
        threads.append(thread)
    deadline = time.time() + 10
    while time.time() < deadline:
        if all(server.started for server in servers):
            return servers, threads
        if any(not thread.is_alive() for thread in threads):
            break
        time.sleep(0.05)
    raise RuntimeError("lab listeners did not start")


def stop_listeners(servers: list[_Server], threads: list[threading.Thread]) -> None:
    for server in servers:
        server.should_exit = True
    for thread in threads:
        thread.join(timeout=3)


def main() -> None:
    servers, threads = start_listeners()
    ui_port = int(os.environ.get("ORCHESTRATOR_PORT", "8100"))
    print("5G lab listeners ready. NRF through assurance stay on 127.0.0.1 ports 8101-8106", flush=True)
    print(f"Operator UI: http://{advertise_host()}:{ui_port}/", flush=True)
    print("No login on that page. Limit who can reach the port.", flush=True)
    stop = threading.Event()

    def _handle(signum: int, _frame: object) -> None:
        del signum
        stop.set()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    stop.wait()
    stop_listeners(servers, threads)


if __name__ == "__main__":
    main()
