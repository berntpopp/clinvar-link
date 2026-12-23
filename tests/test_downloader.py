"""Conditional-download edge cases (respx-mocked, network-free)."""

from __future__ import annotations

import httpx
import respx

from clinvar_link.ingest import downloader

_URL = "https://example.test/variant_summary.txt.gz"


@respx.mock
def test_validators_are_not_sent_when_the_local_copy_is_gone(tmp_path):
    """A 304 without a local file leaves nothing to build from, on this and every later refresh."""
    route = respx.get(_URL).mock(
        side_effect=lambda request: (
            httpx.Response(304)
            if "If-None-Match" in request.headers
            else httpx.Response(200, content=b"body", headers={"ETag": '"v1"'})
        )
    )
    dest, cache = tmp_path / "source.gz", tmp_path / "cache.json"
    assert downloader.download_source(_URL, dest, cache_path=cache)["status"] == "ok"
    assert downloader.download_source(_URL, dest, cache_path=cache)["status"] == "not_modified"
    dest.unlink()
    assert downloader.download_source(_URL, dest, cache_path=cache)["status"] == "ok"
    assert dest.read_bytes() == b"body"
    assert route.call_count == 3
