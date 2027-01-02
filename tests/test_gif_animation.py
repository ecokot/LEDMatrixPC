from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QGuiApplication

from ledmatrixpc.media.animation import load_gif


@pytest.fixture(scope="module", autouse=True)
def _qt_gui_application():
    """QMovie requires a GUI application even when no window is shown."""
    app = QGuiApplication.instance() or QGuiApplication([])
    yield app


def _header(width: int, height: int, palette: bytes) -> bytes:
    color_count = len(palette) // 3
    size_code = color_count.bit_length() - 2
    packed = 0xF0 | size_code
    return (
        b"GIF89a"
        + width.to_bytes(2, "little")
        + height.to_bytes(2, "little")
        + bytes((packed, 0, 0))
        + palette
    )


def _frame(
    delay: int,
    left: int,
    width: int,
    height: int,
    compressed: bytes,
    *,
    disposal: int = 0,
    transparent: int | None = None,
) -> bytes:
    control_flags = (disposal & 0x07) << 2
    transparent_index = 0
    if transparent is not None:
        control_flags |= 0x01
        transparent_index = transparent
    control = (
        b"\\x21\\xF9\\x04"
        + bytes((control_flags, delay, 0, transparent_index, 0))
    )
    descriptor = (
        b"\\x2C"
        + left.to_bytes(2, "little")
        + b"\\x00\\x00"
        + width.to_bytes(2, "little")
        + height.to_bytes(2, "little")
        + b"\\x00"
    )
    return control + descriptor + b"\\x02" + bytes((len(compressed),)) + compressed + b"\\x00"


def _two_frame_gif() -> bytes:
    palette = b"\\x00\\x00\\x00\\xFF\\x00\\x00"
    return (
        _header(1, 1, palette)
        + _frame(5, 0, 1, 1, b"\\x44\\x01")
        + _frame(10, 0, 1, 1, b"\\x4C\\x01")
        + b"\\x3B"
    )


def _partial_transparency_gif() -> bytes:
    palette = b"\\x00\\x00\\x00\\xFF\\x00\\x00"
    return (
        _header(2, 1, palette)
        + _frame(5, 0, 2, 1, b"\\x4C\\x0A")
        + _frame(5, 0, 1, 1, b"\\x44\\x01", transparent=0)
        + b"\\x3B"
    )


def _disposal_gif() -> bytes:
    palette = (
        b"\\x00\\x00\\x00"  # background: black
        + b"\\xFF\\x00\\x00"  # red
        + b"\\x00\\x00\\xFF"  # blue
        + b"\\x00\\xFF\\x00"  # green
    )
    return (
        _header(2, 1, palette)
        + _frame(5, 0, 2, 1, b"\\x4C\\x0A")
        + _frame(5, 0, 1, 1, b"\\x54\\x01", disposal=2)
        + _frame(5, 1, 1, 1, b"\\x5C\\x01")
        + b"\\x3B"
    )


def test_load_gif_decodes_frames_and_preserves_frame_delays(tmp_path) -> None:
    path = tmp_path / "two-frames.gif"
    path.write_bytes(_two_frame_gif())

    animation = load_gif(path)

    assert animation.frame_count == 2
    assert [frame.duration_ms for frame in animation.frames] == [50, 100]
    assert animation.total_duration_ms == 150
    assert all(
        (frame.image.width(), frame.image.height()) == (20, 20)
        for frame in animation.frames
    )
    assert animation.frames[0].pixels[0] == (0, 0, 0)
    assert animation.frames[1].pixels[0] == (255, 0, 0)


def test_load_gif_composites_transparent_partial_frame(tmp_path) -> None:
    path = tmp_path / "transparent-partial.gif"
    path.write_bytes(_partial_transparency_gif())

    animation = load_gif(path)

    assert animation.frame_count == 2
    assert animation.frames[1].pixels[10 * 20] == (255, 0, 0)
    assert animation.frames[1].pixels[10 * 20 + 19] == (255, 0, 0)


def test_load_gif_applies_restore_background_disposal(tmp_path) -> None:
    path = tmp_path / "disposal.gif"
    path.write_bytes(_disposal_gif())

    animation = load_gif(path)

    assert animation.frame_count == 3
    assert animation.frames[2].pixels[10 * 20] == (0, 0, 0)
    assert animation.frames[2].pixels[10 * 20 + 19] == (0, 255, 0)


def test_load_gif_rejects_missing_file(tmp_path) -> None:
    with pytest.raises(ValueError, match="не найден"):
        load_gif(tmp_path / "missing.gif")


def test_load_gif_enforces_frame_limit(tmp_path) -> None:
    path = tmp_path / "two-frames.gif"
    path.write_bytes(_two_frame_gif())

    with pytest.raises(ValueError, match="не более 1"):
        load_gif(path, max_frames=1)


def test_load_gif_enforces_decoded_memory_limit(tmp_path) -> None:
    path = tmp_path / "two-frames.gif"
    path.write_bytes(_two_frame_gif())

    with pytest.raises(ValueError, match="ограничение памяти"):
        load_gif(path, max_decoded_bytes=4)


def test_load_gif_rejects_invalid_limits(tmp_path) -> None:
    path = tmp_path / "two-frames.gif"
    path.write_bytes(_two_frame_gif())

    with pytest.raises(ValueError, match="положительным"):
        load_gif(path, max_frames=0)
