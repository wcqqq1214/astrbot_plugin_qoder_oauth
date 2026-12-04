"""The Qoder request body codec.

Qoder's worker encodes a plaintext request body with a shuffled base64
alphabet, then swaps the first and last thirds of the encoded string. This
module is a port of CLIProxyAPI's ``internal/auth/qoder/codec.go``.

Verified facts preserved from the upstream implementation:

* The alphabet was dumped from live Qoder client memory.
* Grouping is standard base64: every 4 characters carry 24 bits, i.e. 3
  plaintext bytes.
* ``$`` occupies a slot but contributes no bits.
* ``!`` is the alphabet's 64th character and encodes the 6-bit value 63.
* A single plaintext request is encoded as one continuous base64 stream.

The decoder is strict where the Go original is not: a character outside the
alphabet raises :class:`CodecError` instead of decoding as ``-1``.
"""

from __future__ import annotations

#: The custom base64 alphabet (64 characters, all distinct).
BODY_ALPHABET = "_doRTgHZBKcGVjlvpC,@aFSx#DPuNJme&i*MzLOEn)sUrthbf%Y^w.(kIQyXqWA!"
#: The pad character: it occupies a slot and contributes no data.
BODY_PAD = "$"
#: The alphabet character that encodes the 6-bit value 63.
BODY_EXCLAMATION = "!"
#: The 6-bit value ``BODY_EXCLAMATION`` stands for.
BODY_PAD_VALUE = 63

_ALPHABET_INDEX = {char: index for index, char in enumerate(BODY_ALPHABET)}


class CodecError(ValueError):
    """The wire body is not valid Qoder custom base64."""


def _emit(value: int) -> str:
    """The alphabet character for a 6-bit ``value``."""
    if value == BODY_PAD_VALUE:
        return BODY_EXCLAMATION
    return BODY_ALPHABET[value]


def segment_encode(data: bytes) -> str:
    """Encode ``data`` as one custom-base64 segment.

    Bytes become 6-bit groups, most significant bit first, mapped through the
    alphabet. A final partial group is zero-padded into one character, and the
    character count is padded to a multiple of four with ``$``.
    """
    out: list[str] = []
    acc = 0
    bits = 0
    for byte in data:
        acc = (acc << 8) | byte
        bits += 8
        while bits >= 6:
            bits -= 6
            out.append(_emit((acc >> bits) & 0x3F))
    if bits > 0:
        out.append(_emit((acc << (6 - bits)) & 0x3F))
    while len(out) % 4:
        out.append(BODY_PAD)
    return "".join(out)


def _group_bytes(group: str) -> bytes:
    """Decode one 4-character group into ``floor(6 * k / 8)`` bytes.

    ``k`` is the number of non-pad characters in the group. ``$`` is skipped
    and ``!`` maps to 63.
    """
    values: list[int] = []
    for char in group:
        if char == BODY_PAD:
            continue
        if char == BODY_EXCLAMATION:
            values.append(BODY_PAD_VALUE)
            continue
        index = _ALPHABET_INDEX.get(char)
        if index is None:
            raise CodecError(f"character {char!r} is not in the Qoder body alphabet")
        values.append(index)
    count = len(values)
    if count == 0:
        return b""
    acc = 0
    for value in values:
        acc = (acc << 6) | value
    size = (6 * count) // 8
    return bytes((acc >> (6 * count - 8 * (index + 1))) & 0xFF for index in range(size))


def body_decode(encoded: str) -> bytes:
    """Decode a whole custom-base64 body, group by group.

    A trailing partial group (fewer than four characters) carries no data and
    is ignored, as in the upstream implementation.
    """
    out = bytearray()
    for start in range(0, len(encoded) - 3, 4):
        out += _group_bytes(encoded[start : start + 4])
    return bytes(out)


def swap_outer_thirds(encoded: str) -> str:
    """Exchange the first and last thirds of an encoded body."""
    third = len(encoded) // 3
    if third == 0:
        return encoded
    return encoded[-third:] + encoded[third : len(encoded) - third] + encoded[:third]


def encode_body(plaintext: bytes) -> str:
    """Encode one plaintext body as custom base64, without the wire swap."""
    return segment_encode(plaintext)


def decode_body(encoded: str) -> bytes:
    """Decode a body that was encoded with :func:`encode_body`."""
    return body_decode(encoded)


def encode_request_body(plaintext: bytes) -> str:
    """The wire body for a request: custom base64 with the outer thirds swapped."""
    return swap_outer_thirds(segment_encode(plaintext))


def decode_request_body(wire: str) -> bytes:
    """Reverse :func:`encode_request_body`."""
    return body_decode(swap_outer_thirds(wire))
