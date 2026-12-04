"""The Qoder body codec, checked against CLIProxyAPI's own codec tests.

The golden wire body and the round-trip cases are the ones
``internal/auth/qoder/codec_test.go`` asserts.
"""

from __future__ import annotations

import unittest

from src.qoder import codec


class BodyCodecTest(unittest.TestCase):
    def test_roundtrip(self) -> None:
        cases = [
            b'{"parameters":{},"business":{}}',
            b"hello",
            b"",
            b"x" * 100,
            b'{"messages":[{"role":"user","content":"1111111"}]}',
        ]
        for data in cases:
            with self.subTest(data=data):
                encoded = codec.encode_body(data)
                self.assertEqual(len(encoded) % 4, 0)
                self.assertEqual(codec.decode_body(encoded), data)

    def test_value_63_marker_roundtrips(self) -> None:
        # '$' is an in-group pad and '!' encodes the 6-bit value 63; the marker
        # round-trips because the encoder picks the alphabet char for the value.
        marker = bytes([0x01, 0x3F, 0x7F])
        self.assertEqual(codec.decode_body(codec.encode_body(marker)), marker)

    def test_request_body_matches_worker(self) -> None:
        plain = b'{"messages":[]}'
        worker_body = "ByS..Wj^#SJLNYmYKtDx"
        self.assertEqual(codec.encode_request_body(plain), worker_body)
        self.assertEqual(codec.decode_request_body(worker_body), plain)

    def test_request_body_roundtrip_every_length(self) -> None:
        for size in range(513):
            plain = bytes(index % 251 for index in range(size))
            wire = codec.encode_request_body(plain)
            self.assertEqual(codec.decode_request_body(wire), plain, f"{size} bytes")

    def test_alphabet_is_64_distinct_characters(self) -> None:
        self.assertEqual(len(codec.BODY_ALPHABET), 64)
        self.assertEqual(len(set(codec.BODY_ALPHABET)), 64)
        self.assertEqual(
            codec.BODY_ALPHABET[codec.BODY_PAD_VALUE], codec.BODY_EXCLAMATION
        )

    def test_encode_emits_alphabet_characters_and_pads_only(self) -> None:
        for data in (b"abc", b"hello world", b"x"):
            encoded = codec.encode_body(data)
            for char in encoded:
                self.assertTrue(
                    char == codec.BODY_PAD or char in codec.BODY_ALPHABET,
                    f"{char!r} in {encoded!r}",
                )

    def test_segments_concatenate_and_decode(self) -> None:
        # The real captured qqtest body is two segments split at a single '$';
        # each re-encodes exactly, and because both are a multiple of four the
        # group boundaries stay aligned when they are concatenated.
        seg0 = (
            b"in a single response. When multiple independent pieces of "
            b"information are requested and all commands are likely to succeed, "
            b"run multiple tool calls in parallel for optimal performance."
        )
        seg1 = (
            b"mber something, save it immediately as whichever type fits best. "
            b"If they ask you to forget something, find and remove the relevant "
            b"entry."
        )
        first = codec.encode_body(seg0)
        second = codec.encode_body(seg1)
        self.assertEqual(len(first) % 4, 0)
        self.assertEqual(len(second) % 4, 0)
        self.assertEqual(codec.decode_body(first), seg0)
        self.assertEqual(codec.decode_body(second), seg1)
        self.assertEqual(codec.decode_body(first + second), seg0 + seg1)

    def test_mid_group_pad_is_skipped(self) -> None:
        # A '$' inside a group contributes no bits; decoding must not fail.
        pad_group = codec.encode_body(b"123456789")
        self.assertEqual(len(pad_group), 12)
        body = pad_group[:4] + codec.BODY_PAD + pad_group[4:8] + pad_group[8:]
        self.assertTrue(codec.decode_body(body))

    def test_outer_thirds_swap(self) -> None:
        self.assertEqual(codec.swap_outer_thirds("abcdefghi"), "ghidefabc")
        self.assertEqual(codec.swap_outer_thirds("ab"), "ab")
        self.assertEqual(codec.swap_outer_thirds(""), "")

    def test_unknown_character_is_rejected(self) -> None:
        with self.assertRaises(codec.CodecError):
            codec.decode_body("ab?d")


if __name__ == "__main__":
    unittest.main()
