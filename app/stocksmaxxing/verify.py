"""Verify Proof-of-Research receipts (recompute hash + optional onchain read)."""

from __future__ import annotations

from typing import Any

from app.stocksmaxxing.disclaimer import with_disclaimer
from app.stocksmaxxing.research_receipt import sha256_hex
from app.stocksmaxxing.seal_registry import verify_receipt_onchain


async def verify_research_receipt_endpoint(
    *,
    canonical_attestation: dict[str, Any] | None,
    content_hash: str | None,
    brief_id: str | None = None,
) -> dict[str, Any]:
    # Free lookup by content_hash: read sealedAt on the registry without needing
    # the attestation body. Any holder of the hash (or a block explorer) can
    # confirm a seal. Returns onchain_match=true/false and verified=false when
    # the payload is not supplied (we cannot recompute without it).
    if content_hash and not canonical_attestation:
        onchain = await verify_receipt_onchain(content_hash, brief_id=brief_id)
        body: dict[str, Any] = {
            "success": True,
            "content_hash": content_hash.lower(),
            "hash_algorithm": "sha256",
            "computed_hash": None,
            "supplied_content_hash": content_hash.lower(),
            "hash_matches_payload": None,
            "brief_id": brief_id or onchain.get("brief_id"),
            "onchain": onchain,
            "verified": False,
            "note": (
                "Hash-only lookup: the registry entry for this content_hash was found/not "
                "found, but the payload cannot be recomputed without canonical_attestation. "
                "Send canonical_attestation to also check hash_matches_payload."
            ),
        }
        return with_disclaimer(body)

    if not canonical_attestation:
        err_body = {
            "success": False,
            "code": "attestation_required",
            "error": "Provide canonical_attestation JSON or a content_hash to look up",
        }
        return with_disclaimer(err_body)

    computed_hash = sha256_hex(canonical_attestation)
    # When a caller supplies content_hash we must still answer with the hash the
    # attestation actually hashes, otherwise a client cannot tell "your hash was
    # wrong" from "we agreed with your hash". Set claimed_hash to the computed
    # one and report the supplied value separately.
    supplied_hash = (content_hash or computed_hash).lower()
    hash_matches_payload = computed_hash.lower() == supplied_hash
    claimed_hash = computed_hash

    onchain = await verify_receipt_onchain(claimed_hash, brief_id=brief_id)

    body: dict[str, Any] = {
        "success": True,
        "hash_matches_payload": hash_matches_payload,
        # content_hash is ALWAYS the recomputed hash (authoritative).
        # supplied_content_hash echoes what the caller sent, if different.
        "content_hash": claimed_hash,
        "supplied_content_hash": supplied_hash,
        "computed_hash": computed_hash,
        "brief_id": brief_id or onchain.get("brief_id"),
        "onchain": onchain,
        "verified": bool(hash_matches_payload and onchain.get("onchain_match")),
        # Distinguish the two failure modes instead of a bare false:
        "hash_matches_payload": hash_matches_payload,
        "onchain_match": bool(onchain.get("onchain_match")),
        "note": (
            "verified=true requires matching canonical hash AND a non-zero sealedAt on the registry "
            "(deploy RESEARCH_RECEIPT_REGISTRY_ADDRESS on Base Sepolia for demos)."
        ),
    }
    return with_disclaimer(body)
