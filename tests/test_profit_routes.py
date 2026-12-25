"""Profitability route invariants: challenge host matches the buyer, catalog leads with margin."""

from types import SimpleNamespace

from app.payments import (
    paid_catalog,
    request_public_base,
    reset_request_base,
    bind_request_base,
    resource_url_from_path,
)


def _req(host: str, proto: str = "https"):
    return SimpleNamespace(headers={"host": host, "x-forwarded-proto": proto})


def test_sentinel_host_is_the_payment_resource():
    request = _req("sentinel.kwizzlesurp.com")
    assert request_public_base(request) == "https://sentinel.kwizzlesurp.com"
    url = resource_url_from_path("/tools/tokenized_stock_peg_gap_radar", request)
    assert url == "https://sentinel.kwizzlesurp.com/tools/tokenized_stock_peg_gap_radar"


def test_vercel_alias_stays_on_its_own_host():
    request = _req("alpha-sentinel-mcp.vercel.app")
    assert resource_url_from_path("/tools/fetch_price", request).startswith(
        "https://alpha-sentinel-mcp.vercel.app/tools/fetch_price"
    )


def test_spoofed_host_does_not_redirect_settlement():
    request = _req("evil.example")
    url = resource_url_from_path("/tools/fetch_price", request)
    assert "evil.example" not in url
    assert url.endswith("/tools/fetch_price")


def test_catalog_leads_with_high_margin_stock_routes():
    names = [item["name"] for item in paid_catalog() if item["tier"] == "paid"]
    assert names[0] == "tokenized_stock_peg_gap_radar"
    assert names.index("tokenized_stock_research_brief") < names.index("fetch_price")
    assert names.index("calculate_risk_score") < names.index("fetch_price")
    assert names[-1] == "fetch_price"


def test_discovery_copy_leads_with_peg_gap_and_does_not_invent_social():
    from app.agent_surface import agent_card, mcp_well_known
    from app.mcp_http import tools_list_result
    from app.tools_registry import get_tool_spec

    card = agent_card()
    paid_skills = [s for s in card["skills"] if s["price_usdc"] != "free"]
    assert paid_skills[0]["id"] == "tokenized_stock_peg_gap_radar"
    assert card["name"] == "Alpha Sentinel Peg-Gap"
    assert card["description"].startswith("Peg-Gap")

    tools = tools_list_result()["tools"]
    assert tools[0]["name"] == "tokenized_stock_peg_gap_radar"
    manifest = mcp_well_known()
    assert manifest["tools"][0]["name"] == "tokenized_stock_peg_gap_radar"
    assert manifest["description"].startswith("Peg-Gap")
    assert manifest["version"] == "0.3.0"

    sentiment = get_tool_spec("aggregate_sentiment")["description"].lower()
    assert "fear" in sentiment and "greed" in sentiment
    assert "twitter" not in sentiment
    assert "reddit" not in sentiment
    price = get_tool_spec("fetch_price")["description"].lower()
    assert "coingecko" in price and "coinbase" in price and "45" in price


def test_published_trust_key_is_not_a_forged_payto_signature():
    from app.agent_surface import ownership_proofs, well_known_x402

    proofs = ownership_proofs()
    assert len(proofs) == 1
    assert proofs[0].startswith("x402-trust-verification=v1:")
    assert "ownershipProofs" in well_known_x402()
    assert well_known_x402()["ownershipProofs"] == proofs


def test_mcp_challenge_uses_the_caller_host():
    from app.mcp_x402_payment import mcp_resource_url

    token = bind_request_base(_req("sentinel.kwizzlesurp.com"))
    try:
        assert mcp_resource_url("tokenized_stock_peg_gap_radar") == (
            "https://sentinel.kwizzlesurp.com/tools/tokenized_stock_peg_gap_radar"
        )
    finally:
        reset_request_base(token)

    token = bind_request_base(_req("alpha-sentinel-mcp.vercel.app"))
    try:
        assert mcp_resource_url("fetch_price").startswith(
            "https://alpha-sentinel-mcp.vercel.app/tools/fetch_price"
        )
    finally:
        reset_request_base(token)


def test_bind_request_base_scopes_public_urls():
    from app.payments import public_base_url

    token = bind_request_base(_req("sentinel.kwizzlesurp.com"))
    try:
        assert public_base_url() == "https://sentinel.kwizzlesurp.com"
    finally:
        reset_request_base(token)
