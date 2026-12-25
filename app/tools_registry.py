"""Tools Registry - Single Source of Truth for MCP tools.

This module defines all available MCP tools and their specifications.
The registry drives:
- /mcp manifest generation
- Tool execution routing
- README documentation
- Test assertions

Remember to touch ALL related files when adding a new tool!
"""

from typing import Any

# ============================================================================
# Tool Specifications (SSOT)
# ============================================================================

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "fetch_price",
        "description": """Spot cryptocurrency price from CoinGecko, with Coinbase spot as fallback.

45-second cache. Returns price_usd, 24h change, and volume. Research only — not a trading endpoint.

**Cost:** $0.005 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Cryptocurrency symbol (e.g., 'btc', 'eth', 'sol')",
                    "minLength": 1,
                }
            },
            "required": ["symbol"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when price lookup succeeded."},
                "data": {"type": "object", "description": "Normalized price_usd, change_24h, volume_24h, and timestamp."},
                "source": {"type": "string", "description": "Upstream market price provider used."},
                "cost_usd": {"type": "number", "description": "USD fee charged for the call."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Crypto Price Feed ($0.005)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,  # No special credentials needed
        "tier_access": {"free": False, "pro": True},
    },
    {
        "name": "analyze_volatility",
        "description": """Analyze price volatility using statistical Z-score anomaly detection.
        
Calculates standard deviations from mean price to detect anomalous movements.
Configurable thresholds and time windows for customized analysis.

**Use Case:** Identify unusual price movements before they become obvious trends.

**Cost:** $0.02 USD per call

**Parameters:**
- `symbol`: Crypto symbol to analyze
- `window_minutes`: Historical window (1-1440 min, default: 60)
- `z_threshold`: Std dev threshold for anomalies (0.1-5.0σ, default: 2.0)

