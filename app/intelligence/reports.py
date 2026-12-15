"""Market report generation module - Comprehensive analysis synthesis."""

import logging
from datetime import UTC, datetime

from app.config import settings
from app.intelligence.price_feed import (
    fetch_price_from_coingecko,
    fetch_price_with_fallback,
    get_price_history,
)
from app.intelligence.risk import calculate_risk_score_endpoint
from app.intelligence.sentiment import aggregate_sentiment_endpoint
from app.intelligence.volatility import analyze_volatility_endpoint

logger = logging.getLogger(__name__)


def _report_risk_summary(intelligence_bundle, symbols) -> dict:
    """Summarise the risk history window / correlation source across symbols.

    All symbols agreeing on a window or source yields that value; disagreement
    yields "mixed"; no data yields None. Kept separate from the per-symbol
    bundle so the summary has exactly one definition.
    """
    windows = [
        intelligence_bundle.get(s, {}).get("risk_window_days")
        for s in symbols
        if intelligence_bundle.get(s, {}).get("risk_window_days") is not None
    ]
    sources = [
        intelligence_bundle.get(s, {}).get("risk_correlation_source")
        for s in symbols
        if intelligence_bundle.get(s, {}).get("risk_correlation_source")
    ]
    window = windows[0] if len(set(windows)) == 1 else ("mixed" if windows else None)
    source = sources[0] if len(set(sources)) == 1 else ("mixed" if sources else None)
    return {"window_days": window, "correlation_source": source}


