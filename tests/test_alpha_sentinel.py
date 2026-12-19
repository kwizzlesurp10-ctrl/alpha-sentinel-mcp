import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.application import app
from app.config import settings


@pytest_asyncio.fixture
async def client():
    """Create test client."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_root_endpoint(client):
    """`/` is reserved for Mission Control SPA; API discovery is /health."""
    response = await client.get("/")
    assert response.status_code in (200, 404)
    if response.status_code == 200:
        ctype = (response.headers.get("content-type") or "").lower()
        if "json" in ctype:
            data = response.json()
            assert data.get("service") or data.get("status") or data.get("health")


@pytest.mark.asyncio
async def test_health_check(client):
    """Test health check endpoint."""
    response = await client.get("/health")
    
    assert response.status_code == 200
    data = response.json()
    assert data["status"] in ("healthy", "degraded")
    assert "components" in data and "redis" in data["components"]
    assert "components" in data


@pytest.mark.asyncio
async def test_mcp_manifest(client):
    """Test MCP manifest generation."""
    response = await client.get("/.well-known/mcp")
    
    assert response.status_code == 200
    data = response.json()
    assert "mcpServers" in data
    assert "alpha-sentinel" in data["mcpServers"]
    assert "tools" in data["mcpServers"]["alpha-sentinel"]


@pytest.mark.asyncio
async def test_quota_endpoint(client):
    """Test quota retrieval for new agent."""
    agent_id = "test_agent_123"
    response = await client.get(f"/quota/{agent_id}")
    
    assert response.status_code == 200
    data = response.json()
    assert data["agent_id"] == agent_id
    assert data["tier"] == "free"
    assert data["remaining"] == settings.free_tier_monthly_quota
    assert data["rate_limit_per_min"] == settings.free_tier_rate_limit_per_min


@pytest.mark.asyncio
async def test_stats_endpoint(client):
    """Test statistics endpoint."""
    response = await client.get("/stats")
    
    assert response.status_code == 200
    data = response.json()
    assert "total_agents" in data
    assert "free_tier_active" in data
    assert "pro_tier_active" in data


@pytest.mark.asyncio
async def test_wallet_info(client):
    """Test wallet information endpoint (public only)."""
    response = await client.get("/wallet")
    
    assert response.status_code == 200
    data = response.json()
    # Should never expose full addresses
    if data.get("seller_receive_address"):
        assert len(data["seller_receive_address"]) < 50  # Truncated


# ============================================================================
# Intelligence Module Tests
# ============================================================================

from app.intelligence.price_feed import validate_symbol
from app.intelligence.volatility import calculate_z_score, classify_volatility


def test_validate_symbol():
    """Test symbol validation."""
    assert validate_symbol("btc") is True
    assert validate_symbol("ethereum") is True
    assert validate_symbol("nonexistent_coin_xyz") is False


def test_calculate_z_score():
    """Test Z-score calculation."""
    prices = [100.0, 101.0, 102.0, 100.5, 101.5]
    result = calculate_z_score(prices, threshold=2.0)
    
    assert result["anomalies_detected"] is False
    assert "mean" in result
    assert "std_dev" in result
    assert len(result["z_scores"]) == len(prices)


def test_calculate_z_score_with_anomaly():
    """Test Z-score with anomalous price point."""
    prices = [100.0, 100.0, 100.0, 100.0, 200.0]  # Last point is anomalous
    result = calculate_z_score(prices, threshold=1.5)
    
    assert result["anomalies_detected"] is True
    assert len(result["anomalies"]) > 0


def test_classify_volatility():
    """Test volatility classification."""
    assert classify_volatility("NORMAL") == "LOW"
    assert classify_volatility("MODERATE") == "MEDIUM"
    assert classify_volatility("HIGH") == "HIGH"
    assert classify_volatility("CRITICAL") == "CRITICAL"


# ============================================================================
# Tools Registry Tests
# ============================================================================

from app.tools_registry import (
    EXPECTED_TOOL_NAMES,
    FREE_TOOLS,
    PAID_TOOLS,
    TOOL_COUNT,
    get_tool_spec,
)


def test_tool_count_consistency():
    """Test that tool counts match specifications."""
    assert TOOL_COUNT == len(EXPECTED_TOOL_NAMES)
    assert TOOL_COUNT == 14  # crypto intel (5) + stocksmaxxing (8) + payment_option_usage (free)


def test_free_vs_paid_tools():
    """Test free/paid tool categorization."""
    assert "fetch_price" in PAID_TOOLS
    assert "fetch_price" not in FREE_TOOLS
    assert len(PAID_TOOLS) >= 1  # Most tools require credits
    assert set(FREE_TOOLS).isdisjoint(set(PAID_TOOLS))  # No overlap


def test_get_tool_spec():
    """Test tool specification lookup."""
    spec = get_tool_spec("fetch_price")
    assert spec is not None
    assert spec["name"] == "fetch_price"
    assert "inputSchema" in spec
    assert "description" in spec
    
    # Non-existent tool
    assert get_tool_spec("non_existent_tool") is None


# ============================================================================
# Integration Tests (requires mocked APIs)
# ============================================================================

@pytest.mark.asyncio
async def test_fetch_price_integration_requires_payment(client, mock_coingecko_api):
    """Paid HTTP path must not return price data without x402."""
    response = await client.post("/tools/fetch_price?symbol=btc")
    assert response.status_code == 402
    assert response.headers.get("PAYMENT-REQUIRED")


# ============================================================================
# Intelligence report integrity tests
# ============================================================================

def _good_symbol(symbol, price, change, sentiment="bullish", risk="LOW", vol="NORMAL"):
    return {
        "price": {"data": {"price_usd": price, "change_24h": change}},
        "volatility": {"data": {"alert_level": vol}},
        "sentiment": {"data": {"overall": {"sentiment": sentiment, "total_posts_analyzed": 12}}},
        "risk": {"data": {"individual": {symbol: {"risk_level": risk}}}},
    }


def _broken_price_symbol(symbol, err):
    return {
        "price": {"error": err},
        "volatility": {"data": {"alert_level": "NORMAL"}},
        "sentiment": {"data": {"overall": {"sentiment": "bearish"}}},
        "risk": {"data": {"individual": {symbol: {"risk_level": "UNKNOWN"}}}},
    }


def test_report_never_fabricates_zero_price_for_failed_symbol():
    """A 429 on one coin must not render as @$0.00 or as a valid signal."""
    from app.intelligence.reports import generate_executive_summary

    summary = generate_executive_summary(
        {"btc": _good_symbol("btc", 47608, -1.83),
         "eth": _broken_price_symbol("eth", "Client error '429 Too Many Requests'")},
        "daily",
    )
    assert summary["data_complete"] is False
    assert "eth" in summary["unavailable_symbols"]
    assert not any("@$0.00" in k for k in summary["key_signals"]), "fabricated zero price"
    assert any("UNAVAILABLE" in k for k in summary["key_signals"])
    assert summary["overall_market_trend"] in ("bullish", "neutral", "bearish")


def test_report_marks_all_data_incomplete_when_no_prices():
    from app.intelligence.reports import generate_executive_summary

    summary = generate_executive_summary({"btc": {"price": {"data": {}}}}, "daily")
    assert summary["data_complete"] is False
    assert "btc" in summary["unavailable_symbols"]
    assert summary["overall_market_trend"] == "unavailable"


def test_report_complete_when_all_symbols_resolve():
    from app.intelligence.reports import generate_executive_summary

    summary = generate_executive_summary(
        {"btc": _good_symbol("btc", 47608, -1.83),
         "eth": _good_symbol("eth", 1486.2, -0.21, sentiment="bearish")},
        "daily",
    )
    assert summary["data_complete"] is True
    assert summary["unavailable_symbols"] == []


def test_report_flags_component_failure_when_price_is_present():
    """A sentiment upstream failure must mark the symbol incomplete, not silently pass."""
    from app.intelligence.reports import generate_executive_summary

    bundle = {
        "btc": {
            "price": {"data": {"price_usd": 100.0, "change_24h": 1.0}},
            "volatility": {"data": {"alert_level": "NORMAL"}},
            "sentiment": {"data": {"overall": {"sentiment": "bullish"}, "components_failed": []}},
            "risk": {"data": {"individual": {"btc": {"risk_level": "LOW"}}}},
        },
        "eth": {
            "price": {"data": {"price_usd": 50.0, "change_24h": 0.5}},
            "volatility": {"data": {"alert_level": "NORMAL"}},
            "sentiment": {"success": False, "error": "upstream boom"},
            "risk": {"data": {"individual": {"eth": {"risk_level": "LOW"}}}},
        },
    }
    summary = generate_executive_summary(bundle, "daily")
    assert summary["data_complete"] is False
    assert "eth" in summary["unavailable_symbols"]
    eth_signal = next(k for k in summary["key_signals"] if k.startswith("ETH"))
    assert "sentiment=unknown" in eth_signal
    assert not any("@$0.00" in k for k in summary["key_signals"])


def test_macro_proxy_is_labelled_not_treated_as_failure():
    """Fear & Greed-only sentiment is lower quality but must not fail the report."""
    from app.intelligence.reports import generate_executive_summary

    bundle = {
        "btc": {
            "price": {"data": {"price_usd": 100.0, "change_24h": 1.0}},
            "volatility": {"data": {"alert_level": "NORMAL"}},
            "sentiment": {"data": {"overall": {"sentiment": "bearish", "total_posts_analyzed": 0},
                                   "sentiment_quality": "macro_proxy"},
                          "sentiment_quality": "macro_proxy"},
            "risk": {"data": {"individual": {"btc": {"risk_level": "LOW"}}}},
        }
    }
    summary = generate_executive_summary(bundle, "daily")
    assert summary["data_complete"] is True
    assert summary["unavailable_symbols"] == []


def test_risk_falls_back_to_shorter_history_when_7d_is_limited(monkeypatch):
    """A 429 on days=7 degrades to days=1 instead of failing the risk call."""
    import asyncio

    import app.intelligence.risk as R

    """A 429 on days=7 degrades to days=1 instead of failing the risk call."""
    import asyncio

    import app.intelligence.risk as R

    calls = []

    async def fake_history(symbol, days=1, currency="usd"):
        calls.append((symbol, days))
        if days == 7 and symbol == "eth":
            raise RuntimeError("429 Too Many Requests")
        return [{"timestamp": 1797152100000 + i * 60000, "price": 47000.0 - i} for i in range(60)]

    # risk.py imports get_price_history inside the function, so patch the
    # module it resolves from rather than the risk namespace.
    import app.intelligence.price_feed as pf

    monkeypatch.setattr(pf, "get_price_history", fake_history)

    async def fake_price(symbol):
        return {"symbol": symbol, "coingecko_id": "x", "price_usd": 47000.0,
                "change_24h": -1.0, "volume_24h": 1e10,
                "timestamp": "2026-12-14T00:00:00+00:00"}

    monkeypatch.setattr(pf, "fetch_price_from_coingecko", fake_price)

    out = asyncio.run(R.calculate_risk_score_endpoint(["eth"]))
    assert out["success"] is True
    # Top-level summary matches the per-symbol values.
    assert out["window_days"] == 1
    # Correlation describes the BTC series, which stayed on the 7d window.
    assert out["correlation_source"] == "btc_7d"
    assert calls[0] == ("eth", 7)
    assert ("eth", 1) in calls
    assert out["data"]["individual"]["eth"]["window_days"] == 1
    # BTC's 7d series is available, so its correlation uses the full window.
    assert out["data"]["individual"]["eth"]["correlation_source"] == "btc_7d"


def test_partial_report_is_delivered_and_flagged():
    """A report with one resolvable symbol is returned, not a bare 502."""
    import asyncio

    async def fail_eth(symbol):
        if symbol.lower() in ("eth", "ethereum"):
            # Non-rate-limit: the Coinbase fallback must not mask this failure.
            raise RuntimeError("upstream 502")
        return {"symbol": "btc", "coingecko_id": "bitcoin", "price_usd": 47000.0,
                "change_24h": -1.0, "volume_24h": 1e10,
                "timestamp": "2026-12-14T00:00:00+00:00"}

    import app.intelligence.reports as R
    original = R.fetch_price_with_fallback
    R.fetch_price_with_fallback = fail_eth
    try:
        out = asyncio.run(R.generate_market_report_endpoint("daily", ["btc", "eth"], "json"))
    finally:
        R.fetch_price_with_fallback = original

    assert out["success"] is True          # a report was produced
    assert out["metadata"]["data_complete"] is False
    assert out["metadata"]["data_quality"] == "partial"
    assert "eth" in out["metadata"]["failed_symbols"]
    assert any("UNAVAILABLE" in k for k in out["report"]["executive_summary"]["key_signals"])
    assert not any("@$0.00" in k for k in out["report"]["executive_summary"]["key_signals"])


def test_free_tool_has_sample_route():
    """The one free tool must be previewable like every other tool."""

    # Sample inputs must cover every free tool, or its /sample route 404s.
    from app.application import SAMPLE_INPUTS
    from app.tools_registry import FREE_TOOLS

    missing = [t for t in FREE_TOOLS if t not in SAMPLE_INPUTS]
    assert missing == [], f"free tools without sample inputs: {missing}"


def test_invalid_args_rejected_before_payment_gate():
    """Paid calls with malformed args fail before settle; unpaid probes still get x402 challenge."""
    import asyncio

    from app.mcp_http import handle_jsonrpc

    fake_payment_meta = {
        "x402/payment": {
            "x402Version": 2,
            "scheme": "exact",
            "network": "eip155:8453",
            "payload": {},
        }
    }

    async def call(name, args, meta=None):
        params = {"name": name, "arguments": args}
        if meta is not None:
            params["_meta"] = meta
        return await handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": params})

    bad_cases = [
        ("fetch_price", {"symbol": 123}, "not of type"),
        ("fetch_price", {}, "required property"),
        ("fetch_price", {"symbols": "btc"}, "required property"),
        ("analyze_volatility", {"symbol": "btc", "window_minutes": 99999}, "maximum"),
        ("analyze_volatility", {"symbol": "btc", "z_threshold": 0.0}, "minimum"),
        ("tokenized_stock_lookup", {}, "required property"),
    ]
    for name, args, needle in bad_cases:
        # Paid caller: MUST reject malformed arguments before verify/settle (never charge).
        paid_res = asyncio.run(call(name, args, meta=fake_payment_meta))
        paid_result = paid_res.get("result") or {}
        assert paid_result.get("isError") is True, f"{name} {args} should fail validation"
        paid_text = paid_result["content"][0]["text"]
        assert "Invalid arguments" in paid_text, f"{name} {args}: {paid_text[:120]}"
        assert needle in paid_text, f"{name} {args}: expected {needle!r} in {paid_text[:120]}"
        assert "x402Version" not in paid_text, f"paid bad args must not re-challenge/settle"

        # Unpaid probe (x402-trust / Bazaar): MUST still receive x402 PaymentRequired + input_hint.
        unpaid_res = asyncio.run(call(name, args))
        unpaid_result = unpaid_res.get("result") or {}
        assert unpaid_result.get("isError") is True
        sc = unpaid_result.get("structuredContent") or {}
        assert sc.get("x402Version") == 2, f"unpaid probe {name} {args} missing x402 challenge"
        assert sc.get("accepts"), f"unpaid probe {name} {args} missing accepts[]"
        assert needle in (sc.get("input_hint") or ""), f"expected hint containing {needle!r}"

    # A valid unpaid call returns the 402 challenge without an input_hint.
    ok = asyncio.run(call("fetch_price", {"symbol": "btc"}))
    ok_sc = ok["result"]["structuredContent"]
    assert ok_sc["x402Version"] == 2 and "input_hint" not in ok_sc


def test_initialize_negotiates_modern_mcp_protocol_versions():
    """x402-trust and modern MCP clients negotiate 2025-03-26 / 2025-06-18 / 2025-11-25."""
    import asyncio

    from app.mcp_http import handle_jsonrpc

    for ver in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
        resp = asyncio.run(handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": ver,
                "capabilities": {},
                "clientInfo": {"name": "x402-trust", "version": "1.0"},
            },
        }))
        assert "error" not in resp, f"initialize failed for {ver}: {resp}"
        assert resp["result"]["protocolVersion"] == ver


@pytest.mark.asyncio
async def test_x402_trust_mcp_probe_succeeds_on_all_four_mcp_paths(client):
    """Simulate x402-trust's full MCP handshake + unpaid paywall probe on all 4 failing URLs."""
    for path in ("/mcp", "/mcp/mcp", "/api/mcp", "/api/mcp/mcp"):
        init = await client.post(
            path,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "x402-trust", "version": "1.0"},
                },
            },
        )
        assert init.status_code == 200, f"{path} initialize failed: {init.text}"
        init_body = init.json()
        assert "error" not in init_body
        assert init_body["result"]["protocolVersion"] == "2025-06-18"

        listed = await client.post(
            path,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert listed.status_code == 200
        tools = listed.json()["result"]["tools"]
        assert any(t["name"] == "fetch_price" for t in tools)

        # Unpaid probe with empty arguments must yield valid x402 v2 PaymentRequired.
        probe = await client.post(
            path,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "fetch_price", "arguments": {}},
            },
        )
        assert probe.status_code == 200
        res = probe.json()["result"]
        assert res["isError"] is True
        sc = res["structuredContent"]
        assert sc["x402Version"] == 2
        assert sc["accepts"][0]["amount"] == "5000"
        assert res["_meta"]["x402/payment-required"]["x402Version"] == 2

        # Empty {} non-JSON-RPC POST must return -32600 instead of 204.
        bad = await client.post(path, json={})
        assert bad.status_code == 200
        assert bad.json()["error"]["code"] == -32600


