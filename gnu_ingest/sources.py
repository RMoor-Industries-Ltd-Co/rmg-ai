"""Sources. The Dropbox client is READ-ONLY BY CONSTRUCTION: it can only call the endpoints in
ALLOWED_ENDPOINTS, none of which writes, moves, deletes, shares or uploads. There is no method to
add one at runtime; a test asserts the allowlist and that this module names no write endpoint."""
from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Iterator, Optional, Protocol

from .config import Config
from .hashing import hash_chunks
from .store import Entry

ALLOWED_ENDPOINTS = frozenset({
    "/oauth2/token",
    "/2/files/list_folder",
    "/2/files/list_folder/continue",
    "/2/files/get_metadata",
    "/2/files/download",
})


class SourceError(Exception):
    """Transient or reportable source failure (never contains credentials)."""


class PathNotAllowed(SourceError):
    pass


class CursorReset(SourceError):
    pass


class Source(Protocol):
    name: str
    def scan(self, root: str, cursor: Optional[str]) -> tuple[list[Entry], list[str], Optional[str]]: ...
    def open(self, entry: Entry) -> Iterator[bytes]: ...


def path_allowed(path: str, roots: tuple[str, ...], recursive: bool) -> bool:
    """Is this Dropbox path inside the allowlist? With recursive=False only DIRECT children of a
    root qualify, so a folder (and everything inside it) is never reachable."""
    p = "/" + path.strip("/").lower()
    if ".." in p.split("/"):
        return False
    for root in roots:
        r = root.lower().rstrip("/")
        if r == "":  # root "/"
            if recursive or p.count("/") == 1:
                return True
        elif p.startswith(r + "/"):
            if recursive or p[len(r) + 1:].count("/") == 0:
                return True
    return False


