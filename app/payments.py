"""Paid catalog and x402 402-challenge builders over the live tool registry.

Pure functions so tests (and AgentCash discover/check) can assert catalog and
payment-required bodies without a chain. Buyer private keys never live here.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any
from urllib.parse import urlparse

from app.config import parse_price, settings
from app.payto_guard import CANONICAL_PAY_TO
from app.tools_registry import (
    PAID_TOOLS,
    TOOL_HTTP_ALIASES,
    TOOL_HTTP_PATHS,
    TOOL_PRICES,
    TOOL_SPECS,
    http_path_to_tool,
)

# Base mainnet USDC (native token for x402 exact scheme on eip155:8453).
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"

# Hosts allowed to appear in resource.url. Anything else falls back to the
# configured origin so a spoofed Host cannot redirect the USDC authorization.
_CANONICAL_HOSTS = frozenset({
    "sentinel.kwizzlesurp.com",
    "alpha-sentinel-mcp.vercel.app",
})

# Set for the duration of one HTTP request. public_base_url() reads it so
# 402 challenges, MCP, A2A, and /.well-known all name the host the buyer hit.
_request_base: ContextVar[str | None] = ContextVar("x402_request_base", default=None)

# Discovery order: unique Base tokenized-stock routes first (low COGS, no
# free public substitute), then computed scores, then the expensive bundle,
# then commodity feeds that compete with free APIs. Free tools sort last.
_ROUTE_PROFIT_RANK = {
    "tokenized_stock_peg_gap_radar": 0,
    "tokenized_stock_nav_deviation": 1,
    "tokenized_stock_research_brief": 2,
    "tokenized_stock_model_portfolio": 3,
    "tokenized_stock_corporate_action": 4,
    "tokenized_stock_lookup": 5,
    "tokenized_stock_list": 6,
    "tokenized_stock_seal_receipt": 7,
    "calculate_risk_score": 8,
    "generate_market_report": 9,
    "analyze_volatility": 10,
    "aggregate_sentiment": 11,
    "fetch_price": 12,
}


def configured_public_base() -> str:
    return settings.public_base_url.rstrip("/")


def public_base_url() -> str:
    override = _request_base.get()
    if override:
        return override.rstrip("/")
    return configured_public_base()


def request_public_base(request: Any | None) -> str:
    """Origin of this request when it is one of our seller hosts.

    x402 binds the USDC authorization to resource.url. A challenge that names
    alpha-sentinel-mcp.vercel.app while the buyer called sentinel.kwizzlesurp.com
    is dropped by strict clients and catalog monitors — a live 402 surface
    that never settles.
    """
    configured = configured_public_base()
    if request is None:
        return configured
    headers = getattr(request, "headers", None)
    if headers is None:
        return configured
    raw_host = headers.get("x-forwarded-host") or headers.get("host") or ""
    hostname = str(raw_host).split(",")[0].strip().lower().split(":")[0]
    if not hostname:
        return configured
    allowed = set(_CANONICAL_HOSTS)
    parsed = urlparse(configured)
    if parsed.hostname:
        allowed.add(parsed.hostname.lower())
    if hostname not in allowed:
        return configured
    raw_proto = headers.get("x-forwarded-proto") or ""
    proto = str(raw_proto).split(",")[0].strip().lower() or "https"
    if proto not in ("https", "http"):
        proto = "https"
    return f"{proto}://{hostname}"


def bind_request_base(request: Any | None):
    return _request_base.set(request_public_base(request))


def reset_request_base(token) -> None:
    _request_base.reset(token)


def _catalog_sort_key(name: str, is_free: bool) -> tuple[int, int, str]:
    if is_free:
        return (1, 100, name)
    return (0, _ROUTE_PROFIT_RANK.get(name, 50), name)


def seller_pay_to() -> str:
    """Configured seller receive address; defaults to Keith's Base USDC wallet."""
    return (settings.x402_pay_to_address or "").strip() or CANONICAL_PAY_TO


def settlement_network() -> str:
    return settings.x402_default_network


def tool_price_usd(tool_name: str) -> float:
    return parse_price(TOOL_PRICES.get(tool_name, settings.x402_default_price))


def usdc_atomic(price_usd: float) -> str:
    """USDC has 6 decimals; x402 amounts are integer atomic units as strings."""
    return str(int(round(float(price_usd) * 1_000_000)))


def tool_resource_url(tool_name: str, base: str | None = None) -> str:
    path = TOOL_HTTP_PATHS.get(tool_name, f"/tools/{tool_name}")
    return f"{(base or public_base_url())}{path}"


