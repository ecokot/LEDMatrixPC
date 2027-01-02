from __future__ import annotations

from ledmatrixpc.media.animation import load_gif


def _two_frame_gif() -> bytes:
    header = (
        b"GIF89a"
        + b"\x01\x00\x01\x00"
        + b"\xF0\x00\x00"
        + b"\x00\x00\x00"
        + b"\xFF\x00\x00"
    )

    def frame(delay: int, compressed: bytes) -> bytes:
        control = b"\x21\xF9\x04\x00" + bytes((delay, 0)) + b"\x00\x00"
        descriptor = b"\x2C\x00\x00\x00\x00\x01\x00\x01\x00\x00"
        image_data = b"\x02\x02" + compressed + b"\x00"
        return control + descriptor + image_data

    # LZW codes (3 bits): clear, palette index, end.
    return header + frame(5, b"\x44\x01") + frame(10, b"\x4C\x01") + b"\x3B"


def test_load_gif_decodes_frames_and_preserves_frame_delays(tmp_path) -> None:
    path = tmp_path / "two-frames.gif"
    path.write_bytes(_two_frame_gif())

    animation = load_gif(path)

    assert animation.frame_count == 2
    assert [frame.duration_ms for frame in animation.frames] == [50, 100]
    assert animation.total_duration_ms == 150
    assert all((frame.image.width(), frame.image.height()) == (20, 20) for frame in animation.frames)
    assert animation.frames[0].pixels[0] == (0, 0, 0)
    assert animation.frames[1].pixels[0] == (255, 0, 0)


def test_load_gif_rejects_missing_file(tmp_path) -> None:
    import pytest

    with pytest.raises(ValueError, match="не найден"):
        load_gif(tmp_path / "missing.gif")


def test_load_gif_enforces_frame_limit(tmp_path) -> None:
    import pytest

    path = tmp_path / "two-frames.gif"
    path.write_bytes(_two_frame_gif())

    with pytest.raises(ValueError, match="больше 1 кадров"):
        load_gif(path, max_frames=1)


def test_load_gif_rejects_invalid_limits(tmp_path) -> None:
    import pytest

    path = tmp_path / "two-frames.gif"
    path.write_bytes(_two_frame_gif())

    with pytest.raises(ValueError, match="положительным"):
        load_gif(path, max_frames=0)
