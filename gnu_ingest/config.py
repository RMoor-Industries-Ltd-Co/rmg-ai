"""Configuration, from the environment only (Doppler injects it). Secrets are never repr'd."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

_SECRET_FIELDS = {"dropbox_app_secret", "dropbox_refresh_token"}


class ConfigError(Exception):
    pass


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    state_dir: str = "./state"
    handoff_dir: str | None = None  # defaults to <state_dir>/handoff/master-atelier
    rules_path: str | None = None   # defaults to the packaged rules.toml

    dropbox_app_key: str = ""
    dropbox_app_secret: str = field(default="", repr=False)
    dropbox_refresh_token: str = field(default="", repr=False)
    dropbox_api_base: str = "https://api.dropboxapi.com"
    dropbox_content_base: str = "https://content.dropboxapi.com"

    # Allowed Dropbox roots. "/" with recursive=False means TOP-LEVEL FILES ONLY: no folder is
    # ever entered, which is the structural guard against reading anything outside the intake.
    paths: tuple[str, ...] = ("/",)
    recursive: bool = False

    max_verify_bytes: int = 500 * 1024 * 1024  # larger files are registered by Dropbox hash only
    interval_seconds: int = 300
    max_attempts: int = 5
    retry_base_seconds: int = 60
    retry_cap_seconds: int = 6 * 3600
    lease_ttl_seconds: int = 900
    batch_size: int = 50
    http_timeout: int = 60

    @property
    def db_path(self) -> str:
        return os.path.join(self.state_dir, "ingest.sqlite3")

    @property
    def handoff_path(self) -> str:
        return self.handoff_dir or os.path.join(self.state_dir, "handoff", "master-atelier")

    def has_dropbox_credentials(self) -> bool:
        return bool(self.dropbox_app_key and self.dropbox_app_secret and self.dropbox_refresh_token)

    def __repr__(self) -> str:  # never leak secrets, even by accident
        parts = []
        for f in self.__dataclass_fields__:
            v = getattr(self, f)
            parts.append(f"{f}={'<redacted>' if f in _SECRET_FIELDS and v else v!r}")
        return f"Config({', '.join(parts)})"


def _norm_root(p: str) -> str:
    p = "/" + p.strip().strip("/")
    return p.rstrip("/") or "/"


def from_env(env: dict[str, str] | None = None) -> Config:
    e = os.environ if env is None else env
    # Live routing is not implemented and not authorized. Refuse loudly rather than ignore.
    if _bool(e.get("GNU_INGEST_LIVE_ROUTING")):
        raise ConfigError("GNU_INGEST_LIVE_ROUTING is set, but live routing is not implemented or authorized. Unset it.")
    paths = tuple(_norm_root(p) for p in e.get("GNU_INGEST_PATHS", "/").split(",") if p.strip()) or ("/",)
    for p in paths:
        if ".." in p.split("/"):
            raise ConfigError(f"path {p!r} must not contain '..'")
    return Config(
        state_dir=e.get("GNU_INGEST_STATE_DIR", "./state"),
        handoff_dir=e.get("GNU_INGEST_HANDOFF_DIR") or None,
        rules_path=e.get("GNU_INGEST_RULES") or None,
        dropbox_app_key=e.get("DROPBOX_APP_KEY", ""),
        dropbox_app_secret=e.get("DROPBOX_APP_SECRET", ""),
        dropbox_refresh_token=e.get("DROPBOX_REFRESH_TOKEN", ""),
        dropbox_api_base=e.get("DROPBOX_API_BASE", "https://api.dropboxapi.com").rstrip("/"),
        dropbox_content_base=e.get("DROPBOX_CONTENT_BASE", "https://content.dropboxapi.com").rstrip("/"),
        paths=paths,
        recursive=_bool(e.get("GNU_INGEST_RECURSIVE"), False),
        max_verify_bytes=int(e.get("GNU_INGEST_MAX_VERIFY_BYTES", 500 * 1024 * 1024)),
        interval_seconds=int(e.get("GNU_INGEST_INTERVAL_SECONDS", 300)),
        max_attempts=int(e.get("GNU_INGEST_MAX_ATTEMPTS", 5)),
    )
