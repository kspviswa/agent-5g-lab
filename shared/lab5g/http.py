import os
import time
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class ApiResult:
    status: int
    body: dict[str, Any]

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def cause(self) -> str | None:
        detail = self.body.get("detail")
        if isinstance(detail, dict):
            cause = detail.get("cause")
            return str(cause) if cause else None
        cause = self.body.get("cause")
        return str(cause) if cause else None

    def message(self) -> str:
        detail = self.body.get("detail")
        if isinstance(detail, dict) and detail.get("message"):
            return str(detail["message"])
        if isinstance(detail, str):
            return detail
        return str(self.body.get("message", ""))


INTERNAL_HEADERS = {"X-Lab-Role": "operator", "X-Lab-Identity": "lab-internal"}


def service_urls() -> dict[str, str]:
    return {
        "orchestrator": os.environ.get("ORCHESTRATOR_URL", "http://127.0.0.1:8100"),
        "nrf": os.environ.get("NRF_URL", "http://127.0.0.1:8101"),
        "amf": os.environ.get("AMF_URL", "http://127.0.0.1:8102"),
        "smf": os.environ.get("SMF_URL", "http://127.0.0.1:8103"),
        "upf": os.environ.get("UPF_URL", "http://127.0.0.1:8104"),
        "ran": os.environ.get("RAN_URL", "http://127.0.0.1:8105"),
        "assurance": os.environ.get("ASSURANCE_URL", "http://127.0.0.1:8106"),
    }


def request_json(
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
) -> ApiResult:
    attempts = int(os.environ.get("LAB_RETRY_ATTEMPTS", "3"))
    timeout = timeout if timeout is not None else float(os.environ.get("LAB_HTTP_TIMEOUT", "10"))
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = httpx.request(
                method,
                url,
                json=json_body,
                params=params,
                headers=headers,
                timeout=timeout,
            )
            try:
                body = response.json()
            except ValueError:
                body = {"message": response.text}
            if not isinstance(body, dict):
                body = {"data": body}
            return ApiResult(status=response.status_code, body=body)
        except httpx.TransportError as exc:
            last_error = exc
            if attempt + 1 == attempts:
                break
            time.sleep(0.05 * (2**attempt))
    return ApiResult(
        status=503,
        body={
            "detail": {
                "cause": "UPSTREAM_UNAVAILABLE",
                "message": str(last_error) if last_error else "request failed",
            }
        },
    )
