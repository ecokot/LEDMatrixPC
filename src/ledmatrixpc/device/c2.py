"""Async BLE service for the physically validated C2 LED-version-6 device."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from ledmatrixpc.protocol.c2 import (
    UploadAck, build_effect_packet, build_upload, parse_upload_ack, play_payload, segment_payload,
)

SERVICE_UUID = "0000ffff-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"
TARGET_ADDRESS = "08:65:F0:1B:08:C3"
TARGET_NAME = "IOTBT8C3"
PRODUCT_ID = 0x00C2
EXPECTED_LED_VERSION = 6
EXPECTED_LED_COUNT = 400
DEFAULT_MAX_LEN = 182


@dataclass(frozen=True, slots=True)
class DeviceState:
    product_id: int
    led_version: int
    power: int
    mode: int
    play_mode: int
    effect_id: int | None
    speed: int
    led_count: int


def parse_state(packet: bytes) -> DeviceState | None:
    body = packet
    if len(packet) >= 8 and packet[2:4] == b"\x80\x00":
        body = packet[8 : 8 + max(packet[6] - 1, 0)]
    if len(body) < 19 or body[:2] != b"\xEA\x81":
        return None
    mode = body[7]
    return DeviceState(
        product_id=int.from_bytes(body[3:5], "big"),
        led_version=body[5],
        power=body[6],
        mode=mode,
        play_mode=body[8],
        effect_id=body[8] if mode == 0x67 else None,
        speed=body[9],
        led_count=int.from_bytes(body[17:19], "big"),
    )


def advertised_product(advertisement_data: object) -> int | None:
    service_data = getattr(advertisement_data, "service_data", {})
    for service_uuid, data in service_data.items():
        if str(service_uuid).lower().startswith("00005a") and len(data) >= 10:
            return int.from_bytes(data[8:10], "big")
    return None


class C2Device:
    """One BLE connection with guarded, ACK-driven one-frame flash upload."""

    def __init__(
        self,
        on_state: Callable[[DeviceState], None] | None = None,
        on_disconnect: Callable[[], None] | None = None,
    ) -> None:
        self._client: BleakClient | None = None
        self._write_characteristic = None
        self._notify_characteristic = None
        self._notifications: asyncio.Queue[bytes] = asyncio.Queue()
        self._sequence = 0
        self._on_state = on_state
        self._on_disconnect_callback = on_disconnect
        self._intentional_disconnect = False
        self.state: DeviceState | None = None
        self.device: BLEDevice | None = None

    @property
    def is_connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    @staticmethod
    async def scan() -> list[BLEDevice]:
        discovered = await BleakScanner.discover(timeout=6.0, return_adv=True)
        devices: list[BLEDevice] = []
        for device, advertisement in discovered.values():
            name = device.name or advertisement.local_name or ""
            if name == "ISP-CF48F5":
                continue
            if name and name != TARGET_NAME:
                continue
            if device.address.lower() == TARGET_ADDRESS.lower() and advertised_product(advertisement) == PRODUCT_ID:
                devices.append(device)
        return devices

    def _next_sequence(self) -> int:
        self._sequence = (self._sequence % 254) + 1
        return self._sequence

    async def connect(self, device: BLEDevice) -> DeviceState:
        if device.address.lower() != TARGET_ADDRESS.lower():
            raise RuntimeError("Разрешено подключение только к проверенной матрице IOTBT8C3.")
        await self.disconnect()
        self.device = device
        client = BleakClient(device, timeout=20.0, disconnected_callback=self._on_disconnect)
        await client.connect()
        self._client = client
        service = next((item for item in client.services if item.uuid.lower() == SERVICE_UUID), None)
        if service is None:
            await self.disconnect()
            raise RuntimeError("Устройство не предоставляет BLE-службу FFFF.")
        write_char = next((item for item in service.characteristics if item.uuid.lower() == WRITE_UUID), None)
        notify_char = next((item for item in service.characteristics if item.uuid.lower() == NOTIFY_UUID), None)
        if write_char is None or notify_char is None:
            await self.disconnect()
            raise RuntimeError("Не найдены характеристики FF01/FF02.")
        if (
            "write-without-response" not in write_char.properties
            or "write" not in write_char.properties
            or "notify" not in notify_char.properties
        ):
            await self.disconnect()
            raise RuntimeError("Характеристики FF01/FF02 не поддерживают нужные операции.")
        self._write_characteristic = write_char
        self._notify_characteristic = notify_char
        await client.start_notify(notify_char, self._notification_received)
        state = await self.query_state()
        if (state.product_id, state.led_version, state.led_count) != (PRODUCT_ID, EXPECTED_LED_VERSION, EXPECTED_LED_COUNT):
            await self.disconnect()
            raise RuntimeError(
                "Неподдерживаемый профиль: "
                f"product=0x{state.product_id:04X}, LED version={state.led_version}, LEDs={state.led_count}; "
                "ожидается C2 / version 6 / 400 LED."
            )
        return state

    def _on_disconnect(self, _client: BleakClient) -> None:
        self._client = None
        self._write_characteristic = None
        self._notify_characteristic = None
        if not self._intentional_disconnect and self._on_disconnect_callback:
            self._on_disconnect_callback()

    def _notification_received(self, _sender: object, data: bytearray) -> None:
        packet = bytes(data)
        self._notifications.put_nowait(packet)
        state = parse_state(packet)
        if state is not None and state.product_id == PRODUCT_ID:
            self.state = state
            if self._on_state:
                self._on_state(state)

    async def _write(self, packet: bytes) -> None:
        if not self.is_connected or self._write_characteristic is None:
            raise RuntimeError("BLE-соединение отсутствует.")
        await self._client.write_gatt_char(self._write_characteristic, packet, response=False)

    async def _wait_state(
        self,
        timeout: float = 6.0,
        *,
        expected_mode: int | None = None,
        expected_play_mode: int | None = None,
        expected_effect: int | None = None,
        expected_speed: int | None = None,
    ) -> DeviceState:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError("Контроллер не прислал подходящее состояние EA 81.")
            packet = await asyncio.wait_for(self._notifications.get(), remaining)
            state = parse_state(packet)
            if state is None or state.product_id != PRODUCT_ID:
                continue
            self.state = state
            if expected_mode is not None and state.mode != expected_mode:
                continue
            if expected_play_mode is not None and state.play_mode != expected_play_mode:
                continue
            if expected_effect is not None and (state.mode != 0x67 or state.effect_id != expected_effect):
                continue
            if expected_speed is not None and state.speed != expected_speed:
                continue
            return state

    async def query_state(self) -> DeviceState:
        while not self._notifications.empty():
            self._notifications.get_nowait()
        packet = segment_payload(b"\xEA\x81\x8A\x8B", self._next_sequence(), max_len=DEFAULT_MAX_LEN)[0]
        await self._write(packet)
        return await self._wait_state()

    async def apply_effect(self, effect_id: int, speed: int, brightness: int) -> DeviceState:
        if not 1 <= effect_id <= 17:
            raise ValueError("Неизвестный ID эффекта.")
        if not 0 <= speed <= 100 or not 0 <= brightness <= 100:
            raise ValueError("Скорость и яркость должны быть в диапазоне 0–100.")
        while not self._notifications.empty():
            self._notifications.get_nowait()
        packet = build_effect_packet(
            effect_id, sequence=self._next_sequence(), speed=speed, brightness=brightness,
            max_len=DEFAULT_MAX_LEN,
        )[0]
        await self._write(packet)
        try:
            state = await self._wait_state(expected_effect=effect_id, expected_speed=speed)
        except TimeoutError:
            # Never resend a state-changing command; perform one read-only query.
            state = await self.query_state()
        if state.mode != 0x67 or state.effect_id != effect_id or state.speed != speed:
            raise RuntimeError(
                f"Контроллер не подтвердил эффект {effect_id} / скорость {speed}. "
                f"Получено: mode=0x{state.mode:02X}, effect={state.effect_id}, speed={state.speed}."
            )
        return state



    async def _wait_upload_ack(
        self,
        *,
        expected_step: int,
        expected_frame: int | None,
        timeout: float = 6.0,
    ) -> UploadAck:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                label = f"EA {expected_step:02X}"
                if expected_frame is not None:
                    label += f" кадр {expected_frame}"
                raise TimeoutError(f"Нет ACK для {label}; повторная отправка запрещена.")
            packet = await asyncio.wait_for(self._notifications.get(), remaining)
            ack = parse_upload_ack(packet)
            if ack is None or ack.step != expected_step:
                continue
            if expected_frame is not None and ack.frame_index != expected_frame:
                raise RuntimeError(
                    "Контроллер подтвердил другой индекс кадра: "
                    f"ожидался {expected_frame}, получен {ack.frame_index}."
                )
            if ack.status != 0:
                raise RuntimeError(
                    f"Контроллер отклонил EA {ack.step:02X}: status=0x{ack.status:02X}."
                )
            return ack

    def _check_upload_transport(self) -> None:
        if not self.is_connected or self._client is None or self._write_characteristic is None:
            raise RuntimeError("BLE-соединение отсутствует.")
        if "write" not in self._write_characteristic.properties:
            raise RuntimeError("FF01 не поддерживает write-with-response для фрагментов.")
        mtu_size = getattr(self._client, "mtu_size", None)
        if not isinstance(mtu_size, int) or mtu_size < 185:
            raise RuntimeError(
                f"MTU={mtu_size!r}; для проверенного транспорта требуется не менее 185."
            )
        write_limit = getattr(
            self._write_characteristic, "max_write_without_response_size", None
        )
        if not isinstance(write_limit, int) or write_limit < 40:
            raise RuntimeError(
                "Размер BLE write-without-response недостаточен: "
                f"{write_limit!r}, требуется не менее 40."
            )

    async def upload_static_frame(
        self,
        frame: list[tuple[int, int, int]],
        *,
        speed: int = 50,
        brightness: int = 50,
        on_progress: Callable[[str], None] | None = None,
    ) -> DeviceState:
        """Overwrite C2 flash with one frame, wait for every ACK, then play it."""
        if len(frame) != EXPECTED_LED_COUNT:
            raise ValueError(f"Ожидается ровно {EXPECTED_LED_COUNT} пикселей.")
        if not 0 <= speed <= 100 or not 0 <= brightness <= 100:
            raise ValueError("Скорость и яркость должны быть в диапазоне 0–100.")
        self._check_upload_transport()
        if on_progress:
            on_progress("Проверка текущего состояния контроллера…")
        state = await self.query_state()
        if (state.product_id, state.led_version, state.led_count) != (
            PRODUCT_ID, EXPECTED_LED_VERSION, EXPECTED_LED_COUNT
        ):
            raise RuntimeError(
                "Профиль контроллера не совпадает с C2 / LED version 6 / 400 LED."
            )
        if state.power != 0x23:
            raise RuntimeError(
                "Контроллер не находится в подтверждённом состоянии питания "
                f"0x23 (получено 0x{state.power:02X})."
            )

        for step in build_upload([frame]):
            if not self.is_connected:
                raise RuntimeError(
                    "BLE-соединение потеряно во время загрузки; передача остановлена."
                )
            while not self._notifications.empty():
                self._notifications.get_nowait()
            fragments = segment_payload(
                step.payload, self._next_sequence(), max_len=DEFAULT_MAX_LEN
            )
            use_response = len(fragments) > 1
            if on_progress:
                on_progress(
                    f"{step.name}: отправка {len(step.payload)} байт, "
                    f"фрагментов: {len(fragments)}…"
                )
            for fragment in fragments:
                if not self.is_connected:
                    raise RuntimeError(
                        "BLE-соединение потеряно; передача остановлена без повтора."
                    )
                await self._client.write_gatt_char(
                    self._write_characteristic, fragment, response=use_response
                )
            expected_step = step.payload[1]
            expected_frame = (
                int.from_bytes(step.payload[2:4], "big")
                if expected_step == 0x03 else None
            )
            await self._wait_upload_ack(
                expected_step=expected_step, expected_frame=expected_frame
            )
            if on_progress:
                on_progress(f"{step.name}: ACK получен.")

        if not self.is_connected:
            raise RuntimeError(
                "Соединение потеряно после записи flash; "
                "команда воспроизведения не отправлена."
            )
        if on_progress:
            on_progress("Загрузка подтверждена. Запуск сохранённого кадра…")
        play_packet = segment_payload(
            play_payload(mode=2, speed=speed, brightness=brightness),
            self._next_sequence(),
            max_len=DEFAULT_MAX_LEN,
        )[0]
        await self._client.write_gatt_char(
            self._write_characteristic, play_packet, response=False
        )
        return await self._wait_state(
            timeout=6.0, expected_mode=0x74, expected_play_mode=2
        )

    async def disconnect(self) -> None:
        client = self._client
        notify_char = self._notify_characteristic
        self._intentional_disconnect = True
        self._client = None
        self._write_characteristic = None
        self._notify_characteristic = None
        self.state = None
        try:
            if client and client.is_connected:
                if notify_char is not None:
                    try:
                        await client.stop_notify(notify_char)
                    except Exception:
                        pass
                await client.disconnect()
        finally:
            self._intentional_disconnect = False
