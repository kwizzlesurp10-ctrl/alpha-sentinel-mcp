"""The machine-readable storefront surface: /llms.txt, /.well-known/x402, A2A agent card."""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.payments import (
    all_tool_resources,
    paid_catalog,
    public_base_url,
    settlement_network,
)
from app.tools_registry import TOOL_COUNT, TOOL_SPECS


def _base() -> str:
    return public_base_url()


X402_TRUST_VERIFICATION = (
    "x402-trust-verification=v1:"
    "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAES7UjJ9XFU1xMwtXSfsSyOnBoTxMBdKTvypTHDwxiWeIzJ5k3JLtJRDtBo435MFhItcelm_1GFzzsF3ltaL6tjA"
)


def ownership_proofs() -> list[str]:
    """Published origin verification, if one exists.

    settings.ownership_proofs wins when set. Otherwise the x402-trust
    verification key already served at /.well-known/x402-trust.txt is
    published. That key is not a payTo signature; none is invented here.
    """
    configured = [p.strip() for p in settings.ownership_proofs.split(",") if p.strip()]
    if configured:
        return configured
    return [X402_TRUST_VERIFICATION]


def paid_resources() -> list[dict[str, Any]]:
    """HTTP resources derived from the live tool registry (free + paid)."""
    return all_tool_resources()


def well_known_x402() -> dict[str, Any]:
    """Machine manifest of the paid surface, content from live config."""
    catalog = paid_catalog()
    return {
        "version": 1,
        "x402_version": 2,
        "service": "alpha-sentinel-mcp",
        "base_url": _base(),
        "networks": [settlement_network()],
        "payment_header": "PAYMENT-SIGNATURE",
        "challenge_header": "PAYMENT-REQUIRED",
        "receipt_header": "PAYMENT-RESPONSE",
        "resources": [item["url"] for item in catalog],
        "resource_details": catalog,
        "catalog": catalog,
        **({"ownershipProofs": ownership_proofs()} if ownership_proofs() else {}),
        "mcp": {
            "manifest": f"{_base()}/.well-known/mcp",
            "manifest_json": f"{_base()}/.well-known/mcp.json",
            "streamable_http": f"{_base()}/mcp",
            "url": f"{_base()}/mcp",
        },
        "a2a": {
            "agent_card": f"{_base()}/.well-known/agent-card.json",
            "jsonrpc": f"{_base()}/a2a",
        },
        "docs": f"{_base()}/llms.txt",
        "playbooks": f"{_base()}/docs",
        "agentcash": {
            "discover": f"{_base()}/.well-known/x402",
            "payment": "x402",
            "asset": "USDC",
        },
    }


def llms_txt() -> str:
    lines = [
        "# Alpha Sentinel Peg-Gap",
        "",
        "> Peg-Gap radar for Base tokenized stocks: on-chain DEX price versus the underlying reference. NAV deviation, research briefs, and model portfolios follow. Crypto price, volatility, and a market-wide Fear & Greed proxy are the hook, not the product.",
        "> Pay-per-call HTTP and MCP over x402: USDC on Base, no API key, no signup. Unpaid preview: POST /tools/{name}/sample.",
        "> **No trading. No order execution.** Research only. Coinbase tokenized stocks are not offered to U.S. persons.",
        "",
        "## Paid Resources",
        "",
    ]
    for r in paid_resources():
        price = r["price"] if r["price"] == "free" else f"{r['price']} USDC per call"
        lines.append(f"### {r['name']} — {price}")
        lines.append(f"`{r['method']} {r['url']}`")
        lines.append("")
        lines.append(r["what"])
        for k, v in r["params"].items():
            lines.append(f"- `{k}`: {v}")
        lines.append("")
    return "\n".join(lines)


