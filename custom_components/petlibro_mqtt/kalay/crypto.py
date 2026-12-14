"""The TUTK/Kalay packet scrambling ("Luffy" or "TransCode").

Pure Python, no Home Assistant imports. Port of pkg/tutk/crypto.go from
go2rtc (MIT, see LICENSE-go2rtc.txt).

Every datagram is scrambled as a whole: 16-byte blocks are rotated, XORed
with a fixed key and permuted; a shorter tail is XORed and permuted. The
names follow go2rtc: `transcode` is the sending direction, `reverse_transcode`
the receiving one. Inside the AV login the camera uses the two the other way
round, see packets.build_login.
"""

from __future__ import annotations

try:  # Home Assistant ships numpy with its stream integration.
    import numpy as np
except ImportError:  # pragma: no cover - the pure Python path still works
    np = None

_KEY = b"Charlie is the designer of P2P!!"
_MASK = 0xFFFFFFFF

# Byte permutations of go2rtc's swap() for the lengths it handles. Each is
# its own inverse. Other lengths are copied unchanged.
_SWAP: dict[int, tuple[int, ...]] = {
    2: (1, 0),
    4: (2, 3, 0, 1),
    8: (7, 4, 3, 2, 1, 6, 5, 0),
    16: (11, 9, 8, 15, 13, 10, 12, 14, 2, 1, 5, 0, 6, 4, 7, 3),
}


def _swap(src: bytes | bytearray) -> bytes:
    order = _SWAP.get(len(src))
    if order is None:
        return bytes(src)
    return bytes(src[i] for i in order)


def _rotl(value: int, shift: int) -> int:
    shift %= 32
    return ((value << shift) | (value >> (32 - shift))) & _MASK


def _rotate_words(block: bytes, shifts: tuple[int, ...]) -> bytes:
    out = bytearray(16)
    for i, shift in zip(range(0, 16, 4), shifts, strict=True):
        word = int.from_bytes(block[i : i + 4], "little")
        out[i : i + 4] = _rotl(word, shift).to_bytes(4, "little")
    return bytes(out)


def _xor_key(data: bytes) -> bytes:
    return bytes(b ^ k for b, k in zip(data, _KEY, strict=False))


# Rotations per 32-bit word: left by i+3 / i+1 to unscramble, right by
# i+1 / i+3 to scramble (i = byte offset of the word).
_UNSCRAMBLE_FIRST = (3, 7, 11, 15)
_UNSCRAMBLE_SECOND = (1, 5, 9, 13)
_SCRAMBLE_FIRST = (-1, -5, -9, -13)
_SCRAMBLE_SECOND = (-3, -7, -11, -15)


# Blocks at once with numpy: about 50 times faster for a video packet.
_NP_MIN_BLOCKS = 4
if np is not None:
    _NP_PERM = np.array(_SWAP[16], dtype=np.intp)
    _NP_KEY = np.frombuffer(_KEY[:16], dtype=np.uint8)
    _NP_SHIFTS = {
        shifts: np.array([s % 32 for s in shifts], dtype=np.uint32)
        for shifts in (
            (3, 7, 11, 15),
            (1, 5, 9, 13),
            (-1, -5, -9, -13),
            (-3, -7, -11, -15),
        )
    }


def _np_rotl(words, shifts: tuple[int, ...]):
    amount = _NP_SHIFTS[shifts]
    return (words << amount) | (words >> (np.uint32(32) - amount))


def _np_blocks(data: bytes, unscramble: bool) -> bytes:
    def as_words(blocks):
        return np.ascontiguousarray(blocks).view("<u4").astype(np.uint32)

    def as_bytes(words):
        return np.ascontiguousarray(words.astype("<u4")).view(np.uint8).reshape(-1, 16)

    words = as_words(np.frombuffer(data, dtype=np.uint8).reshape(-1, 16))
    if unscramble:
        blocks = as_bytes(_np_rotl(words, _UNSCRAMBLE_FIRST))[:, _NP_PERM] ^ _NP_KEY
        words = _np_rotl(as_words(blocks), _UNSCRAMBLE_SECOND)
    else:
        blocks = (as_bytes(_np_rotl(words, _SCRAMBLE_FIRST)) ^ _NP_KEY)[:, _NP_PERM]
        words = _np_rotl(as_words(blocks), _SCRAMBLE_SECOND)
    return words.astype("<u4").tobytes()


def reverse_transcode(src: bytes) -> bytes:
    """Unscramble (go2rtc ReverseTransCodePartial)."""
    full = len(src) - len(src) % 16
    if np is not None and full >= 16 * _NP_MIN_BLOCKS:
        return _np_blocks(src[:full], True) + _xor_key(_swap(src[full:]))
    out = bytearray()
    for start in range(0, full, 16):
        block = _rotate_words(src[start : start + 16], _UNSCRAMBLE_FIRST)
        block = _xor_key(_swap(block))
        out += _rotate_words(block, _UNSCRAMBLE_SECOND)
    out += _xor_key(_swap(src[full:]))
    return bytes(out)


def transcode(src: bytes) -> bytes:
    """Scramble (go2rtc TransCodePartial)."""
    full = len(src) - len(src) % 16
    if np is not None and full >= 16 * _NP_MIN_BLOCKS:
        return _np_blocks(src[:full], False) + _swap(_xor_key(src[full:]))
    out = bytearray()
    for start in range(0, full, 16):
        block = _rotate_words(src[start : start + 16], _SCRAMBLE_FIRST)
        block = _swap(_xor_key(block))
        out += _rotate_words(block, _SCRAMBLE_SECOND)
    out += _swap(_xor_key(src[full:]))
    return bytes(out)
