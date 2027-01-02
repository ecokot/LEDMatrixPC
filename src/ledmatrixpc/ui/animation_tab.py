"""GIF animation preparation and virtual 20x20 playback tab."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from ledmatrixpc.media.animation import Animation, load_gif
from ledmatrixpc.media.images import GRID_SIZE
from ledmatrixpc.protocol.c2 import image_to_frame


class AnimationTab(QWidget):
    """Local-only GIF workflow. This widget never accesses the BLE device."""

    def __init__(self) -> None:
        super().__init__()
        self.animation: Animation | None = None
        self.filename: str | None = None
        self.background = (0, 0, 0)
        self.current_index = 0
        self._playing = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Локальный предпросмотр GIF. Передача анимации на матрицу "
            "пока не поддерживается."
        ))

        open_row = QHBoxLayout()
        self.open_button = QPushButton("Открыть GIF…")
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

        controls = QHBoxLayout()
        self.play_button = QPushButton("Старт")
        self.play_button.setEnabled(False)
        self.repeat_check = QCheckBox("Повтор")
        self.repeat_check.setChecked(True)
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(25, 200)
        self.speed_slider.setValue(100)
        self.speed_label = QLabel("100%")
        controls.addWidget(self.play_button)
        controls.addWidget(self.repeat_check)
        controls.addWidget(QLabel("Скорость"))
        controls.addWidget(self.speed_slider, 1)
        controls.addWidget(self.speed_label)
        layout.addLayout(controls)

        self.info_label = QLabel("GIF не загружен")
        self.status_label = QLabel("Анимация не воспроизводится.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.info_label)
        layout.addWidget(self.status_label)

        self.open_button.clicked.connect(self.open_gif)
        self.play_button.clicked.connect(self.toggle_playback)
        self.fit_combo.currentIndexChanged.connect(self._reload_if_needed)
        self.side_combo.currentIndexChanged.connect(self._show_current_frame)
        self.flip_check.toggled.connect(self._show_current_frame)
        self.background_button.clicked.connect(self.choose_background)
        self.speed_slider.valueChanged.connect(self._speed_changed)

    def open_gif(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Открыть GIF", "", "GIF-анимации (*.gif);;Все файлы (*.*)"
        )
        if filename:
            self._load_file(filename)

    def _load_file(self, filename: str) -> None:
        self._stop_playback()
        self.animation = None
        self.filename = None
        self.play_button.setEnabled(False)
        self.preview_label.setText("Предпросмотр 20×20 появится здесь")
        self.preview_label.setPixmap(QPixmap())
        self.info_label.setText("GIF не загружен")
        self.file_label.setText("Файл не выбран")
        try:
            animation = load_gif(
                filename,
                fit_mode=str(self.fit_combo.currentData()),
                background=self.background,
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Открытие GIF", str(exc))
            self.status_label.setText(f"Ошибка загрузки GIF: {exc}")
            return

        self.animation = animation
        self.filename = filename
        self.current_index = 0
        self.file_label.setText(Path(filename).name)
        self.play_button.setEnabled(animation.frame_count > 1)
        self._show_current_frame()
        self.status_label.setText("GIF подготовлен. Воспроизведение локальное; BLE не используется.")

    def _reload_if_needed(self, *_args: object) -> None:
        if self.filename:
            self._load_file(self.filename)

    def choose_background(self) -> None:
        color = QColorDialog.getColor(QColor(*self.background), self, "Цвет фона")
        if not color.isValid():
            return
        self.background = (color.red(), color.green(), color.blue())
        self.background_label.setText(color.name().upper())
        self._reload_if_needed()

    def _oriented_image(self, index: int) -> QImage:
        assert self.animation is not None
        frame = self.animation.frames[index]
        packed = image_to_frame(
            list(frame.pixels),
            controller_side=str(self.side_combo.currentData()),
            flip=self.flip_check.isChecked(),
        )
        image = QImage(GRID_SIZE, GRID_SIZE, QImage.Format.Format_RGB32)
        for row in range(GRID_SIZE):
            for column in range(GRID_SIZE):
                red, green, blue = packed[column * GRID_SIZE + row]
                image.setPixelColor(column, row, QColor(red, green, blue))
        return image

    def _show_current_frame(self, *_args: object) -> None:
        if self.animation is None:
            return
        image = self._oriented_image(self.current_index)
        enlarged = image.scaled(
            GRID_SIZE * 22,
            GRID_SIZE * 22,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        self.preview_label.setPixmap(QPixmap.fromImage(enlarged))
        frame = self.animation.frames[self.current_index]
        self.info_label.setText(
            f"Кадр {self.current_index + 1}/{self.animation.frame_count}; "
            f"длительность {frame.duration_ms} мс; "
            f"общая длительность {self.animation.total_duration_ms} мс."
        )

    def toggle_playback(self) -> None:
        if self.animation is None or self.animation.frame_count < 2:
            return
        if self._playing:
            self._stop_playback()
            self.status_label.setText("Воспроизведение приостановлено.")
            return
        self._playing = True
        self.play_button.setText("Пауза")
        self.status_label.setText("GIF воспроизводится в локальном предпросмотре.")
        self._schedule_current_frame()

    def _stop_playback(self) -> None:
        self.timer.stop()
        self._playing = False
        self.play_button.setText("Старт")

    def _schedule_current_frame(self) -> None:
        if not self._playing or self.animation is None:
            return
        duration = self.animation.frames[self.current_index].duration_ms
        speed = self.speed_slider.value() / 100
        self.timer.start(max(1, round(duration / speed)))

    def _advance(self) -> None:
        if not self._playing or self.animation is None:
            return
        next_index = self.current_index + 1
        if next_index >= self.animation.frame_count:
            if not self.repeat_check.isChecked():
                self.current_index = self.animation.frame_count - 1
                self._show_current_frame()
                self._stop_playback()
                self.status_label.setText("Воспроизведение завершено.")
                return
            next_index = 0
        self.current_index = next_index
        self._show_current_frame()
        self._schedule_current_frame()

    def _speed_changed(self, value: int) -> None:
        self.speed_label.setText(f"{value}%")
        if self._playing:
            self._schedule_current_frame()
