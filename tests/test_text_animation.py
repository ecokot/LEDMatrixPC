from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QGuiApplication

from ledmatrixpc.media.text import generate_text_animation


@pytest.fixture(scope="module", autouse=True)
def _qt_gui_application():
    app = QGuiApplication.instance() or QGuiApplication([])
    yield app


def test_generate_text_animation_supports_cyrillic_and_latin() -> None:
    for value in ("Привет", "Hello"):
        animation = generate_text_animation(value)
        assert animation.frame_count > 1
        assert all(len(frame.pixels) == 400 for frame in animation.frames)
        assert all((frame.image.width(), frame.image.height()) == (20, 20) for frame in animation.frames)


def test_text_and_background_colors_are_applied() -> None:
    animation = generate_text_animation(
        "A", text_color=(255, 0, 0), background=(0, 0, 255), font_size=16
    )
    assert animation.frames[0].pixels == ((0, 0, 255),) * 400
    assert animation.frames[-1].pixels == ((0, 0, 255),) * 400
    all_pixels = {pixel for frame in animation.frames for pixel in frame.pixels}
    assert (255, 0, 0) in all_pixels
    assert (0, 0, 255) in all_pixels


def test_directions_are_exact_reverse_sequences() -> None:
    right_to_left = generate_text_animation("Test", direction="right-to-left")
    left_to_right = generate_text_animation("Test", direction="left-to-right")
    assert [frame.pixels for frame in right_to_left.frames] == [
        frame.pixels for frame in reversed(left_to_right.frames)
    ]


def test_frame_interval_is_preserved() -> None:
    animation = generate_text_animation("OK", frame_duration_ms=125)
    assert {frame.duration_ms for frame in animation.frames} == {125}
    assert animation.total_duration_ms == animation.frame_count * 125


@pytest.mark.parametrize(
    "kwargs",
    [
        {"text": ""},
        {"text": "   "},
        {"text": "x", "direction": "up"},
        {"text": "x", "font_size": 0},
        {"text": "x", "frame_duration_ms": 1},
        {"text": "x", "text_color": (256, 0, 0)},
        {"text": "x", "background": (0, -1, 0)},
        {"text": "x", "max_frames": 1},
    ],
)
def test_invalid_text_options_are_rejected(kwargs) -> None:
    with pytest.raises(ValueError):
        generate_text_animation(**kwargs)


def test_frame_limit_is_enforced() -> None:
    with pytest.raises(ValueError, match="кадров"):
        generate_text_animation("A long marquee", font_size=32, max_frames=2)
