"""Price feed module - CoinGecko API integration."""

import asyncio
import logging
import time
from datetime import UTC, datetime

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# CoinGecko free tier rate-limits per IP; one bounded retry turns most
# transient 429/502/503 into a successful read instead of a failed report.
_RETRY_STATUSES = {429, 502, 503}
_RETRY_DELAY_S = 1.0
_MAX_ATTEMPTS = 3

# Short-TTL cache so a report's price + volatility + risk calls share one
# upstream read per symbol instead of firing several CoinGecko requests in a
# burst (which is what trips the free-tier rate limit).
_PRICE_CACHE_TTL_S = 45.0
_HISTORY_CACHE_TTL_S = 300.0
_price_cache: dict[str, tuple[float, dict]] = {}
_history_cache: dict[tuple[str, int], tuple[float, list]] = {}
# Last good history series, kept after TTL so a CoinGecko 429 still fills a
# paid volatility/report call instead of 502ing after the buyer authorized.
_history_stale: dict[str, list] = {}


def _now_mono() -> float:
    return time.monotonic()


def _cache_get(cache: dict, key: str) -> dict | list | None:
    entry = cache.get(key)
    if not entry:
        return None
    expires_at, value = entry
    if expires_at < _now_mono():
        cache.pop(key, None)
        return None
    return value


def _cache_put(cache: dict, key: str, value: dict | list, ttl_s: float) -> None:
    cache[key] = (_now_mono() + ttl_s, value)


def _should_retry(response: "httpx.Response") -> bool:
    return response.status_code in _RETRY_STATUSES


async def _get_once(
    client: "httpx.AsyncClient",
    url: str,
    params: dict | None = None,
    headers: dict | None = None,
) -> "httpx.Response":
    return await client.get(url, params=params, headers=headers)


async def _get_with_retry(
    client: "httpx.AsyncClient",
    url: str,
    params: dict | None = None,
    headers: dict | None = None,
) -> "httpx.Response":
    """GET with a bounded retry (3 attempts) on rate-limit/blip statuses.

    CoinGecko's free tier 429s per IP, and a report needs several calls per
    symbol. Retrying with backoff lets a rate-limit blip clear within the
    request instead of producing an all-UNAVAILABLE report. Persistent
    failures return the last response so the caller can record the error.
    """
    backoff = _RETRY_DELAY_S
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        response = await _get_once(client, url, params=params, headers=headers)
        if not _should_retry(response):
            return response
        if attempt >= _MAX_ATTEMPTS:
            logger.warning(
                "CoinGecko %s on %s persisted after %d attempt(s)",
                response.status_code, url, attempt,
            )
            return response
        logger.warning(
            "CoinGecko %s on %s (attempt %d/%d); retrying",
            response.status_code, url, attempt, _MAX_ATTEMPTS,
        )
        await asyncio.sleep(backoff)
        backoff *= 1.6
    return response


SYMBOL_MAP = {
    "btc": "bitcoin",
    "eth": "ethereum",
    "sol": "solana",
    "ada": "cardano",
    "dot": "polkadot",
    "xrp": "ripple",
    "doge": "dogecoin",
    "bnb": "binancecoin",
    "avax": "avalanche-2",
    "link": "chainlink",
    "matic": "matic-network",
    "pol": "polygon-ecosystem-token",
    "wbtc": "wrapped-bitcoin",
    "ltc": "litecoin",
    "shib": "shiba-inu",
    "uni": "uniswap",
    "usdc": "usd-coin",
    "usdt": "tether",
}


def resolve_coingecko_id(symbol: str) -> str:
    """Resolve symbol or ticker to CoinGecko coin ID."""
    sym = symbol.lower().strip()
    return SYMBOL_MAP.get(sym, sym)


_COINBASE_PRODUCTS = {
    "btc": "BTC", "eth": "ETH", "sol": "SOL", "xrp": "XRP", "doge": "DOGE",
    "ada": "ADA", "avax": "AVAX", "link": "LINK", "dot": "DOT", "ltc": "LTC",
    "bch": "BCH", "etc": "ETC", "xlm": "XLM", "yfi": "YFI", "trx": "TRX",
}


def _looks_like_rate_limit(exc: BaseException) -> bool:
    text = f"{type(exc).__name__} {exc}".upper()
    return "429" in text or "TOO MANY REQUESTS" in text or "RATE LIMIT" in text


