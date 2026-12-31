"""Read-only BLE inspection utility for the LEDMatrixPC Stage 0 investigation.

The utility scans for BLE devices, connects to the selected device, lists GATT
services/characteristics and optionally listens for notifications. It does not
write commands or change device settings.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone

from bleak import BleakClient, BleakScanner

WRITE_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"
SERVICE_UUID = "0000f000-0000-1000-8000-00805f9b34fb"
DEFAULT_ADDRESS = "08:65:F0:1B:08:C3"


def emit(event: str, **fields: object) -> None:
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **fields,
    }
    print(json.dumps(record, ensure_ascii=False, default=str))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan and inspect the Surplife BLE device without writing to it."
    )
    parser.add_argument(
        "--address",
        default=DEFAULT_ADDRESS,
        help=f"BLE address to select (default: {DEFAULT_ADDRESS}).",
    )
    parser.add_argument(
        "--any",
        action="store_true",
        help="Do not select/connect; only list nearby BLE advertisements.",
    )
    parser.add_argument("--scan-seconds", type=float, default=8.0)
    parser.add_argument(
        "--listen-seconds",
        type=float,
        default=8.0,
        help="Seconds to listen for notifications after subscribing (default: 8).",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Connect and enumerate GATT, but do not subscribe to notifications.",
    )
    return parser.parse_args()


async def main() -> int:
    args = parse_args()
    emit(
        "scan_started",
        duration_seconds=args.scan_seconds,
        expected_service_uuid=SERVICE_UUID,
        expected_write_uuid=WRITE_UUID,
        expected_notify_uuid=NOTIFY_UUID,
    )

    discovered = await BleakScanner.discover(
        timeout=args.scan_seconds,
        return_adv=True,
    )

    devices = []
    for device, advertisement in discovered.values():
        services = sorted(str(value).lower() for value in (advertisement.service_uuids or []))
        devices.append(
            {
                "device": device,
                "address": device.address,
                "name": device.name or advertisement.local_name or "",
                "rssi": advertisement.rssi,
                "service_uuids": services,
                "manufacturer_data": {
                    str(key): value.hex(" ")
                    for key, value in advertisement.manufacturer_data.items()
                },
            }
        )

    devices.sort(key=lambda item: (item["name"].lower(), item["address"].lower()))
    for item in devices:
        emit(
            "device_found",
            address=item["address"],
            name=item["name"],
            rssi=item["rssi"],
            service_uuids=item["service_uuids"],
            manufacturer_data=item["manufacturer_data"],
        )

    if args.any:
        emit("scan_completed", device_count=len(devices))
        return 0

    target = args.address.strip().lower()
    matches = [item for item in devices if item["address"].lower() == target]
    if not matches:
        emit(
            "target_not_found",
            requested_address=args.address,
            discovered_count=len(devices),
            hint="Run again with --any and use the address reported by Windows.",
        )
        return 2

    device = matches[0]["device"]
    emit("connecting", address=device.address, name=device.name)
    async with BleakClient(device, timeout=20.0) as client:
        emit("connected", address=device.address, is_connected=client.is_connected)

        services = client.services
        found_write = False
        found_notify = False
        notify_characteristics = []

        for service in services:
            emit(
                "gatt_service",
                uuid=service.uuid,
                description=service.description,
            )
            for characteristic in service.characteristics:
                uuid = characteristic.uuid.lower()
                found_write = found_write or uuid == WRITE_UUID
                found_notify = found_notify or uuid == NOTIFY_UUID
                if "notify" in characteristic.properties:
                    notify_characteristics.append(characteristic)

                emit(
                    "gatt_characteristic",
                    service_uuid=service.uuid,
                    uuid=characteristic.uuid,
                    description=characteristic.description,
                    properties=characteristic.properties,
                    handle=characteristic.handle,
                    is_expected_write=uuid == WRITE_UUID,
                    is_expected_notify=uuid == NOTIFY_UUID,
                )
                for descriptor in characteristic.descriptors:
                    emit(
                        "gatt_descriptor",
                        characteristic_uuid=characteristic.uuid,
                        uuid=descriptor.uuid,
                        handle=descriptor.handle,
                    )

        emit(
            "gatt_summary",
            expected_write_characteristic_found=found_write,
            expected_notify_characteristic_found=found_notify,
            notify_characteristic_count=len(notify_characteristics),
        )

        if not args.no_notify and notify_characteristics:
            subscribed = []

            for characteristic in notify_characteristics:
                characteristic_uuid = characteristic.uuid.lower()

                def on_notification(
                    sender: object,
                    data: bytearray,
                    *,
                    notify_uuid: str = characteristic_uuid,
                ) -> None:
                    emit(
                        "notification",
                        characteristic_uuid=notify_uuid,
                        sender=str(sender),
                        length=len(data),
                        hex=data.hex(" "),
                    )

                try:
                    await client.start_notify(characteristic, on_notification)
                except Exception as exc:
                    emit(
                        "notification_subscription_failed",
                        uuid=characteristic_uuid,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                else:
                    subscribed.append(characteristic)
                    emit(
                        "notification_subscription_started",
                        uuid=characteristic_uuid,
                    )

            if subscribed:
                await asyncio.sleep(max(0.0, args.listen_seconds))

            for characteristic in subscribed:
                try:
                    await client.stop_notify(characteristic)
                finally:
                    emit(
                        "notification_subscription_stopped",
                        uuid=characteristic.uuid.lower(),
                    )
        elif not args.no_notify:
            emit(
                "notification_subscription_skipped",
                reason="no_notify_characteristics_found",
            )

        emit("inspection_completed", address=device.address, is_connected=client.is_connected)

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        emit("interrupted")
        raise SystemExit(130)
    except Exception as exc:  # Keep the diagnostic failure visible in captured output.
        emit("fatal_error", error_type=type(exc).__name__, error=str(exc))
        raise SystemExit(1)
