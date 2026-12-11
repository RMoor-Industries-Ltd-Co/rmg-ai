"""GNUVERSE media ingestion service (GNU-DES-001).

A small, persistent, read-only ingestion worker: it registers media found in a Dropbox intake,
verifies content hashes, classifies by explicit rules, plans (never performs) destination routing,
and emits asset-reference handoff records for Master Atelier.

Hard guarantees, enforced in code and covered by tests:
  * originals are never modified, moved or deleted — the Dropbox client has no write endpoint;
  * routing is DRY-RUN only; there is no live-routing code path;
  * only explicitly allowed Dropbox paths are ever read (default: top-level files, no recursion);
  * credentials come from the environment (Doppler) and are never logged or stored.
"""

__version__ = "0.1.0"