class DropboxSource:
    name = "dropbox"

    def __init__(self, cfg: Config, *, sleep: Callable[[float], None] = time.sleep, max_http_retries: int = 5) -> None:
        if not cfg.has_dropbox_credentials():
            raise SourceError("Dropbox credentials are not configured (DROPBOX_APP_KEY / DROPBOX_APP_SECRET / DROPBOX_REFRESH_TOKEN).")
        self.cfg = cfg
        self._sleep = sleep
        self._max_retries = max_http_retries
        self._token: Optional[str] = None
        self._token_exp = 0.0

    # ── HTTP with bounded, honest retries ─────────────────────────────────────────────────
    def _request(self, req: urllib.request.Request):
        last: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                return urllib.request.urlopen(req, timeout=self.cfg.http_timeout)
            except urllib.error.HTTPError as e:
                body = e.read()[:300].decode("utf-8", "replace")
                if e.code in (429, 500, 502, 503, 504) and attempt < self._max_retries:
                    ra = e.headers.get("Retry-After")
                    delay = float(ra) if ra and ra.replace(".", "", 1).isdigit() else min(60.0, 2.0 ** attempt)
                    self._sleep(delay + random.random() * 0.25)
                    last = e
                    continue
                if e.code == 401 and self._token:  # expired access token: refresh once and retry
                    self._token = None
                    if attempt < self._max_retries:
                        continue
                raise SourceError(f"HTTP {e.code} from Dropbox: {self._scrub(body)}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = e
                if attempt < self._max_retries:
                    self._sleep(min(60.0, 2.0 ** attempt))
                    continue
                raise SourceError(f"network error talking to Dropbox: {type(e).__name__}") from None
        raise SourceError(f"gave up after retries: {type(last).__name__ if last else 'unknown'}")

    def _scrub(self, text: str) -> str:
        for secret in (self.cfg.dropbox_app_secret, self.cfg.dropbox_refresh_token, self._token or ""):
            if secret:
                text = text.replace(secret, "<redacted>")
        return text

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        data = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self.cfg.dropbox_refresh_token,
                                       "client_id": self.cfg.dropbox_app_key, "client_secret": self.cfg.dropbox_app_secret}).encode()
        req = urllib.request.Request(self.cfg.dropbox_api_base + "/oauth2/token", data=data, method="POST")
        with self._request(req) as r:
            body = json.loads(r.read())
        self._token = body["access_token"]
        self._token_exp = time.time() + int(body.get("expires_in", 14400))
        return self._token

    def _rpc(self, endpoint: str, payload: dict) -> dict:
        if endpoint not in ALLOWED_ENDPOINTS:
            raise SourceError(f"endpoint {endpoint!r} is not permitted (read-only client)")
        for _ in range(2):
            req = urllib.request.Request(self.cfg.dropbox_api_base + endpoint, data=json.dumps(payload).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {self._access_token()}", "Content-Type": "application/json"})
            try:
                with self._request(req) as r:
                    return json.loads(r.read())
            except SourceError as e:
                if "HTTP 409" in str(e) and "reset" in str(e):
                    raise CursorReset(str(e)) from None
                raise
        raise SourceError("unreachable")

    # ── scanning ──────────────────────────────────────────────────────────────────────────
    def _to_entry(self, m: dict) -> Optional[Entry]:
        if m.get(".tag") != "file":
            return None
        path = m.get("path_display") or m.get("path_lower") or ""
        if not path_allowed(m.get("path_lower") or path, self.cfg.paths, self.cfg.recursive):
            return None
        media = {}
        mi = (m.get("media_info") or {}).get("metadata") or {}
        if mi:
            media = {k: mi[k] for k in ("time_taken", "dimensions", "duration") if k in mi}
        return Entry(source=self.name, source_id=m["id"], rev=m["rev"], path=path, name=m["name"], size=int(m.get("size", 0)),
                     content_hash=m.get("content_hash", ""), client_modified=m.get("client_modified", ""),
                     server_modified=m.get("server_modified", ""), media=media)

    def scan(self, root: str, cursor: Optional[str]) -> tuple[list[Entry], list[str], Optional[str]]:
        """Return (entries, deleted_source_ids, new_cursor). Pages are drained fully before the
        caller persists the cursor, so a crash mid-scan re-reads rather than skips."""
        if not path_allowed(root + ("/x" if root != "/" else "x"), self.cfg.paths, True):
            raise PathNotAllowed(f"root {root!r} is outside the allowlist")
        entries: list[Entry] = []
        deleted: list[str] = []
        if cursor:
            res = self._rpc("/2/files/list_folder/continue", {"cursor": cursor})
        else:
            res = self._rpc("/2/files/list_folder", {"path": "" if root == "/" else root, "recursive": self.cfg.recursive,
                                                    "include_deleted": True, "include_media_info": True, "limit": 500})
        while True:
            for m in res.get("entries", []):
                if m.get(".tag") == "deleted":
                    deleted.append(m.get("path_lower", ""))
                    continue
                e = self._to_entry(m)
                if e:
                    entries.append(e)
            cursor = res.get("cursor", cursor)
            if not res.get("has_more"):
                return entries, deleted, cursor
            res = self._rpc("/2/files/list_folder/continue", {"cursor": cursor})

    def get_entry(self, path: str) -> Optional[Entry]:
        """Metadata for ONE explicit path (used by the acceptance check). Same allowlist applies."""
        if not path_allowed(path, self.cfg.paths, self.cfg.recursive):
            raise PathNotAllowed(f"{path!r} is outside the allowlist")
        return self._to_entry(self._rpc("/2/files/get_metadata", {"path": path, "include_media_info": True}))

    # ── content (streamed, never written to disk) ─────────────────────────────────────────
    def open(self, entry: Entry) -> Iterator[bytes]:
        # The allowlist check is EAGER (this is not a generator function), so a disallowed path is
        # refused at the call, before any network request is built.
        if not path_allowed(entry.path, self.cfg.paths, self.cfg.recursive):
            raise PathNotAllowed(f"{entry.path!r} is outside the allowlist")
        # Download exactly the revision we registered, so the hash we verify is that revision's.
        req = urllib.request.Request(self.cfg.dropbox_content_base + "/2/files/download", method="POST",
                                     headers={"Authorization": f"Bearer {self._access_token()}",
                                              "Dropbox-API-Arg": json.dumps({"path": f"rev:{entry.rev}"})})
        r = self._request(req)

        def chunks() -> Iterator[bytes]:
            try:
                while True:
                    chunk = r.read(1024 * 1024)
                    if not chunk:
                        return
                    yield chunk
            finally:
                r.close()

        return chunks()


class LocalDirSource:
    """Development/test source over a local directory (top-level files only). Read-only."""
    name = "local"

    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)

    def scan(self, root: str, cursor: Optional[str]):
        out: list[Entry] = []
        for n in sorted(os.listdir(self.root)):
            p = os.path.join(self.root, n)
            if not os.path.isfile(p):
                continue
            ch, _sha, size = hash_chunks(self._read(p))
            st = os.stat(p)
            iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))
            out.append(Entry("local", n, ch[:16], "/" + n, n, size, ch, iso, iso))
        return out, [], None

    @staticmethod
    def _read(p: str) -> Iterator[bytes]:
        with open(p, "rb") as f:
            while chunk := f.read(1024 * 1024):
                yield chunk

    def open(self, entry: Entry) -> Iterator[bytes]:
        return self._read(os.path.join(self.root, entry.source_id))