def test_initialize_rejects_unsupported_protocol_version():
    """A version we do not implement is an error, not an echo."""
    import asyncio

    from app.mcp_http import handle_jsonrpc

    resp = asyncio.run(handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "1999-01-01", "capabilities": {},
                   "clientInfo": {"name": "x", "version": "0"}},
    }))
    assert resp["error"]["code"] == -32602
    assert "Unsupported protocol version" in resp["error"]["message"]


def test_initialize_echoes_served_version_when_supported():
    import asyncio

    from app.mcp_http import handle_jsonrpc, PROTOCOL_VERSION

    resp = asyncio.run(handle_jsonrpc({
        "jsonrpc": "2.0", "id": 2, "method": "initialize",
        "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                   "clientInfo": {"name": "x", "version": "0"}},
    }))
    assert "error" not in resp
    assert resp["result"]["protocolVersion"] == PROTOCOL_VERSION


@pytest.mark.asyncio
async def test_free_tool_http_route_is_not_gated(client):
    """The free tool must answer over HTTP without a payment challenge."""
    r = await client.get("/tools/payment_option_usage")
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body.get("success") is True
    assert "usage" in body


def test_paid_catalog_includes_free_tools_with_zero_price(client):
    """Catalog and /stats must agree on what is free."""
    import asyncio

    from app.payments import paid_catalog
    from app.tools_registry import FREE_TOOLS, PAID_TOOLS

    catalog = paid_catalog()
    names = {item["name"]: item for item in catalog}
    assert set(PAID_TOOLS) <= set(names)
    for free in FREE_TOOLS:
        assert free in names, f"free tool {free} missing from catalog"
        assert names[free]["price_usdc"] == 0
        assert names[free]["amount"] == "0"
        assert names[free]["network"] is None
        assert names[free]["tier"] == "free"
    # Paid entries keep a network and a nonzero amount.
    for paid in PAID_TOOLS:
        assert names[paid]["network"] is not None
        assert float(names[paid]["amount"]) > 0


