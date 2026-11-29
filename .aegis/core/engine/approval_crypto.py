"""Stdlib-only Ed25519 digital signatures for trusted HUMAN approval (R1-B).

A plain JSON ApprovalRecord cannot prove the approver's identity: any field can
be typed by the executing agent. Trust therefore comes from a detached Ed25519
signature issued by a trusted approval endpoint that holds the PRIVATE key. The
governance engine only ever holds the PUBLIC key (a trust anchor), so the
executing AI agent — which has no private key — cannot forge a HUMAN approval.

This is the public-domain reference Ed25519 (DJB et al.), implemented with only
the standard library so the gate runs anywhere PyYAML runs (no `cryptography`
dependency in CI). It is verified against RFC 8032 test vectors in the suite.

Key encodings are lowercase hex (32-byte public key, 64-byte signature, 32-byte
seed). ``sign`` is the approval-endpoint helper; ``verify`` is the engine path.
"""

from __future__ import annotations

import hashlib
from typing import Tuple

_B = 256
_Q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493


def _H(m: bytes) -> bytes:
    return hashlib.sha512(m).digest()


def _inv(x: int) -> int:
    return pow(x, _Q - 2, _Q)


_D = (-121665 * _inv(121666)) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * _inv(_D * y * y + 1)
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _I) % _Q
    if x % 2 != 0:
        x = _Q - x
    return x


_BY = (4 * _inv(5)) % _Q
_BX = _xrecover(_BY)
_BASE = [_BX % _Q, _BY % _Q, 1, (_BX * _BY) % _Q]
_IDENT = [0, 1, 1, 0]


def _edwards_add(P, Q):
    x1, y1, z1, t1 = P
    x2, y2, z2, t2 = Q
    a = ((y1 - x1) * (y2 - x2)) % _Q
    b = ((y1 + x1) * (y2 + x2)) % _Q
    c = (t1 * 2 * _D * t2) % _Q
    dd = (z1 * 2 * z2) % _Q
    e, f, g, h = b - a, dd - c, dd + c, b + a
    return [(e * f) % _Q, (g * h) % _Q, (f * g) % _Q, (e * h) % _Q]


def _scalarmult(P, e: int):
    Q = _IDENT
    while e > 0:
        if e & 1:
            Q = _edwards_add(Q, P)
        P = _edwards_add(P, P)
        e >>= 1
    return Q


def _bit(h: bytes, i: int) -> int:
    return (h[i // 8] >> (i % 8)) & 1


def _encodeint(y: int) -> bytes:
    return bytes(sum(((y >> (k * 8 + j)) & 1) << j for j in range(8))
                 for k in range(_B // 8))


def _encodepoint(P) -> bytes:
    x, y, z, _t = P
    zi = _inv(z)
    x = (x * zi) % _Q
    y = (y * zi) % _Q
    bits = [(y >> i) & 1 for i in range(_B - 1)] + [x & 1]
    return bytes(sum(bits[k * 8 + j] << j for j in range(8))
                 for k in range(_B // 8))


def _isoncurve(P) -> bool:
    x, y, z, _t = P
    return (z % _Q != 0
            and (x * y - z * _t) % _Q == 0  # extended consistency (not used alone)
            and (-x * x + y * y - z * z - _D * _t * _t) % _Q == 0)


def _decodepoint(s: bytes):
    y = sum(2 ** i * _bit(s, i) for i in range(_B - 1))
    x = _xrecover(y)
    if x & 1 != _bit(s, _B - 1):
        x = _Q - x
    P = [x, y, 1, (x * y) % _Q]
    if not _isoncurve(P):
        raise ValueError("decoding point that is not on curve")
    return P


def _hint(m: bytes) -> int:
    h = _H(m)
    return sum(2 ** i * _bit(h, i) for i in range(2 * _B))


def _secret_expand(seed: bytes) -> Tuple[int, bytes]:
    if len(seed) != 32:
        raise ValueError("seed must be 32 bytes")
    h = _H(seed)
    a = 2 ** (_B - 2) + sum(2 ** i * _bit(h, i) for i in range(3, _B - 2))
    return a, h[_B // 8:_B // 4]


def publickey(seed: bytes) -> bytes:
    """Derive the 32-byte public key from a 32-byte private seed."""
    a, _prefix = _secret_expand(seed)
    return _encodepoint(_scalarmult(_BASE, a))


def sign(message: bytes, seed: bytes, pk: bytes) -> bytes:
    """Approval-endpoint helper: sign ``message`` with the private ``seed``."""
    a, prefix = _secret_expand(seed)
    r = _hint(prefix + message)
    R = _scalarmult(_BASE, r)
    enc_R = _encodepoint(R)
    S = (r + _hint(enc_R + pk + message) * a) % _L
    return enc_R + _encodeint(S)


def verify(message: bytes, signature: bytes, pk: bytes) -> bool:
    """Engine path: verify a detached signature against a trusted public key.

    Returns False (never raises) on any malformed input so a forged or corrupt
    credential is simply rejected.
    """
    try:
        if len(signature) != 64 or len(pk) != 32:
            return False
        R = _decodepoint(signature[:32])
        A = _decodepoint(pk)
        S = int.from_bytes(signature[32:64], "little")
        if S >= _L:
            return False
        h = _hint(_encodepoint(R) + pk + message)
        lhs = _scalarmult(_BASE, S)
        rhs = _edwards_add(R, _scalarmult(A, h))
        return _encodepoint(lhs) == _encodepoint(rhs)
    except (ValueError, IndexError, TypeError):
        return False


def sign_hex(message: bytes, seed_hex: str) -> str:
    seed = bytes.fromhex(seed_hex)
    return sign(message, seed, publickey(seed)).hex()


def verify_hex(message: bytes, signature_hex: str, pubkey_hex: str) -> bool:
    try:
        return verify(message, bytes.fromhex(signature_hex), bytes.fromhex(pubkey_hex))
    except (ValueError, TypeError):
        return False
