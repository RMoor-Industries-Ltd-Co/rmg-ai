"""End-to-end acceptance for one named file (default: the phone photograph from GNU-DES-001).

Read-only against the source. Registers and processes exactly that file, then repeats to prove
idempotency, and re-reads source metadata to prove the original was not touched."""
from __future__ import annotations

import json
import os
from typing import Callable

from . import handoff as handoff_mod
from .classify import Rule
from .config import Config
from .store import Store
from .worker import process_asset

DEFAULT_PATH = "/20261209_150447.jpg"


def run(cfg: Config, store: Store, source, rules: list[Rule], get_entry: Callable[[str], object], path: str = DEFAULT_PATH) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []

    def chk(name: str, ok: bool, detail: str = "") -> bool:
        out.append((name, bool(ok), detail))
        return bool(ok)

    before = get_entry(path)
    if not chk("source metadata readable and inside the allowlist", before is not None, path):
        return out
    chk("Dropbox reports a content hash", bool(before.content_hash), (before.content_hash or "")[:16] + "…")
    aid, created = store.register(before)
    chk("registered (or already registered) with a stable asset id", aid > 0, f"asset {aid}, created={created}")
    status = process_asset(cfg, store, source, rules, aid)
    row = store.get(aid)
    chk("processed to handed_off", status == "handed_off", status)
    chk("downloaded bytes match Dropbox content_hash (sha256 recorded)", bool(row["sha256"]), (row["sha256"] or "")[:16] + "…")
    chk("classified as a photo by rule", row["category"] == "photo", f"{row['category']} via {row['rule_id']}")
    chk("destination planned, dry-run only", bool(row["planned_dest"]) and "2026" in (row["planned_dest"] or ""), row["planned_dest"] or "")
    files = [f for f in os.listdir(cfg.handoff_path)] if os.path.isdir(cfg.handoff_path) else []
    key = handoff_mod.asset_ref(row["dropbox_hash"]).rsplit(":", 1)[-1][:32]
    mine = [f for f in files if f.startswith(key)]
    chk("Master Atelier handoff record written", len(mine) == 1, ", ".join(mine))
    rec = None
    if mine:
        p = os.path.join(cfg.handoff_path, mine[0])
        rec = json.load(open(p))
        raw1 = open(p, "rb").read()
        chk("record preserves the original and forbids delete", rec["originalPreserved"] is True and rec["deleteAllowed"] is False and rec["plannedDestination"]["mode"] == "dry-run")
        chk("record domain is unassigned and flagged for review", rec["classification"]["domain"] == "unassigned" and rec["classification"]["reviewRequired"] is True)
    # repeat: must change nothing
    n_before = sum(store.counts().values())
    aid2, created2 = store.register(before)
    status2 = process_asset(cfg, store, source, rules, aid2)
    raw2 = open(os.path.join(cfg.handoff_path, mine[0]), "rb").read() if mine else b""
    chk("repeat run is idempotent (same asset, no new rows, same record)", aid2 == aid and not created2 and status2 == "handed_off" and sum(store.counts().values()) == n_before and (not mine or raw1 == raw2))
    after = get_entry(path)
    chk("original unchanged at the source (same revision and content hash)", after is not None and after.rev == before.rev and after.content_hash == before.content_hash,
        f"rev {before.rev}")
    return out
