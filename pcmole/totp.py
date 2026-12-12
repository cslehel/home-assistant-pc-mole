"""One-time codes (TOTP, RFC 6238) for granting time without Home Assistant.

A parent keeps a secret per amount ("+15", "+30", "+60") in any authenticator
app; the code the app shows is typed on the PC and checked here, offline.  The
standard parameters every authenticator uses: HMAC-SHA1, six digits, a new code
every 30 seconds.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import struct
from typing import Optional
from urllib.parse import quote

STEP_SECONDS = 30
DIGITS = 6
MIN_SECRET_BYTES = 10      # 80 bits, the least RFC 4226 allows (16 base32 characters)


def decode_secret(text: str) -> bytes:
    """The bytes of a base32 secret as authenticator apps show it (spaces, dashes and lower
    case are fine).  ``ValueError`` when it is not one or is too short."""
    cleaned = "".join(str(text).split()).replace("-", "").upper().rstrip("=")
    if not cleaned:
        raise ValueError("the secret is empty")
    try:
        raw = base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))
    except (binascii.Error, ValueError):
        raise ValueError("the secret is not base32 (letters A-Z and digits 2-7)") from None
    if len(raw) < MIN_SECRET_BYTES:
        raise ValueError(f"the secret is too short (at least {MIN_SECRET_BYTES * 8 // 5} characters)")
    return raw


def new_secret(size: int = 20) -> str:
    """A fresh random secret, base32 (160 bits: what authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(size)).decode("ascii").rstrip("=")


def code_at(secret: bytes, counter: int) -> str:
    """The code of time step ``counter`` (RFC 4226 with the step as the counter)."""
    digest = hmac.new(secret, struct.pack(">Q", int(counter)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def clean_code(text: object) -> Optional[str]:
    """What was typed as a code: six digits (spaces and dashes left out), else None."""
    if not isinstance(text, (str, int)) or isinstance(text, bool):
        return None
    digits = "".join(ch for ch in str(text) if ch not in " -\t")
    return digits if len(digits) == DIGITS and digits.isascii() and digits.isdigit() else None


def matching_step(secret: bytes, code: str, now: float, valid_seconds: float = 120.0) -> Optional[int]:
    """The time step ``code`` belongs to, when it is one of the codes shown within the last
    ``valid_seconds`` (or the next one: the phone's clock may be a little ahead); else None.
    Every candidate is compared, in constant time each."""
    current = int(now // STEP_SECONDS)
    back = max(0, int(-(-float(valid_seconds) // STEP_SECONDS)))
    found: Optional[int] = None
    for step in range(current - back, current + 2):
        if hmac.compare_digest(code_at(secret, step), code) and found is None:
            found = step
    return found


def otpauth_uri(secret: str, label: str, issuer: str = "PC Mole") -> str:
    """The ``otpauth://`` address an authenticator app takes (typed in, or as a QR code)."""
    return (f"otpauth://totp/{quote(issuer)}:{quote(label)}?secret={quote(secret)}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}")