async def _fetch_price_coinbase_spot(symbol: str) -> dict | None:
    """Spot price from Coinbase, used only when CoinGecko is rate-limiting.

    Change and volume are unknown here, so they are None (never 0.0) and the
    caller renders them as unavailable rather than inventing a flat line.
    """
    product = _COINBASE_PRODUCTS.get(symbol.lower())
    if not product:
        return None
    url = f"https://api.exchange.coinbase.com/products/{product}-USD/ticker"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await _get_with_retry(client, url)
    except Exception:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
        price_usd = float(payload["price"])
    except Exception:
        return None
    return {
        "symbol": symbol.lower(),
        "coingecko_id": None,
        "price_usd": price_usd,
        "change_24h": None,
        "volume_24h": None,
        "price_source": "coinbase_spot",
        "timestamp": datetime.now(UTC).isoformat(),
    }


async def fetch_price_with_fallback(symbol: str) -> dict:
    """CoinGecko price, with a Coinbase spot fallback on rate limiting.

    The fallback keeps the price component usable when the free tier 429s a
    caller; unknown 24h change/volume are reported as None so no zero is
    fabricated.
    """
    try:
        return await fetch_price_from_coingecko(symbol)
    except Exception as exc:
        if not _looks_like_rate_limit(exc):
            raise
        fallback = await _fetch_price_coinbase_spot(symbol)
        if fallback is None:
            raise
        logger.warning("CoinGecko rate-limited %s; used Coinbase spot", symbol)
        return fallback


async def _history_via_range(coin_id: str, days: int, currency: str) -> list | None:
    """Fetch history via /market_chart/range and resample to daily points."""
    now = int(datetime.now(UTC).timestamp())
    start = now - days * 86400
    url = f"{settings.coingecko_base_url}/coins/{coin_id}/market_chart/range"
    params = {"vs_currency": currency, "from": start, "to": now}
    try:
        async with httpx.AsyncClient(timeout=settings.x402_http_timeout) as client:
            response = await _get_with_retry(client, url, params=params)
            response.raise_for_status()
            payload = response.json()
    except Exception:
        return None
    points = payload.get("prices") or []
    if not points:
        return None
    # One point per day, oldest first.
    by_day: dict[int, float] = {}
    for ts_ms, price in points:
        if price is None:
            continue
        day = int(ts_ms) // 86400000
        by_day[day] = float(price)
    return [{"timestamp": ts * 1000, "price": price} for ts, price in sorted(by_day.items())]


async def fetch_price_from_coingecko(symbol: str) -> dict:
    """Fetch real-time price from CoinGecko API.
    
    Args:
        symbol: Crypto symbol or ticker (e.g., 'btc', 'bitcoin', 'eth')
        
    Returns:
        Price data dict with symbol, price_usd, change_24h, volume
        
    Raises:
        HTTPError on API failure
    """
    coin_id = resolve_coingecko_id(symbol)
    cached_price = _cache_get(_price_cache, f"price:{coin_id}")
    if cached_price is not None:
        return cached_price
    url = f"{settings.coingecko_base_url}/simple/price"
    params = {
        "ids": coin_id,
        "vs_currencies": "usd",
        "include_24hr_change": "true",
        "include_24hr_vol": "true",
    }
    
    headers = {}
    if settings.coingecko_api_key:
        headers["x-cg-demo-api-key"] = settings.coingecko_api_key
    
    async with httpx.AsyncClient(timeout=settings.x402_http_timeout) as client:
        response = await _get_with_retry(client, url, params=params, headers=headers)
        response.raise_for_status()
        
        data = response.json()
        if coin_id not in data:
            raise ValueError(f"Symbol '{symbol}' (CoinGecko ID: '{coin_id}') not found on CoinGecko")
        
        price_data = data[coin_id]
        result = {
            "symbol": symbol.lower(),
            "coingecko_id": coin_id,
            "price_usd": price_data["usd"],
            "change_24h": price_data.get("usd_24h_change", 0.0),
            "volume_24h": price_data.get("usd_24h_vol", 0.0),
            "timestamp": datetime.now(UTC).isoformat(),
        }
        _cache_put(_price_cache, f"price:{coin_id}", result, _PRICE_CACHE_TTL_S)
        return result


