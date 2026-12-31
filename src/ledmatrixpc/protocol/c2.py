"""Offline protocol helpers for the IOTBT 0xC2 curtain upload probe.

This module performs no Bluetooth I/O. It builds 20x20 HSV16 frames, raw LZ4 blocks,
EA 01..04 upload steps, V0 transport fragments and parses upload acknowledgements.
The hardware upload path is deliberately kept separate from the BLE diagnostic utility.
"""

from __future__ import annotations

import colorsys
from dataclasses import dataclass
from typing import Sequence

GRID = 20
PIXELS_PER_FRAME = GRID * GRID
BYTES_PER_FRAME = PIXELS_PER_FRAME * 2
MAX_UPLOAD_BYTES = 102_400
MAX_UPLOAD_FRAMES = MAX_UPLOAD_BYTES // BYTES_PER_FRAME
DEFAULT_MAX_LEN = 182
MAGIC_MARKER = b"\x80\x00"
COMMAND_FAMILY_UPLOAD = 0x0A


def _check_range(name: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")


def rgb_to_hsv16(red: int, green: int, blue: int) -> int:
    """Pack RGB into the curtain's 16-bit HSV pixel (H7 | S4 | V5)."""
    _check_range("red", red, 0, 255)
    _check_range("green", green, 0, 255)
    _check_range("blue", blue, 0, 255)
    hue, saturation, value = colorsys.rgb_to_hsv(
        red / 255, green / 255, blue / 255
    )
    hue_degrees = round(hue * 360) % 360
    saturation_percent = round(saturation * 100)
    value_percent = round(value * 100)
    hue_bits = hue_degrees * 120 // 360
    saturation_bits = saturation_percent * 15 // 100
    value_bits = value_percent * 31 // 100
    return (hue_bits << 9) | (saturation_bits << 5) | value_bits


def image_to_frame(
    pixels: Sequence[tuple[int, int, int]],
    *,
    controller_side: str = "left",
    flip: bool = False,
) -> list[tuple[int, int, int]]:
    """Map row-major image pixels to column-major curtain buffer order."""
    if len(pixels) != PIXELS_PER_FRAME:
        raise ValueError(f"expected {PIXELS_PER_FRAME} pixels, got {len(pixels)}")
    if controller_side not in ("left", "right"):
        raise ValueError("controller_side must be 'left' or 'right'")
    frame: list[tuple[int, int, int]] = [(0, 0, 0)] * PIXELS_PER_FRAME
    for y in range(GRID):
        for x in range(GRID):
            column = GRID - 1 - x if controller_side == "right" else x
            row = GRID - 1 - y if flip else y
            frame[column * GRID + row] = pixels[y * GRID + x]
    return frame


def frame_blob(frame: Sequence[tuple[int, int, int]]) -> bytes:
    """Encode 400 buffer-order RGB pixels as 800 big-endian HSV16 bytes."""
    if len(frame) != PIXELS_PER_FRAME:
        raise ValueError(f"expected {PIXELS_PER_FRAME} pixels, got {len(frame)}")
    out = bytearray()
    for red, green, blue in frame:
        out.extend(rgb_to_hsv16(red, green, blue).to_bytes(2, "big"))
    return bytes(out)


# The raw-block compressor below is adapted from the MIT-licensed
# oliv3r/ha-surplife-ble C2 implementation. See THIRD_PARTY_NOTICES.md.
_MIN_MATCH = 4
_LAST_LITERALS = 5
_MATCH_FIND_LIMIT = 12
_MAX_OFFSET = 65_535


def _length_extension(out: bytearray, value: int) -> None:
    while value >= 255:
        out.append(255)
        value -= 255
    out.append(value)


def _emit_lz4_sequence(
    out: bytearray, literals: bytes, match_length: int, offset: int
) -> None:
    literal_length = len(literals)
    token = (min(literal_length, 15) << 4) | (
        min(match_length - _MIN_MATCH, 15) if match_length else 0
    )
    out.append(token)
    if literal_length >= 15:
        _length_extension(out, literal_length - 15)
    out.extend(literals)
    if match_length:
        out.extend(offset.to_bytes(2, "little"))
        if match_length - _MIN_MATCH >= 15:
            _length_extension(out, match_length - _MIN_MATCH - 15)


def lz4_compress(data: bytes) -> bytes:
    """Compress bytes to a raw LZ4 block (no frame header or size prefix)."""
    data = bytes(data)
    size = len(data)
    out = bytearray()
    if size < _MATCH_FIND_LIMIT + 1:
        _emit_lz4_sequence(out, data, 0, 0)
        return bytes(out)

    match_start_limit = size - _MATCH_FIND_LIMIT
    match_end_limit = size - _LAST_LITERALS
    table: dict[bytes, int] = {}
    anchor = 0
    pos = 0
    while pos <= match_start_limit:
        key = data[pos : pos + 4]
        candidate = table.get(key, -1)
        table[key] = pos
        if candidate < 0 or pos - candidate > _MAX_OFFSET:
            pos += 1
            continue
        end = pos + 4
        candidate_end = candidate + 4
        while end < match_end_limit and data[end] == data[candidate_end]:
            end += 1
            candidate_end += 1
        _emit_lz4_sequence(out, data[anchor:pos], end - pos, pos - candidate)
        pos = anchor = end
    _emit_lz4_sequence(out, data[anchor:], 0, 0)
    return bytes(out)


def lz4_decompress(block: bytes, expected_size: int) -> bytes:
    """Decompress a raw LZ4 block and require exactly expected_size output bytes."""
    out = bytearray()
    pos = 0
    while True:
        if pos >= len(block):
            raise ValueError("truncated LZ4 block: missing token")
        token = block[pos]
        pos += 1
        literal_length = token >> 4
        if literal_length == 15:
            while True:
                if pos >= len(block):
                    raise ValueError("truncated LZ4 block: literal length")
                extra = block[pos]
                pos += 1
                literal_length += extra
                if extra != 255:
                    break
        if pos + literal_length > len(block):
            raise ValueError("truncated LZ4 block: literals")
        if len(out) + literal_length > expected_size:
            raise ValueError("LZ4 block expands beyond expected size")
        out.extend(block[pos : pos + literal_length])
        pos += literal_length
        if pos == len(block):
            break
        if pos + 2 > len(block):
            raise ValueError("truncated LZ4 block: offset")
        offset = block[pos] | (block[pos + 1] << 8)
        pos += 2
        if offset == 0 or offset > len(out):
            raise ValueError("invalid LZ4 match offset")
        match_length = token & 0x0F
        if match_length == 15:
            while True:
                if pos >= len(block):
                    raise ValueError("truncated LZ4 block: match length")
                extra = block[pos]
                pos += 1
                match_length += extra
                if extra != 255:
                    break
        match_length += _MIN_MATCH
        if len(out) + match_length > expected_size:
            raise ValueError("LZ4 block expands beyond expected size")
        start = len(out) - offset
        for index in range(match_length):
            out.append(out[start + index])
    if len(out) != expected_size:
        raise ValueError(
            f"LZ4 block expanded to {len(out)} bytes, expected {expected_size}"
        )
    return bytes(out)


@dataclass(frozen=True)
class UploadStep:
    name: str
    payload: bytes


def upload_header(frame_count: int) -> bytes:
    _check_range("frame_count", frame_count, 1, MAX_UPLOAD_FRAMES)
    return (
        b"\xEA\x01\x01"
        + (BYTES_PER_FRAME * frame_count).to_bytes(4, "big")
        + bytes(16)
        + frame_count.to_bytes(2, "big")
        + bytes(15)
    )


def upload_address(block_lengths: Sequence[int]) -> bytes:
    if not 1 <= len(block_lengths) <= MAX_UPLOAD_FRAMES:
        raise ValueError("address table must contain 1 to 128 frames")
    out = bytearray(b"\xEA\x02")
    offset = 0
    for length in block_lengths:
        _check_range("compressed frame length", length, 1, 0xFFFF)
        _check_range("compressed offset", offset, 0, 0xFFFFFFFF)
        out.extend(offset.to_bytes(4, "big"))
        out.extend(length.to_bytes(2, "big"))
        offset += length
    return bytes(out)


def build_upload(frames: Sequence[Sequence[tuple[int, int, int]]]) -> list[UploadStep]:
    """Build the acked EA 01, EA 02, per-frame EA 03 and EA 04 upload sequence."""
    if not 1 <= len(frames) <= MAX_UPLOAD_FRAMES:
        raise ValueError(f"upload must contain 1 to {MAX_UPLOAD_FRAMES} frames")
    blocks = [lz4_compress(frame_blob(frame)) for frame in frames]
    steps = [
        UploadStep("header", upload_header(len(blocks))),
        UploadStep("address", upload_address([len(block) for block in blocks])),
    ]
    for index, block in enumerate(blocks, 1):
        steps.append(
            UploadStep("content " + str(index), b"\xEA\x03" + index.to_bytes(2, "big") + block)
        )
    steps.append(UploadStep("end", b"\xEA\x04\x00"))
    return steps


def segment_payload(
    payload: bytes,
    sequence: int,
    *,
    command_family: int = COMMAND_FAMILY_UPLOAD,
    max_len: int = DEFAULT_MAX_LEN,
) -> list[bytes]:
    """Wrap a V0 command, splitting it into MagicHome2 segments if required."""
    _check_range("sequence", sequence, 0, 255)
    _check_range("command_family", command_family, 0, 255)
    _check_range("max_len", max_len, 9, 255)
    if len(payload) > 0xFFFF:
        raise ValueError("payload exceeds the V0 16-bit length field")
    if len(payload) <= max_len - 8:
        return [
            bytes((0x00, sequence))
            + MAGIC_MARKER
            + len(payload).to_bytes(2, "big")
            + bytes((len(payload) + 1, command_family))
            + payload
        ]

    first_chunk_size = max_len - 8
    out = [
        bytes((0x40, sequence, 0x00, 0x00))
        + len(payload).to_bytes(2, "big")
        + bytes((first_chunk_size + 1, command_family))
        + payload[:first_chunk_size]
    ]
    pos = first_chunk_size
    fragment_index = 1
    while pos < len(payload):
        chunk = payload[pos : pos + max_len - 5]
        pos += len(chunk)
        control = fragment_index | (0x8000 if pos >= len(payload) else 0)
        out.append(
            bytes((0x40, sequence))
            + control.to_bytes(2, "big")
            + bytes((len(chunk),))
            + chunk
        )
        fragment_index += 1
    return out


@dataclass(frozen=True)
class UploadAck:
    step: int
    status: int
    frame_index: int | None = None


def parse_upload_ack(packet: bytes) -> UploadAck | None:
    """Parse a bare or V0-wrapped EA upload ACK from ff02 notifications."""
    body = packet
    if len(packet) >= 8 and packet[2:4] == MAGIC_MARKER:
        body_length = max(packet[6] - 1, 0)
        body = packet[8 : 8 + body_length]
    if len(body) < 3 or body[0] != 0xEA or body[1] not in (1, 2, 3, 4):
        return None
    step = body[1]
    if step == 3:
        if len(body) < 5:
            return None
        return UploadAck(step, body[4], int.from_bytes(body[2:4], "big"))
    return UploadAck(step, body[2])



def effect_payload(
    effect_id: int,
    *,
    speed: int = 50,
    brightness: int = 100,
    preview: bool = False,
) -> bytes:
    """Build the C2 built-in effect payload E0 02 <preview> <id> <speed> <brightness>.

    The C2-specific reference lists IDs 1..17; only IDs 1 and 10 were hardware-verified
    on a different IOTBT437 unit. This helper validates the documented range but does
    not claim every ID works on every firmware revision.
    """
    _check_range("effect_id", effect_id, 1, 17)
    _check_range("speed", speed, 0, 100)
    _check_range("brightness", brightness, 0, 100)
    return bytes((0xE0, 0x02, 0x01 if preview else 0x00, effect_id, speed, brightness))


def build_effect_packet(
    effect_id: int,
    *,
    sequence: int,
    speed: int = 50,
    brightness: int = 100,
    preview: bool = False,
    max_len: int = DEFAULT_MAX_LEN,
) -> list[bytes]:
    """Build the complete FF01 V0 transport packet(s) for one C2 built-in effect.

    The command family is 0x0A. This is an offline builder: it performs no BLE I/O.
    """
    return segment_payload(
        effect_payload(
            effect_id,
            speed=speed,
            brightness=brightness,
            preview=preview,
        ),
        sequence,
        command_family=0x0A,
        max_len=max_len,
    )


def play_payload(*, mode: int = 2, speed: int = 50, brightness: int = 100) -> bytes:
    _check_range("mode", mode, 0, 255)
    _check_range("speed", speed, 0, 100)
    _check_range("brightness", brightness, 0, 100)
    return bytes((0xE2, 0x09, mode, speed, brightness, 0x00))


def make_test_pattern() -> list[tuple[int, int, int]]:
    """Return a deterministic 20x20 multicolour mosaic for a one-frame probe."""
    import random

    palette = (
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 0),
        (255, 0, 255),
        (0, 255, 255),
        (255, 255, 255),
        (0, 0, 0),
    )
    rng = random.Random(0xC2)
    pixels = [rng.choice(palette) for _ in range(PIXELS_PER_FRAME)]
    pixels[0] = (255, 0, 0)
    pixels[GRID - 1] = (0, 255, 0)
    pixels[(GRID - 1) * GRID] = (0, 0, 255)
    pixels[-1] = (255, 255, 255)
    pixels[(GRID // 2) * GRID + GRID // 2] = (255, 255, 0)
    return image_to_frame(pixels, controller_side="left")
