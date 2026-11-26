import io
import tarfile
from threading import Event
from unittest.mock import patch

import httpx
import pytest

from forgereview.worker.dashboard import run_dashboard_review
from forgereview.worker.repository import review_public_repository


def test_dashboard_stops_waiting_for_a_stalled_review():
    release = Event()

    def stalled(report):
        release.wait(2)
        report("Late progress")

    try:
        with pytest.raises(TimeoutError, match="timed out"):
            run_dashboard_review(stalled, lambda _: pytest.fail("late progress"), timeout=0.05)
    finally:
        release.set()


async def test_public_repository_uses_archive_without_api_or_token():
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        source = b"print('hello')\n"
        entry = tarfile.TarInfo("example-HEAD/src/demo.py")
        entry.size = len(source)
        tar.addfile(entry, io.BytesIO(source))

    def github(request):
        assert str(request.url) == "https://codeload.github.com/owner/example/tar.gz/HEAD"
        assert "Authorization" not in request.headers
        return httpx.Response(200, content=archive.getvalue())

    client = httpx.AsyncClient(transport=httpx.MockTransport(github))
    with patch("forgereview.worker.repository.httpx.AsyncClient", return_value=client):
        result = await review_public_repository("owner/example", 25, lambda _: None)

    assert result.scanned_files == ["src/demo.py"]
    assert "PRINT_STATEMENT" in result.findings[0].rule_id