async def get_price_history(
    symbol: str, 
    days: int = 1,
    currency: str = "usd"
) -> list[dict]:
    """Get historical price data for volatility calculations.
    
    Args:
        symbol: Crypto symbol
        days: Number of days of history (1-30)
        currency: Quote currency (default: USD)
        
    Returns:
        List of OHLCV data points
    """
    coin_id = resolve_coingecko_id(symbol)
    cache_key = f"history:{coin_id}:{days}"
    cached_history = _cache_get(_history_cache, cache_key)
    if cached_history is not None:
        return cached_history
    url = f"{settings.coingecko_base_url}/coins/{coin_id}/market_chart"
    params: dict[str, str | int] = {
        "vs_currency": currency,
        "days": min(days, 30),  # CoinGecko free tier limit
    }
    
    headers = {}
    if settings.coingecko_api_key:
        headers["x-cg-demo-api-key"] = settings.coingecko_api_key
    
    async with httpx.AsyncClient(timeout=settings.x402_http_timeout) as client:
        try:
            response = await _get_with_retry(client, url, params=params, headers=headers)
            response.raise_for_status()

            data = response.json()
            prices = data.get("prices", [])

            # Convert to structured format
            result = [
                {
                    "timestamp": ts,
                    "price": price,
                }
                for ts, price in prices
            ]
            _cache_put(_history_cache, cache_key, result, _HISTORY_CACHE_TTL_S)
            _history_stale[cache_key] = result
            return result
        except Exception:
            # Some gateways rate-limit /market_chart specifically. For short
            # windows fall back to /market_chart/range and resample daily so
            # the caller still gets usable OHLCV-shaped data.
            if days <= 7:
                ranged = await _history_via_range(coin_id, days, currency)
                if ranged is not None:
                    _cache_put(_history_cache, cache_key, ranged, _HISTORY_CACHE_TTL_S)
                    _history_stale[cache_key] = ranged
                    return ranged
            stale = _history_stale.get(cache_key)
            if stale:
                logger.warning(
                    "CoinGecko history unavailable for %s; serving last good series (%d pts)",
                    coin_id,
                    len(stale),
                )
                return stale
            raise


async def fetch_price_from_coinbase(symbol: str) -> dict:
    """Fetch spot price from Coinbase API fallback.
    
    Args:
        symbol: Crypto symbol or ticker (e.g., 'btc', 'eth')
    """
    base = symbol.upper()
    rev_map = {v: k.upper() for k, v in SYMBOL_MAP.items()}
    if symbol.lower() in rev_map:
        base = rev_map[symbol.lower()]
    url = f"https://api.coinbase.com/v2/prices/{base}-USD/spot"
    async with httpx.AsyncClient(timeout=settings.x402_http_timeout) as client:
        response = await client.get(url)
        response.raise_for_status()
        data = response.json()
        amount = float(data["data"]["amount"])
        return {
            "symbol": symbol.lower(),
            "coingecko_id": resolve_coingecko_id(symbol),
            "price_usd": amount,
            "change_24h": 0.0,
            "volume_24h": 0.0,
            "source": "coinbase_spot_fallback",
            "timestamp": datetime.now(UTC).isoformat(),
        }


async def fetch_price_endpoint(symbol: str) -> dict:
    """Main endpoint wrapper for price fetching (x402-gated).
    
    This function is called AFTER payment verification via x402.
    Direct calls should go through MCP tool interface.
    
    Args:
        symbol: Crypto symbol
        
    Returns:
        Structured price response
    """
    try:
        price_data = await fetch_price_from_coingecko(symbol)
        return {
            "success": True,
            "data": price_data,
            "source": "coingecko",
            "cost_usd": settings.price_feed_price_usd,
        }
    except Exception as e:
        logger.warning(f"CoinGecko price fetch failed ({e}), attempting Coinbase fallback...")
        try:
            price_data = await fetch_price_from_coinbase(symbol)
            return {
                "success": True,
                "data": price_data,
                "source": "coinbase_fallback",
                "cost_usd": settings.price_feed_price_usd,
            }
        except Exception as cb_err:
            logger.error(f"Price fetch error on all sources: {cb_err}")
            return {
                "success": False,
                "error": f"Failed to fetch price: {e!s} (fallback: {cb_err!s})",
                "symbol": symbol,
                "suggestions": ["btc", "eth", "sol", "ada", "dot"],
            }


def validate_symbol(symbol: str) -> bool:
    """Validate if symbol is supported by CoinGecko.
    
    Common symbols verified against CoinGecko's API:
    """
    popular_symbols = [
        "bitcoin", "ethereum", "solana", "cardano", "polkadot",
        "ripple", "dogecoin", "binancecoin", "avalanche-2", "chainlink",
        "polygon", "wrapped-bitcoin", "litecoin", "shiba-inu", "uniswap"
    ]
    sym = symbol.lower().strip()
    return sym in SYMBOL_MAP or sym in popular_symbols