async def generate_market_report_endpoint(
    report_type: str = "daily",
    symbols: list[str] | None = None,
    format: str = "json"
) -> dict:
    """Generate comprehensive market intelligence report.
    
    Combines price data, volatility, sentiment, and risk into a single report.
    
    Report types:
    - daily: 24-hour overview with key metrics
    - weekly: 7-day trends and patterns  
    - monthly: 30-day strategic analysis
    
    Args:
        report_type: Type of report (daily/weekly/monthly)
        symbols: Coins to include (default: BTC, ETH)
        format: Output format (json/pdf)
        
    Returns:
        Comprehensive market report
        
    Raises:
        ValueError for invalid parameters
    """
    try:
        # Validate parameters
        valid_types = ["daily", "weekly", "monthly"]
        if report_type not in valid_types:
            raise ValueError(f"Report type must be one of: {valid_types}")
        
        if format not in ["json", "pdf"]:
            raise ValueError("Format must be 'json' or 'pdf'")
        
        # Default symbols
        if symbols is None:
            symbols = ["bitcoin", "ethereum"]
        
        # Calculate lookback period
        lookback_days = {"daily": 1, "weekly": 7, "monthly": 30}[report_type]
        
        # Gather all intelligence data. Upstream failures are recorded per symbol
        # with the real error; they are never substituted with zeros or defaults.
        intelligence_bundle = {}
        failed_symbols: list[str] = []

        for symbol in symbols:
            logger.info(f"Generating report data for {symbol}...")

            # Fetch current price
            try:
                price_data = await fetch_price_with_fallback(symbol)
            except Exception as e:
                logger.warning(f"Price fetch failed for {symbol}: {e}")
                price_data = {"error": str(e)}
                failed_symbols.append(symbol)

            # Fetch the history window once and share it with volatility and
            # risk. A report previously made one history call per component
            # plus a correlation call, which is what tripped the rate limit.
            symbol_history = None
            if "error" not in price_data:
                try:
                    symbol_history = await get_price_history(symbol, days=7)
                    history_days = 7
                except Exception:
                    try:
                        symbol_history = await get_price_history(symbol, days=1)
                        history_days = 1
                    except Exception as e:
                        logger.warning("History unavailable for %s: %s", symbol, e)

            # Analyze volatility (reusing the warmed series when available)
            try:
                vol_data = await analyze_volatility_endpoint(
                    symbol=symbol,
                    window_minutes=lookback_days * 24 * 60,
                    z_threshold=settings.volatility_z_score_threshold,
                    history=symbol_history,
                )
            except Exception as e:
                logger.warning(f"Volatility analysis failed for {symbol}: {e}")
                vol_data = {"error": str(e)}
                failed_symbols.append(symbol)

            # Aggregate sentiment
            try:
                sent_data = await aggregate_sentiment_endpoint(
                    symbols=[symbol],
                    sources=["twitter", "reddit"],
                    window_minutes=lookback_days * 24 * 60,
                )
            except Exception as e:
                logger.warning(f"Sentiment analysis failed for {symbol}: {e}")
                sent_data = {"error": str(e)}
                failed_symbols.append(symbol)

            # Calculate risk (reuses the warmed 7-day series from the cache)

            # Calculate risk
            try:
                risk_data = await calculate_risk_score_endpoint(
                    symbols=[symbol],
                    include_factors=["volatility", "liquidity", "correlation"],
                )
            except Exception as e:
                logger.warning(f"Risk assessment failed for {symbol}: {e}")
                risk_data = {"error": str(e)}
                failed_symbols.append(symbol)

            # Mark which components actually succeeded so downstream consumers
            # can distinguish "missing" from "failed".
            component_errors = []
            if isinstance(price_data, dict) and "error" in price_data:
                component_errors.append("price")
            if isinstance(vol_data, dict) and vol_data.get("error"):
                component_errors.append("volatility")
            if isinstance(sent_data, dict) and not sent_data.get("success"):
                component_errors.append("sentiment")
            if isinstance(risk_data, dict) and not risk_data.get("success"):
                component_errors.append("risk")

            if component_errors:
                failed_symbols.append(symbol)
        # The loop appends per component; de-duplicate before returning.

            # calculate_risk_score_endpoint returns
            # {"success": True, "data": {"individual": {...}, "portfolio": ...}},
            # so window_days / correlation_source are inside data.individual,
            # NOT directly under data. The report must unwrap the right level
            # or the summary silently comes back all-None.
            # {"success": True, "data": {"individual": {...}, "portfolio": ...}}
            risk_payload = (
                risk_data.get("data", {}) if isinstance(risk_data, dict) else {}
            )

            intelligence_bundle[symbol] = {
                "price": price_data,
                "volatility": vol_data,
                "sentiment": sent_data,
                "risk": risk_data,
                # Per-symbol window fields surfaced next to the risk object so a
                # consumer reading the report never has to unwrap risk.data.individual.
                "risk_window_days": (
                    (risk_payload.get("individual") or {}).get(symbol, {}).get("window_days")
                ),
                "risk_correlation_source": (
                    (risk_payload.get("individual") or {}).get(symbol, {}).get("correlation_source")
                ),
                "components_ok": [c for c in ("price", "volatility", "sentiment", "risk") if c not in component_errors],
                "components_failed": component_errors,
            }
        
        # Generate executive summary
        exec_summary = generate_executive_summary(intelligence_bundle, report_type)
        
        import time as _time

        started = _time.perf_counter()

        # Calculate total cost
        total_cost = (
            settings.price_feed_price_usd * len(symbols) +
            settings.volatility_alerts_price_usd * len(symbols) +
            settings.sentiment_analysis_price_usd * len(symbols) +
            settings.risk_assessment_price_usd * len(symbols)
        )
        
        # De-duplicate: a symbol can fail several components.
        failed_symbols = list(dict.fromkeys(failed_symbols))
        data_complete = all(_symbol_complete(intelligence_bundle.get(s, {})) for s in symbols)
        priced = [s for s in symbols if "error" not in intelligence_bundle.get(s, {}).get("price", {})]
        if symbols and not priced:
            # No price at all: there is no report to write.
            logger.error("Report aborted: no price data for %s", symbols)
            return {
                "success": False,
                "error": "All intelligence sources failed for every requested symbol",
                "failed_symbols": list(symbols),
                "metadata": {"total_symbols_analyzed": 0, "symbols_analyzed": 0,
                             "failed_symbols": list(symbols), "data_complete": False,
                             "data_quality": "unavailable", "sentiment_quality": "unknown",
                             "cost_usd": round(total_cost, 2)},
                "format_requested": format,
                "cost_usd": total_cost,
            }

        return {
            # success = a report was produced. Completeness is reported separately
            # as data_complete/data_quality so partial results are deliverable
            # and visible instead of being turned into a bare 502.
            "success": True,
            "report": {
                "type": report_type,
                "generated_at": datetime.now(UTC).isoformat(),
                "lookback_days": lookback_days,
                "symbols": symbols,
                "executive_summary": exec_summary,
                "intelligence_by_coin": intelligence_bundle,
                "recommendations": generate_recommendations(intelligence_bundle),
            },
            "metadata": {
                # Top-level history window + correlation source, so consumers
                # do not have to unwrap risk.data.individual.<symbol>.
                "risk_window_days": _report_risk_summary(intelligence_bundle, symbols)["window_days"],
                "risk_correlation_source": _report_risk_summary(intelligence_bundle, symbols)["correlation_source"],
                "total_symbols_analyzed": len(symbols),
                "symbols_analyzed": sum(1 for s in symbols if _symbol_complete(intelligence_bundle.get(s, {}))),
                "failed_symbols": failed_symbols,
                "data_complete": data_complete,
                "data_quality": "complete" if data_complete else "partial",
                "sentiment_quality": (
                    "symbol_level"
                    if any(
                        intelligence_bundle.get(s, {}).get("sentiment", {})
                        .get("data", {}).get("sentiment_quality") == "symbol_level"
                        for s in symbols
                    ) else "macro_proxy"
                ),
                "cost_usd": round(total_cost, 2),
                "data_sources": ["coingecko", "twitter", "reddit"],
                "processing_time_seconds": round(_time.perf_counter() - started, 3),
            },
            "format_requested": format,
            "cost_usd": total_cost,
        }
        
    except ValueError as e:
        logger.error(f"Invalid parameters: {e}")
        return {
            "success": False,
            "error": str(e),
            "report_type": report_type,
        }
    except Exception as e:
        logger.error(f"Report generation error: {e}")
        return {
            "success": False,
            "error": f"Report generation failed: {e!s}",
            "report_type": report_type,
        }


