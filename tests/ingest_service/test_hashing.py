import hashlib

import pytest

from gnu_ingest.hashing import BLOCK_SIZE, StreamHasher, hash_chunks
from .conftest import ref_content_hash


@pytest.mark.parametrize("n", [0, 1, 100, BLOCK_SIZE - 1, BLOCK_SIZE, BLOCK_SIZE + 1, 2 * BLOCK_SIZE, 2 * BLOCK_SIZE + 7])
def test_matches_reference_and_sha256(n):
    data = (hashlib.sha256(b"x").digest() * (n // 32 + 1))[:n]
    ch, sha, size = hash_chunks([data])
    assert ch == ref_content_hash(data)
    assert sha == hashlib.sha256(data).hexdigest()
    assert size == n


def test_chunking_does_not_change_the_result():
    data = bytes(range(256)) * 40000  # ~10 MB, crosses two block boundaries
    whole = hash_chunks([data])
    for step in (4096, 65536, BLOCK_SIZE - 3, BLOCK_SIZE, BLOCK_SIZE + 5):
        assert hash_chunks(data[i:i + step] for i in range(0, len(data), step)) == whole
    small = data[:5000]
    assert hash_chunks(small[i:i + 1] for i in range(len(small))) == hash_chunks([small])


def test_empty_is_sha256_of_nothing():
    ch, sha, size = hash_chunks([])
    assert ch == hashlib.sha256(b"").hexdigest() and sha == ch and size == 0