def test_report_aborts_when_no_symbol_resolves():
    """If nothing resolves, return an error rather than an all-UNAVAILABLE report."""
    import asyncio

    async def boom(symbol):
        # Non-rate-limit so the price fallback cannot rescue the all-fail case.
        raise RuntimeError("upstream 500")

    import app.intelligence.reports as R
    original = R.fetch_price_with_fallback
    R.fetch_price_with_fallback = boom
    try:
        out = asyncio.run(R.generate_market_report_endpoint("daily", ["btc", "eth"], "json"))
    finally:
        R.fetch_price_with_fallback = original
    assert out["success"] is False
    assert "report" not in out
    assert out["metadata"]["data_quality"] == "unavailable"
    assert out["metadata"]["symbols_analyzed"] == 0
    assert "failed_symbols" in out


def test_report_reuses_warmed_history_for_risk(monkeypatch):
    """Risk must not cause a second history burst per symbol."""
    import asyncio

    import app.intelligence.reports as R
    import app.intelligence.price_feed as pf

    history_calls = []

    async def counting_history(symbol, days=1, currency="usd"):
        history_calls.append((symbol, days))
        return [{"timestamp": 1797152100000, "price": 47000.0}] * 50

    monkeypatch.setattr(pf, "get_price_history", counting_history)
    monkeypatch.setattr(R, "get_price_history", counting_history)

    async def fake_price(symbol):
        return {"symbol": symbol, "coingecko_id": "x", "price_usd": 47000.0,
                "change_24h": -1.0, "volume_24h": 1e10,
                "timestamp": "2026-12-14T00:00:00+00:00"}

    monkeypatch.setattr(R, "fetch_price_with_fallback", fake_price)

    async def fake_vol(symbol, window_minutes=60, z_threshold=2.0, history=None):
        return {"success": True, "data": {"alert_level": "NORMAL", "data_points": len(history or [])}}

    monkeypatch.setattr(R, "analyze_volatility_endpoint", fake_vol)

    async def fake_risk(symbols, include_factors=None):
        return {"success": True, "data": {"individual": {symbols[0]: {"risk_level": "LOW"}}}}

    monkeypatch.setattr(R, "calculate_risk_score_endpoint", fake_risk)

    async def fake_sent(symbols, sources=None, window_minutes=60):
        return {"success": True,
                "data": {"overall": {"sentiment": "neutral", "total_posts_analyzed": 5},
                         "by_symbol": {s: {"total_posts": 5, "macro_proxy": False} for s in symbols}},
                "sentiment_quality": "symbol_level", "components_failed": []}

    monkeypatch.setattr(R, "aggregate_sentiment_endpoint", fake_sent)

    out = asyncio.run(R.generate_market_report_endpoint("daily", ["btc", "eth"], "json"))
    # One warm-up read per symbol, plus whatever the components themselves need.
    warm = [c for c in history_calls if c[1] == 7]
    assert len(warm) == 2, f"expected one 7d read per symbol, got {warm}"
    # Neither component should trigger a separate history fetch.
    assert len(history_calls) == 2, f"expected exactly 2 history calls total, got {history_calls}"
    assert out["metadata"]["data_complete"] is True


