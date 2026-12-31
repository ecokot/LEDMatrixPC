"""Async BLE service for the physically validated C2 LED-version-6 device."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from ledmatrixpc.protocol.c2 import build_effect_packet, segment_payload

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
    effect_id: int | None
    speed: int | None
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
        effect_id=body[8] if mode == 0x67 else None,
        speed=body[9] if mode == 0x67 else None,
        led_count=int.from_bytes(body[17:19], "big"),
    )


def advertised_product(advertisement_data: object) -> int | None:
    service_data = getattr(advertisement_data, "service_data", {})
    for service_uuid, data in service_data.items():
        if str(service_uuid).lower().startswith("00005a") and len(data) >= 10:
            return int.from_bytes(data[8:10], "big")
    return None


class C2Device:
    """One BLE connection; no flash/frame upload methods are exposed here."""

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
        if "write-without-response" not in write_char.properties or "notify" not in notify_char.properties:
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

    async def _wait_state(self, timeout: float = 6.0, *, expected_effect: int | None = None, expected_speed: int | None = None) -> DeviceState:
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
