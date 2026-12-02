"""NRF registry. One SQLite file, deterministic register and discover."""

from typing import Any

from fastapi import Depends, FastAPI, Query
from pydantic import BaseModel, ConfigDict, Field

from shared.lab5g.db import LockedConnection
from shared.lab5g.events import publish
from shared.lab5g.rbac import require
from shared.lab5g.timeutil import utc_now
from shared.lab5g.web import fail, instrument

_store: "NrfStore | None" = None


class NrfStore:
    def __init__(self) -> None:
        self.db = LockedConnection("nrf.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS nf (
                nf_instance_id TEXT PRIMARY KEY,
                nf_type TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                status TEXT NOT NULL,
                capacity INTEGER,
                priority INTEGER NOT NULL DEFAULT 0,
                health TEXT NOT NULL,
                last_heartbeat TEXT NOT NULL,
                lab_id TEXT
            );
            """
        )

    def close(self) -> None:
        self.db.close()

    def upsert(self, row: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        self.db.execute(
            """
            INSERT INTO nf (
                nf_instance_id, nf_type, endpoint, status, capacity, priority,
                health, last_heartbeat, lab_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(nf_instance_id) DO UPDATE SET
                nf_type=excluded.nf_type,
                endpoint=excluded.endpoint,
                status=excluded.status,
                capacity=excluded.capacity,
                priority=excluded.priority,
                health=excluded.health,
                last_heartbeat=excluded.last_heartbeat,
                lab_id=excluded.lab_id
            """,
            (
                row["nf_instance_id"],
                row["nf_type"],
                row["endpoint"],
                row["status"],
                row.get("capacity"),
                row.get("priority", 0),
                row.get("health", "HEALTHY"),
                now,
                row.get("lab_id"),
            ),
        )
        found = self.get(row["nf_instance_id"])
        assert found is not None
        return found

    def get(self, nf_instance_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM nf WHERE nf_instance_id = ?", (nf_instance_id,)
        ).fetchone()
        return dict(row) if row else None

    def delete(self, nf_instance_id: str) -> dict[str, Any] | None:
        current = self.get(nf_instance_id)
        if current is None:
            return None
        self.db.execute("DELETE FROM nf WHERE nf_instance_id = ?", (nf_instance_id,))
        return current

    def patch(self, nf_instance_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        current = self.get(nf_instance_id)
        if current is None:
            return None
        allowed = ("endpoint", "status", "capacity", "priority", "health", "lab_id")
        for key in allowed:
            if key in fields and fields[key] is not None:
                current[key] = fields[key]
        current["last_heartbeat"] = utc_now()
        self.db.execute(
            """
            UPDATE nf SET endpoint=?, status=?, capacity=?, priority=?, health=?,
                last_heartbeat=?, lab_id=?
            WHERE nf_instance_id=?
            """,
            (
                current["endpoint"],
                current["status"],
                current["capacity"],
                current["priority"],
                current["health"],
                current["last_heartbeat"],
                current["lab_id"],
                nf_instance_id,
            ),
        )
        return self.get(nf_instance_id)

    def discover(self, nf_type: str | None, health: str | None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM nf WHERE 1=1"
        params: list[Any] = []
        if nf_type:
            sql += " AND nf_type = ?"
            params.append(nf_type.upper())
        if health:
            sql += " AND health = ?"
            params.append(health.upper())
        sql += " ORDER BY priority ASC, nf_instance_id ASC"
        return [dict(row) for row in self.db.execute(sql, params).fetchall()]


def store() -> NrfStore:
    global _store
    if _store is None:
        _store = NrfStore()
    return _store


def reset_for_tests() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


class RegisterNf(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    nf_instance_id: str = Field(alias="nfInstanceId")
    nf_type: str = Field(alias="nfType")
    endpoint: str
    status: str = Field(default="REGISTERED", alias="nfStatus")
    capacity: int | None = None
    priority: int = 0
    health: str = "HEALTHY"
    lab_id: str | None = Field(default=None, alias="labId")


class PatchNf(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    endpoint: str | None = None
    status: str | None = Field(default=None, alias="nfStatus")
    capacity: int | None = None
    priority: int | None = None
    health: str | None = None
    lab_id: str | None = Field(default=None, alias="labId")


def _emit(topic: str, event_type: str, row: dict[str, Any], status: str) -> None:
    publish(
        agent_id="nrf",
        event_type=event_type,
        topic=topic,
        status=status,
        lab_id=row.get("lab_id"),
        payload=row,
    )


def create_app() -> FastAPI:
    app = FastAPI(title="NRF Agent", version="0.1.0")
    instrument(app, "nrf", lambda: _metrics())

    @app.get("/nnrf-nfm/v1/nf-instances")
    def list_nf(identity: str = Depends(require("read"))) -> dict[str, Any]:
        del identity
        items = store().discover(None, None)
        return {"items": items, "count": len(items)}

    @app.post("/nnrf-nfm/v1/nf-instances")
    def register(body: RegisterNf, identity: str = Depends(require("operate"))) -> Any:
        del identity
        row = store().upsert(
            {
                "nf_instance_id": body.nf_instance_id,
                "nf_type": body.nf_type.upper(),
                "endpoint": body.endpoint,
                "status": body.status.upper(),
                "capacity": body.capacity,
                "priority": body.priority,
                "health": body.health.upper(),
                "lab_id": body.lab_id,
            }
        )
        _emit("nrf/nf-registered", "nf-registered", row, "REGISTERED")
        return row

    @app.get("/nnrf-disc/v1/nf-instances")
    def discover(
        nf_type: str | None = Query(default=None, alias="nf-type"),
        health: str | None = None,
        identity: str = Depends(require("read")),
    ) -> dict[str, Any]:
        del identity
        items = store().discover(nf_type, health)
        return {"items": items, "count": len(items)}

    @app.get("/nf-instances/{nf_instance_id}")
    def get_nf(nf_instance_id: str, identity: str = Depends(require("read"))) -> Any:
        del identity
        row = store().get(nf_instance_id)
        if row is None:
            return fail(404, "NF_NOT_FOUND", f"No NF {nf_instance_id}")
        return row

    @app.patch("/nf-instances/{nf_instance_id}")
    def patch_nf(
        nf_instance_id: str, body: PatchNf, identity: str = Depends(require("operate"))
    ) -> Any:
        del identity
        before = store().get(nf_instance_id)
        row = store().patch(nf_instance_id, body.model_dump(exclude_unset=True))
        if row is None:
            return fail(404, "NF_NOT_FOUND", f"No NF {nf_instance_id}")
        if before and before.get("health") != row.get("health"):
            _emit("nrf/nf-health-changed", "nf-health-changed", row, row["health"])
        return row

    @app.delete("/nf-instances/{nf_instance_id}")
    def delete_nf(nf_instance_id: str, identity: str = Depends(require("operate"))) -> Any:
        del identity
        row = store().delete(nf_instance_id)
        if row is None:
            return fail(404, "NF_NOT_FOUND", f"No NF {nf_instance_id}")
        _emit("nrf/nf-deregistered", "nf-deregistered", row, "DEREGISTERED")
        return {"deleted": nf_instance_id}

    return app


def _metrics() -> str:
    items = store().discover(None, None)
    lines = ["lab_up{service=\"nrf\"} 1", f"nrf_nf_instances{{service=\"nrf\"}} {len(items)}"]
    return "\n".join(lines) + "\n"
