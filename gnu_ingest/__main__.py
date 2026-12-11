"""CLI:  python -m gnu_ingest {doctor|tick|loop|status|acceptance} [--local-dir DIR]"""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__
from .acceptance import DEFAULT_PATH, run as run_acceptance
from .classify import RulesError, load_rules
from .config import ConfigError, from_env
from .sources import DropboxSource, LocalDirSource, SourceError
from .store import Store
from .worker import loop, tick


def _source(cfg, args):
    if args.local_dir:
        return LocalDirSource(args.local_dir)
    return DropboxSource(cfg)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="gnu_ingest", description="GNUVERSE media ingestion (dry-run routing only)")
    ap.add_argument("command", choices=["doctor", "tick", "loop", "status", "acceptance"])
    ap.add_argument("--local-dir", help="use a local directory instead of Dropbox (development/dry runs)")
    ap.add_argument("--path", default=DEFAULT_PATH, help="acceptance: the source path to verify")
    args = ap.parse_args(argv)
    try:
        cfg = from_env()
        rules = load_rules(cfg.rules_path)
    except (ConfigError, RulesError) as e:
        print(f"CONFIG ERROR: {e}", file=sys.stderr)
        return 2

    if args.command == "doctor":
        ok = True
        def line(name, good, detail=""):
            nonlocal ok
            ok = ok and good
            print(f"{'OK  ' if good else 'FAIL'} {name}{': ' + detail if detail else ''}")
        print(f"gnu_ingest {__version__} — routing mode: DRY-RUN ONLY")
        line("rules valid", True, f"{len(rules)} rules")
        line("state dir writable", os.access(os.path.dirname(os.path.abspath(cfg.db_path)) if os.path.exists(os.path.dirname(os.path.abspath(cfg.db_path))) else ".", os.W_OK), cfg.state_dir)
        if args.local_dir:
            line("source", True, f"local directory {args.local_dir} (Dropbox credentials not needed)")
        else:
            line("Dropbox credentials present", cfg.has_dropbox_credentials(), "yes (values not shown)" if cfg.has_dropbox_credentials() else "NO — set DROPBOX_APP_KEY, DROPBOX_APP_SECRET, DROPBOX_REFRESH_TOKEN via Doppler")
        line("allowed paths", True, f"{', '.join(cfg.paths)}  recursive={cfg.recursive}")
        if cfg.paths == ("/",) and cfg.recursive:
            line("scope is narrow", False, "root + recursive reads the WHOLE Dropbox; use a dedicated intake folder or keep recursive off")
        return 0 if ok else 1

    store = Store(cfg.db_path)
    if args.command == "status":
        print({"counts": store.counts(), "db": cfg.db_path, "handoff": cfg.handoff_path})
        return 0
    try:
        source = _source(cfg, args)
    except SourceError as e:
        print(f"CANNOT START: {e}", file=sys.stderr)
        return 1
    if args.command == "tick":
        print(tick(cfg, store, source, rules))
        return 0
    if args.command == "loop":
        loop(cfg, store, source, rules)
        return 0
    if args.command == "acceptance":
        if args.local_dir:
            get_entry = lambda p: next((e for e in source.scan("/", None)[0] if e.path == p), None)
        else:
            get_entry = source.get_entry
        results = run_acceptance(cfg, store, source, rules, get_entry, args.path)
        for name, good, detail in results:
            print(f"{'PASS' if good else 'FAIL'} — {name}{': ' + detail if detail else ''}")
        bad = [r for r in results if not r[1]]
        print("\nACCEPTANCE PASSED" if not bad and results else f"\nACCEPTANCE FAILED ({len(bad)})")
        return 0 if not bad and results else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
