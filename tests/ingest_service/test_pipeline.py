"""GNU-DES-001 acceptance and safety tests, against a local Dropbox stand-in."""
import dataclasses
import json
import os
import threading
import time

import pytest

from gnu_ingest import acceptance, handoff, router, sources
from gnu_ingest.classify import RulesError, classify, load_rules
from gnu_ingest.config import ConfigError, from_env
from gnu_ingest.sources import DropboxSource, PathNotAllowed, path_allowed
from gnu_ingest.store import Entry, Store
from gnu_ingest.worker import LEASE, process_asset, tick
from .conftest import fake_jpeg

PHOTO = "/20261209_150447.jpg"
RULES = load_rules()


def make(cfg):
    return Store(cfg.db_path), DropboxSource(cfg, sleep=lambda s: None)


# ── the acceptance scenario from the directive ───────────────────────────────────────────────
def test_acceptance_with_the_phone_photograph(cfg, stub):
    stub.add(PHOTO, fake_jpeg(9))
    store, src = make(cfg)
    results = acceptance.run(cfg, store, src, RULES, src.get_entry, PHOTO)
    failed = [r for r in results if not r[1]]
    assert not failed, failed
    assert len(results) >= 11
    rec = json.load(open(os.path.join(cfg.handoff_path, os.listdir(cfg.handoff_path)[0])))
    assert rec["schema"] == "gnuverse.asset-ref/v1" and rec["classification"]["category"] == "photo"
    assert rec["plannedDestination"]["path"].startswith("GNUVERSE-Intake/photos/2026/2026-12/")
    assert rec["contentHash"]["verified"] is True


def test_acceptance_reports_failure_when_the_file_is_missing(cfg, stub):
    store, src = make(cfg)
    with pytest.raises(sources.SourceError):
        acceptance.run(cfg, store, src, RULES, src.get_entry, "/nope.jpg")


# ── idempotency, revisions, duplicates ───────────────────────────────────────────────────────
def test_tick_is_idempotent(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1)); stub.add("/b.mov", b"movie" * 100)
    store, src = make(cfg)
    first = tick(cfg, store, src, RULES)
    assert first["registered"] == 2 and first["processed"] == {"handed_off": 2}
    files = sorted(os.listdir(cfg.handoff_path))
    second = tick(cfg, store, src, RULES)
    assert second["registered"] == 0 and second["processed"] == {}
    assert sorted(os.listdir(cfg.handoff_path)) == files
    assert sum(store.counts().values()) == 2


def test_new_revision_is_a_new_asset_and_the_old_one_is_kept(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1), rev="r1")
    store, src = make(cfg)
    tick(cfg, store, src, RULES)
    stub.add(PHOTO, fake_jpeg(2), rev="r2")           # edited upstream
    s = tick(cfg, store, src, RULES)
    assert s["registered"] == 1 and sum(store.counts().values()) == 2
    assert len(os.listdir(cfg.handoff_path)) == 2


def test_duplicate_content_is_flagged_not_dropped(cfg, stub):
    stub.add("/a.jpg", fake_jpeg(5)); stub.add("/copy of a.jpg", fake_jpeg(5))
    store, src = make(cfg)
    tick(cfg, store, src, RULES)
    with store.tx() as c:
        rows = c.execute("SELECT name, duplicate_of FROM assets ORDER BY id").fetchall()
    assert rows[0]["duplicate_of"] is None and rows[1]["duplicate_of"] is not None
    assert sum(store.counts().values()) == 2


def test_incremental_scan_uses_the_cursor_and_records_source_deletions(cfg, stub):
    stub.add("/a.jpg", fake_jpeg(1))
    store, src = make(cfg)
    tick(cfg, store, src, RULES)
    assert store.get_cursor("dropbox", "/")
    stub.add("/b.jpg", fake_jpeg(2))
    stub.remove("/a.jpg")
    s = tick(cfg, store, src, RULES)
    assert s["registered"] == 1
    with store.tx() as c:
        a = c.execute("SELECT source_deleted, status FROM assets WHERE name='a.jpg'").fetchone()
    assert a["source_deleted"] == 1 and a["status"] == "handed_off"   # kept; nothing is deleted on our side