def test_report_exposes_risk_window_summary_top_level(monkeypatch):
    """window_days/correlation_source must be readable without unwrapping symbols."""
    import asyncio

    import app.intelligence.reports as R

    async def fake_price(symbol):
        return {"symbol": symbol, "coingecko_id": "x", "price_usd": 47000.0,
                "change_24h": -1.0, "volume_24h": 1e10,
                "timestamp": "2026-12-14T00:00:00+00:00"}

    monkeypatch.setattr(R, "fetch_price_with_fallback", fake_price)

    async def fake_hist(symbol, days=1, currency="usd"):
        return [{"timestamp": 1797152100000 + i * 60000, "price": 47000.0 - i} for i in range(60)]

    import app.intelligence.price_feed as pf
    monkeypatch.setattr(pf, "get_price_history", fake_hist)

    async def fake_vol(symbol, window_minutes=60, z_threshold=2.0, history=None):
        return {"success": True, "data": {"alert_level": "NORMAL"}}

    monkeypatch.setattr(R, "analyze_volatility_endpoint", fake_vol)

    async def fake_risk(symbols, include_factors=None):
        return {"success": True,
                "data": {"individual": {s: {"risk_level": "LOW",
                                           "window_days": 7,
                                           "correlation_source": "btc_7d"}
                                        for s in symbols}}}

    monkeypatch.setattr(R, "calculate_risk_score_endpoint", fake_risk)

    async def fake_sent(symbols, sources=None, window_minutes=60):
        return {"success": True,
                "data": {"overall": {"sentiment": "neutral", "total_posts_analyzed": 3}},
                "sentiment_quality": "symbol_level", "components_failed": []}

    monkeypatch.setattr(R, "aggregate_sentiment_endpoint", fake_sent)

    out = asyncio.run(R.generate_market_report_endpoint("daily", ["btc", "eth"], "json"))
    md = out["metadata"]
    assert md["risk_window_days"] == 7
    assert md["risk_correlation_source"] == "btc_7d"
    # Per-symbol copies also present, same values.
    for s in ("btc", "eth"):
        assert out["report"]["intelligence_by_coin"][s]["risk_window_days"] == 7
        assert out["report"]["intelligence_by_coin"][s]["risk_correlation_source"] == "btc_7d"