def agent_card() -> dict[str, Any]:
    """A2A Protocol v0.3 Agent Card for ecosystem discovery.

    Skills are 1:1 with TOOL_SPECS. `url` is the JSON-RPC Send Message / Get Task
    endpoint. Payment is advertised as x402 + AgentCash (USDC).
    """
    base = _base()
    network = settlement_network()
    from app.tools_registry import TOOL_PRICES

    skills = [
        {
            "id": spec["name"],
            "name": spec["name"],
            "description": spec["description"].strip(),
            "price_usdc": "free"
            if spec["tier_access"].get("free")
            else TOOL_PRICES.get(spec["name"], "$0.01"),
            "tags": ["crypto", "market-intelligence", "x402", "agentcash", "base", "a2a"],
            "inputModes": ["application/json", "text/plain"],
            "outputModes": ["application/json"],
        }
        for spec in TOOL_SPECS
    ]

    return {
        "name": "Alpha Sentinel Peg-Gap",
        "description": (
            "Peg-Gap radar for Base tokenized stocks: on-chain DEX price versus "
            "the underlying reference, then NAV deviation and research briefs. "
            "x402 USDC on Base. Research only — no trading."
        ),
        "url": f"{base}/a2a",
        "preferredTransport": "JSONRPC",
        "version": "0.3.0",
        "protocolVersion": "0.3.0",
        "provider": {
            "organization": "SEVTECH",
            "url": "https://github.com/kwizzlesurp10-ctrl/alpha-sentinel-mcp",
        },
        "documentationUrl": f"{base}/llms.txt",
        "defaultInputModes": ["application/json", "text/plain"],
        "defaultOutputModes": ["application/json"],
        "supportedInterfaces": [
            {
                "url": f"{base}/a2a",
                "protocolBinding": "JSONRPC",
                "protocolVersion": "0.3",
            },
        ],
        "additionalInterfaces": [
            {"url": f"{base}/a2a", "transport": "JSONRPC"},
            {"url": f"{base}/mcp", "transport": "HTTP"},
        ],
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "extendedAgentCard": False,
            "extensions": [
                {
                    "uri": "https://github.com/google-agentic-commerce/a2a-x402/blob/main/spec/v0.2",
                    "description": "x402 micropayments for A2A skills (USDC on Base).",
                    "required": False,
                },
                {
                    "uri": "https://github.com/google-a2a/a2a-x402/v0.1",
                    "description": "Legacy a2a-x402 extension URI.",
                    "required": False,
                },
            ],
        },
        "skills": skills,
        "securitySchemes": {
            "x402": {
                "type": "apiKey",
                "in": "header",
                "name": "PAYMENT-SIGNATURE",
                "description": (
                    f"x402 micropayments (USDC) on {network}. "
                    "AgentCash discover/check/fetch compatible."
                ),
            },
            "agentcash": {
                "type": "apiKey",
                "in": "header",
                "name": "X-PAYMENT",
                "description": (
                    f"AgentCash x402 pay-per-call. USDC on {network}. "
                    "npx agentcash@latest discover this origin, then fetch."
                ),
            },
        },
        "security": [
            {},
            {"x402": []},
            {"agentcash": []},
        ],
    }


def mcp_well_known() -> dict[str, Any]:
    """Remote MCP registration document (Streamable HTTP + Protocol SEO manifest)."""
    from app.tools_registry import TOOL_PRICES
    from app.tools_registry import TOOL_SPECS as specs

    base = _base()
    http_url = f"{base}/mcp"
    network = settlement_network()
    return {
        "$schema": "https://static.modelcontextprotocol.io/schemas/2025-09-29/server.schema.json",
        "schema_version": "1.0",
        "protocolVersion": "2024-11-05",
        "name": "io.github.kwizzlesurp10-ctrl/alpha-sentinel-mcp",
        "title": "Alpha Sentinel — Predictive Alpha & On-chain Market Intelligence",
        "version": "0.3.0",
        "description": (
            "Peg-Gap on Base tokenized stocks: on-chain DEX price versus the underlying "
            "reference, plus NAV deviation, research briefs, and model portfolios. "
            "Crypto price, volatility, and a market-wide Fear & Greed proxy are secondary. "
            "x402 USDC on Base. Research only — no trading."
        ),
        "keywords": [
            "Tokenized Stocks",
            "Peg-Gap",
            "x402",
            "Base",
            "On-chain Market Intelligence",
            "NAV Deviation",
            "Agent-Ready Market Research Data",
            "Volatility",
            "MCP Server",
            "AgentCash",
        ],
        "homepage": base,
        "documentation": f"{base}/docs",
        "llms_txt": f"{base}/llms.txt",
        "playbooks": [
            {
                "slug": "automate-volatility-alerts",
                "title": "How to Automate Crypto Volatility Alerts for Research Agents",
                "url": f"{base}/docs/automate-volatility-alerts",
            },
            {
                "slug": "integrate-predictive-alpha",
                "title": "Integrating Predictive Alpha Feeds via MCP & x402",
                "url": f"{base}/docs/integrate-predictive-alpha",
            },
            {
                "slug": "reduce-slippage-sentiment",
                "title": "Grounding Agent Research with Real-Time Sentiment Aggregation",
                "url": f"{base}/docs/reduce-slippage-sentiment",
            },
        ],
        "x402": {
            "version": 2,
            "network": network,
            "asset": "USDC",
            "discovery": f"{base}/.well-known/x402",
            "payment_header": "PAYMENT-SIGNATURE",
            "challenge_header": "PAYMENT-REQUIRED",
            "receipt_header": "PAYMENT-RESPONSE",
        },
        "remotes": [
            {
                "type": "streamable-http",
                "url": http_url,
            }
        ],
        "mcpServers": {
            "alpha-sentinel": {
                "url": http_url,
                "type": "streamable-http",
                "transport": "streamable-http",
                "command": "python",
                "args": ["run_stdio.py"],
                "description": (
                    "Alpha Sentinel — Predictive Alpha & On-chain Market Intelligence "
                    "(x402 Monetized API for Agent-Ready Market Research Data; research only)"
                ),
                "tools": specs,
            }
        },
        "url": http_url,
        "streamableHttpUrl": http_url,
        "transport": "streamable-http",
        "tools": [
            {
                "name": t["name"],
                "description": t["description"][:280],
                "inputSchema": t["inputSchema"],
                "price": TOOL_PRICES.get(t["name"], "$0.01"),
                "free_tier": t["tier_access"]["free"],
                "endpoint": f"{base}/tools/{t['name']}",
            }
            for t in specs
        ],
        "count": TOOL_COUNT,
        "http_base": f"{base}/tools",
    }


