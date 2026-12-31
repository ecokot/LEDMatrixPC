"""Guarded one-frame upload probe for the IOTBT product 0xC2 curtain.

This is an experimental Stage 0 tool, not the production BLE transport.
It only targets the configured address, verifies product 0xC2 and 400 LEDs,
writes one deterministic test frame to FF01, waits for each EA 01..04 ACK,
then holds frame 1 with E2 09 mode 2.

It never writes to FE00/FF11. A flash write can replace the animation stored
on the device and cannot be rolled back by this tool. Actual execution requires
both explicit CLI flags and an interactive confirmation phrase.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from bleak import BleakClient, BleakScanner

try:
    from .c2_protocol import (
        DEFAULT_MAX_LEN,
        build_upload,
        make_test_pattern,
        parse_upload_ack,
        play_payload,
        segment_payload,
    )
except ImportError:  # Running this file directly from tools/ on Windows.
    from c2_protocol import (
        DEFAULT_MAX_LEN,
        build_upload,
        make_test_pattern,
        parse_upload_ack,
        play_payload,
        segment_payload,
    )

SERVICE_UUID = "0000ffff-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"
DEFAULT_ADDRESS = "08:65:F0:1B:08:C3"
PRODUCT_ID = 0x00C2
EXPECTED_LED_COUNT = 400
CONFIRMATION = "UPLOAD ONE FRAME TO C2"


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
        "play_mode": body[8],
        "speed": body[9],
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
    expected_play_mode: int | None = None,
) -> dict[str, int]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError("timed out waiting for an EA 81 state notification")
        packet = await asyncio.wait_for(notifications.get(), remaining)
        state = parse_state(packet)
        if state is None:
            continue
        if state["product_id"] != PRODUCT_ID:
            continue
        if expected_mode is not None and state["mode"] != expected_mode:
            continue
        if expected_play_mode is not None and state["play_mode"] != expected_play_mode:
            continue
        emit("state_notification", raw=packet.hex(" "), state=state)
        return state


async def wait_for_ack(
    notifications: asyncio.Queue[bytes],
    *,
    expected_step: int,
    expected_frame: int | None,
    timeout: float,
) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError(
                f"no acknowledgement for EA {expected_step:02X}"
                + (f" frame {expected_frame}" if expected_frame is not None else "")
            )
        packet = await asyncio.wait_for(notifications.get(), remaining)
        ack = parse_upload_ack(packet)
        if ack is None or ack.step != expected_step:
            continue
        if expected_frame is not None and ack.frame_index != expected_frame:
            raise RuntimeError(
                f"EA 03 acknowledgement index mismatch: expected {expected_frame}, "
                f"received {ack.frame_index}"
            )
        emit(
            "upload_ack",
            raw=packet.hex(" "),
            step=ack.step,
            frame_index=ack.frame_index,
            status=ack.status,
        )
        if ack.status != 0:
            raise RuntimeError(
                f"device rejected EA {ack.step:02X} with status 0x{ack.status:02X}"
            )
        return


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Guarded one-frame flash-write probe for an IOTBT 0xC2 curtain."
    )
    parser.add_argument("--address", default=DEFAULT_ADDRESS)
    parser.add_argument("--ack-timeout", type=float, default=6.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--allow-flash-write",
        action="store_true",
        help="Explicitly allow replacing the animation stored in device flash.",
    )
    parser.add_argument(
        "--play-test-pattern",
        action="store_true",
        help="Explicitly play the uploaded one-frame test pattern.",
    )
    return parser.parse_args()


def dry_run() -> int:
    steps = build_upload([make_test_pattern()])
    content_fragments = segment_payload(steps[2].payload, 4, max_len=DEFAULT_MAX_LEN)
    emit(
        "dry_run_only",
        writes_performed=False,
        frame_count=1,
        step_sizes=[{"name": step.name, "payload_bytes": len(step.payload)} for step in steps],
        compressed_frame_bytes=len(steps[2].payload) - 4,
        expected_transport_max_len=DEFAULT_MAX_LEN,
        content_fragment_count=len(content_fragments),
        content_fragment_lengths=[len(fragment) for fragment in content_fragments],
        play_payload=play_payload(mode=2, speed=50, brightness=50).hex(" "),
        test_pattern="multicolour mosaic; red/green/blue/white corner markers; yellow centre",
        note="No BLE scan, connection or write was performed.",
    )
    return 0


async def run_probe(address: str, ack_timeout: float) -> int:
    target = address.strip().lower()
    emit("scan_started", target_address=target)
    discovered = await BleakScanner.discover(timeout=8.0, return_adv=True)
    matches = [
        (device, advertisement)
        for device, advertisement in discovered.values()
        if device.address.lower() == target
    ]
    if not matches:
        emit("target_not_found", address=target)
        return 2

    device, advertisement = matches[0]
    product = advertised_product(advertisement)
    if product is None:
        emit(
            "refused",
            reason="advertising_service_data_does_not_confirm_product_0xC2",
            service_data={
                str(key): value.hex(" ")
                for key, value in advertisement.service_data.items()
            },
        )
        return 3

    emit(
        "target_verified_from_advertising",
        address=device.address,
        name=device.name or advertisement.local_name,
        service_uuid=product[0],
        product_id=f"0x{product[1]:04X}",
        service_data=advertisement.service_data,
    )

    notifications: asyncio.Queue[bytes] = asyncio.Queue()
    async with BleakClient(device, timeout=20.0) as client:
        emit(
            "connected",
            address=device.address,
            backend_id=getattr(client, "backend_id", None),
            mtu_size=getattr(client, "mtu_size", None),
        )
        write_characteristic = None
        notify_characteristic = None
        write_service_found = False

        for service in client.services:
            if service.uuid.lower() != SERVICE_UUID:
                continue
            write_service_found = True
            for characteristic in service.characteristics:
                uuid = characteristic.uuid.lower()
                if uuid == WRITE_UUID:
                    write_characteristic = characteristic
                elif uuid == NOTIFY_UUID:
                    notify_characteristic = characteristic

        if not write_service_found or write_characteristic is None or notify_characteristic is None:
            emit("refused", reason="expected_FFFF_FF01_FF02_profile_not_found")
            return 4
        if "write" not in write_characteristic.properties:
            emit("refused", reason="FF01_does_not_support_write_request")
            return 5
        if "notify" not in notify_characteristic.properties:
            emit("refused", reason="FF02_does_not_support_notifications")
            return 6

        mtu_size = getattr(client, "mtu_size", None)
        if not isinstance(mtu_size, int) or mtu_size < DEFAULT_MAX_LEN + 3:
            emit(
                "refused",
                reason="negotiated_MTU_below_C2_tested_185_bytes",
                mtu_size=mtu_size,
                minimum_mtu=DEFAULT_MAX_LEN + 3,
            )
            return 7

        no_response_limit = getattr(
            write_characteristic, "max_write_without_response_size", None
        )
        if "write-without-response" not in write_characteristic.properties:
            emit("refused", reason="FF01_write_without_response_not_available")
            return 8
        if not isinstance(no_response_limit, int) or no_response_limit < 40:
            emit(
                "refused",
                reason="FF01_write_without_response_limit_too_small",
                max_write_without_response_size=no_response_limit,
            )
            return 9

        emit(
            "transport_profile",
            mtu_size=mtu_size,
            max_write_without_response_size=no_response_limit,
            segment_max_len=DEFAULT_MAX_LEN,
            write_uuid=WRITE_UUID,
            notify_uuid=NOTIFY_UUID,
        )

        def on_notification(sender: object, data: bytearray) -> None:
            packet = bytes(data)
            emit("notification", sender=str(sender), length=len(packet), hex=packet.hex(" "))
            notifications.put_nowait(packet)

        await client.start_notify(notify_characteristic, on_notification)
        try:
            # Read-only state query before any flash write.
            query = segment_payload(b"\xEA\x81\x8A\x8B", 1, max_len=DEFAULT_MAX_LEN)[0]
            emit("state_query_sending", packet=query.hex(" "), response=False)
            await client.write_gatt_char(write_characteristic, query, response=False)
            state = await wait_for_state(notifications, timeout=5.0)
            if state["led_count"] != EXPECTED_LED_COUNT or state["power"] != 0x23:
                emit(
                    "refused",
                    reason="state_does_not_match_powered_on_400_LED_C2",
                    state=state,
                )
                return 10

            steps = build_upload([make_test_pattern()])
            sequence = 1
            for step in steps:
                sequence = (sequence + 1) & 0xFF
                fragments = segment_payload(
                    step.payload, sequence, max_len=DEFAULT_MAX_LEN
                )
                use_response = len(fragments) > 1
                emit(
                    "upload_step_sending",
                    name=step.name,
                    sequence=sequence,
                    payload_bytes=len(step.payload),
                    fragment_count=len(fragments),
                    gatt_response=use_response,
                )
                for index, fragment in enumerate(fragments, 1):
                    emit(
                        "upload_fragment_sending",
                        step=step.name,
                        fragment_index=index,
                        fragment_count=len(fragments),
                        length=len(fragment),
                        hex=fragment.hex(" "),
                    )
                    await client.write_gatt_char(
                        write_characteristic,
                        fragment,
                        response=use_response,
                    )

                expected_step = step.payload[1]
                expected_frame = (
                    int.from_bytes(step.payload[2:4], "big")
                    if expected_step == 0x03
                    else None
                )
                await wait_for_ack(
                    notifications,
                    expected_step=expected_step,
                    expected_frame=expected_frame,
                    timeout=ack_timeout,
                )

            # The upload is now stored in flash. This command holds frame 1.
            sequence = (sequence + 1) & 0xFF
            play = segment_payload(
                play_payload(mode=2, speed=50, brightness=50),
                sequence,
                max_len=DEFAULT_MAX_LEN,
            )[0]
            emit("play_command_sending", packet=play.hex(" "), response=False)
            await client.write_gatt_char(write_characteristic, play, response=False)
            state = await wait_for_state(
                notifications,
                timeout=5.0,
                expected_mode=0x74,
                expected_play_mode=2,
            )
            emit(
                "probe_completed",
                success=True,
                frame_count=1,
                state=state,
                note="The one-frame test pattern is stored in device flash.",
            )
            return 0
        finally:
            await client.stop_notify(notify_characteristic)


async def main() -> int:
    args = parse_args()
    if args.ack_timeout <= 0:
        emit("refused", reason="ack_timeout_must_be_positive", writes_performed=False)
        return 13
    if args.dry_run:
        return dry_run()
    if not args.allow_flash_write or not args.play_test_pattern:
        emit(
            "refused",
            reason="both_--allow-flash-write_and_--play-test-pattern_are_required",
            writes_performed=False,
        )
        return 11
    print(
        "\nWARNING: this probe uploads one 20x20 frame to persistent device flash.\n"
        "It may replace the animation currently stored on the curtain.\n"
        "The old flash contents cannot be backed up or restored by this tool.\n"
        "No writes are sent to the OTA characteristic.\n"
    )
    confirmation = input(f'Type exactly "{CONFIRMATION}" to continue: ')
    if confirmation != CONFIRMATION:
        emit("cancelled", writes_performed=False)
        return 12
    return await run_probe(args.address, args.ack_timeout)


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
            note="The probe never retries flash writes automatically.",
        )
        raise SystemExit(1)