def test_report_marks_mixed_windows_when_symbols_differ(monkeypatch):
    """Disagreeing windows report "mixed" instead of silently picking one."""
    import asyncio

    import app.intelligence.reports as R

    async def fake_price(symbol):
        return {"symbol": symbol, "coingecko_id": "x", "price_usd": 47000.0,
                "change_24h": -1.0, "volume_24h": 1e10,
                "timestamp": "2026-12-14T00:00:00+00:00"}

    monkeypatch.setattr(R, "fetch_price_with_fallback", fake_price)

    async def fake_hist(symbol, days=1, currency="usd"):
        return [{"timestamp": 1797152100000 + i * 60000, "price": 47000.0 - i} for i in range(60)]

    import app.intelligence.price_feed as pf
    monkeypatch.setattr(pf, "get_price_history", fake_hist)

    async def fake_vol(symbol, window_minutes=60, z_threshold=2.0, history=None):
        return {"success": True, "data": {"alert_level": "NORMAL"}}

    monkeypatch.setattr(R, "analyze_volatility_endpoint", fake_vol)

    async def fake_risk(symbols, include_factors=None):
        # BTC on 7d, ETH on 1d: the summary must say "mixed".
        window = 7 if symbols[0] == "btc" else 1
        return {"success": True,
                "data": {"individual": {s: {"risk_level": "LOW",
                                           "window_days": window,
                                           "correlation_source": "btc_7d"}
                                        for s in symbols}}}

    monkeypatch.setattr(R, "calculate_risk_score_endpoint", fake_risk)

    async def fake_sent(symbols, sources=None, window_minutes=60):
        return {"success": True,
                "data": {"overall": {"sentiment": "neutral", "total_posts_analyzed": 3}},
                "sentiment_quality": "symbol_level", "components_failed": []}

    monkeypatch.setattr(R, "aggregate_sentiment_endpoint", fake_sent)

    out = asyncio.run(R.generate_market_report_endpoint("daily", ["btc", "eth"], "json"))
    assert out["metadata"]["risk_window_days"] == "mixed"
    assert out["report"]["intelligence_by_coin"]["btc"]["risk_window_days"] == 7
    assert out["report"]["intelligence_by_coin"]["eth"]["risk_window_days"] == 1