**Alert Levels:** NORMAL → MODERATE → HIGH → CRITICAL""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Cryptocurrency symbol",
                },
                "window_minutes": {
                    "type": "integer",
                    "default": 60,
                    "minimum": 1,
                    "maximum": 1440,
                    "description": "Analysis window in minutes",
                },
                "z_threshold": {
                    "type": "number",
                    "default": 2.0,
                    "minimum": 0.1,
                    "maximum": 5.0,
                    "description": "Z-score threshold for anomalies",
                }
            },
            "required": ["symbol"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when volatility analysis succeeded."},
                "data": {"type": "object", "description": "Statistical Z-score, mean, std_dev, and price_trend metrics."},
                "symbol": {"type": "string", "description": "Queried cryptocurrency symbol."},
                "window_minutes": {"type": "integer", "description": "Historical lookback window in minutes."},
                "threshold_used": {"type": "number", "description": "Anomaly Z-score threshold applied."},
                "cost_usd": {"type": "number", "description": "USD fee charged for the call."},
                "timestamp": {"type": "string", "description": "UTC ISO timestamp of analysis."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Volatility Z-Score Analysis ($0.02)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},  # Pro/credits only
    },
    {
        "name": "aggregate_sentiment",
        "description": """Market-wide Fear & Greed proxy from alternative.me. Macro only.

Not per-symbol social sentiment. No social network is queried. The sources field is accepted and ignored. The same index is copied onto each requested symbol and labelled macro_proxy.

**Cost:** $0.01 USD per call""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of crypto symbols to analyze",
                    "minItems": 1,
                },
                "sources": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ignored. Response is a market-wide Fear & Greed proxy, not a social feed.",
                },
                "window_minutes": {
                    "type": "integer",
                    "default": 60,
                    "minimum": 5,
                    "maximum": 1440,
                    "description": "Time window for sentiment history",
                }
            },
            "required": ["symbols"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when sentiment aggregation succeeded."},
                "data": {"type": "object", "description": "Overall sentiment label/score and per-symbol breakdown."},
                "symbols": {"type": "array", "items": {"type": "string"}, "description": "Analyzed crypto symbols."},
                "sources_used": {"type": "array", "items": {"type": "string"}, "description": "Data sources queried."},
                "sources_requested": {"type": "array", "items": {"type": "string"}, "description": "Requested sentiment sources."},
                "window_minutes": {"type": "integer", "description": "Lookback window in minutes."},
                "cost_usd": {"type": "number", "description": "USD fee charged for the call."},
                "timestamp": {"type": "string", "description": "UTC ISO timestamp."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Crypto Sentiment Aggregation ($0.01)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": True,  # Needs API keys
        "tier_access": {"free": False, "pro": True},
    },
    {
        "name": "calculate_risk_score",
        "description": """Calculate multi-factor risk assessment for cryptocurrencies.
        
Combines volatility, liquidity, market cap tier, and Bitcoin correlation into
a comprehensive risk score (0-1 scale) with actionable recommendations.

**Use Case:** Assess position sizing and stop-loss levels.

**Cost:** $0.03 USD per call

**Risk Levels:** LOW | MEDIUM | HIGH | CRITICAL

**Factors Analyzed:**
- Volatility risk (40% weight)
- Liquidity risk (25% weight)
- Market cap tier (20% weight)
- BTC correlation (15% weight)""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of crypto symbols to assess",
                    "minItems": 1,
                },
                "include_factors": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["volatility", "liquidity", "correlation"]},
                    "default": ["volatility", "liquidity", "correlation"],
                    "description": "Risk factors to analyze",
                }
            },
            "required": ["symbols"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when risk assessment succeeded."},
                "data": {"type": "object", "description": "Per-symbol risk scores, factor weights, and portfolio rollup."},
                "symbols": {"type": "array", "items": {"type": "string"}, "description": "Assessed crypto symbols."},
                "cost_usd": {"type": "number", "description": "USD fee charged for the call."},
                "timestamp": {"type": "string", "description": "UTC ISO timestamp."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Multi-Factor Risk Score ($0.03)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
    },
    {
        "name": "generate_market_report",
        "description": """Generate comprehensive market intelligence report.
        
Synthesizes price, volatility, sentiment, and risk data into actionable insights.
Perfect for daily briefings or strategic planning.

**Use Case:** End-of-day summary or pre-trade due diligence.

**Cost:** $0.15 USD per report

**Report Types:**
- daily: 24-hour overview
- weekly: 7-day trends  
- monthly: 30-day strategic analysis

**Includes:** Executive summary, key signals, actionable recommendations""",
        "inputSchema": {
            "type": "object",
            "properties": {
                "report_type": {
                    "type": "string",
                    "enum": ["daily", "weekly", "monthly"],
                    "default": "daily",
                    "description": "Type of report to generate",
                },
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["bitcoin", "ethereum"],
                    "description": "Cryptocurrencies to include",
                },
                "format": {
                    "type": "string",
                    "enum": ["json", "pdf"],
                    "default": "json",
                    "description": "Output format",
                }
            },
            "required": [],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "success": {"type": "boolean", "description": "True when report generation succeeded."},
                "report_type": {"type": "string", "description": "Report horizon (daily, weekly, monthly)."},
                "symbols": {"type": "array", "items": {"type": "string"}, "description": "Symbols covered in report."},
                "executive_summary": {"type": "object", "description": "Synthesized executive signals and takeaways."},
                "intelligence_bundle": {"type": "object", "description": "Per-symbol price, volatility, sentiment, and risk data."},
                "cost_usd": {"type": "number", "description": "USD fee charged for the call."},
                "timestamp": {"type": "string", "description": "UTC ISO timestamp."},
                "error": {"type": "string", "description": "Error detail when success is false."},
            },
            "required": ["success"],
        },
        "annotations": {
            "title": "Market Intelligence Report ($0.15)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        "requires_env": False,
        "tier_access": {"free": False, "pro": True},
    },
    {
        "name": "payment_option_usage",
        "description": """Read-only x402 payment-option analytics.

Returns how often buyers paid with each advertised USDC rail (network + asset).
Seller challenges rank ``accepts[]`` most-used-first (Base USDC tie-break).

**Cost:** Free — no x402 payment required.""",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "requires_env": False,
        "tier_access": {"free": True, "pro": True},
    },
]

from app.stocksmaxxing.registry import (
    STOCKSMAXXING_TOOL_HTTP_PATHS,
    STOCKSMAXXING_TOOL_PRICES,
    STOCKSMAXXING_TOOL_SPECS,
)

TOOL_SPECS.extend(STOCKSMAXXING_TOOL_SPECS)

# Discovery order: differentiated stock routes first, commodity crypto feeds last.
_DISCOVERY_ORDER = [
    "tokenized_stock_peg_gap_radar",
    "tokenized_stock_nav_deviation",
    "tokenized_stock_research_brief",
    "tokenized_stock_model_portfolio",
    "tokenized_stock_corporate_action",
    "tokenized_stock_lookup",
    "tokenized_stock_list",
    "tokenized_stock_seal_receipt",
    "calculate_risk_score",
    "generate_market_report",
    "analyze_volatility",
    "aggregate_sentiment",
    "fetch_price",
    "payment_option_usage",
]
_specs_by_name = {spec["name"]: spec for spec in TOOL_SPECS}
_missing = [name for name in _DISCOVERY_ORDER if name not in _specs_by_name]
_extra = [spec["name"] for spec in TOOL_SPECS if spec["name"] not in set(_DISCOVERY_ORDER)]
if _missing or _extra:
    raise RuntimeError(f"discovery order drift missing={_missing} extra={_extra}")
