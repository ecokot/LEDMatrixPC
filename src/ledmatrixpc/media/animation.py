"""GIF decoding and deterministic 20x20 animation preparation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QImage, QImageReader

from ledmatrixpc.media.images import RGBPixel, render_image

DEFAULT_MAX_FRAMES = 300
DEFAULT_MAX_DECODED_BYTES = 64 * 1024 * 1024
MIN_FRAME_DURATION_MS = 10
DEFAULT_FRAME_DURATION_MS = 100


@dataclass(frozen=True)
class AnimationFrame:
    """One prepared 20x20 frame and its display duration."""

    image: QImage
    pixels: tuple[RGBPixel, ...]
    duration_ms: int


@dataclass(frozen=True)
class Animation:
    """Prepared GIF animation independent from the GUI and BLE layers."""

    frames: tuple[AnimationFrame, ...]
    loop_count: int

    @property
    def frame_count(self) -> int:
        return len(self.frames)

    @property
    def total_duration_ms(self) -> int:
        return sum(frame.duration_ms for frame in self.frames)


def load_gif(
    filename: str | Path,
    *,
    fit_mode: str = "fit",
    background: tuple[int, int, int] = (0, 0, 0),
    max_frames: int = DEFAULT_MAX_FRAMES,
    max_decoded_bytes: int = DEFAULT_MAX_DECODED_BYTES,
) -> Animation:
    """Decode a GIF using Qt's animation handler and prepare each full frame.

    QImageReader's GIF handler is responsible for composing partial frames and
    applying GIF transparency/disposal before each image is returned.
    Only the resulting 20x20 images are retained in the returned animation.
    """
    if max_frames < 1:
        raise ValueError("Ограничение числа кадров должно быть положительным.")
    if max_decoded_bytes < 4:
        raise ValueError("Ограничение памяти слишком мало.")

    path = Path(filename)
    if not path.is_file():
        raise ValueError("GIF-файл не найден.")
    reader = QImageReader(str(path))
    reader.setFormat(b"gif")
    if not reader.canRead():
        raise ValueError(f"Не удалось открыть GIF: {reader.errorString()}")

    canvas_size = reader.size()
    if canvas_size.isValid():
        estimated_frame_bytes = canvas_size.width() * canvas_size.height() * 4
        if estimated_frame_bytes > max_decoded_bytes:
            raise ValueError("Размер кадра GIF превышает ограничение памяти.")
    else:
        estimated_frame_bytes = 0

    known_count = reader.imageCount()
    if known_count > max_frames:
        raise ValueError(
            f"В GIF {known_count} кадров; допустимо не более {max_frames}."
        )

    frames: list[AnimationFrame] = []
    decoded_bytes = 0
    frame_index = 0

    while True:
        if frame_index:
            if not reader.jumpToNextImage():
                break
        if frame_index >= max_frames:
            raise ValueError(
                f"В GIF больше {max_frames} кадров; увеличь ограничение "
                "или подготовь файл с меньшим числом кадров."
            )

        decoded = reader.read()
        if decoded.isNull():
            if not frames:
                raise ValueError(f"Не удалось прочитать GIF: {reader.errorString()}")
            raise ValueError(
                f"Ошибка чтения кадра {frame_index + 1}: {reader.errorString()}"
            )

        width = decoded.width()
        height = decoded.height()
        frame_bytes = width * height * 4
        decoded_bytes += frame_bytes
        if decoded_bytes > max_decoded_bytes:
            raise ValueError(
                "GIF превышает ограничение памяти при декодировании кадров."
            )

        rendered, pixels = render_image(
            decoded,
            fit_mode=fit_mode,
            background=background,
        )
        delay = reader.nextImageDelay()
        duration_ms = max(
            MIN_FRAME_DURATION_MS,
            delay if delay > 0 else DEFAULT_FRAME_DURATION_MS,
        )
        frames.append(
            AnimationFrame(
                image=rendered.copy(),
                pixels=tuple(pixels),
                duration_ms=duration_ms,
            )
        )
        frame_index += 1

    if not frames:
        raise ValueError("GIF не содержит кадров.")
    return Animation(tuple(frames), reader.loopCount())