def paid_catalog(base_url: str | None = None, network: str | None = None,
                 *, include_free: bool = True) -> list[dict[str, Any]]:
    """Every catalogued tool (paid by default) with URL, method, USDC price, network.

    Free tools are included with price_usdc 0 / amount "0" when include_free is
    True so a single catalog describes the whole surface. Historically this
    returned paid-only, which left /catalog and /.well-known/paid-catalog
    disagreeing with /stats free_tools and with llms.txt (which lists free too).
    """
    base = (base_url or public_base_url()).rstrip("/")
    net = network or settlement_network()
    catalog: list[dict[str, Any]] = []
    for spec in TOOL_SPECS:
        name = spec["name"]
        is_free = bool(spec["tier_access"].get("free"))
        if not include_free and not is_free:
            continue
        if not include_free and name not in PAID_TOOLS:
            continue
        price_usd = tool_price_usd(name)
        catalog.append(
            {
                "name": name,
                "url": tool_resource_url(name, base),
                "method": "POST",
                "price": "free" if is_free else TOOL_PRICES.get(name, "$0.01"),
                "price_usdc": 0.0 if is_free else price_usd,
                "amount": "0" if is_free else usdc_atomic(price_usd),
                "network": None if is_free else net,
                "tier": "free" if is_free else "paid",
                "description": spec["description"].strip().split("\n", 1)[0].strip(),
            }
        )
    catalog.sort(key=lambda item: _catalog_sort_key(item["name"], item["tier"] == "free"))
    return catalog


def all_tool_resources(base_url: str | None = None) -> list[dict[str, Any]]:
    """Paid + free HTTP resources (llms.txt / storefront). Derived from registry."""
    base = (base_url or public_base_url()).rstrip("/")
    net = settlement_network()
    out: list[dict[str, Any]] = []
    for spec in TOOL_SPECS:
        name = spec["name"]
        free = bool(spec["tier_access"].get("free"))
        price_usd = tool_price_usd(name)
        out.append(
            {
                "name": name,
                "url": tool_resource_url(name, base),
                "method": "POST",
                "price": "free" if free else TOOL_PRICES.get(name, "$0.01"),
                "price_usdc": 0.0 if free else price_usd,
                "amount": "0" if free else usdc_atomic(price_usd),
                "network": None if free else net,
                "what": spec["description"].strip().split("\n", 1)[0].strip(),
                "params": {
                    k: (v.get("description") or k)
                    for k, v in (spec.get("inputSchema") or {}).get("properties", {}).items()
                },
            }
        )
    out.sort(key=lambda item: _catalog_sort_key(item["name"], item["price"] == "free"))
    return out


def payment_required_body(
    tool_name: str,
    *,
    resource_url: str | None = None,
    network: str | None = None,
    pay_to: str | None = None,
    price_usd: float | None = None,
) -> dict[str, Any]:
    """x402 payment-required payload (HTTP 402 body).

    Top-level network/payTo/amount/resource are required for AgentCash check;
    `accepts[]` follows the x402 exact-scheme challenge shape.
    """
    net = network or settlement_network()
    pay = pay_to or seller_pay_to()
    usd = tool_price_usd(tool_name) if price_usd is None else float(price_usd)
    amount = usdc_atomic(usd)
    resource = resource_url or tool_resource_url(tool_name)
    accept = {
        "scheme": "exact",
        "network": net,
        "maxAmountRequired": amount,
        "amount": amount,
        "resource": resource,
        "description": f"Alpha Sentinel {tool_name}",
        "mimeType": "application/json",
        "payTo": pay,
        "maxTimeoutSeconds": 300,
        "asset": USDC_BASE,
        "extra": {"name": "USDC", "version": "2"},
    }
    return {
        "x402Version": 1,
        "error": "Payment required",
        "network": net,
        "payTo": pay,
        "amount": amount,
        "resource": resource,
        "accepts": [accept],
    }


def payment_header_present(headers: Any) -> bool:
    if headers is None:
        return False
    getter = headers.get if hasattr(headers, "get") else lambda *_: None
    for key in ("PAYMENT-SIGNATURE", "X-PAYMENT", "payment-signature", "x-payment"):
        val = getter(key)
        if val:
            return True
    return False


def paid_tool_for_request_path(path: str) -> str | None:
    """Return the paid tool name for this HTTP path, or None if not gated."""
    name = http_path_to_tool(path)
    if name and name in PAID_TOOLS:
        return name
    # Alias table is already consulted by http_path_to_tool; keep a direct check.
    bare = path.split("?")[0]
    if bare.startswith("/api/"):
        bare = bare[4:]
    alias = TOOL_HTTP_ALIASES.get(bare)
    if alias and alias in PAID_TOOLS:
        return alias
    return None


def resource_url_from_path(path: str, request: Any | None = None) -> str:
    parsed = urlparse(path)
    bare = parsed.path or path
    if bare.startswith("/api/"):
        bare = bare[4:] or "/"
    if not bare.startswith("/"):
        bare = "/" + bare
    base = request_public_base(request) if request is not None else public_base_url()
    return f"{base}{bare}"