def _symbol_complete(bundle: dict) -> bool:
    """True only when every component is present and successful.

    Components fail in two shapes: a top-level {"error": ...} or a block with
    success=False. Sentiment may also succeed while carrying a
    components_failed marker (zero per-symbol posts), which is incomplete.
    """
    if not isinstance(bundle, dict):
        return False
    price = bundle.get("price")
    if not isinstance(price, dict) or "error" in price:
        return False
    price_payload = price.get("data", price)
    if not isinstance(price_payload, dict) or "price_usd" not in price_payload:
        return False
    for component in ("volatility", "sentiment", "risk"):
        block = bundle.get(component)
        if not isinstance(block, dict):
            return False
        if block.get("error") or block.get("success") is False:
            return False
        if block.get("components_failed"):
            return False
    # A macro-proxy sentiment is lower quality but not a failure; it is
    # surfaced as sentiment_quality rather than marking the report incomplete.
        # Sentiment with no per-symbol posts is not real sentiment data.
        if component == "sentiment" and block.get("success") is not False:
            payload = block.get("data", block)
            if isinstance(payload, dict) and payload.get("components_failed"):
                return False
    return True


def _price_view(data: dict) -> dict:
    """Return price fields only when a real price exists; never default to 0.0."""
    p_info = data.get("price", {})
    if not isinstance(p_info, dict):
        return {}
    if "error" in p_info:
        return {"error": p_info["error"]}
    p_data = p_info.get("data", p_info)
    if not isinstance(p_data, dict) or "price_usd" not in p_data:
        return {"error": "no price data"}
    return p_data


