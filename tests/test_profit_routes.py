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


def test_bind_request_base_scopes_public_urls():
    from app.payments import public_base_url

    token = bind_request_base(_req("sentinel.kwizzlesurp.com"))
    try:
        assert public_base_url() == "https://sentinel.kwizzlesurp.com"
    finally:
        reset_request_base(token)
