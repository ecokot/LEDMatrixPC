"""Generate a scrolling text animation for the 20x20 LED matrix."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter

from ledmatrixpc.media.animation import Animation, AnimationFrame
from ledmatrixpc.media.images import GRID_SIZE, render_image

DEFAULT_FONT_FAMILY = "Arial"
DEFAULT_FONT_SIZE = 14
DEFAULT_FRAME_DURATION_MS = 60
MIN_FRAME_DURATION_MS = 10
MAX_FRAME_DURATION_MS = 1000
DEFAULT_MAX_FRAMES = 2000


def generate_text_animation(
    text: str,
    *,
    text_color: tuple[int, int, int] = (255, 255, 255),
    background: tuple[int, int, int] = (0, 0, 0),
    font_family: str = DEFAULT_FONT_FAMILY,
    font_size: int = DEFAULT_FONT_SIZE,
    direction: str = "right-to-left",
    frame_duration_ms: int = DEFAULT_FRAME_DURATION_MS,
    max_frames: int = DEFAULT_MAX_FRAMES,
) -> Animation:
    """Render text to a horizontal strip and move a 20x20 viewport across it.

    The first and last frames are fully blank; the text enters and exits beyond
    the viewport edges. Direction describes the visual movement on the matrix.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Введи текст для бегущей строки.")
    if direction not in {"left-to-right", "right-to-left"}:
        raise ValueError("Неизвестное направление движения.")
    if not 1 <= font_size <= 256:
        raise ValueError("Размер шрифта должен быть от 1 до 256.")
    if not MIN_FRAME_DURATION_MS <= frame_duration_ms <= MAX_FRAME_DURATION_MS:
        raise ValueError(
            f"Интервал кадра должен быть от {MIN_FRAME_DURATION_MS} до "
            f"{MAX_FRAME_DURATION_MS} мс."
        )
    if max_frames < 2:
        raise ValueError("Ограничение числа кадров должно быть не меньше 2.")
    for name, color in (("текста", text_color), ("фона", background)):
        if len(color) != 3 or any(not isinstance(c, int) or not 0 <= c <= 255 for c in color):
            raise ValueError(f"Цвет {name} должен содержать три значения 0–255.")

    font = QFont(font_family)
    font.setPixelSize(font_size)
    metrics = QFontMetrics(font)
    text_width = max(1, metrics.horizontalAdvance(text))
    strip_width = text_width + GRID_SIZE * 2
    frame_count = strip_width - GRID_SIZE + 1
    if frame_count > max_frames:
        raise ValueError(
            f"Для этой строки потребуется {frame_count} кадров; "
            f"допустимо не более {max_frames}. Уменьши текст или размер шрифта."
        )

    strip = QImage(strip_width, GRID_SIZE, QImage.Format.Format_ARGB32)
    strip.fill(QColor(*background))
    painter = QPainter(strip)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, False)
    painter.setFont(font)
    painter.setPen(QColor(*text_color))
    baseline = (GRID_SIZE - metrics.height()) // 2 + metrics.ascent()
    painter.drawText(GRID_SIZE, baseline, text)
    painter.end()

    frames: list[AnimationFrame] = []
    positions = range(frame_count)
    if direction == "left-to-right":
        positions = reversed(range(frame_count))

    for offset in positions:
        window = strip.copy(offset, 0, GRID_SIZE, GRID_SIZE).convertToFormat(
            QImage.Format.Format_RGB32
        )
        rendered, pixels = render_image(window, fit_mode="stretch", background=background)
        frames.append(
            AnimationFrame(
                image=rendered.copy(),
                pixels=tuple(pixels),
                duration_ms=frame_duration_ms,
            )
        )
    return Animation(tuple(frames), 0)