def test_price_fallback_uses_coinbase_when_coingecko_rate_limited(monkeypatch):
    """Rate limit falls back to a real spot price; unknown fields stay None."""
    import asyncio

    import app.intelligence.price_feed as pf

    calls = []

    class CoinGecko429(Exception):
        pass

    async def coingecko_429(symbol):
        calls.append(("coingecko", symbol))
        raise RuntimeError("429 Too Many Requests")

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"price": "1455.26"}

    async def coinbase_get(self, url, *args, **kwargs):
        calls.append(("coinbase", url))
        return FakeResponse()

    monkeypatch.setattr(pf, "fetch_price_from_coingecko", coingecko_429)
    monkeypatch.setattr(pf.httpx.AsyncClient, "get", coinbase_get, raising=False)
    monkeypatch.setattr(pf, "_RETRY_DELAY_S", 0)

    price = asyncio.run(pf.fetch_price_with_fallback("eth"))
    assert price["price_usd"] == 1455.26
    assert price["price_source"] == "coinbase_spot"
    assert price["change_24h"] is None
    assert price["volume_24h"] is None
    assert ("coinbase", "https://api.exchange.coinbase.com/products/ETH-USD/ticker") in calls


def test_summary_renders_unknown_change_as_na_not_zero():
    """A fallback price with no 24h change must not print a flat 0.00%."""
    from app.intelligence.reports import generate_executive_summary

    bundle = {
        "eth": {
            "price": {"data": {"price_usd": 1455.26, "change_24h": None,
                               "volume_24h": None, "price_source": "coinbase_spot"}},
            "volatility": {"data": {"alert_level": "NORMAL"}},
            "sentiment": {"data": {"overall": {"sentiment": "neutral", "total_posts_analyzed": 3},
                                   "sentiment_quality": "symbol_level"},
                          "sentiment_quality": "symbol_level"},
            "risk": {"data": {"individual": {"eth": {"risk_level": "LOW"}}}},
        }
    }
    summary = generate_executive_summary(bundle, "daily")
    signal = next(k for k in summary["key_signals"] if k.startswith("ETH @"))
    assert "change=n/a" in signal
    assert "vol=n/a" in signal
    assert "0.00%" not in signal


