"""Refuse retired / wrong seller receive addresses.

Canonical production payTo is Keith's Base USDC receive wallet
``0x0d25A44f74868eCE53B305C97139CF4B62963410``. The addresses below were used
in earlier experiments and must never appear in a live PAYMENT-REQUIRED.
"""

from __future__ import annotations

# Lowercase for comparison. Do not reintroduce these anywhere in challenges.
import hashlib

# SHA-256 hashes of retired seller receive addresses
RETIRED_PAY_TO_HASHES: frozenset[str] = frozenset(
    {
        "df880fc802b194970e70bbff86e16ab0e61862d389a74870dddf0859313cfe9c",
        "6d2a78f45386d0f92fcc64b9463563f6fd91331dd1b22a19e66d11620a5bd803",
    }
)

CANONICAL_PAY_TO = "0x0d25A44f74868eCE53B305C97139CF4B62963410"


def normalize_pay_to(addr: str | None) -> str | None:
    if not addr:
        return None
    cleaned = addr.strip()
    if not cleaned:
        return None
    return cleaned.lower()


def is_retired_pay_to(addr: str | None) -> bool:
    n = normalize_pay_to(addr)
    return bool(n and hashlib.sha256(n.encode()).hexdigest() in RETIRED_PAY_TO_HASHES)


def assert_pay_to_allowed(addr: str | None) -> None:
    """Raise ValueError when *addr* is a retired seller wallet."""
    if is_retired_pay_to(addr):
        raise ValueError(
            f"X402_PAY_TO_ADDRESS {addr!r} is a retired seller wallet and must not "
            f"be used. Set it to {CANONICAL_PAY_TO}."
        )
