"""Guarded one-command probe for a built-in effect on the user's IOTBT C2 curtain.

This probe performs one read-only state query, verifies the exact target and C2/400-LED
state, then sends exactly one E0 02 effect command (one selected ID 1-17, speed 50,
brightness 50). It never loops over IDs or retries a command.
It never sends power/color commands, EA 01..04 uploads, or writes to FE00/FF11.

Actual execution requires --allow-state-change and an exact interactive confirmation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from bleak import BleakClient, BleakScanner

try:
    from .c2_protocol import build_effect_packet, segment_payload
except ImportError:  # Running this file directly from tools/ on Windows.
    from c2_protocol import build_effect_packet, segment_payload

SERVICE_UUID = "0000ffff-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"
TARGET_ADDRESS = "08:65:F0:1B:08:C3"
TARGET_NAME = "IOTBT8C3"
PRODUCT_ID = 0x00C2
EXPECTED_LED_COUNT = 400
DEFAULT_EFFECT_ID = 10
EFFECT_SPEED = 50
EFFECT_BRIGHTNESS = 50
MIN_EFFECT_ID = 1
MAX_EFFECT_ID = 17
DEFAULT_MAX_LEN = 182


def confirmation_phrase(effect_id: int) -> str:
    return f"RUN C2 EFFECT {effect_id}"


def emit(event: str, **fields: Any) -> None:
    print(
        json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": event,
                **fields,
            },
            ensure_ascii=False,
            default=str,
        )
    )


def unwrap_notification(packet: bytes) -> bytes:
    if len(packet) >= 8 and packet[2:4] == b"\x80\x00":
        length = max(packet[6] - 1, 0)
        return packet[8 : 8 + length]
    return packet


def parse_state(packet: bytes) -> dict[str, int] | None:
    body = unwrap_notification(packet)
    if len(body) < 19 or body[:2] != b"\xEA\x81":
        return None
    return {
        "product_id": int.from_bytes(body[3:5], "big"),
        "led_version": body[5],
        "power": body[6],
        "mode": body[7],
        "effect_id": body[8] if body[7] == 0x67 else -1,
        "speed": body[9] if body[7] == 0x67 else -1,
        "led_count": int.from_bytes(body[17:19], "big"),
    }


def advertised_product(advertisement: Any) -> tuple[str, int] | None:
    for service_uuid, data in advertisement.service_data.items():
        uuid = str(service_uuid).lower()
        if uuid.startswith("00005a") and len(data) >= 10:
            product_id = int.from_bytes(data[8:10], "big")
            if product_id == PRODUCT_ID:
                return uuid, product_id
    return None


async def wait_for_state(
    notifications: asyncio.Queue[bytes],
    *,
    timeout: float,
    expected_mode: int | None = None,
    expected_effect: int | None = None,
    expected_speed: int | None = None,
) -> dict[str, int]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError("timed out waiting for an EA 81 state notification")
        packet = await asyncio.wait_for(notifications.get(), remaining)
        state = parse_state(packet)
        if state is None or state["product_id"] != PRODUCT_ID:
            continue
        if expected_mode is not None and state["mode"] != expected_mode:
            continue
        if expected_effect is not None and state["effect_id"] != expected_effect:
            continue
        if expected_speed is not None and state["speed"] != expected_speed:
            continue
        emit("state_notification", raw=packet.hex(" "), state=state)
        return state


def dry_run(effect_id: int = DEFAULT_EFFECT_ID) -> int:
    query = segment_payload(b"\xEA\x81\x8A\x8B", 1, max_len=DEFAULT_MAX_LEN)[0]
    effect = build_effect_packet(
        effect_id,
        sequence=2,
        speed=EFFECT_SPEED,
        brightness=EFFECT_BRIGHTNESS,
        max_len=DEFAULT_MAX_LEN,
    )[0]
    emit(
        "dry_run",
        target_address=TARGET_ADDRESS,
        target_name=TARGET_NAME,
        service_uuid=SERVICE_UUID,
        write_uuid=WRITE_UUID,
        notify_uuid=NOTIFY_UUID,
        state_query_packet=query.hex(" "),
        effect_packet=effect.hex(" "),
        effect_id=effect_id,
        speed=EFFECT_SPEED,
        brightness=EFFECT_BRIGHTNESS,
        ble_io=False,
        flash_write=False,
    )
    return 0


async def run_probe(effect_id: int = DEFAULT_EFFECT_ID) -> int:
    target = TARGET_ADDRESS.lower()
    emit("scan_started", target_address=target)
    discovered = await BleakScanner.discover(timeout=8.0, return_adv=True)
    matches = [
        (device, advertisement)
        for device, advertisement in discovered.values()
        if device.address.lower() == target
    ]
    if not matches:
        emit("refused", reason="exact_target_address_not_found", writes_performed=False)
        return 2

    device, advertisement = matches[0]
    product = advertised_product(advertisement)
    if product is None:
        emit("refused", reason="advertising_does_not_confirm_product_0xC2", writes_performed=False)
        return 3
    name = device.name or advertisement.local_name or ""
    if name and name != TARGET_NAME:
        emit("refused", reason="unexpected_device_name", observed_name=name, writes_performed=False)
        return 4

    notifications: asyncio.Queue[bytes] = asyncio.Queue()
    async with BleakClient(device, timeout=20.0) as client:
        write_characteristic = None
        notify_characteristic = None
        service_found = False
        for service in client.services:
            if service.uuid.lower() != SERVICE_UUID:
                continue
            service_found = True
            for characteristic in service.characteristics:
                uuid = characteristic.uuid.lower()
                if uuid == WRITE_UUID:
                    write_characteristic = characteristic
                elif uuid == NOTIFY_UUID:
                    notify_characteristic = characteristic

        if not service_found or write_characteristic is None or notify_characteristic is None:
            emit("refused", reason="expected_FFFF_FF01_FF02_profile_not_found", writes_performed=False)
            return 5
        if "write-without-response" not in write_characteristic.properties:
            emit("refused", reason="FF01_write_without_response_not_supported", writes_performed=False)
            return 6
        if "notify" not in notify_characteristic.properties:
            emit("refused", reason="FF02_notifications_not_supported", writes_performed=False)
            return 7

        def on_notification(sender: object, data: bytearray) -> None:
            packet = bytes(data)
            emit("notification", sender=str(sender), length=len(packet), hex=packet.hex(" "))
            notifications.put_nowait(packet)

        await client.start_notify(notify_characteristic, on_notification)
        try:
            query = segment_payload(b"\xEA\x81\x8A\x8B", 1, max_len=DEFAULT_MAX_LEN)[0]
            emit("read_only_state_query", packet=query.hex(" "), writes_state=False)
            await client.write_gatt_char(write_characteristic, query, response=False)
            state = await wait_for_state(notifications, timeout=6.0)
            if state["led_count"] != EXPECTED_LED_COUNT or state["power"] != 0x23:
                emit(
                    "refused",
                    reason="state_must_confirm_powered_on_400_LED_C2",
                    state=state,
                    effect_command_sent=False,
                )
                return 8
            if (
                state["mode"] == 0x67
                and state["effect_id"] == effect_id
                and state["speed"] == EFFECT_SPEED
            ):
                emit(
                    "refused",
                    reason="requested_effect_and_speed_are_already_active",
                    state=state,
                    effect_command_sent=False,
                )
                return 9

            # Drop any queued pre-command state so only a new notification can confirm the effect.
            while not notifications.empty():
                notifications.get_nowait()

            effect = build_effect_packet(
                effect_id,
                sequence=2,
                speed=EFFECT_SPEED,
                brightness=EFFECT_BRIGHTNESS,
                max_len=DEFAULT_MAX_LEN,
            )[0]
            emit(
                "effect_command_sending",
                packet=effect.hex(" "),
                effect_id=effect_id,
                speed=EFFECT_SPEED,
                brightness=EFFECT_BRIGHTNESS,
                flash_write=False,
                retry=False,
            )
            await client.write_gatt_char(write_characteristic, effect, response=False)
            confirmed = await wait_for_state(
                notifications,
                timeout=6.0,
                expected_mode=0x67,
                expected_effect=effect_id,
                expected_speed=EFFECT_SPEED,
            )
            emit(
                "effect_state_confirmed",
                state=confirmed,
                brightness_readback_available=False,
                flash_write=False,
            )
            return 0
        finally:
            await client.stop_notify(notify_characteristic)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="One guarded built-in effect test on the exact IOTBT C2 device."
    )
    parser.add_argument("--dry-run", action="store_true", help="print packets without BLE I/O")
    parser.add_argument(
        "--effect-id",
        type=int,
        choices=range(MIN_EFFECT_ID, MAX_EFFECT_ID + 1),
        default=DEFAULT_EFFECT_ID,
        help="one documented effect ID (1-17); no automatic iteration",
    )
    parser.add_argument(
        "--allow-state-change",
        action="store_true",
        help="allow one built-in effect command after interactive confirmation",
    )
    return parser.parse_args(argv)


async def main() -> int:
    args = parse_args()
    if args.dry_run:
        return dry_run(args.effect_id)
    if not args.allow_state_change:
        emit(
            "refused",
            reason="--allow-state-change_required",
            writes_performed=False,
        )
        return 10

    print(
        "\nThis test changes the visible effect on the exact C2 matrix.\n"
        f"It sends one built-in effect command (ID {args.effect_id}, speed 50, brightness 50).\n"
        "It does not send power/color commands and does not write frames to flash.\n"
        "It uses only FFFF/FF01 and FFFF/FF02.\n"
    )
    expected_confirmation = confirmation_phrase(args.effect_id)
    confirmation = input(f'Type exactly "{expected_confirmation}" to continue: ')
    if confirmation != expected_confirmation:
        emit("cancelled", writes_performed=False)
        return 11
    return await run_probe(args.effect_id)


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        emit("interrupted", note="No automatic retry is attempted.")
        raise SystemExit(130)
    except Exception as exc:
        emit(
            "fatal_error",
            error_type=type(exc).__name__,
            error=str(exc),
            note="No automatic retry is attempted.",
        )
        raise SystemExit(1)
