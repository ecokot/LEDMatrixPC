"""Read-only BLE inspection utility for the LEDMatrixPC Stage 0 investigation.

The utility scans for BLE devices, connects to the selected device, lists GATT
services/characteristics and listens for notifications. By default it does not
write commands. The explicit --query-state option sends one documented state
query; it does not change the light state.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone

from bleak import BleakClient, BleakScanner

WRITE_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"
SERVICE_UUID = "0000ffff-0000-1000-8000-00805f9b34fb"
DEFAULT_ADDRESS = "08:65:F0:1B:08:C3"


def emit(event: str, **fields: object) -> None:
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **fields,
    }
    print(json.dumps(record, ensure_ascii=False, default=str))


def build_transport_packet(payload: bytes, sequence: int = 1, cmd_id: int = 0x0A) -> bytes:
    """Wrap one short command in the documented BLE transport v0 header."""
    if len(payload) > 254:
        raise ValueError("Payload is too long for a single transport v0 packet.")
    length = len(payload)
    return bytes(
        (
            0x00,
            sequence & 0xFF,
            0x80,
            0x00,
            (length >> 8) & 0xFF,
            length & 0xFF,
            (length + 1) & 0xFF,
            cmd_id & 0xFF,
        )
    ) + payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan and inspect the Surplife BLE device; state queries are opt-in."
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
        "--query-state",
        action="store_true",
        help=(
            "Send one EA 81 8A 8B state query to ff01 after subscribing to "
            "notifications. This does not change power, colour or effects."
        ),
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
                "service_data": {
                    str(key).lower(): value.hex(" ")
                    for key, value in advertisement.service_data.items()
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
            service_data=item["service_data"],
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
        emit(
            "connected",
            address=device.address,
            is_connected=client.is_connected,
            backend_id=getattr(client, "backend_id", None),
            mtu_size=getattr(client, "mtu_size", None),
        )

        services = client.services
        found_write = False
        found_notify = False
        notify_characteristics = []
        write_characteristic = None

        for service in services:
            emit(
                "gatt_service",
                uuid=service.uuid,
                description=service.description,
            )
            for characteristic in service.characteristics:
                uuid = characteristic.uuid.lower()
                found_write = found_write or uuid == WRITE_UUID
                if uuid == WRITE_UUID:
                    write_characteristic = characteristic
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
                    max_write_without_response_size=(
                        getattr(characteristic, "max_write_without_response_size", None)
                        if "write-without-response" in characteristic.properties
                        else None
                    ),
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

            if args.query_state:
                if write_characteristic is None:
                    emit(
                        "state_query_skipped",
                        reason="expected_write_characteristic_not_found",
                        uuid=WRITE_UUID,
                    )
                    return 3
                query_payload = bytes.fromhex("EA 81 8A 8B")
                packet = build_transport_packet(query_payload, sequence=1, cmd_id=0x0A)
                emit(
                    "state_query_sending",
                    characteristic_uuid=WRITE_UUID,
                    payload=query_payload.hex(" "),
                    packet=packet.hex(" "),
                    response=False,
                )
                await client.write_gatt_char(write_characteristic, packet, response=False)
                emit("state_query_sent", characteristic_uuid=WRITE_UUID)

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
