"""Master Atelier asset-reference handoff.

The handoff carries a REFERENCE, never the media: where the original lives, its verified content
hashes, and what ingestion concluded. Master Atelier resolves the reference through its own
approved path. One JSON file per (content hash, revision), written atomically, so repeating a
handoff is idempotent and a consumer never sees a half-written record.

Schema `gnuverse.asset-ref/v1` is defined here because no existing PIAAR contract specifies an
asset-reference shape (see docs). Treat it as proposed until a contract adopts it.
"""
from __future__ import annotations

import json
import os
import tempfile
from typing import Any

SCHEMA = "gnuverse.asset-ref/v1"


def asset_ref(content_hash: str) -> str:
    return f"gnu-asset:dbxch:{content_hash}"


def build_record(row: Any, c: Any) -> dict:
    verified = bool(row["sha256"])
    return {
        "schema": SCHEMA,
        "assetRef": asset_ref(row["dropbox_hash"]),
        "source": {"system": row["source"], "id": row["source_id"], "path": row["path"], "rev": row["rev"]},
        "name": row["name"],
        "size": row["size"],
        "mime": c.mime,
        "capturedAt": row["client_modified"],
        "contentHash": {"dropbox": row["dropbox_hash"], "sha256": row["sha256"], "verified": verified,
                        "verification": "downloaded-and-matched" if verified else "metadata-only"},
        "classification": {"category": c.category, "rule": c.rule_id, "domain": c.domain, "reviewRequired": c.review_required},
        "plannedDestination": {"mode": "dry-run", "path": c.planned_dest},
        "duplicateOfAssetId": row["duplicate_of"],
        "originalPreserved": True,
        "deleteAllowed": False,
    }


def write(handoff_dir: str, rec: dict) -> str:
    os.makedirs(handoff_dir, exist_ok=True)
    key = rec["assetRef"].rsplit(":", 1)[-1][:32]
    name = f"{key}-{rec['source']['rev']}.json"
    final = os.path.join(handoff_dir, name)
    fd, tmp = tempfile.mkstemp(dir=handoff_dir, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, final)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return final
