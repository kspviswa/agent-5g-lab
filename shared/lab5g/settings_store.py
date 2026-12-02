import os
from dataclasses import dataclass

from shared.lab5g.db import LockedConnection

_db: LockedConnection | None = None


def _conn() -> LockedConnection:
    global _db
    if _db is None:
        _db = LockedConnection("settings.sqlite")
        _db.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
    return _db


def reset_for_tests() -> None:
    global _db
    if _db is not None:
        _db.close()
        _db = None


@dataclass
class LlmSettings:
    base_url: str
    model: str
    api_key: str

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model)

    def public(self) -> dict[str, str | bool]:
        return {
            "base_url": self.base_url,
            "model": self.model,
            "api_key_set": bool(self.api_key),
        }


def _get(key: str) -> str | None:
    row = _conn().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    return str(row["value"])


def load_llm_settings() -> LlmSettings:
    base = _get("llm_base_url")
    model = _get("llm_model")
    key = _get("llm_api_key")
    return LlmSettings(
        base_url=(base if base is not None else os.environ.get("LLM_BASE_URL", "")).strip(),
        model=(model if model is not None else os.environ.get("LLM_MODEL", "")).strip(),
        api_key=(key if key is not None else os.environ.get("LLM_API_KEY", "")).strip(),
    )


def save_llm_settings(*, base_url: str, model: str, api_key: str | None) -> LlmSettings:
    conn = _conn()
    conn.execute(
        "INSERT INTO settings(key, value) VALUES('llm_base_url', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (base_url.strip(),),
    )
    conn.execute(
        "INSERT INTO settings(key, value) VALUES('llm_model', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (model.strip(),),
    )
    if api_key is not None and api_key.strip():
        conn.execute(
            "INSERT INTO settings(key, value) VALUES('llm_api_key', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (api_key.strip(),),
        )
    return load_llm_settings()


def sam_model_name(model: str) -> str:
    """OpenAI-compatible custom provider needs an openai/ prefix when none is set."""
    cleaned = model.strip()
    if not cleaned:
        return cleaned
    if "/" in cleaned:
        return cleaned
    return f"openai/{cleaned}"
