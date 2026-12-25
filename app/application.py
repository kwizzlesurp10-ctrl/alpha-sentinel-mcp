"""Alpha Sentinel MCP Server - Main FastAPI application (Vercel + local)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.routing import APIRouter

from app.agent_surface import (
    X402_TRUST_VERIFICATION,
    agent_card,
    llms_txt,
    mcp_well_known,
    robots_txt,
    sitemap_xml,
    well_known_x402,
)
from app.commerce import CommerceLayer
from app.redis_client import command as redis_cmd
from app.config import settings
from app.intelligence.price_feed import fetch_price_endpoint
from app.intelligence.reports import generate_market_report_endpoint
from app.intelligence.risk import calculate_risk_score_endpoint
from app.intelligence.sentiment import aggregate_sentiment_endpoint
from app.intelligence.volatility import analyze_volatility_endpoint
from app.payments import (
    bind_request_base,
    paid_catalog,
    paid_tool_for_request_path,
    public_base_url,
    reset_request_base,
    resource_url_from_path,
)
from app.payto_guard import assert_pay_to_allowed
from app.rate_limit import allow_free_request
from app.sample_cache import get as sample_cache_get
from app.sample_cache import set as sample_cache_set
from app.tool_payment_gate import finalize_pending_payment, handle_paid_tool_request
from app.tools_registry import (
    FREE_TOOLS,
    TOOL_COUNT,
    TOOL_PRICES,
    list_all_tools,
    list_free_tools,
)
from app import x402_services as x402_module
from app.x402_services import X402Services

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Refuse retired seller wallets before serving any route.
assert_pay_to_allowed(settings.x402_pay_to_address)

app = FastAPI(
    title="Alpha Sentinel MCP Server",
    description=(
        "Peg-Gap on Base tokenized stocks: on-chain DEX price versus the underlying "
        "reference. NAV deviation, research briefs, and crypto research hooks follow. "
        "x402 USDC on Base. Research only — no trading."
    ),
    version="0.3.0",
    contact={"name": "Keith Severson", "email": settings.contact_email},
    docs_url="/openapi",
)

_ROOT_DIR = Path(__file__).resolve().parent.parent
_STATIC_DIR = _ROOT_DIR / "static"
_DOCS_DIR = _STATIC_DIR / "docs"
_SPA_INDEX = _ROOT_DIR / "dashboard" / "dist" / "index.html"
PLAYBOOK_SLUGS = {
    "automate-volatility-alerts",
    "integrate-predictive-alpha",
    "reduce-slippage-sentiment",
}

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

commerce_layer = CommerceLayer(settings)
x402_services = X402Services(settings)

# FastMCP HTTP is not mounted at /mcp — first-party Streamable HTTP JSON-RPC
# owns that path so initialize/tools/list work without the optional package.


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def _request_params(request: Request) -> dict:
    """Merge query string with JSON body so GET and POST both work."""
    params: dict = {k: v for k, v in request.query_params.multi_items()}
    if request.method in ("POST", "PUT", "PATCH"):
        try:
            body = await request.json()
        except Exception:
            body = None
        if isinstance(body, dict):
            params.update({k: v for k, v in body.items() if v is not None})
    return params


def _operator_authorized(request: Request) -> bool:
    token = settings.operator_token
    if not token:
        return False
    auth = request.headers.get("Authorization") or ""
    if auth.startswith("Bearer ") and auth[7:].strip() == token:
        return True
    return request.headers.get("X-Operator-Token") == token


def _agent_id_from_request(request: Request, path_agent: str | None = None) -> str:
    header = request.headers.get("X-Agent-Id") or request.headers.get("X-Agent-ID")
    if header:
        return header.strip()
    return path_agent or "anonymous"


def _as_list(value, default):
    if value is None:
        return default
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        if "," in value:
            return [part.strip() for part in value.split(",") if part.strip()]
        return [value]
    return default



async def _as_json_response(response):
    """Re-buffer a BaseHTTPMiddleware StreamingResponse into JSONResponse."""
    if isinstance(response, JSONResponse):
        return response
    body = b""
    if hasattr(response, "body_iterator"):
        async for chunk in response.body_iterator:
            body += chunk if isinstance(chunk, (bytes, bytearray)) else bytes(chunk)
    elif hasattr(response, "body"):
        raw = response.body
        body = raw if isinstance(raw, (bytes, bytearray)) else bytes(raw)
    try:
        content = json.loads(body.decode() or "null")
    except Exception:
        content = {"raw": body.decode("utf-8", errors="replace")}
    headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
    return JSONResponse(status_code=response.status_code, content=content, headers=headers)


def _drop_content_length(response):
    """Vercel's Python runtime raises if the streamed body exceeds Content-Length.

    BaseHTTPMiddleware re-buffers the downstream body and can emit more bytes
    than the length Starlette already wrote. Dropping the header lets the
    runtime frame the real body. This was 500ing POST /mcp and paid POSTs —
    the calls that have to succeed for a sale.
    """
    headers = getattr(response, "headers", None)
    if headers is not None and "content-length" in headers:
        del headers["content-length"]
    return response


@app.middleware("http")
async def normalize_vercel_api_path(request: Request, call_next):
    """Map Vercel function paths so routes resolve under /api/* and bare /*.

    Vercel may present:
      - /api
      - /api/health
      - /health (via rewrite)
      - /index / /index.py quirks
    """
    token = bind_request_base(request)
    try:
        return _drop_content_length(await _dispatch_http(request, call_next))
    finally:
        reset_request_base(token)


async def _dispatch_http(request: Request, call_next):
    path = request.scope.get("path", "") or "/"

    # Strip accidental script suffixes
    for junk in ("/index.py", "/index"):
        if path.endswith(junk):
            path = path[: -len(junk)] or "/"

    if path.startswith("/api/index"):
        path = path[len("/api/index") :] or "/"

    # If path is exactly the function root, treat as /
    if path in ("/api", "/api/"):
        path = "/"
    elif path.startswith("/api/"):
        # Keep /api/* as-is (routes are registered with /api prefix too)
        # Also expose bare path twin via duplicate router — no strip needed.
        pass

    if path != request.scope.get("path"):
        request.scope["path"] = path
        request.scope["raw_path"] = path.encode("utf-8")

    if "/sample" in path and request.method in ("GET", "POST"):
        client = request.client.host if request.client else "unknown"
        if not allow_free_request(client):
            return JSONResponse(
                status_code=429,
                content={"error": "rate_limit_exceeded", "retry_after_seconds": 60},
            )

    if request.method in ("GET", "POST", "PUT", "PATCH"):
        bare = path.split("?")[0]
        if bare.endswith("/sample"):
            return await call_next(request)
        tool_name = paid_tool_for_request_path(path)
        if tool_name:
            gate = await handle_paid_tool_request(
                request,
                tool_name,
                resource_url_from_path(path, request),
            )
            if gate is not None:
                return gate

    response = await call_next(request)
    from fastapi.responses import Response

    if getattr(request.state, "x402_pending", None) is not None:
        # BaseHTTPMiddleware wraps the downstream body as a StreamingResponse,
        # so re-buffer it into a JSONResponse before deferred settle/cache.
        response = await _as_json_response(response)
        response = await finalize_pending_payment(request, response)

    if hasattr(request.state, "x402_receipt_header") and isinstance(response, Response):
        receipt = request.state.x402_receipt_header
        if receipt:
            response.headers["PAYMENT-RESPONSE"] = receipt
            response.headers.setdefault(
                "Access-Control-Expose-Headers",
                "PAYMENT-REQUIRED,PAYMENT-RESPONSE",
            )
    return response


api = APIRouter(tags=["alpha-sentinel"])


@api.get("/", response_class=HTMLResponse, include_in_schema=False)
async def semantic_landing_page():
    """Serve the semantic HTML5 landing page for human & AI agent discovery."""
    for candidate in (_STATIC_DIR / "index.html", _ROOT_DIR / "index.html"):
        if candidate.is_file():
            return HTMLResponse(content=candidate.read_text(encoding="utf-8"))
    if _SPA_INDEX.is_file():
        return HTMLResponse(content=_SPA_INDEX.read_text(encoding="utf-8"))
    return JSONResponse(
        content={
            "service": "Alpha Sentinel MCP Server",
            "status": "operational",
            "health": "/health",
            "docs": "/docs",
            "mcp": "/.well-known/mcp.json",
        }
    )


@api.get("/mission-control", response_class=HTMLResponse, include_in_schema=False)
async def mission_control_spa():
    """Serve the interactive Mission Control SPA bundle if built."""
    if _SPA_INDEX.is_file():
        return HTMLResponse(content=_SPA_INDEX.read_text(encoding="utf-8"))
    for candidate in (_STATIC_DIR / "index.html", _ROOT_DIR / "index.html"):
        if candidate.is_file():
            return HTMLResponse(content=candidate.read_text(encoding="utf-8"))
    raise HTTPException(status_code=404, detail="Mission Control bundle not found")


@api.get("/docs", response_class=HTMLResponse, include_in_schema=False)
@api.get("/docs/", response_class=HTMLResponse, include_in_schema=False)
async def playbooks_index():
    """Serve the Use-Case Documentation & Playbooks hub."""
    index_path = _DOCS_DIR / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=404, detail="Playbooks index not found")
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"))


@api.get("/docs/{playbook}", response_class=HTMLResponse, include_in_schema=False)
async def playbook_article(playbook: str):
    """Serve an individual technical playbook article."""
    slug = playbook.removesuffix(".html")
    if slug in ("index", ""):
        return await playbooks_index()
    if slug not in PLAYBOOK_SLUGS:
        raise HTTPException(status_code=404, detail=f"Playbook '{playbook}' not found")
    article_path = _DOCS_DIR / f"{slug}.html"
    if not article_path.is_file():
        raise HTTPException(status_code=404, detail=f"Playbook '{slug}' file missing")
    return HTMLResponse(content=article_path.read_text(encoding="utf-8"))



@api.get("/x402/payment-options/usage")
async def payment_option_usage_http():
    """Free read-only counts for multi-rail x402 payment options."""
    from app.payment_option_usage import get_usage_report
    from app.payment_options import catalog_for_docs

    report = await get_usage_report()
    return {
        "success": True,
        "usage": report,
        "catalog": catalog_for_docs(),
    }


@api.get("/health")
async def health_check():
    from app.redis_client import ping as redis_ping

    x402_status = await x402_services.status() if x402_services else {"enabled": False}
    redis_status = await redis_ping()
    redis_ok = bool(redis_status.get("ok"))
    fac = str(x402_status.get("facilitator") or "")
    cdp_ok = bool(x402_status.get("cdp_credentials_configured"))
    fac_broken = fac.startswith("misconfigured") or (
        x402_status.get("enabled") and "eip155:8453" in str(x402_status.get("network") or "") and not cdp_ok
    )
    status = "healthy"
    if not redis_ok or fac_broken:
        status = "degraded"
    return {
        "status": status,
        "service": "alpha-sentinel-api",
        "version": "0.3.0",
        "timestamp": _now_iso(),
        "components": {
            "api": "running",
            "commerce": await commerce_layer.status(),
            "x402": x402_status,
            "redis": redis_status,
        },
    }


@api.get("/doctor")
async def doctor():
    """Ops readiness checks for Mission Control."""
    checks = []

    pay_to = settings.x402_pay_to_address
    checks.append(
        {
            "id": "pay_to",
            "name": "Seller receive address",
            "status": "pass" if pay_to else "fail",
            "message": f"Configured ({pay_to[:10]}…)" if pay_to else "X402_PAY_TO_ADDRESS missing",
            "fix": "Set X402_PAY_TO_ADDRESS in Vercel env (seller cold wallet only)",
        }
    )

    checks.append(
        {
            "id": "buyer_key",
            "name": "Buyer private key (must stay local)",
            "status": "pass" if not settings.evm_private_key else "warn",
            "message": "Not set on server (correct)"
            if not settings.evm_private_key
            else "EVM_PRIVATE_KEY is set on server — move to local-only",
            "fix": "Unset EVM_PRIVATE_KEY on Vercel; keep buyer key in ~/secrets only",
        }
    )

    checks.append(
        {
            "id": "network",
            "name": "Default settlement network",
            "status": "pass",
            "message": settings.x402_default_network,
        }
    )

    checks.append(
        {
            "id": "tools",
            "name": "Tool registry",
            "status": "pass" if TOOL_COUNT >= 5 else "fail",
            "message": f"{TOOL_COUNT} tools registered ({len(FREE_TOOLS)} free)",
        }
    )

    from app.redis_client import ping as redis_ping

    redis_status = await redis_ping()
    redis_ok = bool(redis_status.get("ok"))
    checks.append(
        {
            "id": "redis",
            "name": "Upstash Redis",
            "status": "pass" if redis_ok else ("fail" if redis_status.get("enabled") else "warn"),
            "message": "PONG"
            if redis_ok
            else redis_status.get("reason") or redis_status.get("error") or "not configured",
            "fix": "Install via `vercel integration add upstash/upstash-kv --plan free`",
        }
    )

    cg_ok = False
    cg_msg = "not probed"
    try:
        import httpx

        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(f"{settings.coingecko_base_url}/ping")
            cg_ok = r.status_code == 200
            cg_msg = f"HTTP {r.status_code}"
    except Exception as exc:
        cg_msg = str(exc)[:120]

    checks.append(
        {
            "id": "coingecko",
            "name": "CoinGecko reachability",
            "status": "pass" if cg_ok else "warn",
            "message": cg_msg,
            "fix": "Optional COINGECKO_API_KEY for higher rate limits",
        }
    )

    worst = "pass"
    for c in checks:
        if c["status"] == "fail":
            worst = "fail"
            break
        if c["status"] == "warn" and worst == "pass":
            worst = "warn"

    return {"status": worst, "timestamp": _now_iso(), "checks": checks}


_STOCK_SAMPLE_PRICE = {
    "tokenized_stock_peg_gap_radar": 0.03,
    "tokenized_stock_nav_deviation": 0.02,
    "tokenized_stock_research_brief": 0.05,
    "tokenized_stock_model_portfolio": 0.08,
}


def _stock_sample_payload(tool_name: str, args: dict) -> dict:
    """Free preview that cannot 502 and does not invent a live gap or NAV."""
    from app.payments import public_base_url
    from app.stocksmaxxing.disclaimer import DISCLAIMER_SHORT

    symbols = args.get("symbols")
    if isinstance(symbols, list) and symbols:
        symbol = str(symbols[0])
    elif isinstance(args.get("symbol"), str) and args["symbol"]:
        symbol = str(args["symbol"])
    else:
        symbol = "CRCLc"
    base = public_base_url().rstrip("/")
    return {
        "sample": True,
        "paid": False,
        "tool": tool_name,
        "fixed_input": args,
        "preview": {
            "truncated": True,
            "symbol": symbol,
            "catalog_excerpt": [
                {
                    "symbol": "CRCLc",
                    "name": "Circle Internet Group Inc.",
                    "chain": "base",
                }
            ],
            "withheld": (
                "Live DEX price, NAV, gap percent, and portfolio weights "
                "are not in this preview and are not invented here."
            ),
        },
        "disclaimer": DISCLAIMER_SHORT,
        "research_only": True,
        "not_investment_advice": True,
        "no_trading_or_execution": True,
        "us_person_trading_not_supported": True,
        "upsell_url": f"{base}/tools/{tool_name}",
        "price_usdc": _STOCK_SAMPLE_PRICE[tool_name],
    }


SAMPLE_INPUTS: dict[str, dict] = {
    "fetch_price": {"symbol": "btc"},
    "analyze_volatility": {"symbol": "btc", "window_minutes": 60, "z_threshold": 2.0},
    "aggregate_sentiment": {
        "symbols": ["btc", "eth"],
        "sources": ["news"],
        "window_minutes": 60,
    },
    "calculate_risk_score": {
        "symbols": ["btc", "eth"],
        "include_factors": ["volatility", "liquidity", "correlation"],
    },
    "generate_market_report": {
        "report_type": "daily",
        "symbols": ["btc", "eth"],
        "format": "json",
    },
    "tokenized_stock_list": {"query": "circle", "page_size": 5},
    "tokenized_stock_lookup": {"symbol": "CRCLc"},
    "tokenized_stock_nav_deviation": {"symbol": "CRCLc"},
    "tokenized_stock_corporate_action": {
        "corporate_action_id": "e82812a6-0b24-41c4-8ed1-322d1b466d33",
    },
    "tokenized_stock_research_brief": {"symbols": ["CRCLc", "RKTc"]},
    "tokenized_stock_seal_receipt": {
        "content_hash": "0x0000000000000000000000000000000000000000000000000000000000000001",
        "brief_id": "0000000000000001",
    },
    "tokenized_stock_peg_gap_radar": {"alert_threshold_pct": 2.0, "page_size": 10, "symbols": ["CRCLc"]},
    "tokenized_stock_model_portfolio": {
        "symbols": ["CRCLc", "RKTc"],
        "current_weights": {"CRCLc": 0.6, "RKTc": 0.4},
        "objective": "balanced",
    },
    # Free tool: no payment gate, and it had no preview entry so its
    # /sample route 404'd while every other tool did. Uses the same shape
    # as the underlying implementation (empty args -> aggregate rail usage).
    "payment_option_usage": {},
}


async def _run_tool_sample(tool_name: str) -> dict:
    cache_key = f"sample:{tool_name}"
    cached = sample_cache_get(cache_key)
    if cached is not None:
        return cached

    args = SAMPLE_INPUTS[tool_name]
    if tool_name in _STOCK_SAMPLE_PRICE:
        payload = _stock_sample_payload(tool_name, args)
        sample_cache_set(cache_key, payload)
        return payload

    from app.mcp_http import run_tool_sample

    result = await run_tool_sample(tool_name, args)
    payload = {
        "sample": True,
        "tool": tool_name,
        "fixed_input": args,
        "preview": result.get("structuredContent") or result,
        "upsell": f"Full access: POST /tools/{tool_name.replace('_score', '').replace('generate_market_report', 'generate_report')} with x402 payment",
    }
    sample_cache_set(cache_key, payload)
    return payload


@api.get("/tools/{tool_name}/sample")
@api.post("/tools/{tool_name}/sample")
async def tool_sample(tool_name: str):
    alias = {
        "calculate_risk": "calculate_risk_score",
        "generate_report": "generate_market_report",
    }.get(tool_name, tool_name)
    if alias not in SAMPLE_INPUTS:
        raise HTTPException(status_code=404, detail="unknown tool sample")
    try:
        return await _run_tool_sample(alias)
    except Exception as exc:
        logger.error("sample failed for %s: %s", tool_name, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@api.post("/mcp")
@api.post("/mcp/")
@api.post("/mcp/mcp")
async def mcp_jsonrpc(request: Request):
    """Streamable HTTP MCP JSON-RPC: initialize, tools/list, tools/call."""
    from app.mcp_http import handle_jsonrpc

    try:
        payload = await request.json()
    except Exception as exc:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}},
        )
    if isinstance(payload, list):
        results = []
        for item in payload:
            if isinstance(item, dict):
                resp = await handle_jsonrpc(item)
                if resp is not None:
                    results.append(resp)
        return JSONResponse(content=results)
    if not isinstance(payload, dict):
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
        )
    resp = await handle_jsonrpc(payload)
    if resp is None:
        return JSONResponse(status_code=204, content=None)
    return JSONResponse(content=resp)


@api.get("/mcp")
@api.get("/mcp/")
@api.get("/mcp/mcp")
async def mcp_http_info():
    from app.mcp_http import mcp_tools

    tools = mcp_tools()
    return {
        "transport": "streamable-http",
        "url": f"{public_base_url()}/mcp",
        "protocol": "mcp",
        "methods": ["initialize", "tools/list", "tools/call"],
        "status": "ONLINE",
        "toolsCount": len(tools),
        "tools": tools,
    }


@api.get("/tools/payment_option_usage")
@api.post("/tools/payment_option_usage")
async def http_payment_option_usage(request: Request):
    """Free, read-only: how often buyers paid with each advertised USDC rail."""
    from app.payment_option_usage import get_usage_report
    from app.payment_options import catalog_for_docs

    report = await get_usage_report()
    return {"success": True, "usage": report, "catalog": catalog_for_docs()}


@api.get("/tools/fetch_price")
@api.post("/tools/fetch_price")
async def http_fetch_price(request: Request):
    """Paid price feed (x402). Unpaid requests are rejected by middleware."""
    params = await _request_params(request)
    symbol = params.get("symbol")
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    try:
        return await fetch_price_endpoint(str(symbol))
    except Exception as e:
        logger.error("Price fetch failed: %s", e)
        raise HTTPException(status_code=502, detail=str(e)) from e


@api.get("/tools/analyze_volatility")
@api.post("/tools/analyze_volatility")
async def http_analyze_volatility(request: Request):
    params = await _request_params(request)
    symbol = params.get("symbol")
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    window_minutes = int(params.get("window_minutes") or 60)
    z_threshold = float(params.get("z_threshold") or 2.0)
    try:
        return await analyze_volatility_endpoint(str(symbol), window_minutes, z_threshold)
    except Exception as e:
        logger.error("Volatility analysis failed: %s", e)
        raise HTTPException(status_code=502, detail=str(e)) from e


@api.get("/tools/aggregate_sentiment")
@api.post("/tools/aggregate_sentiment")
async def http_aggregate_sentiment(request: Request):
    params = await _request_params(request)
    symbols = _as_list(params.get("symbols"), ["btc", "eth"])
    sources = params.get("sources")
    if sources is not None:
        sources = _as_list(sources, None)
    window_minutes = int(params.get("window_minutes") or 60)
    try:
        return await aggregate_sentiment_endpoint(symbols, sources, window_minutes)
    except Exception as e:
        logger.error("Sentiment analysis failed: %s", e)
        raise HTTPException(status_code=502, detail=str(e)) from e


async def _http_calculate_risk(request: Request):
    params = await _request_params(request)
    symbols = _as_list(params.get("symbols"), ["btc", "eth"])
    include_factors = _as_list(
        params.get("include_factors"), ["volatility", "liquidity", "correlation"]
    )
    try:
        return await calculate_risk_score_endpoint(symbols, include_factors)
    except Exception as e:
        logger.error("Risk calculation failed: %s", e)
        raise HTTPException(status_code=502, detail=str(e)) from e


@api.get("/tools/calculate_risk")
@api.post("/tools/calculate_risk")
async def http_calculate_risk(request: Request):
    return await _http_calculate_risk(request)


@api.get("/tools/calculate_risk_score")
@api.post("/tools/calculate_risk_score")
async def http_calculate_risk_score(request: Request):
    return await _http_calculate_risk(request)


async def _http_generate_report(request: Request):
    params = await _request_params(request)
    report_type = str(params.get("report_type") or "daily")
    symbols = _as_list(params.get("symbols"), ["btc", "eth"])
    fmt = str(params.get("format") or "json")
    try:
        return await generate_market_report_endpoint(report_type, symbols, fmt)
    except Exception as e:
        logger.error("Report generation failed: %s", e)
        raise HTTPException(status_code=502, detail=str(e)) from e


@api.get("/tools/generate_report")
@api.post("/tools/generate_report")
async def http_generate_report(request: Request):
    return await _http_generate_report(request)


@api.get("/tools/generate_market_report")
@api.post("/tools/generate_market_report")
async def http_generate_market_report(request: Request):
    return await _http_generate_report(request)


from app.stocksmaxxing.http import STOCKSMAXXING_HTTP_HANDLERS

for _tool_name, _handler in STOCKSMAXXING_HTTP_HANDLERS.items():
    api.add_api_route(
        f"/tools/{_tool_name}",
        _handler,
        methods=["GET", "POST"],
        name=f"stocksmaxxing_{_tool_name}",
    )

api.add_api_route(
    "/peg-gap",
    STOCKSMAXXING_HTTP_HANDLERS["tokenized_stock_peg_gap_radar"],
    methods=["GET", "POST"],
    name="peg_gap_short",
)


_STOCKSMAXXING_STATIC = _STATIC_DIR / "stocksmaxxing"


@api.get("/stocksmaxxing/peg-gap", response_class=HTMLResponse, include_in_schema=False)
async def stocksmaxxing_peg_gap_dashboard():
    """Peg-Gap Radar visual (research only)."""
    page = _STOCKSMAXXING_STATIC / "peg-gap.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="peg-gap dashboard not found")
    return HTMLResponse(content=page.read_text(encoding="utf-8"))


@api.get("/stocksmaxxing/api/peg-gap")
async def stocksmaxxing_peg_gap_public_api(
    request: Request,
    alert_threshold_pct: float = Query(default=2.0, ge=0.1, le=50.0),
    page_size: int = Query(default=25, ge=1, le=40),
):
    client = request.client.host if request.client else "unknown"
    if not allow_free_request(client):
        return JSONResponse(
            status_code=429,
            content={"error": "rate_limit_exceeded", "retry_after_seconds": 60},
        )
    from app.stocksmaxxing.services import peg_gap_public_preview

    return await peg_gap_public_preview(alert_threshold_pct=alert_threshold_pct, page_size=page_size)


@api.get("/stocksmaxxing/api/cron/warm-peg-gap")
async def stocksmaxxing_cron_warm_peg_gap(
    request: Request,
    alert_threshold_pct: float = Query(default=2.0, ge=0.1, le=50.0),
    page_size: int = Query(default=25, ge=1, le=40),
):
    """Refresh peg-gap KV snapshot (Vercel Cron or operator token)."""
    authorized = _operator_authorized(request)
    cron_secret = settings.peg_gap_cron_secret
    if cron_secret and request.headers.get("Authorization") == f"Bearer {cron_secret}":
        authorized = True
    if request.headers.get("x-vercel-cron") == "1":
        authorized = True
    if not authorized:
        raise HTTPException(status_code=401, detail="cron_or_operator_required")
    from app.stocksmaxxing.services import warm_peg_gap_snapshot

    return await warm_peg_gap_snapshot(alert_threshold_pct=alert_threshold_pct, page_size=page_size)


@api.get("/stocksmaxxing/verify-receipt")
@api.post("/stocksmaxxing/verify-receipt")
async def stocksmaxxing_verify_receipt(request: Request):
    """Public verify: recompute canonical hash and read onchain sealedAt (if configured)."""
    client = request.client.host if request.client else "unknown"
    if not allow_free_request(client):
        return JSONResponse(
            status_code=429,
            content={"error": "rate_limit_exceeded", "retry_after_seconds": 60},
        )
    params = await _request_params(request)
    attestation = params.get("canonical_attestation")
    if isinstance(attestation, str):
        try:
            attestation = json.loads(attestation)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    from app.stocksmaxxing.verify import verify_research_receipt_endpoint

    return await verify_research_receipt_endpoint(
        canonical_attestation=attestation if isinstance(attestation, dict) else None,
        content_hash=params.get("content_hash"),
        brief_id=params.get("brief_id"),
    )


@api.get("/.well-known/agent-card.json")
async def agent_card_endpoint():
    return agent_card()


@api.get("/.well-known/agent.json")
async def agent_json_endpoint():
    return agent_card()


@api.get("/.well-known/mcp")
@api.get("/.well-known/mcp.json")
@api.get("/.well-known/mcp/server-card.json")
async def mcp_manifest():
    return JSONResponse(content=mcp_well_known())


@api.get("/server.json")
async def server_json_endpoint():
    return JSONResponse(content=json.loads((_ROOT_DIR / "server.json").read_text(encoding="utf-8")))


@api.get("/.well-known/x402")
async def well_known_x402_endpoint():
    return well_known_x402()


@api.get("/.well-known/x402-trust.txt", response_class=PlainTextResponse)
async def well_known_x402_trust_txt():
    """Domain ownership proof for x402-trust.com provider verification."""
    return (
        X402_TRUST_VERIFICATION + "\n"
    )


@api.get("/.well-known/x402list.txt", response_class=PlainTextResponse, include_in_schema=False)
async def well_known_x402list_txt():
    """One-time x402 List owner-update proof. Public file, not a payment key.

    Request ecf56df2-aa96-4725-b21b-712cd585ae7d, expires 2026-12-28T10:09:52Z.
    An env value overrides the published line.
    """
    published = "x402list-verify-JvHqN-6uO1_FjB1AHVSI57EPQyEM4ONp5YY6FBoAzy4"
    token = (settings.x402list_ownership_token or published).strip()
    if not token:
        raise HTTPException(status_code=404, detail="x402list token is not set")
    return token if token.endswith("\n") else token + "\n"


@api.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt_endpoint():
    return llms_txt()


@api.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt_endpoint():
    return robots_txt()


@api.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml_endpoint():
    return Response(content=sitemap_xml(), media_type="application/xml")


@api.get("/catalog")
@api.get("/.well-known/paid-catalog")
async def paid_catalog_endpoint():
    """AgentCash-parseable paid catalog: URL, method, USDC price, network."""
    return {
        "service": "alpha-sentinel-mcp",
        "payment": "x402",
        "agentcash": True,
        "network": settings.x402_default_network,
        "tools": paid_catalog(),
    }


@api.get("/.well-known/paid-resources")
async def paid_resources_endpoint():
    return paid_catalog()


@api.get("/quota/{agent_id}")
async def get_quota(agent_id: str, request: Request):
    caller = _agent_id_from_request(request, agent_id)
    if caller != agent_id and not _operator_authorized(request):
        raise HTTPException(status_code=403, detail="quota visible for your agent id only")
    quota = await commerce_layer.get_quota(agent_id)
    return {
        "agent_id": agent_id,
        "tier": quota.tier,
        "remaining": quota.remaining,
        "remaining_calls": quota.remaining,
        "limit": quota.limit,
        "rate_limit_per_min": quota.rate_limit_per_min,
        "reset_at": quota.reset_at if quota.reset_at else None,
    }


@api.post("/upgrade/{agent_id}")
async def upgrade_to_pro_route(agent_id: str, request: Request):
    if not _operator_authorized(request):
        raise HTTPException(status_code=401, detail="operator token required")
    await commerce_layer.upgrade_to_pro(agent_id)
    quota = await commerce_layer.get_quota(agent_id)
    return {"agent_id": agent_id, "tier": quota.tier, "remaining": quota.remaining, "limit": quota.limit}


@api.post("/credits/{agent_id}")
async def purchase_credits_route(agent_id: str, request: Request, num_credits: int = 100):
    if not _operator_authorized(request):
        raise HTTPException(status_code=401, detail="operator token required")
    if num_credits <= 0 or num_credits > 100000:
        raise HTTPException(status_code=400, detail="num_credits must be 1..100000")
    remaining, cost = await commerce_layer.purchase_tool_credits(agent_id, num_credits)
    return {"agent_id": agent_id, "credits": num_credits, "cost_usd": cost, "remaining": remaining}


@api.get("/stats")
async def get_stats():
    stats = await commerce_layer.get_stats()
    commerce_status = await commerce_layer.status()
    return {
        "total_agents": stats.get("total_agents", 0),
        "free_tier_active": max(
            stats.get("free_active", 0), commerce_status.get("free_tier_count", 0)
        ),
        "pro_tier_active": max(
            stats.get("pro_active", 0), commerce_status.get("pro_tier_count", 0)
        ),
        "tool_credits_sold": stats.get("tool_credits_sold", 0),
        "revenue_today_usd": round(stats.get("revenue_today_usd", 0.0), 2),
        "calls_today": stats.get("calls_today", 0),
        "avg_latency_ms": stats.get("avg_latency_ms", 0.0),
        "tool_count": TOOL_COUNT,
        "active_tools": list_all_tools(),
        "free_tools": list_free_tools(),
        "pricing": TOOL_PRICES,
        "network": settings.x402_default_network,
        "pay_to_configured": bool(settings.x402_pay_to_address),
        "timestamp": _now_iso(),
    }


_PULSE_CHALLENGE_CACHE: dict[str, dict] = {}


def _build_pulse_challenge(resource_url: str) -> dict:
    cached = _PULSE_CHALLENGE_CACHE.get(resource_url)
    if cached:
        return cached

    from app.models import BuildSellerRequirementsInput

    built = x402_module.build_seller_requirements(
        BuildSellerRequirementsInput(
            network=x402_module.resolve_revenue_network(),
            pay_to=settings.x402_pay_to_address,
            price=settings.pulse_price,
            scheme="exact",
            description="Base Mainnet live block, gas fee, and transaction activity pulse report",
            resource_url=resource_url,
            mime_type="application/json",
            discoverable=settings.bazaar_discoverable,
            discovery_method="GET",
            discovery_input_example={"block_depth": 12},
            discovery_output_example={
                "network": "eip155:8453",
                "latest_block": 1,
                "blocks_sampled": 12,
                "avg_base_fee_gwei": 0.01,
            },
            service_name=(settings.bazaar_service_name or "Alpha Sentinel")[:32],
            service_tags=["base", "pulse", "gas", "x402"],
        )
    )
    try:
        from x402.http import decode_payment_required_header

        pr = decode_payment_required_header(built["payment_required_header"])
        pr_body = pr.model_dump(by_alias=True, exclude_none=True) if hasattr(pr, "model_dump") else dict(pr)
    except Exception:
        pr_body = {"error": "Payment required", "x402Version": 2}

    entry = {
        "header": built["payment_required_header"],
        "requirements": built.get("requirements") or [],
        "body": pr_body,
    }
    _PULSE_CHALLENGE_CACHE[resource_url] = entry
    return entry


def _pulse_402_response(challenge: dict, resource_url: str, extra: dict | None = None) -> JSONResponse:
    body = challenge["body"]
    reqs = challenge["requirements"]
    content = {
        **body,
        "x402Version": body.get("x402Version", 2),
        "error": (extra or {}).get("error") or body.get("error") or "Payment required",
        "network": x402_module.resolve_revenue_network(),
        "payTo": settings.x402_pay_to_address,
        "amount": reqs[0].get("amount") if reqs else None,
        "resource": resource_url,
        "accepts": body.get("accepts") or reqs,
    }
    if extra:
        content.update({k: v for k, v in extra.items() if v is not None})
    content = {k: v for k, v in content.items() if v is not None}
    return JSONResponse(
        status_code=402,
        content=content,
        headers={
            "PAYMENT-REQUIRED": challenge["header"],
            "Access-Control-Expose-Headers": "PAYMENT-REQUIRED,PAYMENT-RESPONSE",
        },
    )


@api.get("/pulse")
@api.post("/pulse")
async def get_pulse_report(request: Request, block_depth: int = Query(default=12, ge=1, le=100)):
    from app.deploy_env import is_vercel_production
    from app.pulse import generate_pulse_report
    from app.tool_payment_gate import (
        _seller_ready_for_settlement,
        payment_signature_from_request,
        settlement_receipt_header,
    )

    if is_vercel_production():
        ready, reason = _seller_ready_for_settlement()
        if not ready:
            return JSONResponse(
                status_code=503,
                headers={"Retry-After": "120"},
                content={"error": "x402_seller_misconfigured", "detail": reason},
            )

    resource_url = resource_url_from_path(str(request.url.path), request)
    try:
        challenge = _build_pulse_challenge(resource_url)
    except Exception as exc:
        logger.warning("Pulse challenge build failed: %s", exc)
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "30"},
            content={"error": "challenge_unavailable", "detail": str(exc)[:200]},
        )

    sig = payment_signature_from_request(request)
    if not sig:
        return _pulse_402_response(challenge, resource_url)

    verified = await x402_module.verify_from_headers(sig, challenge["header"])
    if not verified.get("is_valid"):
        return _pulse_402_response(
            challenge,
            resource_url,
            extra={
                "error": "Payment verification failed",
                "invalid_reason": verified.get("invalid_reason"),
            },
        )

    depth = block_depth
    if request.method == "POST":
        params = await _request_params(request)
        if params.get("block_depth") is not None:
            try:
                depth = max(1, min(int(params["block_depth"]), 100))
            except (TypeError, ValueError):
                pass

    try:
        report = await generate_pulse_report(depth)
    except Exception as exc:
        logger.error("Pulse generation failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    settled = await x402_module.settle_verified_payment(verified)
    if not settled.get("payment_settled"):
        return _pulse_402_response(
            challenge,
            resource_url,
            extra={
                "error": "Payment settlement failed",
                "invalid_reason": settled.get("settlement_error")
                or settled.get("invalid_reason")
                or "settlement_failed",
                "settlement_error": settled.get("settlement_error"),
            },
        )

    headers = {"Access-Control-Expose-Headers": "PAYMENT-REQUIRED,PAYMENT-RESPONSE"}
    receipt = settlement_receipt_header(settled.get("settlement"))
    if receipt:
        headers["PAYMENT-RESPONSE"] = receipt
    return JSONResponse(status_code=200, content=report, headers=headers)


@api.get("/ledger/{name}")
async def get_ledger(name: str, request: Request):
    if not _operator_authorized(request):
        raise HTTPException(status_code=401, detail="operator token required")
    if name not in ["spend", "revenue"]:
        raise HTTPException(status_code=400, detail="name must be 'spend' or 'revenue'")
    try:
        with open(f"ledger/{name}.jsonl", encoding="utf-8") as f:
            entries = [line.strip() for line in f if line.strip()]
        return {"name": name, "count": len(entries), "entries": entries[-100:]}
    except FileNotFoundError:
        # Vercel has no persistent local ledger; fall back to the Redis stats hash so the
        # operator view reflects live aggregates instead of an empty ledger.
        try:
            raw = await redis_cmd("HGETALL", commerce_layer.stats_key)
            pairs = list(zip(raw[0::2], raw[1::2])) if raw else []
            stats = {k: v for k, v in pairs}
            if name == "revenue":
                return {
                    "name": name,
                    "count": int(stats.get("tool_credits_sold", 0) or 0),
                    "entries": [
                        {"tool_credits_sold": stats.get("tool_credits_sold"),
                         "revenue_today_usd": stats.get("revenue_today_usd")}
                    ],
                }
            return {
                "name": name,
                "count": int(stats.get("total_agents", 0) or 0),
                "entries": [
                    {"total_agents": stats.get("total_agents"),
                     "free_active": stats.get("free_active"),
                     "pro_active": stats.get("pro_active"),
                     "calls_today": stats.get("calls_today")}
                ],
            }
        except Exception as e:  # noqa: BLE001
            return {"name": name, "count": 0, "entries": [], "error": str(e)}


@api.get("/wallet")
async def get_wallet_info():
    addr = settings.x402_pay_to_address
    return {
        "seller_receive_address": (addr[:10] + "…") if addr and len(addr) > 10 else addr,
        "network": settings.x402_default_network,
        "pay_to_configured": bool(addr),
        "buyer_key_on_server": bool(settings.evm_private_key),
    }


@api.get("/swarm/stats")
async def get_swarm_stats():
    if not settings.swarm_enabled:
        return {"enabled": False}
    return {"enabled": True, "status": "not_loaded_in_serverless_build"}


@api.post("/a2a")
async def a2a_jsonrpc(request: Request):
    """A2A JSON-RPC: message/send (Send Message) and tasks/get (Get Task)."""
    from app.a2a import handle_jsonrpc

    try:
        payload = await request.json()
    except Exception as exc:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}},
        )
    if not isinstance(payload, dict):
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
        )
    return JSONResponse(content=await handle_jsonrpc(payload))


# Register routes at root (local + bare rewrites) AND under /api (Vercel function paths)
app.include_router(api)
app.include_router(api, prefix="/api")


def custom_openapi():
    """AgentCash/x402scan read /openapi.json first — mark paid tools there."""
    from app.openapi_spec import decorate_openapi

    schema = get_openapi(
        title=app.title,
        version=app.version,
        openapi_version=app.openapi_version,
        description=app.description,
        routes=app.routes,
    )
    return decorate_openapi(schema)


app.openapi = custom_openapi  # type: ignore[method-assign]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port)


@api.get("/.well-known/402index-verify.txt", response_class=PlainTextResponse, include_in_schema=False)
async def index402_verify():
    return PlainTextResponse(content="ff4a4ed509882383c877223e0316519a9eb47d82eb3c6d8f8e87f24b1cbf9050\n")
