"""A local Dropbox stand-in so the REAL client code runs end to end, with fault injection."""
from __future__ import annotations

import hashlib
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from gnu_ingest.config import Config


def ref_content_hash(data: bytes) -> str:
    """Independent reference implementation of Dropbox's content_hash."""
    blocks = [hashlib.sha256(data[i:i + 4 * 1024 * 1024]).digest() for i in range(0, len(data), 4 * 1024 * 1024)]
    return hashlib.sha256(b"".join(blocks)).hexdigest()


def fake_jpeg(seed: int = 1, size: int = 20000) -> bytes:
    body = hashlib.sha256(str(seed).encode()).digest() * (size // 32 + 1)
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + body[:size] + b"\xff\xd9"


class StubDropbox:
    TOKEN = "stub-access-token"

    def __init__(self) -> None:
        self.files: dict[str, dict] = {}
        self.folders: set[str] = set()
        self.log: list[dict] = []
        self.calls: list[tuple[str, str]] = []   # (endpoint, path-ish)
        self.faults: dict[str, list[int]] = {}   # endpoint -> statuses to return once each, in order
        self.tamper: set[str] = set()            # revs whose download is corrupted
        self.page = 500
        self.token_calls = 0
        self.expire_next_token_use = False
        self._n = 0
        self.lock = threading.Lock()

    # ── content ───────────────────────────────────────────────────────────────────────────
    def add(self, path: str, data: bytes, *, rev: str | None = None, modified: str = "2026-12-09T20:04:47Z") -> dict:
        with self.lock:
            self._n += 1
            lower = path.lower()
            name = path.rsplit("/", 1)[-1]
            f = {".tag": "file", "id": f"id:{self._n:06d}", "name": name, "path_lower": lower, "path_display": path,
                 "rev": rev or f"{self._n:08x}", "size": len(data), "content_hash": ref_content_hash(data),
                 "client_modified": modified, "server_modified": modified, "_data": data}
            self.files[lower] = f
            self.log.append(self.public(f))
            return f

    def remove(self, path: str) -> None:
        with self.lock:
            self.files.pop(path.lower(), None)
            self.log.append({".tag": "deleted", "path_lower": path.lower()})

    @staticmethod
    def public(f: dict) -> dict:
        return {k: v for k, v in f.items() if not k.startswith("_")}

    def top_level(self) -> list[dict]:
        out = [self.public(f) for p, f in self.files.items() if p.count("/") == 1]
        out += [{".tag": "folder", "name": p.strip("/"), "path_lower": p} for p in sorted(self.folders)]
        return out

    # ── server ────────────────────────────────────────────────────────────────────────────
    def serve(self):
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def _send(self, code, body=b"", headers=None, ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                ep = self.path
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                with stub.lock:
                    q = stub.faults.get(ep)
                    code = q.pop(0) if q else None
                arg = self.headers.get("Dropbox-API-Arg")
                payload = json.loads(arg) if arg else (json.loads(raw) if raw and ep != "/oauth2/token" else {})
                stub.calls.append((ep, payload.get("path", "") if isinstance(payload, dict) else ""))
                if code:
                    return self._send(code, b'{"error_summary":"injected"}', {"Retry-After": "0"} if code == 429 else {})
                if ep == "/oauth2/token":
                    form = urllib.parse.parse_qs(raw.decode())
                    stub.token_calls += 1
                    if form.get("refresh_token") != ["good-refresh"] or form.get("client_id") != ["key"] or form.get("client_secret") != ["secret"]:
                        return self._send(400, b'{"error":"invalid_grant"}')
                    return self._send(200, json.dumps({"access_token": stub.TOKEN, "expires_in": 14400}).encode())
                if self.headers.get("Authorization") != f"Bearer {stub.TOKEN}" or stub.expire_next_token_use:
                    stub.expire_next_token_use = False
                    return self._send(401, b'{"error_summary":"expired_access_token"}')
                if ep == "/2/files/list_folder":
                    allf = stub.top_level() if not payload.get("recursive") else [stub.public(f) for f in stub.files.values()] + [{".tag": "folder", "path_lower": p} for p in stub.folders]
                    page, rest = allf[:stub.page], allf[stub.page:]
                    stub._rest = rest
                    return self._send(200, json.dumps({"entries": page, "cursor": f"c:{len(stub.log)}" if not rest else "page", "has_more": bool(rest)}).encode())
                if ep == "/2/files/list_folder/continue":
                    cur = payload["cursor"]
                    if cur == "reset-me":
                        return self._send(409, b'{"error_summary":"reset/..."}')
                    if cur == "page":
                        rest = stub._rest
                        page, stub._rest = rest[:stub.page], rest[stub.page:]
                        return self._send(200, json.dumps({"entries": page, "cursor": f"c:{len(stub.log)}" if not stub._rest else "page", "has_more": bool(stub._rest)}).encode())
                    idx = int(cur.split(":")[1])
                    ents = [e for e in stub.log[idx:] if e["path_lower"].count("/") == 1]
                    return self._send(200, json.dumps({"entries": ents, "cursor": f"c:{len(stub.log)}", "has_more": False}).encode())
                if ep == "/2/files/get_metadata":
                    f = stub.files.get(payload["path"].lower())
                    return self._send(200, json.dumps(stub.public(f)).encode()) if f else self._send(409, b'{"error_summary":"path/not_found/"}')
                if ep == "/2/files/download":
                    rev = payload["path"].split("rev:")[1]
                    f = next((x for x in stub.files.values() if x["rev"] == rev), None)
                    if not f:
                        return self._send(409, b'{"error_summary":"path/not_found/"}')
                    data = f["_data"] if rev not in stub.tamper else f["_data"][:-1] + b"X"
                    return self._send(200, data, ctype="application/octet-stream")
                return self._send(404, b"{}")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def stub():
    s = StubDropbox().serve()
    yield s
    s.close()


@pytest.fixture
def cfg(tmp_path, stub):
    return Config(state_dir=str(tmp_path / "state"), dropbox_app_key="key", dropbox_app_secret="secret", dropbox_refresh_token="good-refresh",
                  dropbox_api_base=stub.url, dropbox_content_base=stub.url, retry_base_seconds=0, http_timeout=10)