def test_history_falls_back_to_range_endpoint(monkeypatch):
    """A 429 on /market_chart falls back to /market_chart/range, resampled daily."""
    import asyncio

    import app.intelligence.price_feed as pf

    calls = []

    class FakeResponse:
        def __init__(self, payload, status=200):
            self._payload = payload
            self.status_code = status

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    async def fake_get(self, url, *args, **kwargs):
        calls.append(str(url))
        if "market_chart/range" in str(url):
            return FakeResponse({"prices": [
                [1797152100000, 47000.0],
                [1797238500000, 47010.0],
                [1797324900000, 47020.0],
            ]})
        return FakeResponse({"prices": []}, 429)

    monkeypatch.setattr("httpx.AsyncClient.get", fake_get)
    monkeypatch.setattr(pf, "_RETRY_DELAY_S", 0)

    history = asyncio.run(pf.get_price_history("btc", days=3))
    assert len(history) == 3, history
    assert all("timestamp" in point and "price" in point for point in history)
    assert any("market_chart/range" in call for call in calls)

    # Cached: a second read costs no extra upstream call.
    calls.clear()
    again = asyncio.run(pf.get_price_history("btc", days=3))
    assert again == history
    assert calls == []


def test_price_feed_uses_short_ttl_cache(monkeypatch):
    """Second read within the TTL is served without another upstream call."""
    import asyncio

    import app.intelligence.price_feed as pf

    calls = []

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"bitcoin": {"usd": 47000, "usd_24h_change": -1.0, "usd_24h_vol": 1e10}}

        def raise_for_status(self):
            return None

    async def counting_get(self, url, *args, **kwargs):
        calls.append(url)
        return FakeResponse()

    monkeypatch.setattr("httpx.AsyncClient.get", counting_get)
    monkeypatch.setattr(pf, "_RETRY_DELAY_S", 0)

    first = asyncio.run(pf.fetch_price_from_coingecko("btc"))
    second = asyncio.run(pf.fetch_price_from_coingecko("btc"))
    assert first["price_usd"] == second["price_usd"] == 47000
    assert len(calls) == 1, "second read should come from cache"


