from __future__ import annotations

import pytest

from ledmatrixpc.device.c2 import C2Device


class FakeClient:
    is_connected = True

    def __init__(self, mtu_size: int) -> None:
        self.mtu_size = mtu_size


class FakeCharacteristic:
    def __init__(self, *, properties: list[str], write_limit: int) -> None:
        self.properties = properties
        self.max_write_without_response_size = write_limit


def _device(*, mtu: int = 185, write_limit: int = 40, properties: list[str] | None = None) -> C2Device:
    device = C2Device()
    device._client = FakeClient(mtu)
    device._write_characteristic = FakeCharacteristic(
        properties=properties or ["write", "write-without-response"],
        write_limit=write_limit,
    )
    return device


def test_upload_transport_accepts_documented_minimums() -> None:
    _device()._check_upload_transport()


def test_upload_transport_rejects_mtu_below_185_before_any_write() -> None:
    with pytest.raises(RuntimeError, match="MTU"):
        _device(mtu=184)._check_upload_transport()


def test_upload_transport_rejects_small_write_without_response_limit() -> None:
    with pytest.raises(RuntimeError, match="write-without-response"):
        _device(write_limit=39)._check_upload_transport()


def test_upload_transport_requires_write_with_response_for_fragments() -> None:
    with pytest.raises(RuntimeError, match="write-with-response"):
        _device(properties=["write-without-response"])._check_upload_transport()