def generate_executive_summary(
    intelligence: dict,
    report_type: str
) -> dict:
    """Generate AI-readable executive summary from intelligence bundle.

    Creates a concise, actionable summary for downstream agents.
    Symbols with incomplete data are reported as unavailable and excluded
    from trend/opportunity calculations instead of being rendered as zeros.
    """
    summary_points = []
    overall_trend = "neutral"
    unavailable: list[str] = []

    for symbol, data in intelligence.items():
        # Extract key signals
        p_info = _price_view(data)
        if "error" in p_info:
            unavailable.append(symbol)
            summary_points.append(
                f"{symbol.upper()} @UNAVAILABLE (data error: {p_info['error'][:120]})"
            )
            continue

        price_usd = p_info.get("price_usd")
        if price_usd is None:
            unavailable.append(symbol)
            summary_points.append(f"{symbol.upper()} @UNAVAILABLE (missing price_usd)")
            continue

        # Fallback sources may not carry a 24h change; None means unknown,
        # and is rendered as n/a rather than a fabricated flat line.
        price_change = p_info.get("change_24h")
        if price_change is None:
            change_text = "change=n/a"
        else:
            change_text = f"{'▲' if float(price_change) > 0 else '▼'}{abs(float(price_change)):.2f}%"
        volume = p_info.get("volume_24h")
        volume_text = f"vol=${float(volume):.0f}" if volume is not None else "vol=n/a"

        sent_info = data.get("sentiment", {})
        sent_data = sent_info.get("data", sent_info) if isinstance(sent_info, dict) else {}
        sentiment_cat = "unknown"
        if isinstance(sent_data, dict):
            sentiment_cat = (sent_data.get("overall") or {}).get("sentiment", "unknown")

        risk_info = data.get("risk", {})
        risk_data = risk_info.get("data", risk_info) if isinstance(risk_info, dict) else {}
        risk_level = "unknown"
        if isinstance(risk_data, dict):
            risk_level = (risk_data.get("individual") or {}).get(symbol, {}).get("risk_level", "unknown")

        vol_info = data.get("volatility", {})
        vol_data = vol_info.get("data", vol_info) if isinstance(vol_info, dict) else {}
        alert_level = "unknown"
        if isinstance(vol_data, dict):
            alert_level = vol_data.get("alert_level", "unknown")

        # Build signal string, marking unknown factors rather than inventing values
        signals = [
            f"{symbol.upper()} @${float(price_usd):.2f}",
            change_text,
            volume_text,
            f"sentiment={sentiment_cat}",
            f"risk={risk_level}",
            f"volatility={alert_level}",
        ]
        if sentiment_cat == "unknown":
            signals[-3] = "sentiment=unknown"
        if risk_level == "unknown":
            signals[-2] = "risk=unknown"
        if alert_level == "unknown":
            signals[-1] = "volatility=unknown"

        summary_points.append(" | ".join(signals))

        # Determine overall trend only from fully-available symbols
        if sentiment_cat in ("bullish", "bearish") and risk_level in ("LOW", "MEDIUM"):
            rank = {"neutral": 0, "bearish": 1, "bullish": 2}
            if rank[sentiment_cat] > rank[overall_trend]:
                overall_trend = sentiment_cat

    complete = [s for s in intelligence if s not in unavailable and _symbol_complete(intelligence[s])]
    critical = [
        k for k, v in intelligence.items()
        if not _price_view(v).get("error")
        and (v.get("risk", {}).get("data", {}) or {}).get("individual", {}).get(k, {}).get("risk_level") == "CRITICAL"
    ]
    opportunities = [
        s for s in summary_points
        if "@" in s and "sentiment=bullish" in s and "risk=LOW" in s and "UNAVAILABLE" not in s
    ]

    return {
        "report_type": report_type,
        "signal_count": len(summary_points),
        "key_signals": summary_points[:5],  # Top 5 signals
        "overall_market_trend": overall_trend if complete else "unavailable",
        "high_risk_assets": critical,
        "actionable_opportunities": len(opportunities),
        "unavailable_symbols": [s for s in intelligence if s not in complete],
        "data_complete": len(complete) == len(intelligence),
    }


def generate_recommendations(intelligence: dict) -> list[str]:
    """Generate AI-actionable recommendations from intelligence.
    
    For use by downstream agents executing trading strategies.
    """
    recommendations = []
    
    for symbol, data in intelligence.items():
        risk_data = data.get("risk", {}).get("data", {}).get("individual", {}).get(symbol, {})
        risk_data.get("risk_level", "UNKNOWN")
        recommendations_list = risk_data.get("recommendations", [])
        
        for rec in recommendations_list[:2]:  # Top 2 recommendations per coin
            recommendations.append(f"{symbol}: {rec}")
    
    return recommendations[:10]  # Limit to top 10 across all coins
