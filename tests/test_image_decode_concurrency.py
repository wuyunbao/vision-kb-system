"""在隔离解释器中检查 C1 与授权读取共用解码器的并发警告行为。"""
import asyncio
import os
import subprocess
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import patch
from zlib import crc32

import httpx
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

import test_image_read as sample
import test_image_read_service as service
from rag_service import image_access
from rag_service.image_access import ImageAccess, ImageKey, MemoryImages
from rag_service.original_image import ImageLimits, valid_image

BAD = sample.PNG[:42] + b"bad" + sample.PNG[45:]
BROKEN = ImageKey(asset_id="broken", revision="sample")


@pytest.mark.parametrize("scenario", ["serial", "threads", "http"])
def test_decode_isolation(tmp_path: Path, scenario: str) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP"}}
    env["WORKING_DIR"] = str(tmp_path)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), scenario],
                   env=env, cwd=ROOT, timeout=90, check=True)


def _probe() -> None:
    before = len(seen)
    warnings.warn("ordinary", UserWarning)
    assert len(seen) == before + 1 and str(seen[-1].message) == "ordinary"
    with pytest.raises(RuntimeWarning):
        warnings.warn("custom", RuntimeWarning)
    assert warnings.filters is original and warnings.filters == baseline


def _serial() -> None:
    limits = ImageLimits()
    for data in (sample.PNG, sample.JPEG):
        assert valid_image(data, limits)
        _probe()
    tag = b"acTL" + bytes(8)
    chunk = (8).to_bytes(4, "big") + tag + crc32(tag).to_bytes(4, "big")
    for data in (BAD, sample.PNG[:-1], sample.picture(animated=True),
                 sample.PNG[:33] + chunk + sample.PNG[33:],
                 sample.JPEG[:2] + b"\xff\xe2\x00\x0aMPF\x00junk" + sample.JPEG[2:]):
        assert not valid_image(data, limits)
        _probe()
    for threshold in (23, 10):
        with patch.object(Image, "MAX_IMAGE_PIXELS", threshold):
            assert not valid_image(sample.PNG, limits)
        _probe()
    with patch.object(Image, "open", side_effect=RuntimeError), pytest.raises(RuntimeError):
        valid_image(sample.PNG, limits)
    _probe()


def _threads() -> None:
    entered, release = [Event(), Event()], [Event(), Event()]
    real = Image.open

    def gated(stream: BytesIO, *, formats: tuple[str, ...]) -> Image.Image:
        index = int(formats == ("JPEG",))
        entered[index].set()
        assert release[index].wait(10)
        return real(stream, formats=formats)

    assert image_access.valid_image is valid_image
    with patch.object(Image, "open", gated), ThreadPoolExecutor(2) as pool:
        try:
            a = pool.submit(valid_image, sample.PNG, ImageLimits())
            assert entered[0].wait(5)
            b = pool.submit(image_access.valid_image, sample.JPEG, ImageLimits())
            assert entered[1].wait(5)
            _probe()
            release[0].set()
            assert a.result(5)
            _probe()
            release[1].set()
            assert b.result(5)
        finally:
            for event in release:
                event.set()
    _probe()


async def _http() -> None:
    f = sample.Fixture(())
    jpeg = sample.row(sample.JPEG, service.SECOND, media="image/jpeg").model_copy(
        update={"user": "bob", "conversation": "chat2"})
    records = {sample.KEY: (sample.row(),), service.SECOND: (jpeg,), BROKEN: (sample.row(BAD, BROKEN),)}
    blobs = {("batch", sample.KEY): sample.PNG, ("batch", service.SECOND): sample.JPEG, ("batch", BROKEN): BAD}
    f.images = ImageAccess(MemoryImages(records, blobs))
    expected: dict[str, int] = {}

    async def read(client: httpx.AsyncClient, case: str) -> None:
        key = {"jpeg": service.SECOND, "broken": BROKEN}.get(case, sample.KEY)
        headers = sample.headers("bob" if case in {"jpeg", "user"} else "alice",
                                 "chat2" if case in {"jpeg", "chat"} else "chat1")
        response = await client.post(service.URL, headers=headers, json=key.model_dump())
        status = {"user": 403, "chat": 403, "broken": 503}.get(case, 200)
        assert response.status_code == status
        trace = response.headers["x-retrieval-trace"]
        assert trace and trace not in expected
        expected[trace] = status
        if status == 200:
            assert response.content == blobs["batch", key]
            assert response.headers["content-type"] == records[key][0].resource.media_type
            assert response.headers["x-vision-authorized"] == headers["X-Vision-Delegation"] + "." + trace
        else:
            assert response.json()["request_id"] == trace and "x-vision-authorized" not in response.headers

    async with service.service._client(service._app(f)) as client:
        batches = [["png"], *([["png"] * 20, ["png", "jpeg"] * 10,
                               ["png", "jpeg", "chat", "user", "broken"] * 4] * 3)]
        for batch in batches:
            await asyncio.gather(*(read(client, case) for case in batch))
            events = [call.args[0] for call in f.audit.call_args_list]
            assert len(events) == len(expected)
            assert {e.correlation_id: e.http_status for e in events} == expected
            _probe()


if __name__ == "__main__":
    if sys.argv[1] == "http":
        service.service._engine()
        import rag_service.server

    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always", UserWarning)
        warnings.simplefilter("error", RuntimeWarning)
        original, baseline = warnings.filters, warnings.filters.copy()
        _probe()
        if sys.argv[1] == "http":
            asyncio.run(_http())
        else:
            {"threads": _threads, "serial": _serial}[sys.argv[1]]()
        _probe()
