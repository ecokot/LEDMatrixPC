from __future__ import annotations

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tools import c2_upload_probe


class C2ProbeGuardTests(unittest.TestCase):
    def test_missing_flash_flags_refuses_before_ble(self) -> None:
        with (
            patch.object(sys, "argv", ["c2_upload_probe.py"]),
            patch.object(c2_upload_probe, "run_probe", new_callable=AsyncMock) as run_probe,
        ):
            result = asyncio.run(c2_upload_probe.main())
        self.assertEqual(result, 11)
        run_probe.assert_not_awaited()

    def test_dry_run_does_not_start_ble(self) -> None:
        with (
            patch.object(sys, "argv", ["c2_upload_probe.py", "--dry-run"]),
            patch.object(c2_upload_probe, "run_probe", new_callable=AsyncMock) as run_probe,
        ):
            result = asyncio.run(c2_upload_probe.main())
        self.assertEqual(result, 0)
        run_probe.assert_not_awaited()

    def test_user_device_state_frame(self) -> None:
        body = bytes.fromhex(
            "ea 81 01 00 c2 06 23 66 01 32 f0 00 00 00 00 00 "
            "01 01 90 00 04 01 02 03 00"
        )
        state = c2_upload_probe.parse_state(body)
        self.assertEqual(
            state,
            {
                "product_id": 0x00C2,
                "led_version": 6,
                "power": 0x23,
                "mode": 0x66,
                "play_mode": 0x01,
                "speed": 0x32,
                "led_count": 400,
            },
        )

    def test_wrapped_user_state_frame(self) -> None:
        body = bytes.fromhex(
            "ea 81 01 00 c2 06 23 66 01 32 f0 00 00 00 00 00 "
            "01 01 90 00 04 01 02 03 00"
        )
        packet = bytes.fromhex("04 9d 80 00 00 19 1a 15") + body
        self.assertEqual(c2_upload_probe.parse_state(packet)["product_id"], 0x00C2)

    def test_advertisement_product_id(self) -> None:
        advertisement = SimpleNamespace(
            service_data={
                "00005a02-0000-1000-8000-00805f9b34fb": bytes.fromhex(
                    "80 08 08 65 f0 1b 08 c3 00 c2 1d 06 01 05"
                )
            }
        )
        self.assertEqual(
            c2_upload_probe.advertised_product(advertisement),
            ("00005a02-0000-1000-8000-00805f9b34fb", 0x00C2),
        )


if __name__ == "__main__":
    unittest.main()
