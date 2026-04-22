# bitso-mcp

A minimal Python MCP server exposing Bitso's public + private API with a
global safety-mode switch. Designed to plug into any MCP-compatible client
(Claude Desktop, Cursor, OpenClaw, etc.) over stdio.

## Safety modes

Set with the `BITSO_MODE` environment variable (default: `readonly`):

| Mode       | Public tools | Trading tools                                             |
| ---------- | ------------ | --------------------------------------------------------- |
| `readonly` | allowed      | rejected with a clear error                               |
| `paper`    | allowed      | accepted and **simulated** — no real Bitso calls          |
| `live`     | allowed      | executed against the real Bitso API, **requires** `confirm=true` |

Every trading tool accepts a `confirm: bool = false` argument:

- `readonly` → always rejected
- `paper` → simulated (confirm is ignored)
- `live` + `confirm=false` → rejected
- `live` + `confirm=true` → real API call

## File tree

```
bitso-mcp/
├── README.md
├── .gitignore
├── requirements.txt
└── src/
    └── bitso_mcp/
        ├── __init__.py
        ├── config.py          # BITSO_MODE + helpers
        ├── bitso_client.py    # async Bitso HTTP client + HMAC signing
        ├── tools.py           # MCP tool implementations + safety gate
        └── server.py          # MCP stdio entry point
```

## Tools

Market (public, always allowed):

- `bitso_list_books`
- `bitso_ticker(book)`
- `bitso_order_book(book, aggregate=true)`
- `bitso_recent_trades(book, limit=25)`
- `bitso_market_snapshot(book, trades_limit=25)` — ticker + order book + trades
  plus derived `best_bid`, `best_ask`, `spread`, `mid_price`, `bid_depth`,
  `ask_depth`.

Trading (private, mode-gated, all accept `confirm: bool = false`):

- `bitso_balance`
- `bitso_fees`
- `bitso_place_order(book, side, type, [major|minor], price?, client_id?, time_in_force?)`
- `bitso_cancel_order(oid)`
- `bitso_open_orders(book?)`

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Environment variables

```bash
export BITSO_MODE=readonly            # readonly | paper | live
export BITSO_API_KEY=your_key         # required for paper? no. for live? yes.
export BITSO_API_SECRET=your_secret
export BITSO_BASE_URL=https://api.bitso.com   # optional; defaults shown
```

## Run (stdio)

```bash
python -m bitso_mcp.server
```

With the `src` layout, run from the repo root (the module is importable via
`PYTHONPATH=src`):

```bash
PYTHONPATH=src python -m bitso_mcp.server
```

## Claude Desktop / generic MCP client config

`~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "bitso": {
      "command": "python",
      "args": ["-m", "bitso_mcp.server"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/bitso-mcp/src",
        "BITSO_MODE": "readonly"
      }
    }
  }
}
```

## OpenClaw MCP registration

Register the server with the OpenClaw CLI (stdio transport):

```bash
openclaw mcp add bitso \
  --command python \
  --args "-m" "bitso_mcp.server" \
  --env PYTHONPATH=/absolute/path/to/bitso-mcp/src \
  --env BITSO_MODE=readonly \
  --env BITSO_API_KEY=$BITSO_API_KEY \
  --env BITSO_API_SECRET=$BITSO_API_SECRET
```

For paper/live mode, switch `BITSO_MODE` accordingly. Use `live` only when
you truly want real orders to be placed.

## Example calls

Readonly (default) — public works, trading blocked:

```json
// bitso_ticker
{ "book": "btc_mxn" }

// bitso_place_order — REJECTED
{ "book": "btc_mxn", "side": "buy", "type": "market", "minor": "100" }
```

Paper — simulated:

```bash
BITSO_MODE=paper python -m bitso_mcp.server
```

```json
// bitso_place_order — returns a fake oid, no real call
{ "book": "btc_mxn", "side": "buy", "type": "limit", "major": "0.001", "price": "1200000" }
```

Live — real call, explicit confirm:

```bash
BITSO_MODE=live BITSO_API_KEY=... BITSO_API_SECRET=... python -m bitso_mcp.server
```

```json
// bitso_place_order
{
  "book": "btc_mxn",
  "side": "buy",
  "type": "limit",
  "major": "0.001",
  "price": "1200000",
  "confirm": true
}
```

## Assumptions

- Bitso v3 REST API at `https://api.bitso.com` (overridable via
  `BITSO_BASE_URL`). Signing format used:
  `HMAC_SHA256(secret, nonce + METHOD + request_path + json_body)` with header
  `Authorization: Bitso <key>:<nonce>:<signature>`, which matches the
  documented Bitso private API scheme.
- `request_path` includes the query string for GET/DELETE with params, and
  the JSON body is the literal request body for POST.
- Responses are unwrapped: if the payload is `{"success": true, "payload": …}`
  we return the `payload`; errors raise `BitsoAPIError`.
- Paper mode does not reach the network for trading tools; it returns
  deterministic-looking but synthetic data so agents can exercise the full
  flow safely.
- `confirm=true` is enforced only in `live` mode. In `paper` it's ignored by
  design so simulated flows don't require it.
- The `mcp` Python SDK (>= 1.2) is available on the client side; this server
  uses its stdio transport and the `Server`/`Tool`/`TextContent` primitives.
- No persistence, no database, no Docker — everything is in-process and
  environment-driven, per the project constraints.
