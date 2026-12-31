from __future__ import annotations

import unittest

from tools.c2_protocol import (
    GRID,
    UploadAck,
    build_upload,
    build_effect_packet,
    effect_payload,
    frame_blob,
    image_to_frame,
    lz4_compress,
    lz4_decompress,
    make_test_pattern,
    parse_upload_ack,
    play_payload,
    rgb_to_hsv16,
    segment_payload,
    upload_address,
    upload_header,
)


class C2PixelTests(unittest.TestCase):
    def test_primary_color_vectors(self) -> None:
        self.assertEqual(rgb_to_hsv16(255, 0, 0), 0x01FF)
        self.assertEqual(rgb_to_hsv16(0, 255, 0), 0x51FF)
        self.assertEqual(rgb_to_hsv16(0, 0, 255), 0xA1FF)
        self.assertEqual(rgb_to_hsv16(0, 0, 0), 0x0000)

    def test_column_major_mapping(self) -> None:
        pixels = [(0, 0, 0)] * (GRID * GRID)
        pixels[3 * GRID + 2] = (255, 0, 0)  # row-major image coordinate x=2, y=3
        left = image_to_frame(pixels)
        self.assertEqual(left[2 * GRID + 3], (255, 0, 0))
        right = image_to_frame(pixels, controller_side="right")
        self.assertEqual(right[(GRID - 1 - 2) * GRID + 3], (255, 0, 0))
        flipped = image_to_frame(pixels, flip=True)
        self.assertEqual(flipped[2 * GRID + (GRID - 1 - 3)], (255, 0, 0))

    def test_frame_is_800_bytes(self) -> None:
        frame = [(255, 0, 0)] * (GRID * GRID)
        blob = frame_blob(frame)
        self.assertEqual(len(blob), 800)
        self.assertEqual(blob[:2], bytes.fromhex("01 ff"))
        self.assertEqual(blob[-2:], bytes.fromhex("01 ff"))


class C2Lz4Tests(unittest.TestCase):
    def test_hardware_red_frame_golden_vector(self) -> None:
        raw = bytes.fromhex("01 ff") * 400
        compressed = lz4_compress(raw)
        self.assertEqual(
            compressed,
            bytes.fromhex("2f 01 ff 02 00 ff ff ff 09 50 ff 01 ff 01 ff"),
        )
        self.assertEqual(lz4_decompress(compressed, 800), raw)

    def test_deterministic_data_round_trip(self) -> None:
        raw = bytes(range(256)) * 3 + bytes(32)
        compressed = lz4_compress(raw)
        self.assertEqual(lz4_decompress(compressed, len(raw)), raw)


class C2EffectTests(unittest.TestCase):
    def test_effect_payload_vector(self) -> None:
        self.assertEqual(
            effect_payload(10, speed=80, brightness=100),
            bytes.fromhex("e0 02 00 0a 50 64"),
        )
        self.assertEqual(
            effect_payload(1, speed=0, brightness=0, preview=True),
            bytes.fromhex("e0 02 01 01 00 00"),
        )

    def test_effect_transport_vector(self) -> None:
        packets = build_effect_packet(10, sequence=1, speed=80, brightness=100)
        self.assertEqual(
            packets,
            [bytes.fromhex("00 01 80 00 00 06 07 0a e0 02 00 0a 50 64")],
        )

    def test_effect_builder_rejects_undocumented_ids_and_ranges(self) -> None:
        for effect_id in (0, 18, 255):
            with self.subTest(effect_id=effect_id), self.assertRaises(ValueError):
                effect_payload(effect_id)
        with self.assertRaises(ValueError):
            effect_payload(1, speed=101)
        with self.assertRaises(ValueError):
            effect_payload(1, brightness=-1)


class C2UploadTests(unittest.TestCase):
    def test_header_and_address_vectors(self) -> None:
        header = upload_header(1)
        self.assertEqual(len(header), 40)
        self.assertEqual(header[:7], bytes.fromhex("ea 01 01 00 00 03 20"))
        self.assertEqual(header[23:25], bytes.fromhex("00 01"))
        self.assertEqual(upload_address([15]), bytes.fromhex("ea 02 00 00 00 00 00 0f"))

    def test_single_frame_upload_steps(self) -> None:
        red = [(255, 0, 0)] * 400
        steps = build_upload([red])
        self.assertEqual([step.name for step in steps], ["header", "address", "content 1", "end"])
        self.assertEqual(len(steps[0].payload), 40)
        self.assertEqual(steps[1].payload, bytes.fromhex("ea 02 00 00 00 00 00 0f"))
        self.assertEqual(steps[2].payload[:4], bytes.fromhex("ea 03 00 01"))
        self.assertEqual(lz4_decompress(steps[2].payload[4:], 800), bytes.fromhex("01 ff") * 400)
        self.assertEqual(steps[3].payload, bytes.fromhex("ea 04 00"))

    def test_v0_single_packet_vector(self) -> None:
        packet = segment_payload(bytes.fromhex("e2 0b 01 ff"), 0x4F)[0]
        self.assertEqual(packet, bytes.fromhex("00 4f 80 00 00 04 05 0a e2 0b 01 ff"))

    def test_v0_fragmentation_and_reassembly(self) -> None:
        payload = bytes(range(256)) * 3 + bytes(32)
        fragments = segment_payload(payload, 7, max_len=182)
        self.assertGreater(len(fragments), 1)
        self.assertEqual(len(fragments[0]), 182)
        self.assertTrue(all(frame[0] == 0x40 and frame[1] == 7 for frame in fragments))
        self.assertEqual(fragments[0][2:4], b"\x00\x00")
        self.assertEqual(int.from_bytes(fragments[0][4:6], "big"), len(payload))
        rebuilt = bytearray(fragments[0][8:])
        for index, frame in enumerate(fragments[1:], 1):
            control = int.from_bytes(frame[2:4], "big")
            self.assertEqual(control & 0x7FFF, index)
            self.assertEqual(bool(control & 0x8000), index == len(fragments) - 1)
            rebuilt.extend(frame[5:])
        self.assertEqual(bytes(rebuilt), payload)

    def test_upload_ack_parsing(self) -> None:
        bare = parse_upload_ack(bytes.fromhex("ea 03 00 01 00"))
        self.assertEqual(bare, UploadAck(step=3, status=0, frame_index=1))
        wrapped = bytes.fromhex("04 01 80 00 00 05 06 15 ea 03 00 01 00")
        self.assertEqual(parse_upload_ack(wrapped), UploadAck(step=3, status=0, frame_index=1))
        self.assertEqual(parse_upload_ack(bytes.fromhex("ea 01 00")), UploadAck(1, 0))
        self.assertIsNone(parse_upload_ack(bytes.fromhex("ea 81 01 00 c2")))

    def test_play_static_frame(self) -> None:
        self.assertEqual(play_payload(), bytes.fromhex("e2 09 02 32 64 00"))

    def test_test_pattern_is_large_enough_to_exercise_fragmentation(self) -> None:
        steps = build_upload([make_test_pattern()])
        compressed = steps[2].payload[4:]
        self.assertGreater(len(compressed), 174)
        self.assertEqual(lz4_decompress(compressed, 800), frame_blob(make_test_pattern()))


if __name__ == "__main__":
    unittest.main()