def test_cursor_reset_triggers_a_clean_rescan(cfg, stub):
    stub.add("/a.jpg", fake_jpeg(1))
    store, src = make(cfg)
    store.set_cursor("dropbox", "/", "reset-me")
    s = tick(cfg, store, src, RULES)
    assert s["registered"] == 1 and not s["scan_errors"]


def test_pagination_is_drained_before_the_cursor_is_saved(cfg, stub):
    stub.page = 2
    for i in range(5):
        stub.add(f"/p{i}.jpg", fake_jpeg(i))
    store, src = make(cfg)
    assert tick(cfg, store, src, RULES)["registered"] == 5


# ── concurrency protection ───────────────────────────────────────────────────────────────────
def test_only_one_worker_runs_at_a_time(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1))
    store, src = make(cfg)
    assert store.acquire_lease(LEASE, "other-worker", 60)
    assert tick(cfg, store, src, RULES) == {"status": "skipped_locked"}
    assert sum(store.counts().values()) == 0                       # touched nothing
    store.release_lease(LEASE, "other-worker")
    assert tick(cfg, store, src, RULES)["registered"] == 1


def test_an_expired_lease_is_taken_over(cfg):
    store = Store(cfg.db_path)
    assert store.acquire_lease(LEASE, "dead-worker", 1, now=1000.0)
    assert not store.acquire_lease(LEASE, "new", 60, now=1000.5)
    assert store.acquire_lease(LEASE, "new", 60, now=1002.0)


def test_simultaneous_workers_register_every_file_exactly_once(cfg, stub):
    for i in range(6):
        stub.add(f"/c{i}.jpg", fake_jpeg(i))
    results = []

    def run():
        store, src = make(cfg)
        results.append(tick(cfg, store, src, RULES))

    ts = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    store = Store(cfg.db_path)
    assert sum(store.counts().values()) == 6 and store.counts() == {"handed_off": 6}
    assert sum(1 for r in results if r.get("registered") == 6) == 1 or sum(r.get("registered", 0) for r in results) == 6


# ── retry, backoff, quarantine ───────────────────────────────────────────────────────────────
def test_transient_http_errors_are_retried_inside_the_client(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1))
    stub.faults["/2/files/list_folder"] = [429, 503]
    stub.faults["/2/files/download"] = [500]
    store, src = make(cfg)
    s = tick(cfg, store, src, RULES)
    assert s["registered"] == 1 and s["processed"] == {"handed_off": 1} and not s["scan_errors"]


def test_persistent_failure_backs_off_then_parks_as_dead_never_deleted(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1))
    cfg = dataclasses.replace(cfg, max_attempts=3, retry_base_seconds=100)
    store, src = make(cfg)
    stub.faults["/2/files/download"] = [500] * 60                  # exceeds the client's own retries every time
    t = 1_000_000.0
    tick(cfg, store, src, RULES, now=t)
    row = store.get(1)
    assert row["status"] == "failed" and row["attempts"] == 1 and row["next_retry_at"] >= t + 100
    assert store.due(10, now=t + 1) == []                          # not due yet: backoff respected
    tick(cfg, store, src, RULES, now=t + 500)
    tick(cfg, store, src, RULES, now=t + 5000)
    row = store.get(1)
    assert row["status"] == "dead" and row["attempts"] == 3
    assert store.due(10, now=t + 10**7) == []                      # parked for a human, not retried forever
    assert os.path.isdir(cfg.state_dir) and sum(store.counts().values()) == 1   # record retained


def test_content_hash_mismatch_is_quarantined_and_not_handed_off(cfg, stub):
    f = stub.add(PHOTO, fake_jpeg(1))
    stub.tamper.add(f["rev"])
    store, src = make(cfg)
    s = tick(cfg, store, src, RULES)
    assert s["processed"] == {"quarantined": 1}
    assert not os.path.exists(cfg.handoff_path) or os.listdir(cfg.handoff_path) == []
    assert store.get(1)["status"] == "quarantined"
    tick(cfg, store, src, RULES)
    assert store.get(1)["attempts"] == 0                           # not retried into acceptance


