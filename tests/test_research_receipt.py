"""Unit tests for Proof-of-Research canonical hashing."""

from __future__ import annotations

from app.stocksmaxxing.research_receipt import (
    build_attestation_payload,
    build_proof_of_research_receipt,
    sha256_hex,
    verify_content_hash,
)


def test_hash_changes_when_payload_changes():
    a = build_attestation_payload(
        symbols=["A"],
        sections=[],
        data_sources=["x"],
        generated_at="2026-01-01T00:00:00+00:00",
    )
    b = dict(a)
    b["symbols"] = ["B"]
    assert sha256_hex(a) != sha256_hex(b)


def test_receipt_envelope_fields():
    r = build_proof_of_research_receipt(
        symbols=["CRCLc"],
        sections=[{"symbol": "CRCLc"}],
        data_sources=["coinbase"],
        generated_at="2026-01-01T00:00:00+00:00",
    )
    assert verify_content_hash(r["canonical_attestation"], r["content_hash"])


def test_content_hash_equals_sha256_of_returned_attestation():
    """Regression: the receipt must return a hash of the attestation it returns.

    Earlier builds hashed a body before canonical_attestation was returned, so
    content_hash did not match sha256(canonical_attestation) and verify-receipt
    recomputed a different digest (see issue log 2026-12-15).
    """
    r = build_proof_of_research_receipt(
        symbols=["CRCLc", "RKTc"],
        sections=[{"symbol": "CRCLc", "nav_price_usd": 1.5}],
        data_sources=["https://api.coinbase.com/v1/tokenized-stocks", "yahoo"],
        generated_at="2026-01-01T00:00:00+00:00",
    )
    assert r["content_hash"] == sha256_hex(r["canonical_attestation"])
    # brief_id is derived from the same hash
    assert r["brief_id"] == r["content_hash"].removeprefix("0x")[:16]
    # hash metadata is self-describing
    assert r["hash_algorithm"] == "sha256"
    assert r["hash_input_field"] == "canonical_attestation"
    assert r["hash_canonicalization"].startswith("json(sort_keys=True")


def test_verify_reports_recomputed_hash_not_supplied_one():
    """A wrong supplied hash must not be echoed as content_hash."""
    import asyncio

    from app.stocksmaxxing.verify import verify_research_receipt_endpoint

    r = build_proof_of_research_receipt(
        symbols=["CRCLc"],
        sections=[{"symbol": "CRCLc"}],
        data_sources=["coinbase"],
        generated_at="2026-01-01T00:00:00+00:00",
    )
    wrong = "0x" + "11" * 32
    out = asyncio.run(verify_research_receipt_endpoint(
        canonical_attestation=r["canonical_attestation"],
        content_hash=wrong,
        brief_id=None,
    ))
    assert out["hash_matches_payload"] is False
    assert out["computed_hash"] == r["content_hash"]
    assert out["content_hash"] == r["content_hash"]
    assert out["supplied_content_hash"] == wrong


def test_verify_hash_only_lookup_does_not_require_attestation():
    """Hash-only lookup must answer without canonical_attestation."""
    import asyncio

    from app.stocksmaxxing.verify import verify_research_receipt_endpoint

    h = "0x" + "ab" * 32
    out = asyncio.run(verify_research_receipt_endpoint(
        canonical_attestation=None, content_hash=h, brief_id=None,
    ))
    assert out["success"] is True
    assert out["content_hash"] == h
    assert out["hash_matches_payload"] is None  # cannot recompute without payload
    assert out["onchain"]["content_hash"] == h
    assert "verified" in out
