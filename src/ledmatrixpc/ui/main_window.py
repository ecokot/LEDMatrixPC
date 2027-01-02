"""Main PySide6 window and effects workflow."""

from __future__ import annotations

import asyncio

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
    QMainWindow, QMessageBox, QPushButton, QSlider, QSpinBox,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from qasync import asyncSlot

from ledmatrixpc.device.c2 import C2Device, DeviceState
from ledmatrixpc.effects.catalog import EFFECTS, EFFECT_BY_ID
from ledmatrixpc.effects.scheduler import EffectScheduler
from ledmatrixpc.effects.sequences import SequenceItem, decode_sequences, encode_sequences, validate_sequence
from ledmatrixpc.ui.animation_tab import AnimationTab
from ledmatrixpc.ui.image_tab import StaticImageTab
from ledmatrixpc.ui.text_tab import TextTab


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("LEDMatrixPC")
        self.resize(960, 760)
        self.device = C2Device(self._state_changed, self._connection_lost)
        self.scheduler = EffectScheduler(
            self._apply_cycle_effect,
            self._cycle_step_changed,
            self._cycle_error,
            self._cycle_finished,
            self._cycle_completed,
        )
        self.sequences: dict[str, list[SequenceItem]] = {}
        self._allow_close = False
        self._image_upload_busy = False
        self._build_ui()
        self._update_cycle_controls(False)
        self._load_saved_sequences()

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        connection = QHBoxLayout()
        self.scan_button = QPushButton("Найти матрицу")
        self.device_combo = QComboBox()
        self.connect_button = QPushButton("Подключить")
        self.disconnect_button = QPushButton("Отключить")
        self.disconnect_button.setEnabled(False)
        connection.addWidget(self.scan_button)
        connection.addWidget(self.device_combo, 1)
        connection.addWidget(self.connect_button)
        connection.addWidget(self.disconnect_button)
        layout.addLayout(connection)

        self.tabs = QTabWidget()
        effects_tab = QWidget()
        tab_layout = QVBoxLayout(effects_tab)
        tab_layout.addWidget(QLabel("Встроенные эффекты контроллера C2"))
        tab_layout.addWidget(QLabel("Названия и описания эффектов исследовательские, не официальные."))
        self.effect_combo = QComboBox()
        for effect in EFFECTS:
            self.effect_combo.addItem(f"{effect.effect_id:02d} — {effect.name}", effect.effect_id)
        tab_layout.addWidget(self.effect_combo)

        params = QFormLayout()
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(0, 100)
        self.speed_slider.setValue(50)
        self.speed_label = QLabel("50")
        speed_row = QHBoxLayout()
        speed_row.addWidget(self.speed_slider, 1)
        speed_row.addWidget(self.speed_label)
        speed_widget = QWidget()
        speed_widget.setLayout(speed_row)
        params.addRow("Скорость", speed_widget)
        self.brightness_slider = QSlider(Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(0, 100)
        self.brightness_slider.setValue(50)
        self.brightness_label = QLabel("50")
        brightness_row = QHBoxLayout()
        brightness_row.addWidget(self.brightness_slider, 1)
        brightness_row.addWidget(self.brightness_label)
        brightness_widget = QWidget()
        brightness_widget.setLayout(brightness_row)
        params.addRow("Яркость", brightness_widget)
        tab_layout.addLayout(params)
        self.apply_button = QPushButton("Применить эффект")
        self.apply_button.setEnabled(False)
        tab_layout.addWidget(self.apply_button)
        self.active_label = QLabel("Активный эффект: неизвестен")
        tab_layout.addWidget(self.active_label)
        tab_layout.addWidget(QLabel("Мои последовательности эффектов"))

        self.cycle_table = QTableWidget(0, 2)
        self.cycle_table.setHorizontalHeaderLabels(["Эффект", "Длительность (сек.)"])
        self.cycle_table.horizontalHeader().setStretchLastSection(True)
        self.cycle_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cycle_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        tab_layout.addWidget(self.cycle_table, 2)
        cycle_edit = QHBoxLayout()
        self.add_effect_button = QPushButton("Добавить выбранный")
        self.remove_effect_button = QPushButton("Удалить")
        self.up_button = QPushButton("↑")
        self.down_button = QPushButton("↓")
        for button in (self.add_effect_button, self.remove_effect_button, self.up_button, self.down_button):
            cycle_edit.addWidget(button)
        tab_layout.addLayout(cycle_edit)
        saved = QHBoxLayout()
        self.sequence_combo = QComboBox()
        self.save_sequence_button = QPushButton("Сохранить как…")
        self.load_sequence_button = QPushButton("Загрузить")
        self.delete_sequence_button = QPushButton("Удалить сохранённый")
        saved.addWidget(self.sequence_combo, 1)
        saved.addWidget(self.save_sequence_button)
        saved.addWidget(self.load_sequence_button)
        saved.addWidget(self.delete_sequence_button)
        tab_layout.addLayout(saved)
        playback = QHBoxLayout()
        self.repeat_check = QCheckBox("Бесконечный повтор")
        self.repeat_check.setChecked(True)
        self.start_cycle_button = QPushButton("Запустить цикл")
        self.pause_cycle_button = QPushButton("Пауза")
        self.resume_cycle_button = QPushButton("Продолжить")
        self.stop_cycle_button = QPushButton("Остановить")
        self.pause_cycle_button.setEnabled(False)
        self.resume_cycle_button.setEnabled(False)
        self.stop_cycle_button.setEnabled(False)
        playback.addWidget(self.repeat_check)
        for button in (self.start_cycle_button, self.pause_cycle_button, self.resume_cycle_button, self.stop_cycle_button):
            playback.addWidget(button)
        tab_layout.addLayout(playback)
        self.cycle_status = QLabel("Цикл не запущен")
        tab_layout.addWidget(self.cycle_status)
        self.tabs.addTab(effects_tab, "Эффекты")
        self.image_tab = StaticImageTab(self.device, self._image_upload_busy_changed)
        self.tabs.addTab(self.image_tab, "Изображение")
        self.animation_tab = AnimationTab()
        self.tabs.addTab(self.animation_tab, "GIF")
        self.text_tab = TextTab()
        self.tabs.addTab(self.text_tab, "Текст")
        layout.addWidget(self.tabs)
        self.status_label = QLabel("Не подключено")
        layout.addWidget(self.status_label)
        self.setCentralWidget(root)

        self.scan_button.clicked.connect(self.scan_devices)
        self.connect_button.clicked.connect(self.connect_device)
        self.disconnect_button.clicked.connect(self.disconnect_device)
        self.apply_button.clicked.connect(self.apply_selected_effect)
        self.speed_slider.valueChanged.connect(self.speed_label.setNum)
        self.brightness_slider.valueChanged.connect(self.brightness_label.setNum)
        self.add_effect_button.clicked.connect(self.add_selected_effect)
        self.remove_effect_button.clicked.connect(self.remove_cycle_effect)
        self.up_button.clicked.connect(lambda: self.move_cycle_effect(-1))
        self.down_button.clicked.connect(lambda: self.move_cycle_effect(1))
        self.save_sequence_button.clicked.connect(self.save_sequence)
        self.load_sequence_button.clicked.connect(self.load_sequence)
        self.delete_sequence_button.clicked.connect(self.delete_sequence)
        self.start_cycle_button.clicked.connect(self.start_cycle)
        self.pause_cycle_button.clicked.connect(self.pause_cycle)
        self.resume_cycle_button.clicked.connect(self.resume_cycle)
        self.stop_cycle_button.clicked.connect(self.stop_cycle)

    def _image_upload_busy_changed(self, busy: bool) -> None:
        self._image_upload_busy = busy
        if busy:
            for widget in (
                self.scan_button, self.connect_button, self.disconnect_button,
                self.apply_button, self.start_cycle_button,
            ):
                widget.setEnabled(False)
            return
        self.scan_button.setEnabled(True)
        self.connect_button.setEnabled(not self.device.is_connected)
        self.disconnect_button.setEnabled(self.device.is_connected)
        self.apply_button.setEnabled(self.device.is_connected)
        self._update_cycle_controls(self.scheduler.running)

    def _load_saved_sequences(self) -> None:
        settings = QSettings("ecokot", "LEDMatrixPC")
        try:
            self.sequences = decode_sequences(str(settings.value("effect_sequences", "{}")))
        except (ValueError, TypeError, KeyError):
            self.sequences = {}
        self._refresh_sequence_names()

    def _persist_sequences(self) -> None:
        QSettings("ecokot", "LEDMatrixPC").setValue("effect_sequences", encode_sequences(self.sequences))

    def _refresh_sequence_names(self) -> None:
        current = self.sequence_combo.currentText()
        self.sequence_combo.clear()
        self.sequence_combo.addItems(sorted(self.sequences))
        if current:
            self.sequence_combo.setCurrentText(current)

    @asyncSlot()
    async def scan_devices(self) -> None:
        self.scan_button.setEnabled(False)
        self.status_label.setText("Поиск матрицы…")
        try:
            devices = await C2Device.scan()
            self.device_combo.clear()
            for device in devices:
                self.device_combo.addItem(f"{device.name or 'IOTBT'} — {device.address}", device)
            self.status_label.setText(f"Найдено устройств C2: {len(devices)}" if devices else "Проверенная матрица IOTBT8C3 не найдена.")
        except Exception as exc:
            self._show_error("Ошибка поиска BLE", exc)
        finally:
            self.scan_button.setEnabled(True)

    @asyncSlot()
    async def connect_device(self) -> None:
        device = self.device_combo.currentData()
        if device is None:
            QMessageBox.information(self, "Подключение", "Сначала найди матрицу.")
            return
        self.connect_button.setEnabled(False)
        self.status_label.setText("Подключение и проверка профиля…")
        try:
            state = await self.device.connect(device)
            self.status_label.setText(f"Подключено: C2 / LED v{state.led_version} / {state.led_count} LED")
            self.image_tab.set_connected(True)
            self.apply_button.setEnabled(True)
            self.disconnect_button.setEnabled(True)
            self._update_cycle_controls(False)
        except Exception as exc:
            await self.device.disconnect()
            self.status_label.setText("Подключение не выполнено")
            self._show_error("Ошибка подключения", exc)
            self.connect_button.setEnabled(True)

    @asyncSlot()
    async def disconnect_device(self) -> None:
        await self.scheduler.stop()
        await self.device.disconnect()
        self.image_tab.set_connected(False)
        self._update_cycle_controls(False)
        self.apply_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.connect_button.setEnabled(True)
        self.status_label.setText("Отключено")
        self.active_label.setText("Активный эффект: неизвестен")

    def _connection_lost(self) -> None:
        asyncio.create_task(self._handle_connection_lost())

    async def _handle_connection_lost(self) -> None:
        await self.scheduler.stop()
        self._update_cycle_controls(False)
        self.apply_button.setEnabled(False)
        self.image_tab.set_connected(False)
        self.disconnect_button.setEnabled(False)
        self.connect_button.setEnabled(not self._image_upload_busy)
        self.status_label.setText("BLE-соединение потеряно; цикл остановлен.")

    def _state_changed(self, state: DeviceState) -> None:
        if state.mode == 0x67 and state.effect_id is not None:
            effect = EFFECT_BY_ID.get(state.effect_id)
            label = effect.name if effect else f"ID {state.effect_id}"
            self.active_label.setText(f"Активный эффект: {label} (ID {state.effect_id}), скорость {state.speed}")

    @asyncSlot()
    async def apply_selected_effect(self) -> None:
        effect_id = self.effect_combo.currentData()
        if effect_id is None or not self.device.is_connected:
            return
        await self.scheduler.stop()
        self._update_cycle_controls(False)
        effect = EFFECT_BY_ID[effect_id]
        self.apply_button.setEnabled(False)
        try:
            state = await self.device.apply_effect(effect.effect_id, self.speed_slider.value(), self.brightness_slider.value())
            self.status_label.setText(f"Эффект «{effect.name}» подтверждён контроллером. Яркость отправлена, обратного чтения нет.")
            self._state_changed(state)
        except Exception as exc:
            self._show_error("Не удалось применить эффект", exc)
        finally:
            self.apply_button.setEnabled(self.device.is_connected)

    def _cycle_items(self) -> list[SequenceItem]:
        items: list[SequenceItem] = []
        for row in range(self.cycle_table.rowCount()):
            effect_id = int(self.cycle_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
            duration_widget = self.cycle_table.cellWidget(row, 1)
            items.append(SequenceItem(effect_id, duration_widget.value()))
        return items

    def _set_cycle_items(self, items: list[SequenceItem]) -> None:
        self.cycle_table.setRowCount(0)
        for item in items:
            row = self.cycle_table.rowCount()
            self.cycle_table.insertRow(row)
            effect = EFFECT_BY_ID[item.effect_id]
            cell = QTableWidgetItem(f"{item.effect_id:02d} — {effect.name}")
            cell.setData(Qt.ItemDataRole.UserRole, item.effect_id)
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.cycle_table.setItem(row, 0, cell)
            duration = QSpinBox()
            duration.setRange(1, 3600)
            duration.setValue(item.duration_seconds)
            self.cycle_table.setCellWidget(row, 1, duration)

    def add_selected_effect(self) -> None:
        effect_id = self.effect_combo.currentData()
        if effect_id is not None:
            items = self._cycle_items()
            items.append(SequenceItem(effect_id, 30))
            self._set_cycle_items(items)
            self.cycle_table.selectRow(len(items) - 1)

    def remove_cycle_effect(self) -> None:
        row = self.cycle_table.currentRow()
        items = self._cycle_items()
        if 0 <= row < len(items):
            items.pop(row)
            self._set_cycle_items(items)

    def move_cycle_effect(self, direction: int) -> None:
        row = self.cycle_table.currentRow()
        items = self._cycle_items()
        target = row + direction
        if 0 <= row < len(items) and 0 <= target < len(items):
            items[row], items[target] = items[target], items[row]
            self._set_cycle_items(items)
            self.cycle_table.selectRow(target)

    def save_sequence(self) -> None:
        try:
            items = self._cycle_items()
            validate_sequence(items)
        except (ValueError, AttributeError) as exc:
            QMessageBox.warning(self, "Сохранение цикла", str(exc))
            return
        name, accepted = QInputDialog.getText(self, "Сохранить цикл", "Название последовательности:")
        if accepted and name.strip():
            self.sequences[name.strip()] = items
            self._persist_sequences()
            self._refresh_sequence_names()
            self.sequence_combo.setCurrentText(name.strip())

    def load_sequence(self) -> None:
        name = self.sequence_combo.currentText()
        if name in self.sequences:
            if self.scheduler.running:
                QMessageBox.information(self, "Цикл", "Сначала останови текущий цикл.")
                return
            self._set_cycle_items(self.sequences[name])

    def delete_sequence(self) -> None:
        name = self.sequence_combo.currentText()
        if name and name in self.sequences:
            del self.sequences[name]
            self._persist_sequences()
            self._refresh_sequence_names()

    async def _apply_cycle_effect(self, effect_id: int) -> None:
        state = await self.device.apply_effect(effect_id, self.speed_slider.value(), self.brightness_slider.value())
        self._state_changed(state)

    def _cycle_step_changed(self, pass_number: int, index: int, effect_id: int, remaining: int) -> None:
        effect = EFFECT_BY_ID[effect_id]
        self.cycle_status.setText(f"Проход {pass_number}, пункт {index}: {effect.name} — осталось {remaining} сек.")

    def _cycle_error(self, error: Exception) -> None:
        self.status_label.setText(f"Цикл прерван: {error}")
        QMessageBox.warning(self, "Цикл эффектов прерван", str(error))

    def _cycle_finished(self) -> None:
        self._update_cycle_controls(False)

    def _cycle_completed(self) -> None:
        self.cycle_status.setText("Цикл завершён")

    @asyncSlot()
    async def start_cycle(self) -> None:
        try:
            items = self._cycle_items()
            validate_sequence(items)
            if not self.device.is_connected:
                raise ValueError("Сначала подключи матрицу.")
            await self.scheduler.start(items, repeat=self.repeat_check.isChecked())
            self._update_cycle_controls(True)
            self.cycle_status.setText("Цикл запущен")
        except Exception as exc:
            self._show_error("Не удалось запустить цикл", exc)

    def pause_cycle(self) -> None:
        self.scheduler.pause()
        self.pause_cycle_button.setEnabled(False)
        self.resume_cycle_button.setEnabled(True)
        self.cycle_status.setText("Пауза — текущий эффект продолжает работать")

    def resume_cycle(self) -> None:
        self.scheduler.resume()
        self.pause_cycle_button.setEnabled(True)
        self.resume_cycle_button.setEnabled(False)
        self.cycle_status.setText("Цикл продолжается")

    @asyncSlot()
    async def stop_cycle(self) -> None:
        await self.scheduler.stop()
        self._update_cycle_controls(False)
        self.cycle_status.setText("Цикл остановлен; последний эффект оставлен активным")

    def _update_cycle_controls(self, running: bool) -> None:
        self.start_cycle_button.setEnabled(not running and self.device.is_connected)
        self.pause_cycle_button.setEnabled(running)
        self.resume_cycle_button.setEnabled(False)
        self.stop_cycle_button.setEnabled(running)
        self.repeat_check.setEnabled(not running)
        self.speed_slider.setEnabled(not running)
        self.brightness_slider.setEnabled(not running)
        self.cycle_table.setEnabled(not running)
        for button in (
            self.add_effect_button, self.remove_effect_button, self.up_button,
            self.down_button, self.save_sequence_button, self.load_sequence_button,
            self.delete_sequence_button,
        ):
            button.setEnabled(not running)
        self.sequence_combo.setEnabled(not running)
        self.image_tab.set_effects_busy(running)

    def _show_error(self, title: str, error: Exception) -> None:
        self.status_label.setText(f"Ошибка: {error}")
        QMessageBox.warning(self, title, str(error))

    def closeEvent(self, event: object) -> None:
        if self._image_upload_busy:
            QMessageBox.warning(
                self,
                "Передача кадра",
                "Дождись завершения или ошибки загрузки кадра перед закрытием приложения.",
            )
            event.ignore()
            return
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        asyncio.create_task(self._shutdown())

    async def _shutdown(self) -> None:
        try:
            await self.scheduler.stop()
            await self.device.disconnect()
        finally:
            self._allow_close = True
            self.close()
