from ledmatrixpc.device.c2 import parse_state


def test_parse_wrapped_effect_state() -> None:
    body = bytes.fromhex("EA 81 01 00 C2 06 23 67 0A 32") + bytes(7) + bytes.fromhex("01 90")
    packet = bytes.fromhex("00 01 80 00 00 06 14 0A") + body
    state = parse_state(packet)
    assert state is not None
    assert state.product_id == 0xC2
    assert state.led_version == 6
    assert state.mode == 0x67
    assert state.effect_id == 10
    assert state.speed == 50
    assert state.led_count == 400


def test_unrelated_notification_is_ignored() -> None:
    assert parse_state(b"\x01\x02\x03") is None
