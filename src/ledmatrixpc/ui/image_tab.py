"""Static PNG/JPEG preparation, preview and guarded C2 upload tab."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)
from qasync import asyncSlot

from ledmatrixpc.device.c2 import C2Device
from ledmatrixpc.media.images import GRID_SIZE, render_image
from ledmatrixpc.protocol.c2 import image_to_frame


class StaticImageTab(QWidget):
    """A one-frame workflow; upload overwrites the controller's persistent frame."""

    def __init__(
        self,
        device: C2Device,
        on_busy_changed: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__()
        self.device = device
        self.on_busy_changed = on_busy_changed
        self.source_image: QImage | None = None
        self.pixels: list[tuple[int, int, int]] | None = None
        self.background = (0, 0, 0)
        self._uploading = False
        self._effects_busy = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Статичное изображение. Передача заменяет содержимое flash контроллера; "
            "предыдущую анимацию приложение сохранить или восстановить не может."
        ))
        open_row = QHBoxLayout()
        self.open_button = QPushButton("Открыть PNG/JPG…")
        self.file_label = QLabel("Файл не выбран")
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        open_row.addWidget(self.open_button)
        open_row.addWidget(self.file_label, 1)
        layout.addLayout(open_row)

        form = QFormLayout()
        self.fit_combo = QComboBox()
        self.fit_combo.addItem("Вписать целиком", "fit")
        self.fit_combo.addItem("Заполнить с обрезкой", "fill")
        self.fit_combo.addItem("Растянуть", "stretch")
        form.addRow("Масштабирование", self.fit_combo)
        self.side_combo = QComboBox()
        self.side_combo.addItem("Контроллер слева", "left")
        self.side_combo.addItem("Контроллер справа", "right")
        form.addRow("Ориентация", self.side_combo)
        self.flip_check = QCheckBox("Перевернуть по вертикали")
        form.addRow("Отражение", self.flip_check)
        background_row = QHBoxLayout()
        self.background_button = QPushButton("Выбрать цвет фона…")
        self.background_label = QLabel("#000000")
        background_row.addWidget(self.background_button)
        background_row.addWidget(self.background_label)
        background_widget = QWidget()
        background_widget.setLayout(background_row)
        form.addRow("Прозрачность / поля", background_widget)
        layout.addLayout(form)

        self.preview_label = QLabel("Предпросмотр 20×20 появится здесь")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumSize(420, 420)
        self.preview_label.setStyleSheet(
            "QLabel { background: #202020; color: #dddddd; border: 1px solid #666; }"
        )
        layout.addWidget(self.preview_label, 1)
        self.info_label = QLabel("Нет подготовленного кадра")
        layout.addWidget(self.info_label)
        self.upload_button = QPushButton("Загрузить кадр на матрицу")
        self.upload_button.setEnabled(False)
        layout.addWidget(self.upload_button)
        self.status_label = QLabel("Загрузка кадров не выполнялась.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.open_button.clicked.connect(self.open_image)
        self.fit_combo.currentIndexChanged.connect(self._refresh_preview)
        self.side_combo.currentIndexChanged.connect(self._refresh_preview)
        self.flip_check.toggled.connect(self._refresh_preview)
        self.background_button.clicked.connect(self.choose_background)
        self.upload_button.clicked.connect(self.upload_image)

    def set_connected(self, connected: bool) -> None:
        self.upload_button.setEnabled(
            connected and self.pixels is not None
            and not self._uploading and not self._effects_busy
        )

    def set_effects_busy(self, busy: bool) -> None:
        self._effects_busy = busy
        self.upload_button.setEnabled(
            self.device.is_connected and self.pixels is not None
            and not self._uploading and not self._effects_busy
        )

    def open_image(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Открыть изображение",
            "",
            "Изображения (*.png *.jpg *.jpeg *.bmp);;Все файлы (*.*)",
        )
        if not filename:
            return
        image = QImage(filename)
        if image.isNull():
            QMessageBox.warning(self, "Открытие изображения", "Файл не удалось прочитать.")
            return
        self.source_image = image
        self.file_label.setText(Path(filename).name)
        self._refresh_preview()

    def choose_background(self) -> None:
        color = QColorDialog.getColor(QColor(*self.background), self, "Цвет фона")
        if not color.isValid():
            return
        self.background = (color.red(), color.green(), color.blue())
        self.background_label.setText(color.name().upper())
        self._refresh_preview()

    def _refresh_preview(self, *_args: object) -> None:
        if self.source_image is None:
            return
        try:
            _preview, pixels = render_image(
                self.source_image,
                fit_mode=str(self.fit_combo.currentData()),
                background=self.background,
            )
            self.pixels = pixels
            oriented = image_to_frame(
                pixels,
                controller_side=str(self.side_combo.currentData()),
                flip=self.flip_check.isChecked(),
            )
            oriented_image = QImage(
                GRID_SIZE, GRID_SIZE, QImage.Format.Format_RGB32
            )
            for row in range(GRID_SIZE):
                for column in range(GRID_SIZE):
                    red, green, blue = oriented[column * GRID_SIZE + row]
                    oriented_image.setPixelColor(
                        column, row, QColor(red, green, blue)
                    )
            enlarged = oriented_image.scaled(
                GRID_SIZE * 22,
                GRID_SIZE * 22,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self.preview_label.setPixmap(QPixmap.fromImage(enlarged))
            self.info_label.setText(
                f"Исходник: {self.source_image.width()}×{self.source_image.height()}; "
                "подготовлено: 20×20, 400 пикселей."
            )
            self.upload_button.setEnabled(
                self.device.is_connected and not self._uploading
                and not self._effects_busy
            )
        except Exception as exc:
            self.pixels = None
            self.upload_button.setEnabled(False)
            self.status_label.setText(f"Ошибка подготовки изображения: {exc}")

    @asyncSlot()
    async def upload_image(self) -> None:
        if (
            self.pixels is None or not self.device.is_connected
            or self._uploading or self._effects_busy
        ):
            return
        answer = QMessageBox.warning(
            self,
            "Перезапись памяти матрицы",
            "Будет загружен один кадр 20×20. Контроллер заменит сохранённое "
            "содержимое flash. Предыдущую анимацию нельзя сохранить или "
            "восстановить средствами приложения. Продолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        frame = image_to_frame(
            self.pixels,
            controller_side=str(self.side_combo.currentData()),
            flip=self.flip_check.isChecked(),
        )
        self._uploading = True
        self.upload_button.setEnabled(False)
        self.open_button.setEnabled(False)
        self.fit_combo.setEnabled(False)
        self.side_combo.setEnabled(False)
        self.flip_check.setEnabled(False)
        self.background_button.setEnabled(False)
        if self.on_busy_changed:
            self.on_busy_changed(True)
        self.status_label.setText("Проверка профиля и параметров BLE…")

        def progress(message: str) -> None:
            self.status_label.setText(message)

        try:
            state = await self.device.upload_static_frame(
                frame, speed=50, brightness=50, on_progress=progress
            )
            self.status_label.setText(
                "Кадр загружен и воспроизведение подтверждено контроллером "
                f"(mode=0x{state.mode:02X}, play_mode={state.play_mode})."
            )
        except Exception as exc:
            self.status_label.setText(
                "Передача прервана. Автоматического повтора не было. "
                f"Содержимое flash может быть частично изменено: {exc}"
            )
            QMessageBox.warning(self, "Ошибка загрузки кадра", str(exc))
        finally:
            self._uploading = False
            self.open_button.setEnabled(True)
            self.fit_combo.setEnabled(True)
            self.side_combo.setEnabled(True)
            self.flip_check.setEnabled(True)
            self.background_button.setEnabled(True)
            self.upload_button.setEnabled(
                self.device.is_connected and self.pixels is not None
                and not self._effects_busy
            )
            if self.on_busy_changed:
                self.on_busy_changed(False)
