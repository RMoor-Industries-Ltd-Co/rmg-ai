"""One ingestion tick, and the loop around it.

Concurrency: a lease row in SQLite makes the worker single-flight — a second worker (another
container, a cron overlap, a manual run) sees the lease and exits without touching anything.
Failure: each asset fails independently with exponential backoff; after max_attempts it is parked
as 'dead' for a human. A content-hash MISMATCH is never retried into acceptance: it is quarantined.
"""
from __future__ import annotations

import signal
import time
import uuid
from typing import Callable, Optional

from . import handoff as handoff_mod
from . import router
from .classify import Rule, classify
from .config import Config
from .hashing import hash_chunks
from .sources import CursorReset, PathNotAllowed, Source, SourceError
from .store import Entry, Store

LEASE = "gnu-ingest"


def _entry(row) -> Entry:
    return Entry(row["source"], row["source_id"], row["rev"], row["path"], row["name"], int(row["size"] or 0), row["dropbox_hash"] or "",
                 row["client_modified"] or "", row["server_modified"] or "")


def process_asset(cfg: Config, store: Store, source: Source, rules: list[Rule], asset_id: int, now: Optional[float] = None) -> str:
    """Verify, classify, plan and hand off ONE registered asset. Returns the resulting status."""
    row = store.get(asset_id)
    if row is None:
        raise KeyError(asset_id)
    if row["status"] in ("handed_off", "classified", "quarantined", "dead", "blocked"):
        return row["status"]  # idempotent: finished (or parked) work is never redone
    e = _entry(row)
    try:
        sha: Optional[str] = row["sha256"]
        if e.size <= cfg.max_verify_bytes:
            content_hash, sha, size = hash_chunks(source.open(e))
            if (e.content_hash and content_hash != e.content_hash) or size != e.size:
                store.update(asset_id, status="quarantined", last_error=f"content mismatch (expected {e.content_hash[:12]}…/{e.size}B, got {content_hash[:12]}…/{size}B)")
                store.event("quarantined", asset_id, "content hash mismatch — original untouched, not handed off")
                return "quarantined"
            store.update(asset_id, sha256=sha)
        c = classify(e, rules)
        p = router.plan(c)
        store.update(asset_id, mime=c.mime, category=c.category, rule_id=c.rule_id, planned_dest=p.path, review_required=int(c.review_required))
        if not c.handoff:
            store.update(asset_id, status="classified", last_error=None)
            return "classified"
        rec = handoff_mod.build_record(store.get(asset_id), c)
        handoff_mod.write(cfg.handoff_path, rec)
        store.update(asset_id, status="handed_off", handed_off_at=(now if now is not None else time.time()), last_error=None)
        store.event("handed_off", asset_id, rec["assetRef"])
        return "handed_off"
    except PathNotAllowed as ex:
        store.update(asset_id, status="blocked", last_error=str(ex)[:300])
        store.event("blocked", asset_id, str(ex))
        return "blocked"
    except Exception as ex:  # SourceError, OSError, anything: back off, never crash the batch
        return store.fail(asset_id, f"{type(ex).__name__}: {ex}", max_attempts=cfg.max_attempts, base=cfg.retry_base_seconds, cap=cfg.retry_cap_seconds, now=now)


def tick(cfg: Config, store: Store, source: Source, rules: list[Rule], *, owner: Optional[str] = None, now: Optional[float] = None) -> dict:
    owner = owner or uuid.uuid4().hex
    if not store.acquire_lease(LEASE, owner, cfg.lease_ttl_seconds, now):
        return {"status": "skipped_locked"}
    summary = {"status": "ok", "registered": 0, "seen": 0, "processed": {}, "scan_errors": []}
    try:
        for root in cfg.paths:
            try:
                cursor = store.get_cursor(source.name, root)
                try:
                    entries, deleted, new_cursor = source.scan(root, cursor)
                except CursorReset:
                    store.clear_cursor(source.name, root)
                    entries, deleted, new_cursor = source.scan(root, None)
                for e in entries:
                    _, created = store.register(e, now)
                    summary["seen"] += 1
                    summary["registered"] += int(created)
                for d in deleted:
                    store.mark_deleted_by_path(source.name, d)
                if new_cursor:
                    store.set_cursor(source.name, root, new_cursor)  # only after every page is registered
            except SourceError as ex:
                summary["scan_errors"].append(f"{root}: {ex}")
                store.event("scan_error", None, f"{root}: {ex}")
        for row in store.due(cfg.batch_size, now):
            if not store.renew_lease(LEASE, owner, cfg.lease_ttl_seconds, now):
                summary["status"] = "lease_lost"
                break
            res = process_asset(cfg, store, source, rules, int(row["id"]), now)
            summary["processed"][res] = summary["processed"].get(res, 0) + 1
        return summary
    finally:
        store.release_lease(LEASE, owner)


def loop(cfg: Config, store: Store, source: Source, rules: list[Rule], *, log: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep, max_ticks: Optional[int] = None) -> None:
    stop = {"flag": False}

    def _stop(*_a):
        stop["flag"] = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    failures, n = 0, 0
    while not stop["flag"] and (max_ticks is None or n < max_ticks):
        n += 1
        try:
            s = tick(cfg, store, source, rules)
            failures = 0
            log(f"[gnu-ingest] tick {s}")
        except Exception as ex:  # a whole-tick failure must not kill a persistent service
            failures += 1
            log(f"[gnu-ingest] tick failed ({type(ex).__name__}); backing off")
        delay = cfg.interval_seconds if failures == 0 else min(cfg.retry_cap_seconds, cfg.interval_seconds * (2 ** min(failures, 6)))
        for _ in range(int(delay)):
            if stop["flag"]:
                break
            sleep(1)
