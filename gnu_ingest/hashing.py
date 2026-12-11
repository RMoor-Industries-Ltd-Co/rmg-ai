"""Content hashing.

Dropbox's `content_hash` is SHA-256 over the concatenation of the SHA-256 of each 4 MiB block.
Computing it locally lets us verify downloaded bytes against the value Dropbox reports, without
trusting transport. A plain SHA-256 is computed in the same pass as our own stable fingerprint.
"""
from __future__ import annotations

import hashlib
from typing import Iterable

BLOCK_SIZE = 4 * 1024 * 1024


class StreamHasher:
    """Single-pass Dropbox content_hash + SHA-256 + byte count."""

    def __init__(self) -> None:
        self._sha = hashlib.sha256()
        self._block_hashes = hashlib.sha256()
        self._block = hashlib.sha256()
        self._block_len = 0
        self.size = 0

    def update(self, data: bytes) -> None:
        self._sha.update(data)
        self.size += len(data)
        view = memoryview(data)
        while len(view):
            room = BLOCK_SIZE - self._block_len
            piece = view[:room]
            self._block.update(piece)
            self._block_len += len(piece)
            view = view[len(piece):]
            if self._block_len == BLOCK_SIZE:
                self._block_hashes.update(self._block.digest())
                self._block = hashlib.sha256()
                self._block_len = 0

    def hexdigests(self) -> tuple[str, str]:
        """(dropbox_content_hash, sha256). Safe to call once, at the end."""
        outer = self._block_hashes.copy()
        if self._block_len:
            outer.update(self._block.digest())
        return outer.hexdigest(), self._sha.hexdigest()


def hash_chunks(chunks: Iterable[bytes]) -> tuple[str, str, int]:
    h = StreamHasher()
    for c in chunks:
        h.update(c)
    content_hash, sha256 = h.hexdigests()
    return content_hash, sha256, h.size