def test_expired_access_token_is_refreshed_transparently(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1))
    store, src = make(cfg)
    stub.expire_next_token_use = True
    assert tick(cfg, store, src, RULES)["registered"] == 1
    assert stub.token_calls >= 2


def test_large_files_are_registered_by_dropbox_hash_without_downloading(cfg, stub):
    stub.add("/big.mov", b"v" * 5000)
    cfg = dataclasses.replace(cfg, max_verify_bytes=1000)
    store, src = make(cfg)
    tick(cfg, store, src, RULES)
    assert not any(ep == "/2/files/download" for ep, _ in stub.calls)
    rec = json.load(open(os.path.join(cfg.handoff_path, os.listdir(cfg.handoff_path)[0])))
    assert rec["contentHash"]["verified"] is False and rec["contentHash"]["verification"] == "metadata-only"


# ── safety: preserve originals, stay in bounds, no credentials leaked ────────────────────────
def test_folders_are_never_entered_or_read(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1))
    stub.folders.add("/m3-corporate")
    stub.add("/m3-corporate/secret.jpg", fake_jpeg(3))
    store, src = make(cfg)
    tick(cfg, store, src, RULES)
    assert not any("m3-corporate" in p for _, p in stub.calls)
    with store.tx() as c:
        assert [r["name"] for r in c.execute("SELECT name FROM assets")] == ["20261209_150447.jpg"]


def test_paths_outside_the_allowlist_are_refused_everywhere(cfg, stub):
    stub.add("/inside/x.jpg", fake_jpeg(1)); stub.add("/outside/y.jpg", fake_jpeg(2))
    cfg = dataclasses.replace(cfg, paths=("/inside",))
    src = DropboxSource(cfg, sleep=lambda s: None)
    with pytest.raises(PathNotAllowed):
        src.get_entry("/outside/y.jpg")
    with pytest.raises(PathNotAllowed):
        src.open(Entry("dropbox", "id", "r", "/outside/y.jpg", "y.jpg", 1, ""))
    with pytest.raises(PathNotAllowed):
        src.scan("/outside", None)
    assert path_allowed("/inside/x.jpg", cfg.paths, False)
    assert not path_allowed("/inside/sub/x.jpg", cfg.paths, False) and not path_allowed("/inside/../outside/y.jpg", cfg.paths, True)
    assert not any("outside" in p for _, p in stub.calls)


def test_the_client_can_only_call_read_endpoints(cfg, stub):
    assert sources.ALLOWED_ENDPOINTS == {"/oauth2/token", "/2/files/list_folder", "/2/files/list_folder/continue", "/2/files/get_metadata", "/2/files/download"}
    src = DropboxSource(cfg, sleep=lambda s: None)
    for bad in ("/2/files/delete_v2", "/2/files/move_v2", "/2/files/upload", "/2/files/copy_v2", "/2/sharing/create_shared_link_with_settings"):
        with pytest.raises(sources.SourceError):
            src._rpc(bad, {})
    text = open(sources.__file__).read().lower()
    for word in ("delete_v2", "move_v2", "/files/upload", "copy_v2", "permanently_delete", "sharing/"):
        assert word not in text


def test_a_full_run_only_uses_read_endpoints(cfg, stub):
    stub.add(PHOTO, fake_jpeg(1))
    store, src = make(cfg)
    tick(cfg, store, src, RULES); tick(cfg, store, src, RULES)
    assert {ep for ep, _ in stub.calls} <= set(sources.ALLOWED_ENDPOINTS)


def test_live_routing_does_not_exist(cfg):
    with pytest.raises(router.LiveRoutingNotAuthorized):
        router.apply("anything")
    with pytest.raises(ConfigError):
        from_env({"GNU_INGEST_LIVE_ROUTING": "true"})
    assert router.plan(classify(Entry("d", "i", "r", PHOTO, "20261209_150447.jpg", 1, "h"), RULES)).mode == "dry-run"
    assert not any(hasattr(router, n) for n in ("move", "copy", "delete", "route"))


