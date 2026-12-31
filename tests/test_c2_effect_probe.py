from __future__ import annotations

import unittest

from tools.c2_effect_probe import (
    confirmation_phrase,
    cycle_confirmation_phrase,
    parse_args,
    parse_state,
)


STATE = bytes.fromhex(
    "ea 81 01 00 c2 06 23 67 0a 32 f0 00 00 00 00 00 01 01 90 00 00 01 02 03 00"
)


class C2EffectProbeStateTests(unittest.TestCase):
    def test_parse_bare_effect_state(self) -> None:
        self.assertEqual(
            parse_state(STATE),
            {
                "product_id": 0x00C2,
                "led_version": 6,
                "power": 0x23,
                "mode": 0x67,
                "effect_id": 10,
                "speed": 50,
                "led_count": 400,
            },
        )

    def test_parse_transport_wrapped_effect_state(self) -> None:
        wrapped = bytes.fromhex("04 3d 80 00 00 19 1a 16") + STATE
        self.assertEqual(parse_state(wrapped), parse_state(STATE))

    def test_reject_unrelated_or_short_notifications(self) -> None:
        self.assertIsNone(parse_state(b"\x00\x01\x02"))
        self.assertIsNone(parse_state(bytes.fromhex("ea 81 01 00 c2")))


    def test_effect_id_argument_is_limited_to_documented_range(self) -> None:
        self.assertEqual(parse_args(["--effect-id", "1"]).effect_id, 1)
        self.assertEqual(parse_args(["--effect-id", "17"]).effect_id, 17)
        with self.assertRaises(SystemExit):
            parse_args(["--effect-id", "18"])

    def test_confirmation_phrase_is_bound_to_selected_effect(self) -> None:
        self.assertEqual(confirmation_phrase(1), "RUN C2 EFFECT 1")
        self.assertEqual(confirmation_phrase(10), "RUN C2 EFFECT 10")

    def test_cycle_arguments_and_confirmation(self) -> None:
        args = parse_args(["--cycle-effects", "--seconds-per-effect", "30"])
        self.assertTrue(args.cycle_effects)
        self.assertEqual(args.seconds_per_effect, 30)
        self.assertEqual(
            cycle_confirmation_phrase(30),
            "RUN C2 EFFECT CYCLE 1-17 30S",
        )

if __name__ == "__main__":
    unittest.main()