TOOL_SPECS[:] = [_specs_by_name[name] for name in _DISCOVERY_ORDER]

# ============================================================================
# Derived Constants (computed from TOOL_SPECS)
# ============================================================================

TOOL_COUNT = len(TOOL_SPECS)

EXPECTED_TOOL_NAMES = [spec["name"] for spec in TOOL_SPECS]

FREE_TOOLS = [spec["name"] for spec in TOOL_SPECS if spec["tier_access"]["free"]]

PAID_TOOLS = [spec["name"] for spec in TOOL_SPECS if not spec["tier_access"]["free"]]

NEEDS_ENV_TOOLS = [spec["name"] for spec in TOOL_SPECS if spec["requires_env"]]

# ============================================================================
# Pricing Configuration
# ============================================================================

TOOL_PRICES = {
    "fetch_price": "$0.005",
    "analyze_volatility": "$0.02",
    "aggregate_sentiment": "$0.01",
    "calculate_risk_score": "$0.03",
    "generate_market_report": "$0.15",
    **STOCKSMAXXING_TOOL_PRICES,
}

# Canonical HTTP paths (1:1 with tool names). Legacy aliases stay accepted.
TOOL_HTTP_PATHS = {
    "fetch_price": "/tools/fetch_price",
    "analyze_volatility": "/tools/analyze_volatility",
    "aggregate_sentiment": "/tools/aggregate_sentiment",
    "calculate_risk_score": "/tools/calculate_risk_score",
    "generate_market_report": "/tools/generate_market_report",
    # Free tool: routed like the paid ones but never gated (not in PAID_TOOLS).
    "payment_option_usage": "/tools/payment_option_usage",
    **STOCKSMAXXING_TOOL_HTTP_PATHS,
}

TOOL_HTTP_ALIASES = {
    "/tools/calculate_risk": "calculate_risk_score",
    "/tools/generate_report": "generate_market_report",
    # Short path sorts ahead of /tools/* on directories that example the first route.
    "/peg-gap": "tokenized_stock_peg_gap_radar",
}


def get_tool_price(tool_name: str) -> str:
    """Get price for a specific tool."""
    return TOOL_PRICES.get(tool_name, "$0.01")


def update_tool_price(tool_name: str, new_price: str):
    """Update tool pricing dynamically.
    
    Only called via operator dashboard action endpoint.
    
    Args:
        tool_name: Name of tool to update
        new_price: New price string (e.g., "$0.02")
        
    Raises:
        ValueError if tool not found
    """
    for spec in TOOL_SPECS:
        if spec["name"] == tool_name:
            spec.get("price", "")
            spec["price"] = new_price
            TOOL_PRICES[tool_name] = new_price
            return
    
    raise ValueError(f"Tool '{tool_name}' not found in registry")


# ============================================================================
# Tool Lookup Functions
# ============================================================================

def get_tool_spec(tool_name: str) -> dict | None:
    """Get specification for a tool by name."""
    for spec in TOOL_SPECS:
        if spec["name"] == tool_name:
            return spec
    return None


def http_path_to_tool(path: str) -> str | None:
    """Map an HTTP path (with or without /api prefix) to a registry tool name."""
    bare = (path or "").split("?")[0]
    if bare.startswith("/api/"):
        bare = bare[4:] or "/"
    for name, mapped in TOOL_HTTP_PATHS.items():
        if bare == mapped:
            return name
    return TOOL_HTTP_ALIASES.get(bare)


def list_all_tools() -> list[str]:
    """List all available tool names."""
    return EXPECTED_TOOL_NAMES.copy()


def list_free_tools() -> list[str]:
    """List tools available in free tier."""
    return FREE_TOOLS.copy()


def list_paid_tools() -> list[str]:
    """List pro/credit-required tools."""
    return PAID_TOOLS.copy()


def validate_tool_call(tool_name: str) -> tuple[bool, str]:
    """Validate if tool can be executed.
    
    Returns:
        (can_execute, message)
    """
    spec = get_tool_spec(tool_name)
    
    if not spec:
        return False, f"Unknown tool: {tool_name}"
    
    if spec["requires_env"]:
        # Would check for required env vars here
        pass
    
    return True, f"Tool '{tool_name}' is available"