def test_price_feed_retries_one_transient_429(monkeypatch):
    """A single 429 is retried; the read succeeds instead of failing the tool."""
    import app.intelligence.price_feed as pf

    calls = []

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"bitcoin": {"usd": 47000, "usd_24h_change": -1.0, "usd_24h_vol": 1e10}}

        def raise_for_status(self):
            return None

    async def flaky_get(self, url, *args, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            resp = FakeResponse()
            resp.status_code = 429
            return resp
        return FakeResponse()

    monkeypatch.setattr("httpx.AsyncClient.get", flaky_get)
    monkeypatch.setattr(pf, "_RETRY_DELAY_S", 0)

    import asyncio

    price = asyncio.run(pf.fetch_price_from_coingecko("btc"))
    assert price["price_usd"] == 47000
    assert len(calls) == 2, "expected exactly one retry"


def test_price_feed_gives_up_after_bounded_retries(monkeypatch):
    """A persistently 429ing endpoint fails rather than looping forever."""
    import asyncio

    import app.intelligence.price_feed as pf

    calls = []

    class FakeResponse:
        status_code = 429

        def json(self):
            return {}

        def raise_for_status(self):
            return None

    async def always_429(self, url, *args, **kwargs):
        calls.append(url)
        return FakeResponse()

    monkeypatch.setattr("httpx.AsyncClient.get", always_429)
    monkeypatch.setattr(pf, "_RETRY_DELAY_S", 0)

    with pytest.raises(Exception):
        asyncio.run(pf.fetch_price_from_coingecko("btc"))
    assert len(calls) == pf._MAX_ATTEMPTS, "must stop after bounded attempts"
    assert pf._MAX_ATTEMPTS == 3, "bounded to a couple of retries, not unbounded"


def test_sentiment_proxy_is_labelled_as_macro_not_social():
    """The Fear & Greed proxy must be identifiable as a macro proxy."""
    from app.intelligence.sentiment import _symbol_sentiment_from_fng

    fng = {"source": "alternative.me_fear_greed", "index_value": 22,
           "classification": "Extreme Fear", "category": "bearish",
           "score": -0.56, "timestamp": "1767000000"}
    rec = _symbol_sentiment_from_fng("btc", fng)
    assert rec["macro_proxy"] is True
    assert rec["is_symbol_sentiment"] is False
    assert rec["total_posts"] == 0
    assert "note" in rec


# ============================================================================
# Helper Fixtures
# ============================================================================

# mock_coingecko_api lives in tests/conftest.py (shared, patches live httpx).
