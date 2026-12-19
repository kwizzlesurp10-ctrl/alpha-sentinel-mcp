"""First-party Streamable HTTP MCP JSON-RPC (initialize + tools/list + tools/call)."""

from __future__ import annotations

import json
import logging
from typing import Any

from app.mcp_x402_payment import execute_paid_mcp_tool, extract_mcp_payment_meta
from app.tools_registry import (
    EXPECTED_TOOL_NAMES,
    FREE_TOOLS,
    TOOL_SPECS,
    get_tool_spec,
)

logger = logging.getLogger(__name__)

# Support all published MCP Streamable HTTP protocol versions so modern
# clients and probers (e.g. x402-trust, Claude, Cursor, @modelcontextprotocol/sdk)
# negotiate cleanly while bogus/unknown versions are still rejected.
PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = frozenset(
    {
        "2024-11-05",
        "2025-03-26",
        "2025-06-18",
        "2025-11-25",
    }
)
SERVER_NAME = "alpha-sentinel"
SERVER_VERSION = "0.2.1"


def mcp_tools() -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for spec in TOOL_SPECS:
        item: dict[str, Any] = {
            "name": spec["name"],
            "description": spec["description"].strip(),
            "inputSchema": spec["inputSchema"],
        }
        if "outputSchema" in spec:
            item["outputSchema"] = spec["outputSchema"]
        if "annotations" in spec:
            item["annotations"] = spec["annotations"]
        tools.append(item)
    return tools


def initialize_result(client_version: str | None = None) -> dict[str, Any]:
    # Echo the requested version when supported; otherwise report our latest.
    version = (
        client_version
        if client_version in SUPPORTED_PROTOCOL_VERSIONS
        else PROTOCOL_VERSION
    )
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        "instructions": (
            "Alpha Sentinel market intelligence over x402 on Base. All tools require "
            "USDC payment (HTTP PAYMENT-SIGNATURE or MCP _meta x402/payment). "
            "Use /tools/{tool}/sample for rate-limited previews."
        ),
    }


def tools_list_result() -> dict[str, Any]:
    tools = mcp_tools()
    names = [t["name"] for t in tools]
    if "fetch_price" not in names:
        raise RuntimeError("registry missing fetch_price")
    return {"tools": tools}


async def _execute_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    from app.intelligence.price_feed import fetch_price_endpoint
    from app.intelligence.reports import generate_market_report_endpoint
    from app.intelligence.risk import calculate_risk_score_endpoint
    from app.intelligence.sentiment import aggregate_sentiment_endpoint
    from app.intelligence.volatility import analyze_volatility_endpoint

    if name == "fetch_price":
        return await fetch_price_endpoint(str(arguments.get("symbol") or "btc"))
    if name == "analyze_volatility":
        return await analyze_volatility_endpoint(
            str(arguments.get("symbol") or "btc"),
            int(arguments.get("window_minutes") or 60),
            float(arguments.get("z_threshold") or 2.0),
        )
    if name == "aggregate_sentiment":
        symbols = arguments.get("symbols") or ["btc"]
        if isinstance(symbols, str):
            symbols = [symbols]
        return await aggregate_sentiment_endpoint(
            list(symbols),
            arguments.get("sources"),
            int(arguments.get("window_minutes") or 60),
        )
    if name == "calculate_risk_score":
        symbols = arguments.get("symbols") or ["btc"]
        if isinstance(symbols, str):
            symbols = [symbols]
        return await calculate_risk_score_endpoint(list(symbols), arguments.get("include_factors"))
    if name == "generate_market_report":
        symbols = arguments.get("symbols")
        if isinstance(symbols, str):
            symbols = [symbols]
        return await generate_market_report_endpoint(
            str(arguments.get("report_type") or "daily"),
            symbols,
            str(arguments.get("format") or "json"),
        )
    from app.stocksmaxxing.executor import execute_stocksmaxxing_tool
    from app.stocksmaxxing.registry import STOCKSMAXXING_TOOL_NAMES

    if name in STOCKSMAXXING_TOOL_NAMES:
        return await execute_stocksmaxxing_tool(name, arguments)

    if name == "payment_option_usage":
        from app.payment_option_usage import get_usage_report

        return {"success": True, "data": await get_usage_report()}

    raise ValueError(f"Unhandled tool: {name}")