def robots_txt() -> str:
    """Protocol SEO robots.txt explicitly allowing x402, AI/MCP, and search crawlers."""
    base = _base()
    return "\n".join(
        [
            "# Alpha Sentinel Market Intelligence — Protocol SEO & Agent Discovery",
            "User-agent: x402",
            "User-agent: x402-bot",
            "User-agent: x402scan",
            "User-agent: AgentCash",
            "Allow: /",
            "Allow: /.well-known/mcp.json",
            "Allow: /.well-known/mcp",
            "Allow: /.well-known/x402",
            "Allow: /.well-known/agent-card.json",
            "Allow: /server.json",
            "Allow: /docs",
            "Allow: /llms.txt",
            "",
            "User-agent: Googlebot",
            "User-agent: Google-Extended",
            "Allow: /",
            "Allow: /.well-known/mcp.json",
            "Allow: /.well-known/mcp",
            "Allow: /.well-known/x402",
            "Allow: /.well-known/agent-card.json",
            "Allow: /server.json",
            "Allow: /docs",
            "Allow: /llms.txt",
            "",
            "User-agent: GPTBot",
            "User-agent: ClaudeBot",
            "User-agent: PerplexityBot",
            "Allow: /",
            "Allow: /.well-known/mcp.json",
            "Allow: /.well-known/mcp",
            "Allow: /.well-known/x402",
            "Allow: /.well-known/agent-card.json",
            "Allow: /server.json",
            "Allow: /docs",
            "Allow: /llms.txt",
            "",
            "User-agent: *",
            "Allow: /",
            "Allow: /.well-known/mcp.json",
            "Allow: /.well-known/mcp",
            "Allow: /.well-known/x402",
            "Allow: /.well-known/agent-card.json",
            "Allow: /server.json",
            "Allow: /docs",
            "Allow: /llms.txt",
            "",
            f"Sitemap: {base}/sitemap.xml",
            "",
        ]
    )


def sitemap_xml() -> str:
    """XML Sitemap for Search Engines and Protocol Indexers."""
    base = _base()
    paths = [
        ("/", "1.0", "daily"),
        ("/docs", "0.9", "weekly"),
        ("/docs/automate-volatility-alerts", "0.8", "weekly"),
        ("/docs/integrate-predictive-alpha", "0.8", "weekly"),
        ("/docs/reduce-slippage-sentiment", "0.8", "weekly"),
        ("/.well-known/mcp.json", "0.9", "daily"),
        ("/.well-known/x402", "0.9", "daily"),
        ("/llms.txt", "0.8", "daily"),
    ]
    url_entries = "\n".join(
        f"  <url>\n    <loc>{base}{path}</loc>\n    <changefreq>{freq}</changefreq>\n    <priority>{prio}</priority>\n  </url>"
        for path, prio, freq in paths
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{url_entries}\n"
        "</urlset>\n"
    )

