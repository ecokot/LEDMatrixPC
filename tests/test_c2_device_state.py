import asyncio

from ledmatrixpc.device.c2 import C2Device, parse_state


def _state_packet(mode: int, play_mode: int, speed: int = 50) -> bytes:
    body = (
        bytes.fromhex("EA 81 01 00 C2 06 23")
        + bytes((mode, play_mode, speed))
        + bytes(7)
        + bytes.fromhex("01 90")
    )
    return bytes.fromhex("00 01 80 00 00 06 14 0A") + body


def test_parse_wrapped_effect_state() -> None:
    state = parse_state(_state_packet(0x67, 10))
    assert state is not None
    assert state.product_id == 0xC2
    assert state.led_version == 6
    assert state.mode == 0x67
    assert state.play_mode == 10
    assert state.effect_id == 10
    assert state.speed == 50
    assert state.led_count == 400


def test_parse_wrapped_uploaded_frame_playback_state() -> None:
    state = parse_state(_state_packet(0x74, 2))
    assert state is not None
    assert state.mode == 0x74
    assert state.play_mode == 2
    assert state.effect_id is None
    assert state.speed == 50


def test_unrelated_notification_is_ignored() -> None:
    assert parse_state(bytes((1, 2, 3))) is None


def test_wait_state_can_confirm_uploaded_frame_mode() -> None:
    async def run() -> None:
        device = C2Device()
        device._notifications.put_nowait(_state_packet(0x67, 10))
        device._notifications.put_nowait(_state_packet(0x74, 2))
        state = await device._wait_state(
            timeout=0.1, expected_mode=0x74, expected_play_mode=2
        )
        assert state.mode == 0x74
        assert state.play_mode == 2

    asyncio.run(run())
