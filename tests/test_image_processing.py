import pytest

from PySide6.QtGui import QColor, QImage

from ledmatrixpc.media.images import GRID_SIZE, render_image


def _solid_image(width: int, height: int, color: QColor) -> QImage:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(color)
    return image


def test_render_image_returns_20_by_20_and_400_row_major_pixels() -> None:
    source = _solid_image(32, 32, QColor(255, 0, 0))
    preview, pixels = render_image(source)
    assert (preview.width(), preview.height()) == (GRID_SIZE, GRID_SIZE)
    assert len(pixels) == 400
    assert set(pixels) == {(255, 0, 0)}


def test_fit_uses_selected_background_for_empty_canvas_area() -> None:
    source = _solid_image(20, 10, QColor(255, 0, 0, 255))
    preview, pixels = render_image(source, fit_mode="fit", background=(0, 0, 255))
    assert pixels[10 * 20 + 10] == (255, 0, 0)
    assert pixels[0] == (0, 0, 255)
    assert preview.pixelColor(0, 0) == QColor(0, 0, 255)


def test_transparent_source_pixels_are_composited_over_background() -> None:
    source = QImage(20, 20, QImage.Format.Format_ARGB32)
    source.fill(QColor(0, 0, 0, 0))
    source.setPixelColor(10, 10, QColor(255, 0, 0, 128))
    _, pixels = render_image(source, background=(0, 0, 255))
    red, green, blue = pixels[10 * 20 + 10]
    assert red in (127, 128)
    assert green == 0
    assert blue in (127, 128)
    assert pixels[0] == (0, 0, 255)


def test_fill_crops_centered_overflow() -> None:
    source = _solid_image(40, 20, QColor(0, 255, 0))
    _, pixels = render_image(source, fit_mode="fill")
    assert len(pixels) == 400
    assert set(pixels) == {(0, 255, 0)}


def test_stretch_accepts_non_square_source() -> None:
    source = _solid_image(40, 10, QColor(12, 34, 56))
    _, pixels = render_image(source, fit_mode="stretch")
    assert set(pixels) == {(12, 34, 56)}


def test_invalid_image_and_fit_mode_are_rejected() -> None:
    with pytest.raises(ValueError):
        render_image(QImage())
    with pytest.raises(ValueError):
        render_image(_solid_image(2, 2, QColor("white")), fit_mode="unknown")
