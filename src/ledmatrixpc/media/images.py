"""Static image loading and deterministic 20x20 rendering."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

GRID_SIZE = 20
RGBPixel = tuple[int, int, int]


def render_image(
    source: QImage,
    *,
    fit_mode: str = "fit",
    background: tuple[int, int, int] = (0, 0, 0),
) -> tuple[QImage, list[RGBPixel]]:
    """Render a source image onto a 20x20 canvas and return row-major RGB pixels.

    Transparent pixels are composited over the selected background. "fit" keeps
    the complete image, "fill" crops centered overflow, and "stretch" changes
    the aspect ratio.
    """
    if source.isNull():
        raise ValueError("Не удалось прочитать изображение или файл пуст.")
    if fit_mode not in {"fit", "fill", "stretch"}:
        raise ValueError("Неизвестный режим масштабирования.")
    if len(background) != 3 or any(not 0 <= channel <= 255 for channel in background):
        raise ValueError("Цвет фона должен содержать три значения 0–255.")

    canvas = QImage(GRID_SIZE, GRID_SIZE, QImage.Format.Format_RGB32)
    canvas.fill(QColor(*background))
    aspect = {
        "fit": Qt.AspectRatioMode.KeepAspectRatio,
        "fill": Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        "stretch": Qt.AspectRatioMode.IgnoreAspectRatio,
    }[fit_mode]
    scaled = source.convertToFormat(QImage.Format.Format_ARGB32).scaled(
        GRID_SIZE, GRID_SIZE, aspect, Qt.TransformationMode.SmoothTransformation
    )
    x = (GRID_SIZE - scaled.width()) // 2
    y = (GRID_SIZE - scaled.height()) // 2
    painter = QPainter(canvas)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    painter.drawImage(x, y, scaled)
    painter.end()

    pixels: list[RGBPixel] = []
    for row in range(GRID_SIZE):
        for column in range(GRID_SIZE):
            color = canvas.pixelColor(column, row)
            pixels.append((color.red(), color.green(), color.blue()))
    return canvas, pixels
