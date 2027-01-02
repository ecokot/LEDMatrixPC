"""Text marquee controls and local 20x20 preview."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from ledmatrixpc.media.animation import Animation
from ledmatrixpc.media.images import GRID_SIZE
from ledmatrixpc.media.text import generate_text_animation
from ledmatrixpc.protocol.c2 import image_to_frame


class TextTab(QWidget):
    """Local-only scrolling text preview; deliberately has no BLE dependency."""

    def __init__(self) -> None:
        super().__init__()
        self.animation: Animation | None = None
        self.background = (0, 0, 0)
        self.text_color = (255, 255, 255)
        self.current_index = 0
        self._playing = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Локальная бегущая строка. Генерация и предпросмотр не используют BLE "
            "и не изменяют содержимое матрицы."
        ))
        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText("Введите текст на русском или английском")
        layout.addWidget(self.text_input)

        form = QFormLayout()
        self.font_combo = QComboBox()
        self.font_combo.addItems(["Arial", "Segoe UI", "Tahoma", "Consolas"])
        form.addRow("Шрифт", self.font_combo)
        self.font_size = QSpinBox()
        self.font_size.setRange(1, 32)
        self.font_size.setValue(14)
        form.addRow("Размер шрифта", self.font_size)
        self.direction_combo = QComboBox()
        self.direction_combo.addItem("Справа налево", "right-to-left")
        self.direction_combo.addItem("Слева направо", "left-to-right")
        form.addRow("Направление", self.direction_combo)
        self.interval_slider = QSlider(Qt.Orientation.Horizontal)
        self.interval_slider.setRange(10, 300)
        self.interval_slider.setValue(60)
        self.interval_label = QLabel("60 мс/кадр")
        interval_row = QHBoxLayout()
        interval_row.addWidget(self.interval_slider, 1)
        interval_row.addWidget(self.interval_label)
        interval_widget = QWidget()
        interval_widget.setLayout(interval_row)
        form.addRow("Скорость", interval_widget)

        colors = QHBoxLayout()
        self.text_color_button = QPushButton("Цвет текста…")
        self.text_color_label = QLabel("#FFFFFF")
        self.background_button = QPushButton("Цвет фона…")
        self.background_label = QLabel("#000000")
        colors.addWidget(self.text_color_button)
        colors.addWidget(self.text_color_label)
        colors.addWidget(self.background_button)
        colors.addWidget(self.background_label)
        colors_widget = QWidget()
        colors_widget.setLayout(colors)
        form.addRow("Цвета", colors_widget)
        layout.addLayout(form)

        self.generate_button = QPushButton("Создать предпросмотр")
        layout.addWidget(self.generate_button)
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
        self.repeat_button = QPushButton("Повтор: вкл.")
        controls.addWidget(self.play_button)
        controls.addWidget(self.repeat_button)
        layout.addLayout(controls)
        self.info_label = QLabel("Анимация не создана")
        self.status_label = QLabel("Ожидание текста.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.info_label)
        layout.addWidget(self.status_label)

        self.repeat = True
        self.generate_button.clicked.connect(self.generate)
        self.play_button.clicked.connect(self.toggle_playback)
        self.repeat_button.clicked.connect(self.toggle_repeat)
        self.interval_slider.valueChanged.connect(self._interval_changed)
        self.text_color_button.clicked.connect(self.choose_text_color)
        self.background_button.clicked.connect(self.choose_background)
        self.text_input.editingFinished.connect(self._regenerate_if_available)
        self.font_combo.currentTextChanged.connect(self._regenerate_if_available)
        self.font_size.valueChanged.connect(self._regenerate_if_available)
        self.direction_combo.currentIndexChanged.connect(self._regenerate_if_available)

    def choose_text_color(self) -> None:
        color = QColorDialog.getColor(QColor(*self.text_color), self, "Цвет текста")
        if color.isValid():
            self.text_color = (color.red(), color.green(), color.blue())
            self.text_color_label.setText(color.name().upper())
            self._regenerate_if_available()

    def choose_background(self) -> None:
        color = QColorDialog.getColor(QColor(*self.background), self, "Цвет фона")
        if color.isValid():
            self.background = (color.red(), color.green(), color.blue())
            self.background_label.setText(color.name().upper())
            self._regenerate_if_available()

    def _regenerate_if_available(self, *_args: object) -> None:
        if self.animation is not None and self.text_input.text().strip():
            self.generate()

    def generate(self) -> None:
        self._stop_playback()
        try:
            animation = generate_text_animation(
                self.text_input.text(),
                text_color=self.text_color,
                background=self.background,
                font_family=self.font_combo.currentText(),
                font_size=self.font_size.value(),
                direction=str(self.direction_combo.currentData()),
                frame_duration_ms=self.interval_slider.value(),
            )
        except (ValueError, RuntimeError) as exc:
            self.animation = None
            self.play_button.setEnabled(False)
            QMessageBox.warning(self, "Бегущая строка", str(exc))
            self.status_label.setText(f"Не удалось создать анимацию: {exc}")
            return
        self.animation = animation
        self.current_index = 0
        self.play_button.setEnabled(animation.frame_count > 1)
        self._show_current_frame()
        self.status_label.setText("Готово. Предпросмотр полностью локальный; BLE не используется.")

    def _oriented_image(self, index: int) -> QImage:
        assert self.animation is not None
        frame = self.animation.frames[index]
        packed = image_to_frame(list(frame.pixels), controller_side="left", flip=False)
        image = QImage(GRID_SIZE, GRID_SIZE, QImage.Format.Format_RGB32)
        for row in range(GRID_SIZE):
            for column in range(GRID_SIZE):
                red, green, blue = packed[column * GRID_SIZE + row]
                image.setPixelColor(column, row, QColor(red, green, blue))
        return image

    def _show_current_frame(self) -> None:
        if self.animation is None:
            return
        image = self._oriented_image(self.current_index)
        enlarged = image.scaled(
            GRID_SIZE * 22, GRID_SIZE * 22,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        self.preview_label.setPixmap(QPixmap.fromImage(enlarged))
        self.info_label.setText(
            f"Кадр {self.current_index + 1}/{self.animation.frame_count}; "
            f"интервал {self.animation.frames[self.current_index].duration_ms} мс."
        )

    def toggle_playback(self) -> None:
        if self.animation is None:
            return
        if self._playing:
            self._stop_playback()
            self.status_label.setText("Воспроизведение приостановлено.")
            return
        self._playing = True
        self.play_button.setText("Пауза")
        self._schedule_frame()

    def _stop_playback(self) -> None:
        self.timer.stop()
        self._playing = False
        self.play_button.setText("Старт")

    def _schedule_frame(self) -> None:
        if self._playing and self.animation is not None:
            self.timer.start(self.interval_slider.value())

    def _advance(self) -> None:
        if not self._playing or self.animation is None:
            return
        next_index = self.current_index + 1
        if next_index >= self.animation.frame_count:
            if not self.repeat:
                self.current_index = self.animation.frame_count - 1
                self._show_current_frame()
                self._stop_playback()
                self.status_label.setText("Воспроизведение завершено.")
                return
            next_index = 0
        self.current_index = next_index
        self._show_current_frame()
        self._schedule_frame()

    def _interval_changed(self, value: int) -> None:
        self.interval_label.setText(f"{value} мс/кадр")
        if self._playing:
            self._schedule_frame()

    def toggle_repeat(self) -> None:
        self.repeat = not self.repeat
        self.repeat_button.setText("Повтор: вкл." if self.repeat else "Повтор: выкл.")
