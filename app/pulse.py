"""Base Mainnet live block & gas fee pulse report."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx

from app.config import settings


async def _rpc_call(client: httpx.AsyncClient, rpc_url: str, method: str, params: list[Any], req_id: int) -> Any:
    res = await client.post(
        rpc_url,
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
        headers={"Content-Type": "application/json"},
    )
    res.raise_for_status()
    payload = res.json()
    if "error" in payload and payload["error"]:
        raise RuntimeError(f"RPC {method} error: {payload['error']}")
    return payload.get("result")


async def generate_pulse_report(block_depth: int = 12) -> dict[str, Any]:
    """Fetch recent Base Mainnet blocks and compute live gas/tx activity metrics."""
    depth = max(1, min(int(block_depth), 12))
    rpc_url = (settings.base_rpc_url or "https://mainnet.base.org").strip()

    async with httpx.AsyncClient(timeout=8.0) as client:
        tip_hex = await _rpc_call(client, rpc_url, "eth_blockNumber", [], 1)
        latest_block = int(str(tip_hex), 16)

        block_nums = [max(0, latest_block - i) for i in range(depth)]
        blocks_raw = await asyncio.gather(
            *[
                _rpc_call(client, rpc_url, "eth_getBlockByNumber", [hex(num), False], idx + 2)
                for idx, num in enumerate(block_nums)
            ],
            return_exceptions=True,
        )

    blocks = [b for b in blocks_raw if isinstance(b, dict)]
    tx_counts: list[int] = []
    gas_used_vals: list[int] = []
    base_fees_gwei: list[float] = []

    for blk in blocks:
        txs = blk.get("transactions")
        if isinstance(txs, list):
            tx_counts.append(len(txs))
        gas_hex = blk.get("gasUsed")
        if gas_hex is not None:
            gas_used_vals.append(int(str(gas_hex), 16))
        fee_hex = blk.get("baseFeePerGas")
        if fee_hex is not None:
            base_fees_gwei.append(int(str(fee_hex), 16) / 1_000_000_000.0)

    sampled = len(blocks)
    return {
        "network": "eip155:8453",
        "latest_block": latest_block,
        "block_depth": depth,
        "blocks_sampled": sampled,
        "avg_tx_count": round(sum(tx_counts) / len(tx_counts), 2) if tx_counts else 0.0,
        "avg_gas_used": round(sum(gas_used_vals) / len(gas_used_vals), 2) if gas_used_vals else 0.0,
        "avg_base_fee_gwei": round(sum(base_fees_gwei) / len(base_fees_gwei), 6) if base_fees_gwei else 0.0,
        "timestamp": datetime.now(UTC).isoformat(),
    }