def test_secrets_never_appear_in_repr_errors_or_state(cfg, stub, tmp_path):
    assert "'secret'" not in repr(cfg) and "good-refresh" not in repr(cfg) and "<redacted>" in repr(cfg)
    stub.add(PHOTO, fake_jpeg(1))
    store, src = make(cfg)
    stub.faults["/2/files/list_folder"] = [400]
    s = tick(cfg, store, src, RULES)
    assert "good-refresh" not in json.dumps(s) and "stub-access-token" not in json.dumps(s)
    blob = open(cfg.db_path, "rb").read() + b"".join(open(os.path.join(cfg.state_dir, f), "rb").read() for f in os.listdir(cfg.state_dir) if os.path.isfile(os.path.join(cfg.state_dir, f)))
    assert b"good-refresh" not in blob and b"stub-access-token" not in blob


def test_missing_credentials_fail_clearly(cfg):
    with pytest.raises(sources.SourceError):
        DropboxSource(dataclasses.replace(cfg, dropbox_refresh_token=""))


# ── classification and routing rules ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,cat,rule", [
    ("20261209_150447.jpg", "photo", "phone-photo"), ("IMG_0042.HEIC", "photo", "image"), ("20261210_091500.mp4", "video", "phone-video"),
    ("clip.mov", "video", "video"), ("voice.m4a", "audio", "audio"), ("notes.pdf", "document", "document"), ("mystery.xyz", "unclassified", "none"),
])
def test_classification(name, cat, rule):
    c = classify(Entry("d", "i", "r", "/" + name, name, 10, "h", "2026-12-09T20:04:47Z"), RULES)
    assert (c.category, c.rule_id) == (cat, rule) and c.domain == "unassigned" and c.review_required


def test_destination_uses_the_filename_date_and_never_escapes():
    c = classify(Entry("d", "i", "r", "/x", "20261209_150447.jpg", 10, "h", "2020-01-01T00:00:00Z"), RULES)
    assert c.planned_dest == "GNUVERSE-Intake/photos/2026/2026-12/20261209_150447.jpg"
    evil = classify(Entry("d", "i", "r", "/x", "../../etc/passwd.jpg", 10, "h", "2026-12-09T00:00:00Z"), RULES)
    assert ".." not in evil.planned_dest.split("/") and not evil.planned_dest.startswith("/")


def test_unclassified_goes_to_review_and_is_not_handed_off(cfg, stub):
    stub.add("/mystery.xyz", b"???")
    store, src = make(cfg)
    s = tick(cfg, store, src, RULES)
    assert s["processed"] == {"classified": 1}
    assert store.get(1)["planned_dest"].startswith("GNUVERSE-Intake/_review/")


@pytest.mark.parametrize("toml", [
    '[[rule]]\nid="a"\ncategory="x"\ndest="/abs/{name}"\n', '[[rule]]\nid="a"\ncategory="x"\ndest="../up/{name}"\n',
    '[[rule]]\nid="a"\ncategory="x"\ndest="ok/{bogus}"\n', '[[rule]]\nid="a"\ncategory="x"\ndest="ok"\nsurprise=1\n',
    '[[rule]]\nid="a"\ncategory="x"\ndest="ok"\nmatch={name_regex="("}\n', '[[rule]]\nid="a"\ncategory="x"\ndest="ok"\n[[rule]]\nid="a"\ncategory="y"\ndest="ok"\n',
])
def test_bad_rules_are_rejected_at_load(tmp_path, toml):
    p = tmp_path / "r.toml"; p.write_text(toml)
    with pytest.raises(RulesError):
        load_rules(str(p))


def test_handoff_is_atomic_and_repeatable(tmp_path):
    rec = {"assetRef": "gnu-asset:dbxch:" + "ab" * 32, "source": {"rev": "r1"}, "x": 1}
    p1 = handoff.write(str(tmp_path), rec); b1 = open(p1, "rb").read()
    p2 = handoff.write(str(tmp_path), rec)
    assert p1 == p2 and open(p2, "rb").read() == b1 and not [f for f in os.listdir(tmp_path) if f.startswith(".tmp-")]
