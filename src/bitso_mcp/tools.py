"""MCP tools for the Bitso server.

All trading tools consult the global BITSO_MODE to decide whether to
reject, simulate, or execute real calls. Execution in live mode also
requires an explicit ``confirm=True`` argument.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from mcp.server import Server
from mcp.types import TextContent, Tool

from . import config
from .bitso_client import BitsoAPIError, BitsoClient


def _err(message: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "error": message, "mode": config.get_mode()}
    out.update(extra)
    return out


def _ok(data: Any, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": True, "mode": config.get_mode(), "data": data}
    out.update(extra)
    return out


# ---------------------------------------------------------------------------
# Safety gate
# ---------------------------------------------------------------------------
def _gate_trading(confirm: bool, action: str) -> dict[str, Any] | None:
    """Return an error dict if the action must be blocked, else None.

    Rules:
      - readonly: reject any trading/account-write action.
      - paper:    allow (caller simulates; ``confirm`` is ignored by design).
      - live:     require BOTH BITSO_ENABLE_LIVE=truthy AND confirm=True.

    Caller must additionally branch on ``config.is_paper()`` to simulate
    instead of hitting the real API.
    """
    mode = config.get_mode()
    if mode == "readonly":
        return _err(
            f"Trading action '{action}' is blocked in readonly mode. "
            "Set BITSO_MODE=paper to simulate or BITSO_MODE=live to execute."
        )
    if mode == "live":
        if not config.is_live_enabled():
            return _err(
                f"Trading action '{action}' is blocked: BITSO_MODE=live but "
                "BITSO_ENABLE_LIVE is not enabled. Set BITSO_ENABLE_LIVE=1 "
                "to allow real API execution."
            )
        if not confirm:
            return _err(
                f"Trading action '{action}' requires confirm=True in live mode."
            )
    return None


# ---------------------------------------------------------------------------
# Market tools (public)
# ---------------------------------------------------------------------------
async def bitso_list_books() -> dict[str, Any]:
    """List all trading books available on Bitso."""
    client = BitsoClient()
    try:
        return _ok(await client.list_books())
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_ticker(book: str) -> dict[str, Any]:
    client = BitsoClient()
    try:
        return _ok(await client.ticker(book))
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_order_book(book: str, aggregate: bool = True) -> dict[str, Any]:
    client = BitsoClient()
    try:
        return _ok(await client.order_book(book, aggregate=aggregate))
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_recent_trades(book: str, limit: int = 25) -> dict[str, Any]:
    client = BitsoClient()
    try:
        return _ok(await client.trades(book, limit=limit))
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_market_snapshot(book: str, trades_limit: int = 25) -> dict[str, Any]:
    """Combined view: ticker + order book + recent trades + derived metrics."""
    client = BitsoClient()
    try:
        ticker = await client.ticker(book)
        ob = await client.order_book(book, aggregate=True)
        trades = await client.trades(book, limit=trades_limit)

        bids = ob.get("bids", []) if isinstance(ob, dict) else []
        asks = ob.get("asks", []) if isinstance(ob, dict) else []

        def _to_float(x: Any) -> float | None:
            try:
                return float(x)
            except (TypeError, ValueError):
                return None

        best_bid = _to_float(bids[0].get("price")) if bids else None
        best_ask = _to_float(asks[0].get("price")) if asks else None
        spread = (
            best_ask - best_bid
            if best_bid is not None and best_ask is not None
            else None
        )
        mid = (
            (best_bid + best_ask) / 2
            if best_bid is not None and best_ask is not None
            else None
        )

        snapshot = {
            "book": book,
            "ticker": ticker,
            "best_bid": best_bid,
            "best_ask": best_ask,
            "spread": spread,
            "mid_price": mid,
            "bid_depth": len(bids),
            "ask_depth": len(asks),
            "order_book": ob,
            "recent_trades": trades,
        }
        return _ok(snapshot)
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# Trading tools (private) — gated by BITSO_MODE (+ BITSO_ENABLE_LIVE)
# ---------------------------------------------------------------------------
async def bitso_balance(confirm: bool = False) -> dict[str, Any]:
    blocked = _gate_trading(confirm, "balance")
    if blocked:
        return blocked
    if config.is_paper():
        return _ok(
            {
                "balances": [
                    {"currency": "mxn", "total": "10000.00", "available": "10000.00", "locked": "0.00"},
                    {"currency": "btc", "total": "0.10000000", "available": "0.10000000", "locked": "0.00000000"},
                ],
                "simulated": True,
            }
        )
    client = BitsoClient()
    try:
        return _ok(await client.balances())
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_fees(confirm: bool = False) -> dict[str, Any]:
    blocked = _gate_trading(confirm, "fees")
    if blocked:
        return blocked
    if config.is_paper():
        return _ok(
            {
                "fees": [
                    {"book": "btc_mxn", "taker_fee_percent": "0.65", "maker_fee_percent": "0.50"}
                ],
                "simulated": True,
            }
        )
    client = BitsoClient()
    try:
        return _ok(await client.fees())
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_place_order(
    book: str,
    side: str,
    type: str,
    major: str | None = None,
    minor: str | None = None,
    price: str | None = None,
    client_id: str | None = None,
    time_in_force: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    if side not in ("buy", "sell"):
        return _err("side must be 'buy' or 'sell'")
    if type not in ("market", "limit"):
        return _err("type must be 'market' or 'limit'")
    if type == "limit" and price is None:
        return _err("price is required for limit orders")
    if major is None and minor is None:
        return _err("either 'major' or 'minor' amount must be provided")

    blocked = _gate_trading(confirm, "place_order")
    if blocked:
        return blocked

    if config.is_paper():
        sim = {
            "oid": f"paper-{uuid.uuid4().hex[:12]}",
            "book": book,
            "side": side,
            "type": type,
            "major": major,
            "minor": minor,
            "price": price,
            "client_id": client_id,
            "time_in_force": time_in_force,
            "status": "open",
            "created_at": int(time.time()),
            "simulated": True,
        }
        return _ok(sim)

    client = BitsoClient()
    try:
        return _ok(
            await client.place_order(
                book=book,
                side=side,
                order_type=type,
                major=major,
                minor=minor,
                price=price,
                client_id=client_id,
                time_in_force=time_in_force,
            )
        )
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_cancel_order(oid: str, confirm: bool = False) -> dict[str, Any]:
    if not oid:
        return _err("oid is required")
    blocked = _gate_trading(confirm, "cancel_order")
    if blocked:
        return blocked

    if config.is_paper():
        return _ok({"cancelled": [oid], "simulated": True})

    client = BitsoClient()
    try:
        return _ok(await client.cancel_order(oid))
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


async def bitso_open_orders(
    book: str | None = None, confirm: bool = False
) -> dict[str, Any]:
    blocked = _gate_trading(confirm, "open_orders")
    if blocked:
        return blocked

    if config.is_paper():
        return _ok({"orders": [], "simulated": True})

    client = BitsoClient()
    try:
        return _ok(await client.open_orders(book=book))
    except BitsoAPIError as e:
        return _err(str(e))
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# MCP registration
# ---------------------------------------------------------------------------
_TOOL_SPECS: list[tuple[Tool, Any]] = [
    (
        Tool(
            name="bitso_list_books",
            description="List all trading books available on Bitso (public).",
            inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        bitso_list_books,
    ),
    (
        Tool(
            name="bitso_ticker",
            description="Get the ticker for a book, e.g. 'btc_mxn' (public).",
            inputSchema={
                "type": "object",
                "properties": {"book": {"type": "string", "description": "Book, e.g. btc_mxn"}},
                "required": ["book"],
                "additionalProperties": False,
            },
        ),
        bitso_ticker,
    ),
    (
        Tool(
            name="bitso_order_book",
            description="Get the order book for a given book (public).",
            inputSchema={
                "type": "object",
                "properties": {
                    "book": {"type": "string"},
                    "aggregate": {"type": "boolean", "default": True},
                },
                "required": ["book"],
                "additionalProperties": False,
            },
        ),
        bitso_order_book,
    ),
    (
        Tool(
            name="bitso_recent_trades",
            description="Recent public trades for a book.",
            inputSchema={
                "type": "object",
                "properties": {
                    "book": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                },
                "required": ["book"],
                "additionalProperties": False,
            },
        ),
        bitso_recent_trades,
    ),
    (
        Tool(
            name="bitso_market_snapshot",
            description=(
                "Combined ticker + order book + recent trades with derived "
                "spread, mid price, and depth counts."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "book": {"type": "string"},
                    "trades_limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                },
                "required": ["book"],
                "additionalProperties": False,
            },
        ),
        bitso_market_snapshot,
    ),
    (
        Tool(
            name="bitso_balance",
            description=(
                "Private account balances. Blocked in readonly mode, simulated "
                "in paper mode, real API call in live mode (requires confirm=true)."
            ),
            inputSchema={
                "type": "object",
                "properties": {"confirm": {"type": "boolean", "default": False}},
                "additionalProperties": False,
            },
        ),
        bitso_balance,
    ),
    (
        Tool(
            name="bitso_fees",
            description="Private fee schedule. Mode-gated (see bitso_balance).",
            inputSchema={
                "type": "object",
                "properties": {"confirm": {"type": "boolean", "default": False}},
                "additionalProperties": False,
            },
        ),
        bitso_fees,
    ),
    (
        Tool(
            name="bitso_place_order",
            description=(
                "Place a new order. Blocked in readonly. Simulated in paper. "
                "In live mode, requires confirm=true."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "book": {"type": "string"},
                    "side": {"type": "string", "enum": ["buy", "sell"]},
                    "type": {"type": "string", "enum": ["market", "limit"]},
                    "major": {"type": "string", "description": "Amount in major currency"},
                    "minor": {"type": "string", "description": "Amount in minor currency"},
                    "price": {"type": "string", "description": "Required for limit orders"},
                    "client_id": {"type": "string"},
                    "time_in_force": {"type": "string"},
                    "confirm": {"type": "boolean", "default": False},
                },
                "required": ["book", "side", "type"],
                "additionalProperties": False,
            },
        ),
        bitso_place_order,
    ),
    (
        Tool(
            name="bitso_cancel_order",
            description="Cancel an order by oid. Mode-gated.",
            inputSchema={
                "type": "object",
                "properties": {
                    "oid": {"type": "string"},
                    "confirm": {"type": "boolean", "default": False},
                },
                "required": ["oid"],
                "additionalProperties": False,
            },
        ),
        bitso_cancel_order,
    ),
    (
        Tool(
            name="bitso_open_orders",
            description="List your open orders, optionally filtered by book. Mode-gated.",
            inputSchema={
                "type": "object",
                "properties": {
                    "book": {"type": "string"},
                    "confirm": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        ),
        bitso_open_orders,
    ),
]


def register_tools(server: Server) -> None:
    """Register all Bitso tools on the given MCP server."""
    import json

    tools = [spec for spec, _ in _TOOL_SPECS]
    handlers = {spec.name: handler for spec, handler in _TOOL_SPECS}

    @server.list_tools()
    async def _list_tools() -> list[Tool]:
        return tools

    @server.call_tool()
    async def _call_tool(name: str, arguments: dict[str, Any] | None) -> list[TextContent]:
        handler = handlers.get(name)
        if handler is None:
            result = _err(f"Unknown tool: {name}")
        else:
            try:
                result = await handler(**(arguments or {}))
            except TypeError as e:
                result = _err(f"Invalid arguments for {name}: {e}")
            except Exception as e:  # noqa: BLE001
                result = _err(f"Unexpected error in {name}: {e}")
        return [TextContent(type="text", text=json.dumps(result, default=str))]
