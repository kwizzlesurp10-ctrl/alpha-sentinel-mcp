"""Stocks Maxxing paid tool specs (merged into app.tools_registry at import time)."""

from __future__ import annotations

from typing import Any

_STOCKS_DISCLAIMER = (
    "RESEARCH ONLY — not investment advice. No trading, execution, custody, or swaps. "
    "Coinbase tokenized stocks are not offered to U.S. persons."
)

STOCKSMAXXING_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "tokenized_stock_list",
        "description": f"""List Coinbase tokenized stocks on Base (read-only catalog).

{_STOCKS_DISCLAIMER}

**Cost:** $0.01 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional name/symbol/ISIN filter"},
                "page_size": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                "page_token": {"type": "string"},
            },
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when catalog lookup succeeded."},
                "data": {"type": "object", "description": "Tokenized stock list, count, and pagination token."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Base Tokenized Stock Catalog ($0.01)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
    {
        "name": "tokenized_stock_lookup",
        "description": f"""Lookup metadata for one tokenized stock (contract, ISIN, multiplier, prospectus).

{_STOCKS_DISCLAIMER}

**Cost:** $0.01 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "minLength": 1, "description": "Token ticker e.g. CRCLc"},
            },
            "required": ["symbol"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when token metadata lookup succeeded."},
                "data": {"type": "object", "description": "Catalog record, metadata, chains, and prospectus URL."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Tokenized Stock Metadata Lookup ($0.01)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
    {
        "name": "tokenized_stock_nav_deviation",
        "description": f"""Compare Chainlink NAV/reference to underlying equity spot (research spread).

{_STOCKS_DISCLAIMER}

**Cost:** $0.02 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "minLength": 1},
            },
            "required": ["symbol"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when NAV vs underlying spread computed."},
                "data": {"type": "object", "description": "NAV price, underlying price, deviation_pct, and staleness."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Tokenized Stock NAV Deviation ($0.02)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
    {
        "name": "tokenized_stock_corporate_action",
        "description": f"""Fetch one announced/applied corporate action by UUID (from onchain Announcement URI).

{_STOCKS_DISCLAIMER}

**Cost:** $0.02 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "corporate_action_id": {
                    "type": "string",
                    "description": "UUID from Announcement event URI",
                },
            },
            "required": ["corporate_action_id"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when corporate action lookup succeeded."},
                "data": {"type": "object", "description": "Corporate action details and upstream source note."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Tokenized Stock Corporate Action ($0.02)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
    {
        "name": "tokenized_stock_research_brief",
        "description": f"""Multi-symbol research brief: metadata, NAV staleness, deviation notes.

{_STOCKS_DISCLAIMER}

**Cost:** $0.05 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 10,
                },
            },
            "required": ["symbols"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when research brief generated."},
                "data": {"type": "object", "description": "Brief sections, data_sources, and proof_of_research_receipt."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Tokenized Stock Research Brief ($0.05)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
    {
        "name": "tokenized_stock_seal_receipt",
        "description": f"""Seal a Proof-of-Research receipt hash on Base (ResearchReceiptRegistry).

Prepares unsigned calldata by default; optional Sepolia submit via env. Not trading.

{_STOCKS_DISCLAIMER}

**Cost:** $0.03 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content_hash": {"type": "string", "description": "0x-prefixed SHA-256 of canonical brief JSON"},
                "brief_id": {"type": "string"},
            },
            "required": ["content_hash"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when calldata or seal tx prepared."},
                "data": {"type": "object", "description": "Receipt seal calldata/tx result and contract source."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Seal Research Receipt on Base ($0.03)",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
    {
        "name": "tokenized_stock_peg_gap_radar",
        "description": f"""Peg-Gap Radar: onchain DEX price vs underlying reference, alerts over threshold %.

{_STOCKS_DISCLAIMER}

**Cost:** $0.03 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "alert_threshold_pct": {"type": "number", "default": 2.0, "minimum": 0.1, "maximum": 50.0},
                "page_size": {"type": "integer", "default": 40, "minimum": 1, "maximum": 100},
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when peg-gap rows built."},
                "data": {"type": "object", "description": "Peg-gap radar rows, metadata, and dashboard_url."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Tokenized Stock Peg-Gap Radar ($0.03)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
    {
        "name": "tokenized_stock_model_portfolio",
        "description": f"""Model portfolio / rebalance suggestions (weights only — no orders).

{_STOCKS_DISCLAIMER}

**Cost:** $0.08 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 12,
                },
                "current_weights": {
                    "type": "object",
                    "additionalProperties": {"type": "number"},
                },
                "objective": {
                    "type": "string",
                    "enum": ["balanced", "low_staleness_nav", "diversified"],
                    "default": "balanced",
                },
            },
            "required": ["symbols"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when suggested weights computed."},
                "data": {"type": "object", "description": "Objective, suggested_weights, rebalance_suggestions, and rationale."},
                "generated_at": {"type": "string", "description": "UTC ISO generation timestamp."},
                "disclaimer": {"type": "string", "description": "Research-only legal disclaimer."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Tokenized Stock Model Portfolio ($0.08)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
        "stocksmaxxing": True,
    },
]

STOCKSMAXXING_TOOL_PRICES: dict[str, str] = {
    "tokenized_stock_list": "$0.01",
    "tokenized_stock_lookup": "$0.01",
    "tokenized_stock_nav_deviation": "$0.02",
    "tokenized_stock_corporate_action": "$0.02",
    "tokenized_stock_research_brief": "$0.05",
    "tokenized_stock_seal_receipt": "$0.03",
    "tokenized_stock_peg_gap_radar": "$0.03",
    "tokenized_stock_model_portfolio": "$0.08",
}

STOCKSMAXXING_TOOL_HTTP_PATHS: dict[str, str] = {
    name: f"/tools/{name}" for name in STOCKSMAXXING_TOOL_PRICES
}

STOCKSMAXXING_TOOL_NAMES: list[str] = list(STOCKSMAXXING_TOOL_PRICES.keys())
