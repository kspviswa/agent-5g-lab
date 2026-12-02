import time
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from shared.lab5g.logging import get_logger


def fail(status: int, cause: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": {"cause": cause, "message": message}})


def instrument(app: FastAPI, service: str, metrics_fn: Callable[[], str] | None = None) -> None:
    log = get_logger(service)

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception(
                "request failed",
                extra={"extra_fields": {"method": request.method, "path": request.url.path}},
            )
            raise
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        log.info(
            "request",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "latency_ms": elapsed_ms,
                }
            },
        )
        return response

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": service}

    @app.get("/metrics")
    def metrics() -> PlainTextResponse:
        body = metrics_fn() if metrics_fn else f'lab_up{{service="{service}"}} 1\n'
        return PlainTextResponse(body, media_type="text/plain; version=0.0.4")