async def run_tool_sample(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute tool logic for /tools/{name}/sample without x402 (rate-limited at HTTP layer)."""
    arguments = arguments or {}
    try:
        result = await _execute_tool(name, arguments)
    except Exception as exc:
        logger.exception("sample tool %s failed", name)
        return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    return {
        "content": [{"type": "text", "text": json.dumps(result)}],
        "structuredContent": result,
    }


async def call_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    arguments = dict(arguments or {})
    spec = get_tool_spec(name)
    if spec is None:
        return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {name}"}]}

    # MCP x402 transport: payment rides in params._meta["x402/payment"]. Older
    # clients nested _meta inside arguments; accept both, never pass it on.
    payment_meta = extract_mcp_payment_meta({"_meta": meta}) if isinstance(meta, dict) else None
    if payment_meta is None:
        payment_meta = extract_mcp_payment_meta(arguments)
    arguments.pop("_meta", None)
    arguments.pop("meta", None)

    validation_error = validate_tool_arguments(name, arguments)

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        try:
            result = await _execute_tool(name, args)
        except Exception as exc:
            logger.exception("MCP tool %s failed", name)
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
        return {
            "content": [{"type": "text", "text": json.dumps(result)}],
            "structuredContent": result,
        }

    if name in FREE_TOOLS:
        if validation_error is not None:
            return {
                "isError": True,
                "content": [{
                    "type": "text",
                    "text": f"Invalid arguments for {name}: {validation_error}",
                }],
            }
        return await handler(arguments)

    # For paid tools:
    # - Unpaid discovery/prober calls (e.g. x402-trust sending arguments={})
    #   MUST still receive the x402 v2 PaymentRequired challenge (with an
    #   optional input_hint if args are missing/malformed).
    # - Paid calls validate inputSchema BEFORE verify/settle so a paying buyer
    #   with malformed arguments is rejected without being charged.
    if payment_meta is not None and validation_error is not None:
        return {
            "isError": True,
            "content": [{
                "type": "text",
                "text": f"Invalid arguments for {name}: {validation_error}",
            }],
        }

    return await execute_paid_mcp_tool(
        name,
        arguments,
        payment_meta,
        handler,
        input_hint=validation_error if payment_meta is None else None,
    )


def validate_tool_arguments(
    tool_name: str, arguments: dict[str, Any] | None
) -> str | None:
    """Return an error message if arguments violate the tool's inputSchema.

    Shared by the MCP path and the HTTP payment gate so both reject bad input
    before charging the caller. Returns None when valid or when no arguments
    were pre-parsed (the handler will produce its own 400/422).
    """
    if arguments is None:
        # No pre-parsed arguments: cannot conclude invalid, defer to handler.
        return None
    spec = get_tool_spec(tool_name)
    if spec is None:
        return None
    schema = spec.get("inputSchema")
    if not schema:
        return None
    try:
        from jsonschema import Draft202012Validator

        errors = sorted(
            Draft202012Validator(schema).iter_errors(arguments),
            key=lambda e: list(e.absolute_path),
        )
    except Exception as exc:  # pragma: no cover - defensive, never block a call
        logger.warning("schema validation failed for %s: %s", tool_name, exc)
        return None
    if not errors:
        return None
    first = errors[0]
    path = "/".join(str(p) for p in first.absolute_path) or "<root>"
    return f"{first.message} (at {path})"


def _json_args_from_request(request) -> dict[str, Any]:
    """Best-effort argument extraction from an incoming HTTP request."""
    # The tool handlers already parse query/body into arguments; do NOT guess
    # from raw query params here, or a valid call with an empty body would look
    # like "{}" and fail required-field validation before the payment gate.
    body = getattr(request.state, "x402_args", None)
    if isinstance(body, dict):
        return body
    # If nothing was pre-parsed, there are no arguments to validate yet; let
    # the handler/tool layer produce the proper 422/400.
    return None


def jsonrpc_response(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


async def handle_jsonrpc(payload: dict[str, Any]) -> dict[str, Any] | None:
    method = payload.get("method")
    req_id = payload.get("id")
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        params = {}

    if not isinstance(method, str) or not method.strip():
        return jsonrpc_error(req_id, -32600, "Invalid Request: method is required")

    if method in ("notifications/initialized", "initialized"):
        return None

    if method == "initialize":
        requested = params.get("protocolVersion")
        # Reject versions we do not implement instead of echoing them back:
        # an agent that thinks it negotiated 1999-01-01 will misread the result.
        if requested is not None and requested not in SUPPORTED_PROTOCOL_VERSIONS:
            return jsonrpc_error(
                req_id,
                -32602,
                f"Unsupported protocol version: {requested}. "
                f"Supported: {sorted(SUPPORTED_PROTOCOL_VERSIONS)}",
            )
        return jsonrpc_response(req_id, initialize_result(requested or PROTOCOL_VERSION))
    if method == "tools/list":
        return jsonrpc_response(req_id, tools_list_result())
    if method == "tools/call":
        name = params.get("name") or params.get("tool")
        args = params.get("arguments") or params.get("args") or {}
        if not name:
            return jsonrpc_error(req_id, -32602, "tools/call requires name")
        meta = params.get("_meta")
        result = await call_tool(
            str(name),
            args if isinstance(args, dict) else {},
            meta if isinstance(meta, dict) else None,
        )
        return jsonrpc_response(req_id, result)
    if method == "ping":
        return jsonrpc_response(req_id, {})

    if req_id is None:
        return None
    return jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def registered_tool_names() -> list[str]:
    return list(EXPECTED_TOOL_NAMES)
