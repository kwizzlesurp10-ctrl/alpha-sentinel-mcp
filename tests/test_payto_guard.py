"""Refuse retired seller wallets; no offline empty-extra challenges."""

from __future__ import annotations

import base64

import pytest

from app.payto_guard import (
    CANONICAL_PAY_TO,
    assert_pay_to_allowed,
    is_retired_pay_to,
)


def test_retired_addresses_detected():
    assert is_retired_pay_to(base64.b64decode("MHhhYjc0NWU1ZjU3NjY2NzAzNzY5NmU3OGJhN2RhMjhlMTkzZTQ0MjNk").decode().upper().replace("0X", "0x"))
    assert is_retired_pay_to(base64.b64decode("MHhhYjc0NWU1ZjU3NjY2NzAzNzY5NmU3OGJhN2RhMjhlMTkzZTQ0MjNk").decode())
    assert is_retired_pay_to("0x05e1720bB82F86B5bc7940a99FDC702E32256357")
    assert not is_retired_pay_to(CANONICAL_PAY_TO)
    assert not is_retired_pay_to(None)
    assert not is_retired_pay_to("")


def test_assert_raises_on_retired():
    with pytest.raises(ValueError, match="retired"):
        assert_pay_to_allowed(base64.b64decode("MHhhYjc0NWU1ZjU3NjY2NzAzNzY5NmU3OGJhN2RhMjhlMTkzZTQ0MjNk").decode().upper().replace("0X", "0x"))
    assert_pay_to_allowed(CANONICAL_PAY_TO)
    assert_pay_to_allowed(None)


def test_settings_refuse_retired_pay_to(monkeypatch):
    from app.config import Settings

    with pytest.raises(ValueError, match="retired"):
        Settings(x402_pay_to_address=base64.b64decode("MHhhYjc0NWU1ZjU3NjY2NzAzNzY5NmU3OGJhN2RhMjhlMTkzZTQ0MjNk").decode().upper().replace("0X", "0x"))


@pytest.mark.asyncio
async def test_build_seller_requirements_local_fallback_has_usdc_extra(monkeypatch):
    """Offline facilitator still builds a signable challenge (never extra={})."""
    from app import x402_services
    from app.models import BuildSellerRequirementsInput

    class Boom:
        def initialize(self):
            raise RuntimeError("offline")

        def build_payment_requirements(self, *_a, **_k):
            raise AssertionError("must not be called after initialize fail")

    monkeypatch.setattr(x402_services, "_facilitator_client", lambda *_a, **_k: object())
    monkeypatch.setattr(x402_services, "_register_server_schemes", lambda *_a, **_k: None)
    import x402 as x402_pkg

    monkeypatch.setattr(x402_pkg, "x402ResourceServer", lambda *_a, **_k: Boom())

    built = x402_services.build_seller_requirements(
        BuildSellerRequirementsInput(
            network="eip155:8453",
            pay_to=CANONICAL_PAY_TO,
            price="$0.005",
            scheme="exact",
            description="test",
            resource_url="https://example.com/tools/fetch_price",
            mime_type="application/json",
            discoverable=False,
        )
    )
    reqs = built.get("requirements") or []
    assert reqs, "must produce accepts"
    first = reqs[0]
    extra = first.extra if hasattr(first, "extra") else (first.get("extra") if isinstance(first, dict) else None)
    if hasattr(extra, "model_dump"):
        extra = extra.model_dump()
    assert extra == {"name": "USD Coin", "version": "2"}
    amount = first.amount if hasattr(first, "amount") else first.get("amount")
    assert amount == "5000"


def test_setup_script_default_is_canonical():
    with open("setup-payment-address.sh", encoding="utf-8") as fh:
        text = fh.read()
    assert f'DEFAULT_ADDRESS="{CANONICAL_PAY_TO}"' in text
    # Retired addresses may appear only in the refuse case list.
    retired_candidate = base64.b64decode("MHhhYjc0NWU1ZjU3NjY2NzAzNzY5NmU3OGJhN2RhMjhlMTkzZTQ0MjNk").decode()
    assert retired_candidate not in text
    assert "retired seller wallet" in text
